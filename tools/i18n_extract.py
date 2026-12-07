#!/usr/bin/env python3
"""Английская версия: собрать из кода все русские строки, которые видит человек (бот, приложение, веб, установщик).

  python3 tools/i18n_extract.py            — показать, сколько строк и сколько ещё без перевода
  python3 tools/i18n_extract.py --missing  — список строк без перевода (их надо добавить в web/i18n-en.json)
  python3 tools/i18n_extract.py --write    — переписать web/i18n-ru.json (каталог русских строк) по коду

Русский текст остаётся в коде как есть — это и есть ключ (как msgid в gettext). web/i18n-en.json: русская строка → английская.
Журналы (log(...)), докстринги, регулярки, сравнения и подсказки моделям не собираются — их человек не видит.
"""
import ast, json, os, re, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CYR = re.compile("[А-Яа-яЁё]")
PY_WEB = ["bot.py", "app.py"]                         # → web/i18n-*.json
HTML_WEB = ["web/index.html", "web/work.html"]
PY_STUDIO = ["studio/install.py", "studio/install_gui.py", "studio/manager.py"]  # → словарь внутри studio/gui.html
HTML_STUDIO = ["studio/gui.html"]
SKIP_CALLS = {"log", "compile", "match", "search", "sub", "subn", "findall", "finditer", "fullmatch", "split", "escape",
              "startswith", "endswith", "count", "index", "find", "rfind", "lstrip", "rstrip", "strip", "removeprefix", "removesuffix",
              "_log", "debug", "getenv", "replace"}
PROMPT_NAME = re.compile(r"(_SYSTEM|_PROMPT|PERSONA|_RULES|_RULE|_JUNK|_RE|_WORDS|_STOP|STOPWORDS|_HINT|SYNONYMS|_Q)$")
PROMPT_KEEP = {"CHAT_SYSTEM", "LIMITS_GUEST", "LIMITS_OWNER", "SEARCH_ON", "SEARCH_OFF"}
try:  # строки, которые человек не видит (кусочки подсказок модели и т.п.) — отмечены вручную
    SKIP = set(json.load(open(os.path.join(ROOT, "tools", "i18n_skip.json"), encoding="utf-8")))
except FileNotFoundError:
    SKIP = set()
PH = re.compile(r"\{\{|\}\}|\{([A-Za-z_]\w*|\d*)(?:![rsa])?(?::[^{}]*)?\}")


def tmpl(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    out, i = [], 0
    for v in node.values:
        if isinstance(v, ast.Constant):
            out.append(v.value.replace("{", "{{").replace("}", "}}"))
        else:
            out.append("{%d}" % i)
            i += 1
    return "".join(out)


def call_name(c):
    f = c.func
    return f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""


def py_strings(path):
    src = open(os.path.join(ROOT, path), encoding="utf-8").read()
    tree = ast.parse(src)
    par = {}
    for n in ast.walk(tree):
        for c in ast.iter_child_nodes(n):
            par[c] = n
    out = []
    for n in ast.walk(tree):
        if not isinstance(n, (ast.Constant, ast.JoinedStr)) or isinstance(par.get(n), ast.JoinedStr):
            continue
        if isinstance(n, ast.Constant) and not isinstance(n.value, str):
            continue
        s = tmpl(n)
        if not s or not CYR.search(s):
            continue
        skip, p, child = False, par.get(n), n
        while p is not None and not skip:
            if isinstance(p, ast.Call) and call_name(p) in SKIP_CALLS and child is not p.func:
                skip = True
            elif isinstance(p, ast.Expr) and p.value is n:
                skip = True  # докстринг или строка-комментарий
            elif isinstance(p, ast.Compare):
                skip = True
            elif isinstance(p, ast.Subscript) and child is p.slice:
                skip = True
            elif isinstance(p, ast.Dict):
                ks = [k.value for k in p.keys if isinstance(k, ast.Constant)]
                if "role" in ks or child in p.keys:
                    skip = True
                else:  # описание инструмента для модели: {"description": "…"}
                    for k, v in zip(p.keys, p.values):
                        if v is child and isinstance(k, ast.Constant) and k.value in ("description", "content", "prompt"):
                            skip = True
            elif isinstance(p, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
                ts = p.targets if isinstance(p, ast.Assign) else [p.target]
                names = [t.id for t in ts if isinstance(t, ast.Name)]
                if any(PROMPT_NAME.search(x) and x not in PROMPT_KEEP for x in names):
                    skip = True
            elif isinstance(p, ast.keyword) and p.arg in ("content", "prompt", "system"):
                skip = True
            if isinstance(p, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Module)):
                break
            child, p = p, par.get(p)
        if not skip and s not in SKIP:
            out.append(s)
    return out


def js_strings(code):
    """строковые литералы JS ('', "", `` с ${…} → {0}); пропускает комментарии и регулярки"""
    out, i, n = [], 0, len(code)
    prev = ""
    while i < n:
        ch = code[i]
        if code.startswith("//", i):
            i = code.find("\n", i)
            i = n if i < 0 else i
            continue
        if code.startswith("/*", i):
            j = code.find("*/", i + 2)
            i = n if j < 0 else j + 2
            continue
        if ch == "/" and (prev == "" or prev in "(,=:[!&|?{};+-*%<>~^"):
            j, cls = i + 1, False
            while j < n and code[j] != "\n":
                if code[j] == "\\":
                    j += 2
                    continue
                if code[j] == "[":
                    cls = True
                elif code[j] == "]":
                    cls = False
                elif code[j] == "/" and not cls:
                    break
                j += 1
            i, prev = j + 1, ")"
            continue
        if ch in "'\"`":
            j, buf, k = i + 1, [], 0
            while j < n and code[j] != ch:
                if code[j] == "\\" and j + 1 < n:
                    e = code[j + 1]
                    buf.append({"n": "\n", "t": "\t"}.get(e, e if e in "'\"`\\$" else "\\" + e))
                    j += 2
                    continue
                if ch == "`" and code.startswith("${", j):
                    d, j = 1, j + 2
                    while j < n and d:
                        d += {"{": 1, "}": -1}.get(code[j], 0)
                        j += 1
                    buf.append("{%d}" % k)
                    k += 1
                    continue
                buf.append(code[j].replace("{", "{{").replace("}", "}}"))
                j += 1
            s = "".join(buf)
            if CYR.search(s):
                out += html_pieces(s)
            i, prev = j + 1, ")"
            continue
        if not ch.isspace():
            prev = ch
        i += 1
    return out


def html_pieces(s):
    """кусок с HTML-разметкой → видимые тексты между тегами (так их увидит переводчик страницы)"""
    if "<" not in s:
        t = s.strip()
        return [t] if CYR.search(t) else []
    res = []
    for part in re.split(r"<[^>]*>", s):
        part = part.strip()
        if CYR.search(part):
            res.append(part)
    for m in re.finditer(r'\b(?:title|placeholder|aria-label|alt)="([^"]*[А-Яа-яЁё][^"]*)"', s):
        res.append(m.group(1).strip())
    return res


def html_strings(path):
    import html.parser
    src = open(os.path.join(ROOT, path), encoding="utf-8").read()
    out = []

    class P(html.parser.HTMLParser):
        tag = None

        def handle_starttag(self, tag, attrs):
            self.tag = tag
            a = dict(attrs)
            if tag == "script" and (a.get("type") == "application/json" or a.get("id") == "i18n-js"):
                self.tag = "skip"  # словарь и копия переводчика внутри studio/gui.html
            for k, v in attrs:
                if k in ("title", "placeholder", "aria-label", "alt", "value") and v and CYR.search(v):
                    out.append(v.strip())
                if k == "content" and v and CYR.search(v) and dict(attrs).get("name") in ("apple-mobile-web-app-title", "description"):
                    out.append(v.strip())

        def handle_endtag(self, tag):
            self.tag = None

        def handle_data(self, d):
            if self.tag == "skip":
                return
            if self.tag in ("script", "style"):
                if self.tag == "script":
                    out.extend(js_strings(d))
                return
            t = re.sub(r"\s+", " ", d).strip()
            if CYR.search(t):
                out.append(t)
    p = P(convert_charrefs=True)
    p.feed(src)
    return out


def catalog(kind="web"):
    seen = {}
    for f in (PY_WEB if kind == "web" else PY_STUDIO):
        for s in py_strings(f):
            seen.setdefault(s, f)
    for f in (HTML_WEB if kind == "web" else HTML_STUDIO):
        for s in html_strings(f):
            if s not in SKIP:
                seen.setdefault(s, f)
    return seen


def placeholders(s):
    return sorted(m.group(0) for m in PH.finditer(s) if m.group(0) not in ("{{", "}}"))


def load(path):
    try:
        return json.load(open(os.path.join(ROOT, path), encoding="utf-8"))
    except FileNotFoundError:
        return {}


GUI = os.path.join(ROOT, "studio", "gui.html")
GUI_DICT = re.compile(r'(<script id="i18n-en" type="application/json">)(.*?)(</script>)', re.S)
GUI_JS = re.compile(r'(<script id="i18n-js">)(.*?)(</script>)', re.S)


def studio_dict():
    m = GUI_DICT.search(open(GUI, encoding="utf-8").read())
    return json.loads(m.group(2)) if m else {}


def dicts():
    """→ {"web": (ru, en), "studio": (ru, en)} — словари, как они лежат в репо"""
    return {"web": (load("web/i18n-ru.json"), load("web/i18n-en.json")), "studio": (dict((k, k) for k in studio_dict()), studio_dict())}


if __name__ == "__main__":
    for kind in ("web", "studio"):
        cat = catalog(kind)
        en = dicts()[kind][1]
        miss = [s for s in cat if s not in en]
        print(f"{kind}: строк {len(cat)}, без перевода {len(miss)}")
        if "--missing" in sys.argv:
            for s in miss:
                print(f"  [{cat[s]}] {json.dumps(s, ensure_ascii=False)}")
    if "--write" in sys.argv:  # каталог русских строк = ключи английского словаря; копия переводчика в studio/gui.html
        en = load("web/i18n-en.json")
        json.dump({k: k for k in en}, open(os.path.join(ROOT, "web/i18n-ru.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=0)
        html = open(GUI, encoding="utf-8").read()
        js = open(os.path.join(ROOT, "web", "i18n.js"), encoding="utf-8").read()
        html = GUI_JS.sub(lambda m: m.group(1) + "\n" + js + m.group(3), html, 1)
        open(GUI, "w", encoding="utf-8").write(html)
        print("записал web/i18n-ru.json и копию web/i18n.js в studio/gui.html")
