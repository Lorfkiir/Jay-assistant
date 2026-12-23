"""Вкладки браузера: список, закрыть нужные, закрыть все. Работает через UI Automation Windows (вкладки Chrome, Edge,
Яндекс, Brave, Opera, Vivaldi, Firefox видны как элементы «TabItem»), без расширений и без доступа к содержимому страниц.
Подтверждений Джей не спрашивает; единственное, что может появиться, — собственный вопрос браузера «Закрыть страницу?»
для несохранённых форм."""
import json
import logging
import time

from core.util import powershell

log = logging.getLogger("tabs")

BROWSERS = ("chrome", "msedge", "firefox", "opera", "brave", "vivaldi", "browser", "yandex")
ALIASES = {"хром": "chrome", "chrome": "chrome", "эдж": "msedge", "edge": "msedge", "яндекс": "browser", "яндекс браузер": "browser",
           "firefox": "firefox", "фаерфокс": "firefox", "файрфокс": "firefox", "опера": "opera", "opera": "opera",
           "брейв": "brave", "brave": "brave", "вивальди": "vivaldi"}

HEAD = r"""
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
$A=[System.Windows.Automation.AutomationElement]; $T=[System.Windows.Automation.TreeScope]
$names=@(%s)
$root=$A::RootElement
$wins=$root.FindAll($T::Children,(New-Object System.Windows.Automation.PropertyCondition($A::ControlTypeProperty,[System.Windows.Automation.ControlType]::Window)))
function Tabs-Of($w){
  $tc=New-Object System.Windows.Automation.PropertyCondition($A::ControlTypeProperty,[System.Windows.Automation.ControlType]::TabItem)
  $w.FindAll($T::Descendants,$tc)
}
function Proc-Of($w){ try{(Get-Process -Id $w.Current.ProcessId -ErrorAction Stop).ProcessName.ToLower()}catch{''} }
"""

LIST = HEAD + r"""
$out=@()
foreach($w in $wins){ $p=Proc-Of $w; if($names -notcontains $p){continue}
  $i=0; foreach($t in (Tabs-Of $w)){ $sel=$false; try{$sel=$t.GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern).Current.IsSelected}catch{}
    $out+=[pscustomobject]@{win=$w.Current.NativeWindowHandle;proc=$p;idx=$i;name=$t.Current.Name;sel=$sel}; $i++ } }
ConvertTo-Json -Compress -InputObject @($out)
"""

SELECT = HEAD + r"""
foreach($w in $wins){ if($w.Current.NativeWindowHandle -ne %d){continue}
  $i=0; foreach($t in (Tabs-Of $w)){ if($i -eq %d){ $t.GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern).Select(); 'ok' }; $i++ } }
"""

ADDRESS = HEAD + r"""
foreach($w in $wins){ $p=Proc-Of $w; if($names -notcontains $p){continue}
  $ec=New-Object System.Windows.Automation.PropertyCondition($A::ControlTypeProperty,[System.Windows.Automation.ControlType]::Edit)
  foreach($e in $w.FindAll($T::Descendants,$ec)){
    $n=$e.Current.Name
    if($n -match '(?i)address|адрес|search or enter|поиск или'){
      try{ $v=$e.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).Current.Value; if($v){ $v; exit } }catch{} } } }
"""

PLAYER_TIME = HEAD + r"""
foreach($w in $wins){ $p=Proc-Of $w; if($names -notcontains $p){continue}
  $tc=New-Object System.Windows.Automation.PropertyCondition($A::ControlTypeProperty,[System.Windows.Automation.ControlType]::Text)
  $times=@()
  foreach($e in $w.FindAll($T::Descendants,$tc)){
    $n=[string]$e.Current.Name
    if($n -match '^\s*((?:\d{1,2}:)?\d{1,2}:\d{2})\s*(?:/|из)\s*((?:\d{1,2}:)?\d{1,2}:\d{2})\s*$'){ $Matches[1]+' '+$Matches[2]; exit }
    if($n -match '^\s*(?:\d{1,2}:)?\d{1,2}:\d{2}\s*$'){ $times+=$n.Trim() } }
  if($times.Count -ge 2){ $times[0]+' '+$times[1] }
  exit }
"""

SEEK = HEAD + r"""
Add-Type -AssemblyName System.Windows.Forms
Add-Type -TypeDefinition 'using System.Runtime.InteropServices; public class JayM{[DllImport("user32.dll")]public static extern bool SetCursorPos(int x,int y);[DllImport("user32.dll")]public static extern void mouse_event(int f,int dx,int dy,int d,int e);}'
foreach($w in $wins){ $p=Proc-Of $w; if($names -notcontains $p){continue}
  try{ $w.SetFocus() }catch{}; Start-Sleep -Milliseconds 300
  $r=$w.Current.BoundingRectangle
  [JayM]::SetCursorPos([int]($r.Left+$r.Width/2),[int]($r.Top+$r.Height/2)); Start-Sleep -Milliseconds 600
  $sc=New-Object System.Windows.Automation.PropertyCondition($A::ControlTypeProperty,[System.Windows.Automation.ControlType]::Slider)
  $best=$null; $bw=0
  foreach($e in $w.FindAll($T::Descendants,$sc)){
    $b=$e.Current.BoundingRectangle
    if($e.Current.IsOffscreen -or $b.Width -lt 200 -or $b.Height -gt 80){continue}
    $nm=[string]$e.Current.Name
    if($nm -match '(?i)volume|громк|звук'){continue}
    if($b.Width -gt $bw){ $best=$b; $bw=$b.Width } }
  if($best -eq $null){ 'none'; exit }
  $x=[int]($best.Left+$best.Width*%d/1000); $y=[int]($best.Top+$best.Height/2)
  [JayM]::SetCursorPos($x,$y); Start-Sleep -Milliseconds 150
  [JayM]::mouse_event(2,0,0,0,0); [JayM]::mouse_event(4,0,0,0,0)
  'ok'
  exit }
'none'
"""

CLOSE_WINDOWS = HEAD + r"""
$n=0; foreach($w in $wins){ $p=Proc-Of $w; if($names -notcontains $p){continue}
  try{ $w.GetCurrentPattern([System.Windows.Automation.WindowPattern]::Pattern).Close(); $n++ }catch{} }
$n
"""


def _names(browser):
    word = str(browser or "").strip().lower()
    key = ALIASES.get(word) or (word if word in BROWSERS else None)
    return [key] if key else list(BROWSERS)


def _quote(names):
    return ",".join("'" + n + "'" for n in names)


def clock_seconds(text):
    """«1:02:05» или «12:30» → секунды; None, если не время."""
    try:
        parts = [int(p) for p in str(text).strip().split(":")]
    except ValueError:
        return None
    if not 2 <= len(parts) <= 3 or any(p < 0 for p in parts):
        return None
    total = 0
    for p in parts:
        total = total * 60 + p
    return total


class Tabs:
    BUDGET = 50          # секунд на одну команду: дольше инструмент не живёт, а Ctrl+W продолжали бы слать вхолостую

    def __init__(self, hotkey, ps=None, sleep=time.sleep, foreground=lambda handle: None, foreground_process=lambda: ""):
        self.hotkey, self.sleep, self.foreground, self.foreground_process = hotkey, sleep, foreground, foreground_process
        self.ps = ps or (lambda script, timeout=20: powershell(script, timeout))

    def _run(self, script, browser, *args):
        code, out = self.ps(script % ((_quote(_names(browser)),) + args), 25)
        return code, (out or "").strip()

    def list(self, browser=""):
        code, out = self._run(LIST, browser)
        if code != 0 or not out:
            return []
        try:
            data = json.loads(out)
        except ValueError:
            return []
        data = [data] if isinstance(data, dict) else data
        return [t for t in data if isinstance(t, dict) and str(t.get("name", "")).strip()]

    def _which(self):
        """Какой браузер имеется в виду, если не сказано: тот, в котором человек сейчас; иначе единственный открытый; иначе None (спросить)."""
        try:
            now = str(self.foreground_process() or "").lower().removesuffix(".exe")
        except Exception:
            now = ""
        if now in BROWSERS:
            return now
        procs = {t["proc"] for t in self.list("")}
        return next(iter(procs)) if len(procs) == 1 else ("" if not procs else None)

    def url(self, browser=""):
        """Адрес страницы из адресной строки верхнего окна браузера (если браузер её отдаёт)."""
        code, out = self._run(ADDRESS, browser)
        line = out.splitlines()[0].strip() if code == 0 and out else ""
        if line and not line.lower().startswith(("http://", "https://")) and "." in line and " " not in line:
            line = "https://" + line                      # браузеры прячут «https://» в адресной строке
        return line if line.lower().startswith(("http://", "https://")) else ""

    def player_time(self, browser=""):
        """Время видеоплеера на странице: (сейчас, всего) в секундах, если плеер отдаёт его текстом; иначе None."""
        code, out = self._run(PLAYER_TIME, browser)
        parts = out.split() if code == 0 and out else []
        if len(parts) != 2:
            return None
        cur, total = (clock_seconds(x) for x in parts)
        return (cur, total) if cur is not None and total and cur <= total else None

    def seek(self, fraction, browser=""):
        """Кликнуть по полосе перемотки плеера на доле fraction (0–1). True, если полоса найдена."""
        permille = max(0, min(999, int(float(fraction) * 1000)))
        code, out = self._run(SEEK, browser, permille)
        return code == 0 and out.endswith("ok")

    def _select(self, tab, browser):
        self.foreground(int(tab["win"]))
        code, out = self._run(SELECT, browser, int(tab["win"]), int(tab["idx"]))
        return code == 0 and "ok" in out

    def _close_selected(self):
        self.hotkey("ctrl+w")
        self.sleep(0.35)

    def run(self, action, text="", browser=""):
        action = str(action or "").strip().lower()
        if action == "close_current":
            self.hotkey("ctrl+w")
            return "Закрыл вкладку."
        if action == "close_all":
            browser = browser or self._which()
            if browser is None:
                return "Открыто несколько браузеров. Скажи, в каком закрыть все вкладки: «в хроме», «в эдже»."
            code, out = self._run(CLOSE_WINDOWS, browser)
            n = int(out) if code == 0 and out.isdigit() else 0
            return f"Закрыл окна браузера: {n}, все вкладки вместе с ними." if n else "Открытых окон браузера не нашёл."
        tabs = self.list(browser)
        if not tabs:
            return "Вкладок не вижу: браузер не открыт или не отдаёт список вкладок."
        if action == "list":
            return "Вкладки: " + "; ".join(f"{t['name'][:60]}" + (" (текущая)" if t.get("sel") else "") for t in tabs[:25]) + \
                (f"; и ещё {len(tabs) - 25}" if len(tabs) > 25 else "") + "."
        if action == "close_matching":
            word = str(text or "").strip().lower()
            if len(word) < 2:
                return "Ошибка: скажи, какие вкладки закрыть (часть названия или сайт)."
            closed, end = 0, time.monotonic() + self.BUDGET
            for _ in range(40):
                if time.monotonic() > end:
                    break
                hit = next((t for t in tabs if word in str(t["name"]).lower()), None)
                if not hit:
                    break
                if not self._select(hit, browser):
                    break
                self._close_selected()
                closed += 1
                tabs = self.list(browser)
            return f"Закрыл вкладок: {closed} («{word}»)." if closed else f"Вкладок со словом «{word}» не нашёл."
        if action == "close_others":
            keep = next((t for t in tabs if t.get("sel")), None)
            if not keep:
                return "Не вижу, какая вкладка текущая."
            closed, end = 0, time.monotonic() + self.BUDGET
            for _ in range(60):
                if time.monotonic() > end:
                    break
                others = [t for t in tabs if t["win"] == keep["win"] and not t.get("sel")]
                if not others:
                    break
                if not self._select(others[0], browser):
                    break
                self._close_selected()
                closed += 1
                tabs = self.list(browser)
                cur = next((t for t in tabs if t["win"] == keep["win"] and t["name"] == keep["name"]), None)
                if cur is None:
                    break
            # вернуть выбор на оставленную вкладку
            tabs = self.list(browser)
            back = next((t for t in tabs if t["win"] == keep["win"] and t["name"] == keep["name"]), None)
            if back and not back.get("sel"):
                self._select(back, browser)
            return f"Оставил одну вкладку, закрыл остальные: {closed}."
        return "Ошибка: action = list, close_current, close_matching, close_others, close_all."
