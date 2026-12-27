"use strict";
const $ = id => document.getElementById(id);
const TITLES = {IDLE: "Скажи «Джей»", LISTENING: "Слушаю", RECOGNIZING: "Распознаю…", THINKING: "Думаю…",
  SPEAKING: "Говорю — Esc, чтобы прервать", DIALOG: "Можно без имени"};
let settings = null, liveAnswer = null;

function el(tag, text, cls) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (cls) node.className = cls;
  return node;
}

// ---------- markdown -> DOM (без innerHTML: текст модели не может внедрить разметку)
const INLINE_SRC = /(`[^`\n]+`|\*\*[^*\n]+\*\*|__[^_\n]+__|\*[^*\s][^*\n]*\*|\[[^\]\n]+\]\((?:https?|file|folder):\/\/[^)\s]+\))/g;
function inline(parent, text) {
  let last = 0, m;
  const INLINE = new RegExp(INLINE_SRC.source, "g");    // свой regex на каждый вызов: вложенные вызовы не сбивают позицию
  while ((m = INLINE.exec(text))) {
    if (m.index > last) parent.append(text.slice(last, m.index));
    const t = m[0];
    if (t[0] === "`") parent.append(el("code", t.slice(1, -1)));
    else if (t.startsWith("**") || t.startsWith("__")) { const b = el("strong"); inline(b, t.slice(2, -2)); parent.append(b); }
    else if (t[0] === "*") { const i = el("em"); inline(i, t.slice(1, -1)); parent.append(i); }
    else {
      const parts = /^\[([^\]]+)\]\((.+)\)$/.exec(t), a = el("a", parts[1]);
      a.href = "#"; a.title = parts[2];
      a.onclick = e => { e.preventDefault(); /^(file|folder):/.test(parts[2]) ? api().open_file(parts[2]) : api().open_url(parts[2]); };
      parent.append(a);
    }
    last = m.index + t.length;
  }
  if (last < text.length) parent.append(text.slice(last));
}

// подсветка кода: небольшой самодельный разборщик, без внешних библиотек
const LANG_NAMES = {py: "Python", python: "Python", js: "JavaScript", javascript: "JavaScript", ts: "TypeScript", typescript: "TypeScript", html: "HTML", css: "CSS",
  json: "JSON", sh: "Shell", bash: "Shell", shell: "Shell", powershell: "PowerShell", ps1: "PowerShell", bat: "Batch", cmd: "Batch", sql: "SQL", java: "Java",
  c: "C", cpp: "C++", "c++": "C++", cs: "C#", csharp: "C#", go: "Go", rust: "Rust", rs: "Rust", php: "PHP", kt: "Kotlin", kotlin: "Kotlin", yaml: "YAML",
  yml: "YAML", xml: "XML", md: "Markdown", markdown: "Markdown", text: "Текст", txt: "Текст", diff: "Diff"};
const KW = {
  Python: "and as assert async await break class continue def del elif else except finally for from global if import in is lambda None nonlocal not or pass raise return self True False try while with yield print",
  JavaScript: "async await break case catch class const continue default delete do else export extends finally for from function if import in instanceof let new null of return static super switch this throw true false try typeof undefined var void while yield",
  Java: "abstract boolean break case catch char class const continue default do double else enum extends final finally float for if implements import int interface long new null package private protected public return short static super switch this throw throws true false try void while",
  "C#": "abstract bool break case catch char class const continue default do double else enum false finally float for foreach if int interface internal long namespace new null override private protected public return static string struct switch this throw true try using var virtual void while",
  "C++": "auto bool break case catch char class const continue default delete do double else enum false float for if include int long namespace new nullptr private public return short static struct switch template this throw true try typedef using void while",
  C: "break case char const continue default do double else enum float for if include int long return short sizeof static struct switch typedef void while",
  Go: "break case chan const continue default defer else func go if import interface map package range return select struct switch type var for true false nil",
  Rust: "as break const continue crate else enum false fn for if impl in let loop match mod move mut pub ref return self Self static struct trait true type use where while",
  SQL: "select from where insert into values update set delete create table alter drop join left right inner outer on group by order having limit and or not null as distinct union primary key",
  PHP: "echo function class if else elseif foreach for while return new public private protected static null true false try catch namespace use",
  Shell: "if then else elif fi for do done while case esac function echo export cd ls cat grep sudo",
  PowerShell: "if else elseif foreach for while function param return Get-ChildItem Write-Host Set-Location",
  Kotlin: "fun val var class object if else when for while return null true false import package override private public",
};
function guessLang(code) {
  const s = code.slice(0, 1500);
  if (/^\s*[{\[][\s\S]*[}\]]\s*$/.test(s) && /"\s*:/.test(s)) return "JSON";
  if (/<(!doctype|html|div|span|body|head|script|p|a|ul|li|h\d)\b/i.test(s)) return "HTML";
  if (/^\s*(def|class|import|from)\s+\w+|:\s*$/m.test(s) && !/[;{]\s*$/m.test(s)) return "Python";
  if (/\b(const|let|var|function)\b|=>|console\.log/.test(s)) return "JavaScript";
  if (/^\s*(select|insert|update|delete|create)\b/i.test(s)) return "SQL";
  if (/^\s*[.#]?[\w-]+\s*\{[^}]*:[^}]*\}/m.test(s)) return "CSS";
  if (/^#!|^\s*(sudo|cd|ls|grep|echo)\s/m.test(s)) return "Shell";
  return "";
}
function highlight(code, lang) {
  const frag = document.createDocumentFragment();
  const add = (txt, cls) => { if (!txt) return; if (cls) frag.append(el("span", txt, "tk-" + cls)); else frag.append(document.createTextNode(txt)); };
  if (lang === "Diff") {
    code.split("\n").forEach((ln, i, arr) => add(ln + (i < arr.length - 1 ? "\n" : ""), /^\+(?!\+\+)/.test(ln) ? "add" : /^-(?!--)/.test(ln) ? "del" : /^@@/.test(ln) ? "k" : ""));
    return frag;
  }
  if (lang === "HTML" || lang === "XML") {
    const re = /(<!--[\s\S]*?-->)|(<\/?[\w:-]+)|("[^"]*"|'[^']*')|(\/?>)/g;
    let last = 0, m;
    while ((m = re.exec(code))) { add(code.slice(last, m.index)); add(m[0], m[1] ? "c" : m[3] ? "s" : "k"); last = re.lastIndex; }
    add(code.slice(last));
    return frag;
  }
  if (lang === "JSON") {
    const re = /("(?:\\.|[^"\\])*")(\s*:)?|\b(true|false|null)\b|(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)/g;
    let last = 0, m;
    while ((m = re.exec(code))) {
      add(code.slice(last, m.index));
      if (m[1]) { add(m[1], m[2] ? "f" : "s"); add(m[2] || ""); } else add(m[0], m[3] ? "k" : "n");
      last = re.lastIndex;
    }
    add(code.slice(last));
    return frag;
  }
  const hash = ["Python", "Shell", "PowerShell", "YAML"].includes(lang);
  const kws = new Set((KW[lang] || KW[{TypeScript: "JavaScript"}[lang]] || "").split(" ").filter(Boolean));
  const ci = lang === "SQL";
  const com = hash ? "#[^\\n]*" : lang === "CSS" ? "\\/\\*[\\s\\S]*?\\*\\/" : lang === "SQL" ? "--[^\\n]*|\\/\\*[\\s\\S]*?\\*\\/" : "\\/\\/[^\\n]*|\\/\\*[\\s\\S]*?\\*\\/";
  const str = "\"\"\"[\\s\\S]*?\"\"\"|'''[\\s\\S]*?'''|\"(?:\\\\.|[^\"\\\\\\n])*\"|'(?:\\\\.|[^'\\\\\\n])*'|`(?:\\\\.|[^`\\\\])*`";
  const re = new RegExp("(" + com + ")|(" + str + ")|\\b(\\d+(?:\\.\\d+)?)\\b|([A-Za-z_][\\w-]*)", "g");
  let last = 0, m;
  while ((m = re.exec(code))) {
    add(code.slice(last, m.index));
    if (m[1]) add(m[1], "c");
    else if (m[2]) add(m[2], "s");
    else if (m[3]) add(m[3], "n");
    else if (kws.has(ci ? m[4].toLowerCase() : m[4])) add(m[4], "k");
    else if (/^[A-Z][a-z][A-Za-z0-9_]*$/.test(m[4])) add(m[4], "t");
    else if (code[re.lastIndex] === "(") add(m[4], "f");
    else add(m[4]);
    last = re.lastIndex;
  }
  add(code.slice(last));
  return frag;
}

function renderMarkdown(root, text) {
  const lines = text.replace(/\r/g, "").split("\n");
  const out = [];
  let i = 0, para = [];
  const flush = () => { if (para.length) { const p = el("p"); inline(p, para.join(" ")); out.push(p); para = []; } };
  const cells = row => row.trim().replace(/^\||\|$/g, "").split("|").map(c => c.trim());
  while (i < lines.length) {
    const line = lines[i];
    let m;
    if ((m = /^\s*```\s*([\w+#-]*)/.exec(line))) {
      flush();
      const code = [];
      i++;
      while (i < lines.length && !/^\s*```/.test(lines[i])) code.push(lines[i++]);
      i++;
      const box = el("div", undefined, "code"), bar = el("div", undefined, "codebar"), pre = el("pre");
      const copy = el("button", "Копировать"); copy.type = "button";
      copy.onclick = async () => {
        try { await navigator.clipboard.writeText(code.join("\n")); copy.textContent = "Скопировано"; } catch (e) { copy.textContent = "Не вышло"; }
        setTimeout(() => { copy.textContent = "Копировать"; }, 1600);
      };
      const src = code.join("\n"), lang = LANG_NAMES[(m[1] || "").toLowerCase()] || guessLang(src);
      bar.append(el("span", lang || "Код"), copy);
      const cd = el("code"); cd.append(highlight(src, lang)); pre.append(cd); box.append(bar, pre); out.push(box);
    } else if (!line.trim()) { flush(); i++; }
    else if ((m = /^(#{1,4})\s+(.*)$/.exec(line))) { flush(); const h = el("h" + m[1].length); inline(h, m[2]); out.push(h); i++; }
    else if (/^\s*([-*_])\s*\1\s*\1[-*_\s]*$/.test(line)) { flush(); out.push(el("hr")); i++; }
    else if (/^\s*>/.test(line)) {
      flush();
      const q = [];
      while (i < lines.length && /^\s*>/.test(lines[i])) q.push(lines[i++].replace(/^\s*>\s?/, ""));
      const b = el("blockquote"), text = q.join(" ");
      const kind = /^(💡|🔥|⭐)/.test(text) ? "tip" : /^(⚠|❗|🚫|⛔)/.test(text) ? "warn" : /^(✅|✔|🎉)/.test(text) ? "ok" : /^(ℹ|📌|📝)/.test(text) ? "info" : "";
      if (kind) b.className = "callout " + kind;                  // цитата с эмодзи в начале превращается в плашку-вывод
      inline(b, text); out.push(b);
    } else if (/^\s*\|.*\|\s*$/.test(line) && i + 1 < lines.length && /^\s*\|?\s*:?-{2,}/.test(lines[i + 1])) {
      flush();
      const table = el("table"), head = el("tr");
      cells(line).forEach(c => { const th = el("th"); inline(th, c); head.append(th); });
      table.append(head);
      i += 2;
      while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) {
        const tr = el("tr");
        cells(lines[i++]).forEach(c => { const td = el("td"); inline(td, c); tr.append(td); });
        table.append(tr);
      }
      out.push(table);
    } else if (/^\s*([-*•+]|\d+[.)])\s+/.test(line)) {
      flush();
      const ordered = /^\s*\d/.test(line), list = el(ordered ? "ol" : "ul");
      while (i < lines.length && /^\s*([-*•+]|\d+[.)])\s+/.test(lines[i])) {
        let item = lines[i++].replace(/^\s*([-*•+]|\d+[.)])\s+/, "");
        const li = el("li"), task = /^\[( |x|X)\]\s+(.*)$/.exec(item);
        if (task) { li.className = "task" + (task[1] === " " ? "" : " done"); item = task[2]; }   // «- [ ] дело» и «- [x] сделано»
        inline(li, item); list.append(li);
      }
      out.push(list);
    } else { para.push(line.trim()); i++; }
  }
  flush();
  root.replaceChildren(...out);
  root.classList.toggle("rich", out.some(n => /^(H[1-4]|TABLE|DIV|BLOCKQUOTE)$/.test(n.tagName)));   // оформленному ответу нужно больше места
  maybeFit(root);
}

// Таблица или код шире окна: просим Python растянуть окно ровно настолько (не чаще раза в полсекунды, только вширь).
let fitTimer = 0;
function maybeFit(root) {
  clearTimeout(fitTimer);
  fitTimer = setTimeout(() => {
    let over = 0;
    root.querySelectorAll("table,pre").forEach(n => { over = Math.max(over, n.scrollWidth - n.clientWidth); });
    if (over > 4) api().fit_window(window.innerWidth + over + 48, 0).catch(() => {});
  }, 450);
}

function setText(node, text) {
  if (node.classList.contains("jay")) renderMarkdown(node, text); else node.textContent = text;
}

// Чат едет вниз сам, только пока человек внизу. Прокрутил вверх, чтобы перечитать, — не дёргаем.
let chatPinned = true;
$("chat").addEventListener("scroll", () => { const c = $("chat"); chatPinned = c.scrollHeight - c.scrollTop - c.clientHeight < 90; }, {passive: true});
const stick = force => { const c = $("chat"); if (force) chatPinned = true; if (chatPinned) c.scrollTop = c.scrollHeight; };

function addMessage(role, text) {
  const node = el("div", undefined, "msg " + role);
  setText(node, text);
  $("chat").appendChild(node);
  while ($("chat").children.length > 100) $("chat").firstChild.remove();
  stick(role === "user");
  return node;
}

// ---------- карточка сводки (всё через textContent: текст из интернета не может внедрить разметку)
const WX = {sun: "☀️", partly: "⛅", cloud: "☁️", rain: "🌧️", snow: "🌨️", storm: "⛈️", fog: "🌫️"};
const safeUrl = u => /^https?:\/\//i.test(u || "") ? u : "";

// ---------- карточка очистки: осмотр -> галочки -> «Очистить» -> итог ----------
const sizeText = n => {
  const u = ["Б", "КБ", "МБ", "ГБ", "ТБ"]; let i = 0, v = n;
  while (v >= 1024 && i < 4) { v /= 1024; i++; }
  return (i === 0 || v >= 100 ? Math.round(v) : v.toFixed(1).replace(".", ",")) + " " + u[i];
};

function cleanupBlock(cl, root) {
  root.dataset.scan = cl.scan_id;
  const box = el("div", undefined, "cl");
  const rows = el("div", undefined, "clRows");
  const groups = cl.groups || [];
  const boxes = {};
  groups.forEach(g => {
    const row = el("label", undefined, "clRow" + (g.info ? " info" : ""));
    const cb = el("input"); cb.type = "checkbox"; cb.checked = !!g.checked; cb.disabled = !!g.info;
    boxes[g.id] = cb;
    const text = el("div", undefined, "clText");
    const name = el("b", g.name);
    if (g.admin) name.append(el("em", "права администратора", "tag"));
    if (g.risky) name.append(el("em", "осторожно", "tag warn"));
    text.append(name, el("small", g.desc));
    const size = el("span", g.size, "clSize");
    row.append(info_or(cb, g.info), text, size);
    rows.append(row);
  });
  const foot = el("div", undefined, "clFoot");
  const total = el("span", undefined, "clTotal");
  const go = el("button", "Очистить", "primary"); go.type = "button";
  const no = el("button", "Отмена", "ghost"); no.type = "button";
  foot.append(total, no, go);
  const status = el("div", undefined, "clStatus"); status.hidden = true;
  box.append(rows, foot, status);

  const chosen = () => groups.filter(g => boxes[g.id].checked && !g.info);
  const refresh = () => {
    const picked = chosen(), bytes = picked.reduce((s, g) => s + (g.bytes || 0), 0);
    total.textContent = picked.length ? "Освободится ≈ " + sizeText(bytes) : "Ничего не выбрано";
    go.disabled = !picked.length;
    delete go.dataset.sure;                                  // любое изменение выбора сбрасывает «Точно?»
    if (picked.some(g => g.admin)) total.append(el("small", "Windows спросит разрешение"));
    go.textContent = "Очистить";
    api().cleanup_select(cl.scan_id, picked.map(g => g.id));
  };
  let sureTimer = 0;
  Object.values(boxes).forEach(cb => cb.onchange = () => { clearTimeout(sureTimer); refresh(); });
  refresh();
  go.onclick = async () => {
    const ids = chosen().map(g => g.id);
    if (chosen().some(g => g.risky) && !go.dataset.sure) {      // необратимое: нужно второе нажатие
      go.dataset.sure = "1"; go.textContent = "Точно? Это нельзя отменить";
      clearTimeout(sureTimer);
      sureTimer = setTimeout(() => { if (go.isConnected && !go.disabled) refresh(); }, 6000);
      return;
    }
    clearTimeout(sureTimer);
    go.disabled = no.disabled = true;
    try {
      const r = await api().cleanup_run(cl.scan_id, ids);
      if (!r.ok) throw new Error(r.text);
    } catch (e) {
      status.hidden = false; status.className = "clStatus"; status.textContent = e.message || "Не получилось запустить очистку.";
      go.disabled = no.disabled = false; delete go.dataset.sure; go.textContent = "Очистить";
    }
  };
  no.onclick = () => api().cleanup_cancel(cl.scan_id);
  return box;
}

function info_or(cb, isInfo) {
  if (isInfo) return el("span", "ⓘ", "clInfo");
  const sw = el("span", undefined, "clSwitch"); sw.append(cb, el("i"));
  return sw;
}

// Пока идёт долгое дело (очистка, проверка), его карточка остаётся последней в чате и прилипает к низу, чтобы её не искать
function setLive(root, on) {
  root.classList.toggle("live", !!on);
  if (on) keepLive();
}
let keeping = false;
function keepLive() {
  if (keeping) return;
  const chat = $("chat"), live = chat.querySelectorAll(".card.live");
  if (!live.length) return;
  keeping = true;
  live.forEach(c => { if (chat.lastElementChild !== c) chat.append(c); });
  keeping = false;
  stick();
}
new MutationObserver(keepLive).observe($("chat"), {childList: true});

function cleanupEvent(ev) {
  const root = document.querySelector(`[data-scan="${ev.scan_id}"]`);
  if (!root) return;
  const box = root.querySelector(".cl"), status = box.querySelector(".clStatus"), foot = box.querySelector(".clFoot");
  setLive(root, ev.state === "running" || ev.state === "error");
  if (ev.state === "running") {
    foot.hidden = true; box.querySelector(".clRows").classList.add("busy");
    status.hidden = false; status.className = "clStatus busy"; status.textContent = ev.step || "Очищаю…";
  } else if (ev.state === "done") {
    box.querySelector(".clRows").remove(); foot.remove();
    status.hidden = false; status.className = "clStatus done"; status.textContent = "";
    status.append(el("div", "Освобождено " + ev.freed, "clBig"));
    (ev.rows || []).forEach(r => {
      const line = el("div", undefined, "clLine");
      line.append(el("span", r.name + (r.note ? " · " + r.note : "")), el("b", r.size));
      status.append(line);
    });
    root.querySelector(".cardGreet").textContent = "Готово";
  } else if (ev.state === "cancelled") {
    box.querySelector(".clRows").remove(); foot.remove();
    status.hidden = false; status.className = "clStatus"; status.textContent = "Очистка отменена.";
    root.querySelector(".cardGreet").textContent = "Отменено";
  } else if (ev.state === "error") {
    foot.hidden = false; status.hidden = false; status.className = "clStatus"; status.textContent = ev.text;
  }
}

function clock(sec) {
  sec = Math.max(0, sec | 0);
  const h = (sec / 3600) | 0, m = ((sec % 3600) / 60) | 0, s = sec % 60;
  return h ? `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}` : `${m}:${String(s).padStart(2, "0")}`;
}

// проверка Защитником: карточка обновляется на месте (шаг, прогресс, время), есть кнопка «Остановить»
function secJobEvent(ev) {
  let root = document.querySelector(`[data-job="${ev.id}"]`);
  if (!root) {
    root = addCard({label: "Проверка Защитником", greeting: ev.name ? ev.name[0].toUpperCase() + ev.name.slice(1) : "Проверка", note: "Ничего не удаляется, если ты сам не подтвердишь карантин."});
    root.dataset.job = ev.id;
    const bar = el("div", undefined, "jobBar"); bar.append(el("i"));
    const text = el("div", undefined, "clStatus busy"), stop = el("button", "Остановить", "jobStop");
    stop.onclick = async () => { stop.disabled = true; stop.textContent = "Останавливаю…"; try { await api().secjob_stop(); } catch (e) { stop.disabled = false; stop.textContent = "Остановить"; } };
    root.querySelector(".cardGreet").after(bar, text, stop);
  }
  const bar = root.querySelector(".jobBar"), text = root.querySelector(".clStatus"), stop = root.querySelector(".jobStop");
  const total = ev.total || 0, pct = total ? Math.round(100 * (ev.done || 0) / total) : 0;
  setLive(root, ev.state === "running");
  if (ev.state === "running") {
    bar.classList.toggle("indet", !total); bar.firstChild.style.width = total ? Math.max(pct, 4) + "%" : "";
    text.className = "clStatus busy"; text.textContent = `${ev.step || "Проверяю…"} · ${clock(ev.elapsed)}`;
  } else {
    bar.remove(); stop.remove();
    text.className = "clStatus " + (ev.state === "done" && !(ev.threats || []).length ? "done" : "");
    text.textContent = ev.summary || ev.step || "Готово";
    root.querySelector(".cardGreet").textContent = ev.state === "cancelled" ? "Остановлено" : ev.state === "done" ? "Готово" : "Прервано";
  }
}

const SVG = "http://www.w3.org/2000/svg";
function chartSvg(values, w, h, dir, big) {
  const svg = document.createElementNS(SVG, "svg");
  svg.setAttribute("viewBox", `0 0 ${w} ${h}`); if (!big) svg.setAttribute("preserveAspectRatio", "none"); svg.setAttribute("class", "spark " + (dir || "flat"));
  const lo = Math.min(...values), hi = Math.max(...values), span = (hi - lo) || 1, pad = big ? 8 : 3;
  const pts = values.map((v, i) => [pad + (w - 2 * pad) * i / (values.length - 1), h - pad - (h - 2 * pad) * (v - lo) / span]);
  const line = pts.map(p => p[0].toFixed(1) + "," + p[1].toFixed(1)).join(" ");
  const area = document.createElementNS(SVG, "polygon");
  area.setAttribute("points", `${pts[0][0]},${h - pad} ${line} ${pts[pts.length - 1][0]},${h - pad}`); area.setAttribute("class", "sparkArea");
  const path = document.createElementNS(SVG, "polyline");
  path.setAttribute("points", line); path.setAttribute("class", "sparkLine"); path.setAttribute("fill", "none");
  svg.append(area, path);
  const last = pts[pts.length - 1], dot = document.createElementNS(SVG, "circle");
  dot.setAttribute("cx", last[0]); dot.setAttribute("cy", last[1]); dot.setAttribute("r", big ? 3.5 : 2.2); dot.setAttribute("class", "sparkDot");
  if (big) svg.append(dot);
  return svg;
}

function numText(x) { return Math.abs(x) >= 1000 ? Math.round(x).toLocaleString("ru-RU") : Math.abs(x) >= 1 ? x.toFixed(2).replace(".", ",") : x.toFixed(4).replace(".", ","); }

// блок курсов: плитки с мини-графиком; нажатие раскрывает большой график этой валюты или монеты
function rateBlock(rows, title) {
  const box = el("div", undefined, "rateBlock");
  box.append(el("h6", title, "cardSub"));
  const grid = el("div", undefined, "rates"), chart = el("div", undefined, "chart"); chart.hidden = true;
  let open = null;
  rows.forEach(r => {
    const cell = el("div", undefined, "rate " + (r.dir || "flat") + (r.spark ? " has" : ""));
    cell.append(el("small", r.name), el("b", r.value));
    if (r.delta) cell.append(el("span", (r.dir === "up" ? "▲ " : r.dir === "down" ? "▼ " : "") + r.delta, "rateDelta"));
    if (r.spark) {
      cell.append(chartSvg(r.spark, 96, 28, r.dir, false));
      cell.tabIndex = 0;
      const toggle = () => {
        if (open === cell) { chart.hidden = true; cell.classList.remove("sel"); open = null; return; }
        if (open) open.classList.remove("sel");
        open = cell; cell.classList.add("sel");
        const lo = Math.min(...r.spark), hi = Math.max(...r.spark);
        const head = el("div", undefined, "chartHead");
        head.append(el("b", r.name), el("span", (r.span || "") + " · от " + numText(lo) + " до " + numText(hi), "chartSpan"));
        chart.replaceChildren(head, chartSvg(r.spark, 320, 120, r.dir, true));
        chart.hidden = false;
      };
      cell.onclick = toggle;
      cell.onkeydown = e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggle(); } };
    }
    grid.append(cell);
  });
  box.append(grid, chart);
  return box;
}

function addCard(c) {
  const root = el("article", undefined, "card");
  const head = el("div", undefined, "cardHead");
  let date = new Date().toLocaleDateString("ru-RU", {weekday: "long", day: "numeric", month: "long"});
  date = date.charAt(0).toUpperCase() + date.slice(1);
  head.append(el("span", c.label || "Сводка", "cardLabel"), el("span", date, "cardDate"));
  root.append(head);
  if (c.greeting) root.append(el("h2", c.greeting, "cardGreet"));
  const w = c.weather;
  if (w) {
    const box = el("div", undefined, "wx " + (w.icon || "cloud"));
    const info = el("div", undefined, "wxInfo");
    info.append(el("b", w.temp || "", "wxTemp"), el("span", w.text || "", "wxText"));
    const line = [w.city, w.details].filter(Boolean).join(" · ");
    if (line) info.append(el("small", line));
    box.append(el("span", WX[w.icon] || WX.cloud, "wxIcon"), info);
    root.append(box);
  }
  if ((c.reminders || []).length) {
    const rem = el("div", undefined, "rem");
    c.reminders.forEach(t => rem.append(el("span", "🔔 " + t, "chip")));
    root.append(rem);
  }
  if ((c.forecast || []).length) {
    const row = el("div", undefined, "fc");
    c.forecast.forEach(d => {
      const day = el("div", undefined, "fcDay");
      day.append(el("small", d.day), el("span", WX[d.icon] || WX.cloud, "fcIcon"), el("b", d.hi || ""), el("small", d.lo || ""));
      row.append(day);
    });
    root.append(row);
  }
  if ((c.rates || []).length) root.append(rateBlock(c.rates, "Курсы валют"));
  if ((c.crypto || []).length) root.append(rateBlock(c.crypto, "Криптовалюты"));
  if ((c.facts || []).length) {
    const box = el("div", undefined, "facts");
    c.facts.forEach(f => { const row = el("div", undefined, "fact"); row.append(el("span", f.label), el("b", f.value)); box.append(row); });
    root.append(box);
  }
  if (c.tip && c.tip.text) {
    const tip = el("div", undefined, "tip");
    tip.append(el("b", "💡 " + (c.tip.kind || "Совет дня")), el("span", c.tip.text));
    root.append(tip);
  }
  if (c.cleanup) { root.append(cleanupBlock(c.cleanup, root)); setLive(root, true); }   // ждёт выбора человека: висит внизу, пока не закончится
  const items = c.items || [];
  if (items.length) root.append(el("h6", c.heading || (c.kind === "answer" ? "Подборка" : "Для тебя"), "cardSub"));
  items.forEach(it => {
    const story = el("a", undefined, "story");
    const url = safeUrl(it.url);
    story.href = "#";
    story.onclick = e => { e.preventDefault(); if (url) api().open_url(url); };
    const img = safeUrl(it.image);
    if (img) {
      const pic = el("img", undefined, "storyImg");
      pic.referrerPolicy = "no-referrer"; pic.loading = "lazy"; pic.alt = ""; pic.draggable = false;
      pic.onerror = () => pic.remove();
      pic.src = img;
      story.append(pic);
    }
    const body = el("div", undefined, "storyBody");
    if (it.topic) body.append(el("span", it.topic, "topic"));
    body.append(el("h3", it.title), el("p", it.text || ""));
    if (it.source) body.append(el("small", it.source + (url ? "  ↗" : "")));
    story.append(body);
    root.append(story);
  });
  if (c.note) root.append(el("p", c.note, "cardNote"));
  $("chat").appendChild(root);
  while ($("chat").children.length > 100) $("chat").firstChild.remove();
  if (!$("home").hidden) showPanel("chatPanel");              // с главного экрана сразу открываем чат
  if (!$("chatPanel").hidden) { $("btnChat").classList.remove("unread"); root.scrollIntoView({block: "start"}); }
  else unread(true);
  return root;
}

function showMic(mic) {
  const yielded = mic.ok && /^Микрофон занят/.test(mic.text);        // Джей уступил микрофон другой программе: это не ошибка
  $("micStatus").textContent = mic.ok && !yielded ? "" : mic.text;
  $("micStatus").classList.toggle("bad", !mic.ok);
}

// ошибки видны и на главном экране (чат может быть закрыт); один таймер, новая ошибка заменяет старую
let noticeTimer = 0;
function notice(text) {
  if ($("home").hidden) return;
  const n = $("notice");
  n.textContent = text; n.hidden = false;
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => { n.hidden = true; }, 9000);
}

function showPhrases(list) {
  $("phrases").replaceChildren(...list.map(p => {
    const li = el("li");
    li.append(el("span", p.text), el("small", p.status + " · " + p.time));
    return li;
  }));
}

function showTimings(rows) {
  const keys = ["vad_end→stt", "stt→first_token", "first_token→first_audio", "инструменты", "всего"];
  const head = el("tr");
  keys.forEach(k => head.appendChild(el("th", k)));
  $("timings").replaceChildren(head, ...rows.map(r => {
    const tr = el("tr");
    keys.forEach(k => tr.appendChild(el("td", r[k] ?? "—")));
    return tr;
  }));
}

// «Запрос принят»: пока нейросеть думает или выполняет действие, в чате живая строка с тем, что сейчас происходит
let pending = null;
function setPending(on, label) {
  if (on) {
    if (!pending) {
      pending = el("div", undefined, "msg jay pending");
      pending.append(el("span", "Думаю"), el("i", undefined, "dots"));
      $("chat").appendChild(pending);
    }
    pending.firstChild.textContent = label || "Думаю";
    stick();
  } else if (pending) { pending.remove(); pending = null; }
}
let curState = "IDLE", hearingNow = false;
const handlers = {
  state: s => { curState = s; hearingNow = false; Orb.setState(s); $("status").textContent = TITLES[s] || s; if (s === "IDLE" || s === "DIALOG") setPending(false); },
  update: s => {
    if (s && s.status === "ready") { $("updText").textContent = "Версия " + s.version + " готова"; $("updBtn").disabled = false; $("updBar").hidden = false; }
    else if (s && s.status === "uptodate") $("updBar").hidden = true;
  },
  activity: t => {
    $("status").textContent = t || TITLES[curState] || curState;
    if (pending) pending.firstChild.textContent = t ? t.replace(/…$/, "") : "Думаю";
  },
  // человек заговорил (по VAD): показываем «слушаю» сразу, не дожидаясь конца фразы и распознавания
  hearing: on => {
    if (on && (curState === "IDLE" || curState === "DIALOG")) { hearingNow = true; Orb.setState("LISTENING"); $("status").textContent = TITLES.LISTENING; }
    else if (!on && hearingNow) { hearingNow = false; handlers.state(curState); }
  },
  level: v => {
    Orb.setLevel(v.level);
    if (v.bands) Orb.setBands(v.bands);
    $("meter").style.width = Math.round(v.level * 100) + "%";
    $("meter").classList.toggle("on", v.speech);
    $("speech").textContent = (v.speech ? "речь" : "тишина") + " · " + v.db + " дБ";
  },
  card: c => addCard(c),
  dictation: on => { $("dictPill").hidden = !on; },
  cleanup: ev => cleanupEvent(ev),
  secjob: ev => secJobEvent(ev),
  chat: m => {
    if (m.role === "user") liveAnswer = null;
    if (m.role !== "user") setPending(false);
    addMessage(m.role, m.text); unread(m.role !== "user");
    if (m.role === "user") setPending(true);
    if (m.role === "error") notice(m.text);
  },
  answer: a => {
    if (a.text && a.text.trim()) setPending(false);
    if (!liveAnswer) liveAnswer = addMessage("jay", "");
    setText(liveAnswer, a.text);
    unread(true);
    stick();
  },
  answer_done: () => { setPending(false); liveAnswer = null; },
  mic: showMic,
  mic_note: t => { const n = $("micNote"); if (n) n.textContent = t; },
  phrases: showPhrases,
  timings: showTimings,
};

handlers.voice_dl = async d => {
  const note = $("dlNote");
  if (d.error) { note.textContent = "Не скачалось: " + d.error; $("dlBtn").disabled = false; }
  else if (d.done) { note.textContent = ""; $("dlBtn").disabled = false; fill(await api().get_settings()); loadHealth(); }
  else note.textContent = "Скачиваю голос… " + d.percent + "%";
};
handlers.wake_dl = d => {
  const note = $("wakeState");
  if (d.error) note.textContent = "Не скачалось: " + d.error;
  else if (d.done) { note.textContent = "Готово"; loadHealth(); }
  else note.textContent = "Скачиваю модель… " + d.percent + "%";
};
// ---- голос Gemini: выбор голоса виден только когда он выбран
function showGeminiVoice(ready) {
  const on = $("tts_engine").value === "gemini";
  $("gvRow").hidden = !on;
  $("evRow").hidden = $("tts_engine").value !== "edge";
  $("slRow").hidden = $("tts_engine").value !== "silero";
  $("slBtn").hidden = $("slRow").dataset.ready === "1";
  if ($("tts_engine").value === "silero" && $("slRow").dataset.ready !== "1" && !$("slBtn").disabled) $("slNote").textContent = "нужна установка (~300 МБ)";
  else if (!$("slBtn").disabled) $("slNote").textContent = "";
  $("tts_rate").closest("label").hidden = on || $("tts_engine").value === "silero";                 // скорость регулируется только у Руслана
  if (ready !== undefined) $("gvRow").dataset.ready = ready ? "1" : "";
  $("gvNote").textContent = $("gvRow").dataset.ready ? "" : "нужен ключ Gemini";
  const own = $("provider").value === "gemini";                   // у нейросети Gemini ключ тот же: второй раз не просим
  $("gkRow").hidden = !on || own;
  $("gemini_key").placeholder = $("gvRow").dataset.ready ? "ключ сохранён" : "вставь ключ";
}
$("tts_engine").onchange = () => showGeminiVoice();
$("slBtn").onclick = async () => { $("slBtn").disabled = true; $("slNote").textContent = "Устанавливаю…"; await api().install_silero(); };
handlers.silero_dl = async d => {
  const note = $("slNote");
  if (d.error) { note.textContent = "Не вышло: " + d.error; $("slBtn").disabled = false; }
  else if (d.done) { $("slBtn").disabled = false; fill(await api().get_settings()); loadHealth(); }
  else note.textContent = d.stage === "модель" ? "Скачиваю модель… " + d.percent + "%" : "Ставлю библиотеку, это пара минут…";
};

// ---- VPN-подписка: всё применяется сразу, без «Сохранить»
function renderVpn(st) {
  if (!st) return;
  const on = $("vpn_on");
  on.disabled = !st.has_sub; on.checked = !!st.enabled;
  $("vpnState").textContent = !st.has_sub ? "Подписка не добавлена"
    : !st.enabled ? "Выключено: Джей ходит в сеть как обычно"
    : st.message || (st.state === "ready" ? "Работает" : "Запускается…");
  $("vpnState").className = st.enabled && st.state === "error" ? "bad" : "";
  const sel = $("vpn_server");
  sel.replaceChildren(new Option("Автоматически (самый быстрый)", ""),
    ...(st.servers || []).map(x => new Option(x.name + (x.ms != null ? " · " + x.ms + " мс" : x.ms === null && st.state !== "starting" ? " · не отвечает" : ""), x.key)));
  sel.value = st.selected || "";
  $("vpnServerRow").hidden = !st.has_sub || !(st.servers || []).length;
  $("vpnRefresh").hidden = $("vpnClear").hidden = !st.has_sub;
  $("vpnSave").textContent = st.has_sub ? "Заменить" : "Добавить";
  $("vpn_sub").placeholder = st.has_sub ? "Сохранена · серверов: " + st.count : $("vpn_sub").placeholder;
}
handlers.vpn = renderVpn;
$("vpn_on").onchange = async e => renderVpn(await api().vpn_enable(e.target.checked));
$("vpn_server").onchange = async e => renderVpn(await api().vpn_select(e.target.value));
$("vpnRefresh").onclick = async () => { $("vpnMsg").textContent = "Обновляю…"; await api().vpn_refresh(); setTimeout(() => { $("vpnMsg").textContent = ""; }, 2500); };
$("vpnClear").onclick = async () => { renderVpn(await api().vpn_clear()); $("vpnMsg").textContent = "Подписка удалена"; };
$("vpnSave").onclick = async () => {
  const text = $("vpn_sub").value.trim(), msg = $("vpnMsg");
  if (!text) { msg.textContent = "Вставь ссылку на подписку"; return; }
  $("vpnSave").disabled = true; msg.textContent = "Проверяю подписку…";
  try {
    const r = await api().vpn_set(text);
    if (r.ok) { $("vpn_sub").value = ""; msg.textContent = "Готово: серверов " + r.count + (r.skipped ? " (пропущено: " + r.skipped + ")" : ""); }
    else msg.textContent = r.error;
    renderVpn(await api().vpn_status()); loadHealth();
  } catch (e) { msg.textContent = "Не получилось: " + e; }
  $("vpnSave").disabled = false;
};

// ---- сервер по SSH
async function loadServer() {
  const s = await api().server_state();
  $("srv_host").value = s.host; $("srv_user").value = s.user; $("srv_port").value = s.port;
  showKey(s.public_key);
}
function showKey(pub) {
  $("srvKeyRow").hidden = !pub; $("srvPub").textContent = pub || "";
  $("srvKey").textContent = pub ? "Создан" : "Создать"; $("srvKey").disabled = !!pub;
}
$("srvSave").onclick = async () => {
  const r = await api().server_save($("srv_host").value, $("srv_user").value, $("srv_port").value);
  $("srvMsg").textContent = r.ok ? "Сохранено" : r.error;
};
$("srvKey").onclick = async () => {
  $("srvMsg").textContent = "";
  const r = await api().server_make_key();
  if (r.ok) showKey(r.public_key); else $("srvMsg").textContent = r.error;
};
$("srvCopy").onclick = async () => {
  try { await navigator.clipboard.writeText($("srvPub").textContent); $("srvMsg").textContent = "Скопировано"; } catch (e) { $("srvMsg").textContent = "Выдели строку и скопируй вручную"; }
};
$("srvTest").onclick = async () => {
  $("srvTest").disabled = true; $("srvMsg").textContent = "Подключаюсь…";
  const saved = await api().server_save($("srv_host").value, $("srv_user").value, $("srv_port").value);
  if (!saved.ok) { $("srvMsg").textContent = saved.error; $("srvTest").disabled = false; return; }
  const r = await api().server_test();
  $("srvMsg").textContent = r.text; $("srvTest").disabled = false;
};

// ---- умный дом
const KIND_NAMES = {vacuum: "Робот-пылесос", switch: "Розетка или лампа"};
async function loadHome() { renderHome(await api().home_list()); }
function renderHome(items) {
  const box = $("homeList");
  box.replaceChildren();
  if (!items.length) { const r = document.createElement("div"); r.className = "r"; r.innerHTML = "<span>Пока пусто</span>"; box.append(r); return; }
  for (const d of items) {
    const row = document.createElement("div"); row.className = "r";
    const label = document.createElement("span"); label.textContent = d.name;
    const sm = document.createElement("small"); sm.textContent = (KIND_NAMES[d.kind] || d.kind) + " · " + d.ip; label.append(sm);
    const acts = document.createElement("span"); acts.className = "actions";
    const test = document.createElement("button"); test.type = "button"; test.className = "link"; test.textContent = "Проверить";
    const base = sm.textContent;
    test.onclick = async () => {
      sm.textContent = "Спрашиваю…";
      try { sm.textContent = await api().home_test(d.name); } catch (e) { sm.textContent = "Не получилось"; }
      setTimeout(() => { sm.textContent = base; }, 8000);
    };
    const del = document.createElement("button"); del.type = "button"; del.className = "link"; del.textContent = "Удалить";
    del.onclick = async () => renderHome(await api().home_remove(d.name));
    acts.append(test, del); row.append(label, acts); box.append(row);
  }
}
$("mcGo").onclick = async () => {
  $("mcGo").disabled = true; $("mcMsg").textContent = "Вхожу…";
  let r;
  try { r = await api().home_cloud($("mc_user").value, $("mc_pass").value, $("mc_region").value); }
  catch (e) { r = {ok: false, error: "Не получилось связаться с Джеем, попробуй ещё раз", url: "", devices: []}; }
  finally { $("mc_pass").value = ""; $("mcGo").disabled = false; }
  $("mcMsg").textContent = r.error;
  if (r.url) { const b = document.createElement("button"); b.type = "button"; b.className = "link"; b.textContent = "Открыть подтверждение"; b.onclick = () => api().open_url(r.url); $("mcMsg").append(" ", b); }
  const box = $("cloudList"); box.replaceChildren(); box.hidden = !r.devices.length;
  for (const d of r.devices) {
    const row = document.createElement("div"); row.className = "r";
    const label = document.createElement("span"); label.textContent = d.name || d.model;
    const sm = document.createElement("small"); sm.textContent = d.model + " · " + d.ip; label.append(sm);
    const act = document.createElement("span"); act.className = "actions";
    if (d.kind) {
      const add = document.createElement("button"); add.type = "button"; add.className = "link"; add.textContent = "Добавить";
      add.onclick = async () => { const a = await api().home_cloud_add(d.i); if (a.ok) { add.textContent = "Добавлено"; add.disabled = true; loadHome(); } else { sm.textContent = a.error; } };
      act.append(add);
    } else { const n = document.createElement("small"); n.textContent = "не поддерживается"; act.append(n); }
    row.append(label, act); box.append(row);
  }
};
$("hmAdd").onclick = async () => {
  const r = await api().home_add($("hm_name").value, $("hm_ip").value, $("hm_token").value, $("hm_kind").value);
  $("hmMsg").textContent = r.ok ? "Добавлено" : r.error;
  if (r.ok) { $("hm_name").value = $("hm_ip").value = $("hm_token").value = ""; loadHome(); }
};

window.jayEvents = batch => (Array.isArray(batch) ? batch : []).forEach(item => {
  // одно кривое событие не должно ронять остальные из пачки и оставлять интерфейс «зависшим»
  try { const [kind, data] = item; if (handlers[kind]) handlers[kind](data); }
  catch (e) { console.error("событие интерфейса:", item && item[0], e); }
});

function unread(flag) {            // точка на кнопке чата, пока чат закрыт
  if (flag && $("chatPanel").hidden) $("btnChat").classList.add("unread");
}

function api() { return window.pywebview.api; }

// ---- настройки: плитки с иконками; раздел раскрывается на всю страницу, иконка плавно переезжает в заголовок
const IMMEDIATE_TABS = ["vpn", "server", "home"];          // у этих разделов свои кнопки, они действуют сразу
let currentTab = "";
function swap(fn) { if (document.startViewTransition && !matchMedia("(prefers-reduced-motion:reduce)").matches) document.startViewTransition(fn); else fn(); }
function applyTab(name) {
  currentTab = name;
  const tile = document.querySelector(`.sect[data-tab="${name}"]`);
  $("launcher").hidden = !!name; $("health").hidden = !!name; $("pageHead").hidden = !name;
  document.querySelectorAll(".pages .tab").forEach(t => { t.hidden = t.dataset.tab !== name; });
  document.querySelector("#settings > h1").hidden = !!name; document.querySelector("#settings > .nav").hidden = !!name;
  if (name && tile) {
    $("phIco").innerHTML = tile.querySelector(".tico").innerHTML;
    $("phTitle").textContent = tile.querySelector(".sname").textContent;
  }
  document.querySelector(".savebar").hidden = (!name || IMMEDIATE_TABS.includes(name)) && !dirty;   // несохранённые правки не прячем
  $("settings").scrollTo({top: 0});
}
function openTab(name) {
  const tile = document.querySelector(`.sect[data-tab="${name}"]`);
  if (tile) tile.querySelector(".tico").style.viewTransitionName = "ico";
  swap(() => {
    if (tile) tile.querySelector(".tico").style.viewTransitionName = "";
    $("phIco").style.viewTransitionName = "ico";
    applyTab(name);
    if (name === "server") loadServer().catch(() => { $("srvMsg").textContent = "Не удалось прочитать настройки сервера"; });
    if (name === "home") loadHome().catch(() => {});
  });
}
function closeTab() {
  const name = currentTab, tile = document.querySelector(`.sect[data-tab="${name}"]`);
  $("phIco").style.viewTransitionName = "ico";
  swap(() => {
    $("phIco").style.viewTransitionName = "";
    if (tile) tile.querySelector(".tico").style.viewTransitionName = "ico";
    applyTab("");
    if (tile) requestAnimationFrame(() => { tile.querySelector(".tico").style.viewTransitionName = ""; });
  });
}
document.querySelectorAll(".sect").forEach(b => { b.onclick = () => openTab(b.dataset.tab); });
$("phBack").onclick = closeTab;
applyTab("");

function showPanel(id) {
  if (id !== "home") $("notice").hidden = true;
  for (const p of ["home", "chatPanel", "summary", "scenariosPanel", "pcPanel", "settings"]) $(p).hidden = p !== id;
  if (id !== "pcPanel") stopPcLive();
  if (id !== "settings") { dirty = false; clearTimeout(hideBar); const bar = $("savebar"); if (bar) bar.classList.remove("show"); }   // ушли без сохранения: полоса не должна висеть
}

function serviceNow() { return settings.services.find(s => s.id === $("provider").value); }

// Адреса сайтов в подсказке («aistudio.google.com») становятся ссылками: за ключом одно нажатие, а не копирование из текста
function linkify(node, text) {
  const parts = [];
  let last = 0, m;
  const re = /\b((?:[a-z0-9-]+\.)+(?:com|ai|io|org))\b/gi;
  while ((m = re.exec(text))) {
    if (m.index > last) parts.push(text.slice(last, m.index));
    const site = m[1], a = el("a", site); a.href = "#"; a.title = "Открыть в браузере";
    a.onclick = e => { e.preventDefault(); api().open_url("https://" + site).catch(() => {}); };
    parts.push(a); last = m.index + m[0].length;
  }
  if (last < text.length) parts.push(text.slice(last));
  node.replaceChildren(...parts);
}

function refreshHints() {
  const s = serviceNow();
  if (!s) return;
  linkify($("hint"), s.hint);
  $("key").placeholder = s.has_key ? "•••••• сохранён" : "вставь ключ";
  const stt = $("stt_provider").value;
  $("sttKeyRow").hidden = stt === "auto" || stt === s.id;
  const other = settings.services.find(x => x.id === stt);
  $("stt_key").placeholder = other && other.has_key ? "ключ сохранён" : "вставь ключ";
  $("sttNote").textContent = stt === "auto" && !s.stt
    ? s.title + " не умеет распознавать речь. Выбери отдельный провайдер: Gemini или OpenAI." : "";
}

const FIX_TEXT = {key: "Ввести ключ", gemkey: "Ввести ключ", voice: "Скачать", wake: "Скачать", hotkey: "Изменить", mic: "Выбрать", vpn: "Открыть"};

async function loadHealth() {
  try {
    const rows = await api().health();
    const box = $("health");
    const problems = rows.filter(r => r.status !== "ok");       // здоровые пункты не показываем: лишний шум
    if (!problems.length) {
      const row = el("div", undefined, "r health ok"); row.append(el("i", undefined, "dot"));
      const text = el("span"); text.append(el("b", "Всё в порядке"), el("small", rows.filter(r => r.id === "wake").map(r => r.text)[0] || "Джей слушает")); row.append(text);
      box.replaceChildren(row);
      return;
    }
    box.replaceChildren(...problems.map(r => {
      const row = el("div", undefined, "r health " + r.status);
      row.append(el("i", undefined, "dot"));
      const text = el("span"); text.append(el("b", r.title), el("small", r.text)); row.append(text);
      if (r.fix) {
        const b = el("button", FIX_TEXT[r.fix] || "Исправить", "link"); b.type = "button";
        b.onclick = () => fixHealth(r.fix);
        row.append(b);
      }
      return row;
    }));
  } catch (e) { console.error("health:", e); }
}

function fixHealth(fix) {
  const go = id => { const e = $(id); if (!e) return; const tab = e.closest(".tab"); if (tab) openTab(tab.dataset.tab); const d = e.closest("details"); if (d) d.open = true; e.scrollIntoView({block: "center", behavior: "smooth"}); e.focus && e.focus(); };
  if (fix === "key") go("key");
  else if (fix === "gemkey") { if ($("provider").value === "gemini") go("key"); else { showGeminiVoice(); go("gemini_key"); } }
  else if (fix === "hotkey") go("hotkey");
  else if (fix === "mic") go("input_device");
  else if (fix === "vpn") go("vpn_sub");
  else if (fix === "voice") { $("dlBtn").click(); }
  else if (fix === "wake") { $("wakeState").textContent = "Скачиваю модель…"; api().download_wake(); }
}

function fill(data) {
  if (!data || typeof data !== "object") data = {};
  if (!Array.isArray(data.services)) data.services = [];
  settings = data;
  // каждый шаг отдельно: сбой в одном поле не должен оставить остальные пустыми
  const step = fn => { try { fn(); } catch (e) { console.error("fill:", e); } };
  const set = (id, v) => { const e = $(id); if (e) e.value = v ?? ""; };
  const tick = (id, v) => { const e = $(id); if (e) e.checked = !!v; };
  const services = data.services || [];
  const titles = id => (services.find(s => s.id === id) || {}).title || id;
  step(() => $("provider").replaceChildren(...services.filter(s => s.chat !== false).map(s => new Option(s.title, s.id))));
  step(() => $("stt_provider").replaceChildren(new Option("Как у нейросети", "auto"), ...(data.stt_providers || []).map(id => new Option(titles(id), id))));
  step(() => $("input_device").replaceChildren(new Option("По умолчанию", ""), ...(data.devices || []).map(d => new Option(d, d))));
  step(() => $("silero_voice").replaceChildren(...(data.silero_voices || []).map(v => new Option(v.title, v.id))));
  step(() => { $("slRow").dataset.ready = data.silero_ready ? "1" : ""; });
  step(() => $("edge_voice").replaceChildren(...(data.edge_voices || []).map(v => new Option(v.title, v.id))));
  step(() => $("gemini_voice").replaceChildren(...(data.gemini_voices || []).map(v => new Option(v.title, v.id))));
  for (const f of ["provider", "stt_provider", "city", "user_name", "input_device", "tts_rate", "sensitivity", "tts_engine", "gemini_voice", "edge_voice", "silero_voice"]) set(f, data[f]);
  step(() => showGeminiVoice(data.gemini_ready));
  step(() => renderVpn(data.vpn));
  step(() => showTurbo(data.turbo));
  step(() => { $("voiceRow").hidden = !!data.voice_ready; $("dlBtn").hidden = !!data.voice_ready; $("voiceState").textContent = data.voice_ready ? "Руслан" : "Руслан — не скачан (≈60 МБ)";
    if (!$("dlBtn").disabled) $("dlNote").textContent = data.voice_ready ? "" : "Без голоса Джей отвечает только текстом. Нажми «Скачать» (нужен интернет)."; });
  tick("autostart", data.autostart);
  tick("voice_interrupt", data.voice_interrupt); set("hotkey", data.hotkey); tick("local_wake", data.local_wake);
  step(() => { const b = data.briefing || {}; tick("br_enabled", b.enabled); tick("st_track", (data.stats || {}).track !== false); $("br_status").textContent = b.status || ""; });
  step(() => { $("sensValue").textContent = data.sensitivity; });
  step(() => { $("ver").textContent = data.version ? "JΛY · версия " + data.version : ""; });
  set("key", ""); set("stt_key", ""); set("gemini_key", "");
  step(refreshHints);
}

function collect() {
  const data = {};
  for (const f of ["provider", "stt_provider", "city", "user_name", "input_device", "tts_rate", "tts_engine", "gemini_voice", "edge_voice", "silero_voice", "key", "stt_key", "gemini_key"]) {
    if (["provider", "stt_provider", "input_device", "tts_rate", "tts_engine", "gemini_voice", "edge_voice", "silero_voice"].includes(f) && !$(f).value) continue;      // пустой select не затирает настройку
    data[f] = $(f).value;
  }
  if (settings && data.provider !== settings.provider) data.model = "";            // другой сервис — своя модель по умолчанию
  data.sensitivity = Number($("sensitivity").value);
  data.autostart = $("autostart").checked;
  data.voice_interrupt = $("voice_interrupt").checked; data.local_wake = $("local_wake").checked; data.hotkey = $("hotkey").value.trim();
  data.briefing = {enabled: $("br_enabled").checked};
  return data;
}

function showSummary(data) {
  $("facts").replaceChildren(...data.facts.map(f => {
    const li = el("li"), del = el("button", "✕");
    del.onclick = async () => showSummary(await api().remove_fact(f.id));
    const text = el("span", f.text), edit = el("button", "✎");
    edit.onclick = () => {
      const input = el("input"); input.value = f.text; input.className = "inline";
      let closed = false;
      const done = async save => { if (closed) return; closed = true; const v = input.value.trim(); if (save && v && v !== f.text) showSummary(await api().edit_fact(f.id, v)); else showSummary(await api().summary()); };
      input.onkeydown = e => { if (e.key === "Enter") done(true); if (e.key === "Escape") done(false); };
      input.onblur = () => done(true);
      text.replaceWith(input); input.focus();
    };
    li.append(text, edit, del);
    return li;
  }));
  $("habits").replaceChildren(...(data.habits || []).map(h => {
    const li = el("li"), del = el("button", "✕");
    del.title = "Забыть привычку";
    del.onclick = async () => showSummary(await api().forget_habit(h.name));
    li.append(el("span", `${h.name} — около ${h.hour}:00 (${h.count} раз)`), del);
    return li;
  }));
  if (!(data.habits || []).length) $("habits").replaceChildren(el("li", "Пока не заметил: нужно хотя бы 4 запуска в одно время"));
  $("scenarios").replaceChildren(...(data.scenarios || []).map(sc => {
    const li = el("li"), run = el("button", "▶"), del = el("button", "✕");
    run.title = "Запустить"; run.onclick = () => api().scenario_run(sc.name);
    del.title = sc.builtin ? "Встроенный: убирается в config.yaml" : "Удалить";
    del.onclick = async () => { const r = await api().scenario_delete(sc.name); $("scError").textContent = r.error || ""; showSummary(r); };
    const body = el("span", sc.name + " — " + sc.steps.join("; "));
    li.append(body, run, del);
    li.onclick = e => { if (e.target === body) { $("scName").value = sc.name; $("scSteps").value = sc.steps.join("\n"); } };
    return li;
  }));
  if (!(data.scenarios || []).length) $("scenarios").replaceChildren(el("li", "Сценариев пока нет"));
  $("prefs").replaceChildren(...Object.entries(data.prefs || {}).map(([k, v]) => {
    const li = el("li"), del = el("button", "✕");
    del.onclick = async () => showSummary(await api().remove_pref(k));
    const text = el("span", k + ": "), val = el("span", v);
    li.append(el("span", k + " — " + v), del);
    return li;
  }));
  if (!Object.keys(data.prefs || {}).length) $("prefs").replaceChildren(el("li", "Пока пусто — Джей запомнит, когда ты ответишь на его вопрос"));
  const rows = list => list.map(([a, b]) => { const li = el("li"); li.append(el("span", a), el("small", String(b))); return li; });
  $("top").replaceChildren(...rows(data.top));
  $("count").textContent = "(" + data.programs.length + ")";
  $("programs").replaceChildren(...rows(data.programs.map(p => [p.name, p.source])));
}

$("btnChat").onclick = () => {
  const open = $("chatPanel").hidden;
  showPanel(open ? "chatPanel" : "home");
  $("btnChat").classList.remove("unread");
  if (open) { $("chat").scrollTop = $("chat").scrollHeight; $("input").focus(); }
};
$("btnClose").onclick = () => api().hide();
$("diagBtn").onclick = async () => {
  const b = $("diagBtn"), out = $("diagOut");
  b.disabled = true; $("diagNote").textContent = "Проверяю…";
  try {
    const r = await api().diagnose();
    out.hidden = false; out.textContent = r.lines.join("\n") + (r.advice ? "\n\n" + r.advice : "");
    $("diagNote").textContent = r.ok ? "Связь есть" : "Связи нет";
  } catch (e) { $("diagNote").textContent = "Не получилось проверить"; }
  b.disabled = false;
};
 $("updCheck").onclick = async () => {
  $("updNote").textContent = "Проверяю…";
  try { $("updNote").textContent = (await api().update_check()).message; } catch (e) { $("updNote").textContent = "Не получилось проверить"; }
};
$("updBtn").onclick = async () => {
  $("updBtn").disabled = true; $("updText").textContent = "Обновляю, Джей перезапустится…";
  try {
    const r = await api().update_install();
    if (!r.ok) { $("updBtn").disabled = false; $("updText").textContent = "Не получилось. Попробуй позже"; return; }
  } catch (e) { $("updBtn").disabled = false; $("updText").textContent = "Не получилось. Попробуй позже"; return; }
  setTimeout(() => { $("updBtn").disabled = false; $("updText").textContent = "Не перезапустился. Скачай Jay-Setup.exe с GitHub"; }, 40000);   // только если установка запущена, а Джей так и не перезапустился
};
$("repBtn").onclick = async () => {
  try {
    const r = await api().report();
    try { await navigator.clipboard.writeText(r.text); $("repNote").textContent = "Скопировано. Пришли это мне"; }
    catch (e) { const out = $("diagOut"); out.hidden = false; out.textContent = r.text; $("repNote").textContent = "Выдели и скопируй текст ниже"; }
  } catch (e) { $("repNote").textContent = "Не получилось собрать отчёт"; }
};
function showTurbo(on) {
  document.body.classList.toggle("turbo", !!on);
  $("btnTurbo").setAttribute("aria-pressed", on ? "true" : "false");
  $("turbo").checked = !!on;
}
async function setTurbo(on) {
  showTurbo(on);
  try { showTurbo((await api().turbo_set(!!on)).turbo); } catch (e) { showTurbo(!on); }
}
$("btnTurbo").onclick = () => setTurbo($("btnTurbo").getAttribute("aria-pressed") !== "true");
$("turbo").onchange = () => setTurbo($("turbo").checked);
$("orbWrap").onclick = () => api().orb_click();
$("dictPill").onclick = () => api().stop_dictation();
document.querySelectorAll(".back").forEach(b => b.onclick = () => {
  if (b.closest("#settings") && currentTab) return closeTab();             // из раздела — сначала к плиткам
  showPanel(b.closest("#summary, #scenariosPanel, #pcPanel") ? "settings" : "home");
});
$("btnScenarios").onclick = async () => { showPanel("scenariosPanel"); showSummary(await api().summary()); };
$("btnSummary").onclick = async () => { showPanel("summary"); showSummary(await api().summary()); };
$("btnSettings").onclick = async () => {
  showPanel("settings"); applyTab("");
  $("result").textContent = "";
  try { fill(await api().get_settings()); } catch (e) { console.error("settings:", e); $("result").textContent = "Не удалось прочитать настройки. Закрой окно и открой снова."; }
  loadHealth();
  let d = {};
  try { d = (await api().voice_debug()) || {}; } catch (e) { console.error("voice_debug:", e); }
  showPhrases(Array.isArray(d.phrases) ? d.phrases : []); showTimings(Array.isArray(d.timings) ? d.timings : []);
};
$("provider").onchange = () => { $("key").value = ""; refreshHints(); showGeminiVoice(); };
$("stt_provider").onchange = refreshHints;
$("sensitivity").oninput = () => { $("sensValue").textContent = $("sensitivity").value; };
$("sensitivity").onchange = () => api().save_settings({sensitivity: Number($("sensitivity").value)});
$("input_device").onchange = () => api().save_settings({input_device: $("input_device").value});
$("dlBtn").onclick = async () => { $("dlBtn").disabled = true; $("dlNote").textContent = "Скачиваю голос…"; await api().download_voice(); };
$("br_now").onclick = async () => {
  const r = await api().briefing_now();
  $("result").textContent = r.ok ? "Готовлю сводку, смотри чат." : "Сейчас Джей занят, попробуй через минуту.";
};
$("micTest").onclick = () => api().mic_test();
// «Сохранить» видно только после изменений; после успешного сохранения панель сама исчезает
var dirty = false, hideBar = 0;            // var: showPanel вызывается раньше этой строки, let дал бы ошибку
const showBar = () => { clearTimeout(hideBar); $("savebar").classList.add("show"); };
for (const ev of ["input", "change"]) $("settings").addEventListener(ev, e => {
  if (e.target.closest("#savebar,#vpnBox,#serverBox,#homeBox,#cloudBox,.nav-row,#br_now,#turbo")) return;
  if (!e.isTrusted) return;
  dirty = true; $("result").className = ""; $("result").textContent = ""; showBar();
});
$("save").onclick = async () => {
  $("result").className = ""; $("result").textContent = "Проверяю…"; $("save").disabled = true;
  try {
    const r = await api().save_and_check(collect());
    if (r.settings) fill(r.settings);
    $("result").className = r.ok ? "ok" : "bad";
    $("result").textContent = r.ok ? "Сохранено" : r.message;
    if (r.ok) { dirty = false; hideBar = setTimeout(() => { if (!dirty) $("savebar").classList.remove("show"); }, 1500); }
    loadHealth();
  } catch (e) {
    $("result").className = "bad"; $("result").textContent = String(e);
  } finally { $("save").disabled = false; }
};
// Пустой чат не оставляем пустым: примеры фраз, по нажатию уходят как сообщение
(function ideas() {
  const box = $("ideas");
  ["Открой Steam", "Сделай потише", "Какая погода?", "Что нового в мире?", "Что ты умеешь?"].forEach(text => {
    const b = el("button", text); b.type = "button"; b.className = "idea";
    b.onclick = () => api().send_text(text);
    box.appendChild(b);
  });
  const sync = () => { $("welcome").hidden = $("chat").children.length > 0; };
  new MutationObserver(sync).observe($("chat"), {childList: true});
  sync();
})();
$("form").onsubmit = e => {
  e.preventDefault();
  const text = $("input").value.trim();
  if (text) { $("input").value = ""; api().send_text(text); }
};
$("factForm").onsubmit = async e => {
  e.preventDefault();
  const text = $("factInput").value.trim();
  if (text) { $("factInput").value = ""; showSummary(await api().add_fact(text)); }
};
$("scForm").onsubmit = async e => {
  e.preventDefault();
  const r = await api().scenario_save($("scName").value.trim(), $("scSteps").value);
  $("scError").textContent = r.error || "";
  if (!r.error) { $("scName").value = ""; $("scSteps").value = ""; }
  showSummary(r);
};
$("rescan").onclick = async () => { await api().rescan(); setTimeout(async () => showSummary(await api().summary()), 4000); };
document.addEventListener("keydown", e => {
  if (e.key !== "Escape" || !(window.pywebview && window.pywebview.api)) return;
  api().interrupt();
  // Esc ещё и «назад» из любого раздела (если не правим текст в поле)
  const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName) && e.target.id !== "input";
  const open = document.querySelector(".panel:not([hidden])");
  if (open && !typing) open.querySelector(".back").click();
});

window.addEventListener("pywebviewready", async () => {
  try { await api().ready(); } catch (e) { console.error("ready:", e); }
  handlers.state("IDLE");                    // сбой ниже не должен оставить «Запуск…» навсегда
  let first = null;
  try { first = await api().get_settings(); showTurbo(first.turbo); } catch (e) { console.error("settings:", e); }
  try { showMic((await api().voice_debug()).mic); } catch (e) {}
  const svc = first && (first.services || []).find(s => s.id === first.provider);
  if (svc && !svc.has_key) {                 // первый запуск: без ключа Джей молчит, ведём человека в настройки
    await $("btnSettings").onclick();
    $("result").className = ""; $("result").textContent = "Вставь ключ API в первое поле и нажми «Сохранить».";
    $("key").focus();
  }
});


// ---- перемещение и размер окна: жест ведём здесь, сдвиги окна считает Python (physical px = css px × devicePixelRatio)
(() => {
  let gesture = null, busy = false, latest = null;
  const send = async () => {
    if (busy || !latest) return;
    busy = true;
    const [mode, dx, dy] = latest; latest = null;
    try { await api().win_apply(mode, dx, dy); } catch (e) {}
    busy = false;
    if (latest) send();
  };
  const down = (el, mode) => el.addEventListener("pointerdown", async e => {
    if (e.button !== 0 || (e.target.closest && e.target.closest("button"))) return;
    e.preventDefault();
    el.setPointerCapture(e.pointerId);
    gesture = {mode, x: e.screenX, y: e.screenY, id: e.pointerId, el, ready: false};
    document.body.classList.add("dragging");
    try { gesture.ready = await api().win_begin(); } catch (err) {}
  });
  const move = e => {
    if (!gesture || e.pointerId !== gesture.id || !gesture.ready) return;
    const k = window.devicePixelRatio || 1;
    latest = [gesture.mode, (e.screenX - gesture.x) * k, (e.screenY - gesture.y) * k];
    send();
  };
  const up = async e => {
    if (!gesture || e.pointerId !== gesture.id) return;
    const g = gesture; gesture = null;
    document.body.classList.remove("dragging");
    try { g.el.releasePointerCapture(e.pointerId); } catch (err) {}
    await new Promise(r => setTimeout(r, 30));
    try { await api().win_end(); } catch (err) {}
  };
  document.querySelectorAll(".grip").forEach(g => down(g, g.dataset.m));
  down(document.querySelector("header"), "move");
  for (const t of ["pointermove"]) document.addEventListener(t, move);
  for (const t of ["pointerup", "pointercancel"]) document.addEventListener(t, up);
  document.querySelector("header").addEventListener("dblclick", e => {
    if (!e.target.closest("button")) api().win_reset();
  });
})();


// ---------- «Мой компьютер»
let pcTimer = 0, pcPeriod = "week";
function stopPcLive() { clearInterval(pcTimer); pcTimer = 0; }
const minText = m => m < 60 ? `${m} мин` : (m % 60 ? `${Math.floor(m / 60)} ч ${m % 60} мин` : `${Math.floor(m / 60)} ч`);

function tile(label, value, name, note, warnAt = 75, badAt = 90) {
  const t = el("div", undefined, "tile"), bar = el("div", undefined, "bar"), fill = el("i");
  const v = value === null || value === undefined ? null : Math.max(0, Math.min(100, value));
  fill.style.width = (v ?? 0) + "%"; bar.append(fill);
  if (v !== null && v >= badAt) t.classList.add("bad"); else if (v !== null && v >= warnAt) t.classList.add("warn");
  t.append(el("span", label), el("b", v === null ? "—" : v + "%"), bar);
  t.append(el("em", name || ""));
  if (note) t.append(el("small", note));
  return t;
}

let pcNames = {};
function renderLive(live, advice) {
  $("pcLive").replaceChildren(
    tile("Процессор", live.cpu, pcNames.cpu, ""),
    tile("Видеокарта", live.gpu, pcNames.gpu, ""),
    tile("Память", live.ram, pcNames.ram, live.ram_free ? `свободно ${live.ram_free} ГБ` : ""),
    tile("Диск C", live.disk, pcNames.disk, live.disk_free ? `свободно ${live.disk_free} ГБ` : "", 85, 93));
  if (advice) {
    const calm = advice.length === 1 && advice[0].startsWith("Всё в порядке");
    $("pcAdvice").textContent = calm ? "Всё в порядке." : advice.join(" ");
    $("pcAdvice").classList.toggle("ok", calm);
  }
}

function barList(listEl, items, fmt, empty) {
  if (!items.length) { listEl.replaceChildren(el("li", empty)); return; }
  const top = Math.max(...items.map(i => i[1]), 1);
  listEl.replaceChildren(...items.map(([name, v]) => {
    const li = el("li"), bar = el("div", undefined, "bar"), fill = el("i");
    fill.style.width = Math.max(3, Math.round(100 * v / top)) + "%"; bar.append(fill);
    li.append(el("span", name), bar, el("small", fmt(v)));
    return li;
  }));
}

function renderPc(d) {
  if (!d || !d.live) return;
  pcNames = d.names || {};
  renderLive(d.live, d.advice);
  const specs = Object.fromEntries(d.specs || []);
  $("pcName").textContent = specs["Модель"] || specs["Тип"] || "Этот компьютер";
  const bat = d.live.battery !== null && d.live.battery !== undefined ? `батарея ${d.live.battery}%${d.live.plugged ? ", на зарядке" : ""}` : "";
  $("pcSub").textContent = [specs["Система"], bat].filter(Boolean).join(" · ") || "Характеристики определяются…";
  const st = d.stats || {};
  const total = $("pcTotal");
  total.textContent = st.active_min ? minText(st.active_min) : "Пока нет данных";
  if (st.days_seen > 1) total.append(el("small", `в среднем ${minText(Math.round(st.active_min / st.days_seen))} в день`));
  barList($("pcApps"), (st.apps || []).slice(0, 5), minText, "Статистика копится, пока ты работаешь.");
  const hours = st.hours || [], top = Math.max(...hours, 0);
  $("pcHours").replaceChildren(...hours.map((m, h) => { const i = el("i"); i.className = m ? "" : "z"; i.style.height = top ? Math.max(3, Math.round(100 * m / top)) + "%" : "3px"; i.title = `${h}:00 — ${minText(m)}`; return i; }));
  barList($("pcTools"), (st.tools || []).slice(0, 5), n => n + " раз", "Пока не пользовался голосом или чатом.");
  $("pcSpecs").replaceChildren(...(d.specs || []).map(([k, v]) => { const li = el("li"); li.append(el("span", k), el("span", v)); return li; }));
}

async function openPc() {
  showPanel("pcPanel");
  try { renderPc(await api().pc_data(pcPeriod)); } catch (e) { console.error("pc:", e); }
  stopPcLive();
  pcTimer = setInterval(async () => {
    if ($("pcPanel").hidden) return stopPcLive();
    try { const r = await api().pc_live(); if (r && r.live) renderLive(r.live, r.advice); } catch (e) { /* следующий опрос */ }
  }, 2500);
}
$("btnPc").onclick = openPc;
handlers.panel = id => { if (id === "pc") openPc(); };
document.querySelectorAll("#pcPeriod button").forEach(b => b.onclick = async () => {
  pcPeriod = b.dataset.p;
  document.querySelectorAll("#pcPeriod button").forEach(x => x.classList.toggle("on", x === b));
  try { renderPc(await api().pc_data(pcPeriod)); } catch (e) { console.error(e); }
});
$("st_track").onchange = () => api().save_settings({stats: {track: $("st_track").checked}});
$("st_clear").onclick = async () => { await api().pc_stats_clear(); renderPc(await api().pc_data(pcPeriod)); };
