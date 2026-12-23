"""Проверка файлов и компьютера движком Защитника Windows: в фоне, с прогрессом, остановкой и сохранением.

Почему так: прежняя «полная проверка» запускалась вслепую (часами, без процента и без кнопки «стоп»), а служба Защитника
продолжала работать даже после таймаута. Теперь:
 * по умолчанию проверяются только подозрительные файлы из последней проверки (минуты, настоящий прогресс «3 из 8»);
 * быстрая и полная проверки - только по явной просьбе и с предупреждением, с временем и кнопкой «Остановить»;
 * одна проверка за раз; остановка отменяет и сам Защитник (MpCmdRun -Cancel);
 * по умолчанию ничего не удаляется: «Только проверить». Карантин - отдельный шаг и только после явного «да»,
   файлы при этом не стираются навсегда, их можно вернуть в «Защита от вирусов и угроз - Журнал защиты»."""
import logging
import re
import subprocess
import threading
import time
from pathlib import Path

from core.util import BELOW_NORMAL, IS_WINDOWS, NO_WINDOW, read_json, write_json

log = logging.getLogger("defender")

MAX_FILES = 15
FILE_TIMEOUT = 240
LIMITS = {"quick": 3600, "full": 8 * 3600}
KIND_NAME = {"files": "проверка подозрительных файлов", "quick": "быстрая проверка", "full": "полная проверка"}
CLEAN = re.compile(r"found no threats|не обнаружил|угроз не найдено|не найдено", re.I)
THREAT = re.compile(r"found\s+\d+\s+threat|обнаружил[аи]?\s+\d+|угроз[аы]?:\s*\d+|threat", re.I)


def classify(text):
    if CLEAN.search(text):
        return "clean"
    if THREAT.search(text):
        return "threat"
    return "unknown"


def mmss(seconds):
    seconds = int(max(0, seconds))
    return f"{seconds // 3600}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}" if seconds >= 3600 else f"{seconds // 60}:{seconds % 60:02d}"


class _Proc:
    def __init__(self, args):
        self.p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  creationflags=NO_WINDOW | BELOW_NORMAL)
        self._out = b""
        self._t = threading.Thread(target=self._read, daemon=True)
        self._t.start()

    def _read(self):
        self._out = self.p.stdout.read() or b""

    def poll(self):
        return self.p.poll()

    def kill(self):
        try:
            self.p.kill()
        except OSError:
            pass

    def output(self):
        self._t.join(2)
        raw = self._out
        for enc in ("utf-8", "cp866", "cp1251"):
            try:
                return raw.decode(enc)
            except UnicodeDecodeError:
                continue
        return raw.decode("utf-8", "replace")


class DefenderJob:
    def __init__(self, find_exe, emit=lambda ev: None, announce=lambda text: None, state_path=None, turns=None,
                 clock=time.time, spawn=None, windows=IS_WINDOWS, poll=0.5):
        self.find_exe, self.emit, self.announce, self.turns = find_exe, emit, announce, turns
        self.path = Path(state_path) if state_path else None
        self.clock, self.spawn, self.windows, self.poll = clock, spawn or _Proc, windows, poll
        self.lock = threading.Lock()
        self.cancel_flag = threading.Event()
        self.proc = None
        self.job = read_json(self.path, None) if self.path else None
        if self.job and self.job.get("state") == "running":      # приложение закрыли посреди проверки
            self.job["state"] = "interrupted"
            self.job["step"] = "Проверка прервана: Джей был закрыт. Начни заново, уже проверенные файлы пропустятся."
            self._save()

    # -- состояние
    def _save(self):
        if self.path and self.job:
            try:
                write_json(self.path, self.job)
            except OSError:
                log.info("состояние проверки не записано")

    def _event(self):
        j = self.job
        self.emit({k: j.get(k) for k in ("id", "kind", "state", "step", "done", "total", "started", "finished", "summary", "threats", "remove")}
                  | {"elapsed": int((j.get("finished") or self.clock()) - j["started"]), "name": KIND_NAME.get(j["kind"], "")})

    def running(self):
        return bool(self.job and self.job.get("state") == "running")

    def status(self):
        j = self.job
        if not j:
            return "Проверок Защитником ещё не было."
        if j["state"] == "running":
            tail = f" Файлов: {j['done']} из {j['total']}." if j["kind"] == "files" else " Защитник не сообщает процент, поэтому показываю время."
            return f"Идёт проверка ({KIND_NAME[j['kind']]}), прошло {mmss(self.clock() - j['started'])}.{tail} Остановить можно в любой момент."
        return j.get("summary") or j.get("step") or "Проверка завершена."

    # -- запуск
    def start(self, kind, files=None, remove=False):
        if not self.windows:
            return "Ошибка: доступно только в Windows."
        if kind not in ("files", "quick", "full"):
            return "Ошибка: kind = files, quick или full."
        exe = self.find_exe()
        if not exe:
            return "Ошибка: не нашёл движок Защитника Windows (MpCmdRun.exe). Возможно, стоит другой антивирус."
        files = [str(f) for f in (files or [])][:MAX_FILES]
        if kind == "files" and not files:
            return "Нечего проверять: в последней проверке нет подозрительных файлов."
        with self.lock:
            if self.running():
                return "Проверка уже идёт. " + self.status()
            old = self.job if (self.job and kind == "files" and self.job.get("kind") == "files" and self.job.get("state") != "done"
                               and self.clock() - self.job.get("started", 0) < 12 * 3600) else None
            known = {r["path"]: r for r in (old or {}).get("results", []) if r["verdict"] == "clean"} if not remove else {}
            self.cancel_flag.clear()
            self.job = {"id": f"d{int(self.clock() * 1000)}", "kind": kind, "state": "running", "started": self.clock(), "finished": None,
                        "step": "Запускаю…", "done": 0, "total": len(files) if kind == "files" else 0, "files": files,
                        "results": [], "summary": "", "threats": [], "remove": bool(remove)}
            self._save()
            self._event()
        threading.Thread(target=self._run, args=(exe, known), daemon=True, name="defender-job").start()
        what = {"files": f"проверка {len(files)} подозрительных файлов (минуты)", "quick": "быстрая проверка (обычно 5–20 минут)",
                "full": "полная проверка (может идти от одного до нескольких часов)"}[kind]
        mode = ("Найденное Защитник поместит в карантин (файлы не стираются, вернуть можно в «Журнале защиты»)." if remove
                else "Только проверка: ничего не удаляется и не меняется.")
        return f"Запустил в фоне: {what}. {mode} В чате карточка со временем и кнопкой «Остановить». Скажу, когда закончу."

    def _spawn_wait(self, args, limit):
        """Запускает процесс и ждёт: следит за отменой и лимитом. Возвращает (текст, причина: ok|cancel|timeout)."""
        proc = self.proc = self.spawn(args)
        began, last = self.clock(), 0.0
        while proc.poll() is None:
            if self.cancel_flag.is_set():
                proc.kill()
                return proc.output(), "cancel"
            now = self.clock()
            if now - began > limit:
                proc.kill()
                return proc.output(), "timeout"
            if now - last >= 1:
                last = now
                self._event()
            time.sleep(self.poll)
        if self.cancel_flag.is_set():
            return proc.output(), "cancel"
        return proc.output(), "ok"

    def _run(self, exe, known):
        j = self.job
        remove = j["remove"]
        flags = [] if remove else ["-DisableRemediation"]
        try:
            if j["kind"] == "files":
                for n, path in enumerate(j["files"], 1):
                    if self.cancel_flag.is_set():
                        break
                    name = Path(path).name
                    j["done"] = n - 1
                    if path in known:
                        j["results"].append({**known[path], "cached": True})
                        j["done"] = n
                        continue
                    j["step"] = f"Файл {n} из {len(j['files'])}: {name}"
                    self._save()
                    self._event()
                    text, why = self._spawn_wait([exe, "-Scan", "-ScanType", "3", "-File", path] + flags, FILE_TIMEOUT)
                    if why == "cancel":
                        break
                    if why == "timeout":
                        self._cancel_engine(exe)           # служба Защитника сама не остановится
                    j["results"].append({"path": path, "name": name, "verdict": "unknown" if why == "timeout" else classify(text),
                                         "note": text.strip()[-160:]})
                    j["done"] = n
                    self._save()
            else:
                j["step"] = "Защитник проверяет компьютер…"
                self._event()
                text, why = self._spawn_wait([exe, "-Scan", "-ScanType", "1" if j["kind"] == "quick" else "2"] + flags, LIMITS[j["kind"]])
                if why != "cancel":
                    verdict = "unknown" if why == "timeout" else classify(text)
                    j["results"].append({"path": "", "name": KIND_NAME[j["kind"]], "verdict": verdict, "note": text.strip()[-300:]})
                    if why == "timeout":
                        self._cancel_engine(exe)
            state = "cancelled" if self.cancel_flag.is_set() else "done"
        except Exception as e:
            log.exception("проверка Защитником")
            state = "error"
            j["step"] = f"Ошибка: {str(e)[:100]}"
        if self.cancel_flag.is_set() and self.proc is not None:
            self._cancel_engine(exe)
        j["threats"] = [r["name"] for r in j["results"] if r["verdict"] == "threat"]
        j["finished"] = self.clock()
        j["turn"] = self.turns() if self.turns else 0
        j["state"] = state
        j["summary"] = self._summary(j, state)
        j["step"] = j["summary"]
        self._save()
        self._event()
        if state != "cancelled":
            try:
                self.announce(j["summary"])
            except Exception:
                log.exception("объявление итога проверки")

    def _cancel_engine(self, exe):
        try:
            p = self.spawn([exe, "-Cancel"])
            end = self.clock() + 15
            while p.poll() is None and self.clock() < end:
                time.sleep(0.2)
        except Exception:
            log.info("не удалось отменить проверку в Защитнике")

    @staticmethod
    def _summary(j, state):
        spent = mmss((j.get("finished") or time.time()) - j["started"])
        res = j["results"]
        if state == "cancelled":
            return f"Проверка остановлена. Успели проверить: {len(res)}, угроз среди них: {len(j['threats'])}. Ничего не удалено."
        if state == "error":
            return j["step"]
        threats = j["threats"]
        unknown = [r["name"] for r in res if r["verdict"] == "unknown"]
        if threats:
            names = ", ".join(threats[:5])
            return (f"Защитник нашёл угрозы: {names}. Файлы не тронуты. Можно переместить их в карантин: "
                    "это обратимо, вернуть можно в «Защита от вирусов и угроз», «Журнал защиты».")
        text = f"Проверка завершена за {spent}: угроз не найдено."
        if unknown:
            text += f" Без однозначного ответа: {', '.join(unknown[:3])}."
        return text

    # -- остановка
    def cancel(self):
        if not self.running():
            return "Сейчас ничего не проверяется."
        self.cancel_flag.set()
        if self.proc is not None:
            self.proc.kill()
        return "Останавливаю проверку. Ничего не удалено."

    # -- карантин: отдельный шаг, только по явному согласию
    def quarantine(self, voice=True):
        j = self.job
        if self.running():
            return "Ошибка: проверка ещё идёт."
        threats = [r for r in (j or {}).get("results", []) if r["verdict"] == "threat" and r["path"]]
        if not threats or j.get("kind") != "files":
            return "Ошибка: нет угроз, найденных точечной проверкой файлов. Сначала defender_scan."
        if self.clock() - (j.get("finished") or 0) > 1800:
            return "Ошибка: результат устарел, проверь файлы заново."
        if voice and self.turns and self.turns() <= j.get("turn", 0):
            return "Ошибка: нужно отдельное согласие человека. Спроси «Поместить в карантин?» и вызови только после ответа «да»."
        return self.start("files", [r["path"] for r in threats], remove=True)
