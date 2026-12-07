/* Тиберий по-английски. Подключается только при английском языке (window.TI_DICT — словарь web/i18n-en.json):
   переводит то, что видно на странице, — тексты, подсказки, всплывающие окна, — по мере появления. Русский режим этот файл не трогает.
   Тот же алгоритм, что tr() в bot.py: точное совпадение → шаблон с {0} → построчно → известные куски. */
(function () {
  "use strict";
  var D = window.TI_DICT;
  if (!D || window.TI_TR) return;
  var CYR = /[А-Яа-яЁё]/, CYR_G = /[А-Яа-яЁё]/g;
  var PH = /\{\{|\}\}|\{([A-Za-z_]\w*|\d*)(?:![rsa])?(?::[^{}]*)?\}/g;
  var NUM = "([\\d.,:\\-–+ ]+?)", ANY = "([\\s\\S]*?)", LINE = "([^\\n]*?)", EMO = /^[^\p{L}\p{N}_\s]+\s+(?=[\p{L}\p{N}_])/u;
  var exact = new Map(), tpls = [], pieces = [];

  function unesc(s) { return s.replace(/\{\{/g, "{").replace(/\}\}/g, "}"); }
  function reEsc(s) { return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"); }
  function hasPh(s) { PH.lastIndex = 0; var m; while ((m = PH.exec(s))) if (m[0] !== "{{" && m[0] !== "}}") return true; return false; }

  function add(k, v) {
    if (!k || !CYR.test(k)) return;
    if (!hasPh(k)) {
      var uk = unesc(k);
      if (!exact.has(uk)) exact.set(uk, unesc(v));
      if ((uk.match(CYR_G) || []).length >= 3 || /^[А-ЯЁ]{2}$/.test(uk)) pieces.push(uk);  // и единицы: ГБ, МБ
      return;
    }
    var src = "", names = [], lits = [], ends = [], last = 0, m;
    PH.lastIndex = 0;
    while ((m = PH.exec(k))) {
      var lit = k.slice(last, m.index);
      if (m[0] === "{{" || m[0] === "}}") { src += reEsc(lit + m[0][0]); lits.push(lit + m[0][0]); last = PH.lastIndex; continue; }
      src += reEsc(lit) + "\u0000"; lits.push(lit); names.push(m[0]); last = PH.lastIndex; ends.push(last);
    }
    var tail = k.slice(last); src += reEsc(tail); lits.push(tail);
    var ml = ends.map(function (e) { var r = k.slice(e); return !r.replace(/ /g, "") || r.charAt(0) === "\n"; });  // {0} многострочный, только если дальше конец или новая строка
    var litAll = lits.join(""), ncyr = (litAll.match(CYR_G) || []).length;
    if (!ncyr) return;
    var frag = lits.reduce(function (a, b) { return b.length > a.length ? b : a; }, "");
    var label = names.length === 1 && !tail && /:\s*$/.test(lits[0]);  // «Ты: {0}» — подпись перед любым текстом
    var parts = src.split("\u0000"), rx = parts[0];
    for (var j = 1; j < parts.length; j++) rx += (ncyr < 4 && !label ? NUM : ml[j - 1] ? ANY : LINE) + parts[j];
    tpls.push({re: new RegExp("^" + rx + "$"), names: names, en: v, frag: frag, w: litAll.length});
  }

  function addAll(k, v) {
    add(k, v);
    var tk = k.trim(), tv = v.trim();
    if (tk !== k) add(tk, tv);
    var em = EMO.exec(k), ev = EMO.exec(v);  // «🎨 Нарисовать» — и без значка: в приложении кнопки рисуются без эмодзи
    if (em && ev) add(k.slice(em[0].length), v.slice(ev[0].length));
    if (k.indexOf("\n") >= 0) {  // многострочные строки — ещё и по строкам: сообщения часто склеены из нескольких
      var a = k.split("\n"), b = v.split("\n");
      if (a.length === b.length) for (var i = 0; i < a.length; i++) if (a[i].trim()) add(a[i].trim(), b[i].trim());
    }
  }
  for (var k in D) if (Object.prototype.hasOwnProperty.call(D, k)) addAll(k, D[k]);
  tpls.sort(function (a, b) { return b.w - a.w; });
  pieces.sort(function (a, b) { return b.length - a.length; });
  var L = "[\\p{L}\\p{N}_]";
  var PIECES = pieces.length ? new RegExp(pieces.map(function (p) {
    return (/^[\p{L}\p{N}]/u.test(p) ? "(?<!" + L + ")" : "") + reEsc(p) + (/[\p{L}\p{N}]$/u.test(p) ? "(?!" + L + ")" : "");
  }).join("|"), "gu") : null;
  var HEAD = PIECES ? new RegExp(PIECES.source, "u") : null;

  function fill(t, g) {
    var anon = 0;
    return t.en.replace(PH, function (tok) {
      if (tok === "{{") return "{";
      if (tok === "}}") return "}";
      var i;
      if (tok === "{}") { var n = -1; for (i = 0; i < t.names.length; i++) if (t.names[i] === "{}" && ++n === anon) break; anon++; }
      else i = t.names.indexOf(tok);
      return i >= 0 && i < t.names.length ? tr(g[i + 1]) : tok;
    });
  }

  var memo = new Map();
  function tr(s) {
    if (typeof s !== "string" || !CYR.test(s)) return s;
    if (exact.has(s)) return exact.get(s);
    if (memo.has(s)) return memo.get(s);
    var out, ws = /^(\s*)([\s\S]*?)(\s*)$/.exec(s);
    if (ws[1] || ws[3]) out = ws[1] + tr(ws[2]) + ws[3];
    else {
      if (PIECES && s.indexOf("\n") < 0 && !CYR.test(s.replace(PIECES, ""))) out = s.replace(PIECES, function (p) { return exact.get(p); });
      if (out === undefined && s.indexOf("; ") >= 0 && s.indexOf("\n") < 0) {  // перечень через «; » — сначала по пунктам, если так переводится целиком
        var o = s.split("; ").map(function (x) {  // «…: 15 ГБ.» — точку в конце отдельно, если без неё переводится
          var t = tr(x);
          if (CYR.test(t) && /\.$/.test(x)) { var t2 = tr(x.slice(0, -1)) + "."; if (!CYR.test(t2)) return t2; }
          return t;
        }).join("; ");
        if (!CYR.test(o)) out = o;
      }
      for (var i = 0; i < tpls.length && out === undefined; i++) {
        var t = tpls[i];
        if (s.indexOf(t.frag) < 0) continue;
        var g = t.re.exec(s);
        if (g) out = fill(t, g);
      }
      if (out === undefined && s.indexOf("\n") >= 0) out = s.split("\n").map(tr).join("\n");
      var em = out === undefined && EMO.exec(s);  // «✅ свободно на диске 130 ГБ» — значок отдельно, текст по словарю
      if (em) out = em[0] + tr(s.slice(em[0].length));
      if (out === undefined && PIECES) {
        HEAD.lastIndex = 0;
        var h = HEAD.exec(s), e = h ? h.index + h[0].length : 0;  // «✅ Ollama работает» + «, моделей: 5» — начало известно, остаток отдельно
        out = h && e < s.length && !CYR.test(s.slice(0, h.index)) ? s.slice(0, h.index) + exact.get(h[0]) + tr(s.slice(e))
          : s.replace(PIECES, function (p) { return exact.get(p); });
      }
      if (out === undefined) out = s;
    }
    if (memo.size > 5000) memo.clear();
    memo.set(s, out);
    return out;
  }

  // ---- страница ----
  var ATTRS = ["placeholder", "title", "aria-label", "alt"];
  var SKIP = {SCRIPT: 1, STYLE: 1, TEXTAREA: 1, NOSCRIPT: 1};  // текст внутри не трогаем; подсказки (placeholder) — переводим
  var seen = new WeakMap();
  function skipEl(el) { return !el || SKIP[el.tagName] || el.isContentEditable; }
  function attr(el, a) {
    var v = el.getAttribute(a);
    if (!v || !CYR.test(v)) return;
    var memoA = seen.get(el) || {};
    if (memoA[a] === v) return;
    var t = tr(v);
    memoA[a] = t; seen.set(el, memoA);
    if (t !== v) el.setAttribute(a, t);
  }
  function node(n) {
    if (n.nodeType === 3) {
      var v = n.nodeValue;
      if (!CYR.test(v) || skipEl(n.parentNode) || seen.get(n) === v) return;
      var t = tr(v);
      seen.set(n, t);
      if (t !== v) n.nodeValue = t;
    } else if (n.nodeType === 1 && !n.isContentEditable) {
      for (var i = 0; i < ATTRS.length; i++) attr(n, ATTRS[i]);
      if (n.tagName === "INPUT" && /^(button|submit)$/i.test(n.type) && CYR.test(n.value)) n.value = tr(n.value);
      if (!skipEl(n)) for (var c = n.firstChild; c; c = c.nextSibling) node(c);
    }
  }
  window.TI_TR = tr;
  window.TI_LANG = "en";
  ["alert", "confirm", "prompt"].forEach(function (f) {
    var o = window[f];
    if (o) window[f] = function (msg) { var a = [].slice.call(arguments); a[0] = tr(String(msg == null ? "" : msg)); return o.apply(window, a); };
  });
  var root = document.documentElement;
  root.lang = "en";
  node(root);
  new MutationObserver(function (ms) {
    for (var i = 0; i < ms.length; i++) {
      var m = ms[i];
      if (m.type === "characterData") node(m.target);
      else if (m.type === "attributes") { if (!m.target.isContentEditable) attr(m.target, m.attributeName); }
      else for (var j = 0; j < m.addedNodes.length; j++) node(m.addedNodes[j]);
    }
  }).observe(root, {subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ATTRS});
  document.addEventListener("DOMContentLoaded", function () { node(root); if (CYR.test(document.title)) document.title = tr(document.title); });
})();
