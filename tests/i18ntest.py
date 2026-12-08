"""Английская версия: словари, бот и приложение по-английски без кириллицы, русский вывод как до перевода, /lang.
Запуск: python3 i18ntest.py <папка с копией бота>
Снимок русского вывода (tests/i18n_ru.json) — с main до перевода: python3 i18ntest.py <папка> --snapshot файл.json"""
import json, os, re, sys, threading, time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
SNAP = os.path.abspath(sys.argv[sys.argv.index("--snapshot") + 1]) if "--snapshot" in sys.argv else None
CYR = re.compile(r"[А-Яа-яЁё]")
PROB = []


def check(name, cond, extra=""):
    print(("OK   " if cond else "FAIL ") + name + (f"  [{str(extra)[:1500]}]" if extra and not cond else ""))
    if not cond:
        PROB.append(name)


def ph(s):
    return sorted(re.findall(r"\{[^{}]*\}", re.sub(r"\{\{|\}\}", "", s)))


# ---------- словари ----------
if not SNAP:
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    import i18n_extract as X
    en = json.load(open(os.path.join(ROOT, "web", "i18n-en.json"), encoding="utf-8"))
    ru = json.load(open(os.path.join(ROOT, "web", "i18n-ru.json"), encoding="utf-8"))
    check("словари ru и en: одинаковые ключи", set(ru) == set(en), sorted(set(ru) ^ set(en))[:10])
    check("словарь ru: перевод = ключ (русский не меняется)", all(k == v for k, v in ru.items()))
    gui = open(os.path.join(ROOT, "studio", "gui.html"), encoding="utf-8").read()
    sen = json.loads(X.GUI_DICT.search(gui).group(2))
    for nm, d in (("web", en), ("установщик", sen)):
        bad = [k for k, v in d.items() if ph(k) != ph(v)]
        check(f"{nm}: плейсхолдеры совпадают", not bad, bad[:5])
        bad = [v for v in d.values() if CYR.search(v)]
        check(f"{nm}: в английском нет кириллицы", not bad, bad[:5])
        bad = [k for k, v in d.items() if not v.strip() and k.strip()]
        check(f"{nm}: нет пустых переводов", not bad, bad[:5])
    js = X.GUI_JS.search(gui)
    check("установщик: копия i18n.js совпадает с web/i18n.js", js and js.group(2).strip() == open(os.path.join(ROOT, "web", "i18n.js"), encoding="utf-8").read().strip())
    miss = {}
    for nm, (cat, d) in X.dicts().items():
        miss[nm] = [s for s in cat if s not in d]
    print(f"     покрытие: web без перевода {len(miss['web'])}, установщик {len(miss['studio'])}  (tools/i18n_extract.py --missing)")
    check("все строки интерфейса переведены", not miss["web"] and not miss["studio"], (miss["web"] + miss["studio"])[:10])

# ---------- бот ----------
D = sys.argv[1]
exec(open(os.path.join(HERE, "harness.py"), encoding="utf-8").read().split('if __name__ == "__main__":')[0])
B.STATE["game"] = False
CAP = []  # подписи из multipart (sendPhoto/sendVoice/sendDocument)


def cap_open(path, data=None, headers=None, timeout=70):
    if data and not (headers or {}).get("Content-Type", "").startswith("application/json"):
        m = re.search(rb'name="caption"\r\n\r\n(.*?)\r\n--', data, re.S)
        if m:
            CAP.append(m.group(1).decode("utf-8", "replace"))
    return fake_open(path, data, headers, timeout)


B.tg_open = cap_open
PROMPTS = []
for _fn in ("ollama_chat", "llama_chat"):
    def _wrap(orig):
        def w(messages, *a, **k):
            PROMPTS.append([m.get("content") for m in messages if m.get("role") == "system"])
            return orig(messages, *a, **k)
        return w
    setattr(B, _fn, _wrap(getattr(B, _fn)))


def mk(params):
    rm = params.get("reply_markup")
    if isinstance(rm, str):
        try:
            rm = json.loads(rm)
        except Exception:
            pass
    return rm


def norm(new):
    return [[m, p.get("text"), p.get("caption"), mk(p)] for m, p in new if m not in ("getUpdates", "getFile", "sendChatAction")]


def stable(x):  # время и числа (аптайм, даты) меняются от запуска к запуску
    return re.sub(r"\d+", "0", json.dumps(x, ensure_ascii=False))


CMDS = {OWNER: ["/start", "/help", "/settings", "/kb", "/users", "/chats", "/new", "/models", "/voice"],  # /health зависит от машины (диск, видеокарта)
        GUEST: ["/start", "/help", "/new"], STRANGER: ["/start", "привет"]}


def ru_collect():
    out = {"CHAT_SYSTEM": B.CHAT_SYSTEM, "HELP": B.HELP, "LIMITS_OWNER": B.LIMITS_OWNER, "LIMITS_GUEST": B.LIMITS_GUEST,
           "help_owner": B.help_text(OWNER), "help_guest": B.help_text(GUEST), "kb_owner": B.main_kb(OWNER), "kb_guest": B.main_kb(GUEST)}
    for who, cmds in CMDS.items():
        for c in cmds:
            out[f"{who} {c}"] = norm(run(f"{who} {c}", B.handle, msg(who, c)))
    for row in B.main_kb(OWNER)["keyboard"]:
        for b in row:
            out[f"кнопка {b['text']}"] = norm(run(f"кнопка {b['text']}", B.handle, msg(OWNER, b["text"])))
    del PROMPTS[:]
    run("промпт", B.handle, msg(OWNER, "расскажи, что такое восьмёрка в монтаже"))
    out["промпт"] = PROMPTS[:]
    return out


snap = ru_collect()
if SNAP:
    prev = json.load(open(SNAP, encoding="utf-8")) if os.path.exists(SNAP) else None
    if prev is not None:  # второй прогон: оставляем только то, что не меняется между запусками
        snap = {k: v for k, v in snap.items() if k in prev and stable(prev[k]) == stable(v)}
    json.dump(snap, open(SNAP, "w", encoding="utf-8"), ensure_ascii=False, indent=0)
    print("снимок:", len(snap), "записей")
    os._exit(0)

ref = json.load(open(os.path.join(HERE, "i18n_ru.json"), encoding="utf-8"))
diff = [k for k in ref if stable(ref[k]) != stable(snap.get(k))]
check(f"русский вывод как до перевода ({len(ref)} проверок)", not diff,
      "; ".join(f"{k}: было {stable(ref[k])[:300]} стало {stable(snap.get(k))[:300]}" for k in diff[:3]))
check("файл языков создан, прежние люди — «известные»", os.path.exists(B.LANG_FILE) and {str(OWNER), str(GUEST)} <= set(json.load(open(B.LANG_FILE))["known"]))


DATA = ("расскажи, что такое восьмёрка в монтаже", "Тестовый ответ модели.", "Тестовый ответ.")  # что человек написал по-русски раньше — его данные


def texts(new, caps=(), chats=None):
    out = []
    for m, p in new:
        if chats and p.get("chat_id") not in chats and "_multipart" not in p:
            continue
        for k in ("text", "caption", "name"):
            if isinstance(p.get(k), str):
                out.append(p[k])
        rm = mk(p)
        if isinstance(rm, dict):
            out += [b.get("text", "") for key in ("keyboard", "inline_keyboard") for row in rm.get(key, []) for b in row if isinstance(b, dict)]
    out += list(caps)
    for d in DATA:
        out = [t.replace(d, "…") for t in out]
    return [re.sub(r"(?<![А-Яа-яЁё])Т(?![А-Яа-яЁё])", "Sam", t) for t in out]  # «Т» — имя из русского прогона


def cyr(lines):
    return sorted({x.strip()[:160] for t in lines for x in (t or "").split("\n") if CYR.search(x)})


# /lang: переключение
n0 = len(SENT)
run("/lang", B.handle, msg(OWNER, "/lang"))
cb = [x for m, p in SENT[n0:] for x in kb_of(p)[0]]
check("/lang без слова — кнопки языков", "lang:en" in cb and "lang:ru" in cb, cb)
n0 = len(SENT)
run("/lang en", B.handle, msg(OWNER, "/lang en"))
new = SENT[n0:]
check("/lang en — ответ по-английски", any(p.get("text") == "🌐 Language: English." for m, p in new), [p.get("text") for m, p in new])
check("/lang en — английская клавиатура", new and not cyr(texts(new)), cyr(texts(new)))
check("/lang en — запомнил в lang.json", json.load(open(B.LANG_FILE))["users"].get(str(OWNER)) == "en")
kb_en = [b["text"] for row in B.tr_kb(B.main_kb(OWNER), "en")["keyboard"] for b in row]
n0 = len(SENT)
run("кнопка по-английски", B.handle, msg(OWNER, kb_en[0]))
check(f"английская кнопка «{kb_en[0]}» работает как русская", len(SENT) > n0 and not cyr(texts(SENT[n0:])), cyr(texts(SENT[n0:])))

# английский: все команды и кнопки — без кириллицы
fakes.LANG = "en"
json.dump({str(GUEST): {"name": "Guest", "perms": {"chat": True}}}, open(os.path.join(D, "users.json"), "w"))
B.USERS = None
B.load_users()
_msg = msg


def msg(uid, text=None, chat=None, **extra):  # имя в Telegram — латиницей (в русском прогоне — «Т»)
    m = _msg(uid, text, chat, **extra)
    m["from"]["first_name"] = "Sam"
    return m


n0, c0 = len(SENT), len(CAP)
t0 = time.time()
p1, _ = explore(OWNER, ["/start", "/help", "hi, how are you?", "draw a cat in a space helmet", "/new", "what is an anamorphic lens?",
                        "/chats", "/settings", "/kb", "/users", "/health", "/models", "/voice"])
run("фото", B.handle, msg(OWNER, None, photo=[{"file_id": "ph1", "width": 64, "height": 64, "file_size": 2000}], caption="make it watercolor"))
run("документ", B.handle, msg(OWNER, None, document={"file_id": "d1", "file_name": "script.txt", "mime_type": "text/plain", "file_size": 100}))
run("стикер", B.handle, msg(OWNER, None, sticker={"file_id": "s1"}))
B.STATE["game"] = False
bad = cyr(texts(SENT[n0:], CAP[c0:], {OWNER}))
n1, c1 = len(SENT), len(CAP)
lang_g = run("гость /lang en", B.handle, msg(GUEST, "/lang en"))
p2, _ = explore(GUEST, ["/start", "hi", "draw a dog"])
bad += cyr(texts(SENT[n1:], CAP[c1:], {OWNER, GUEST}))
print(f"     английский прогон: нажал {len(p1)} + {len(p2)} кнопок, {len(SENT) - n0} ответов за {time.time() - t0:.0f} с")
check("английский: в ответах, подписях и кнопках нет кириллицы", not bad, f"{len(bad)} строк: " + " | ".join(bad[:40]))
check("английский: промпт модели английский и просит отвечать по-английски",
      any(any("answer in English" in (s or "") for s in pr) for pr in PROMPTS[-30:]), [str(p)[:200] for p in PROMPTS[-3:]])

# новый человек: язык из Telegram; прежний гость — как был
n0 = len(SENT)
m = msg(4004, "/start")
m["from"]["language_code"] = "en"
run("новый, Telegram на английском", B.handle, m)
check("новый человек с английским Telegram — по-английски", SENT[n0:] and not cyr(texts([x for x in SENT[n0:] if x[1].get("chat_id") == 4004])),
      cyr(texts(SENT[n0:])))
json.dump({str(GUEST): {"name": "Гость", "perms": {"chat": True}}, "5005": {"name": "Г2", "perms": {"chat": True}}}, open(os.path.join(D, "users.json"), "w"), ensure_ascii=False)
B._LANGS.get("known").add("5005")  # как будто был до появления языков
B.USERS = None
B.load_users()
fakes.LANG = "ru"
n0 = len(SENT)
m = msg(5005, "/help")
m["from"]["language_code"] = "en"
run("прежний гость, Telegram на английском", B.handle, m)
check("прежний человек остаётся на русском, даже если Telegram английский", any(CYR.search(t) for t in texts(SENT[n0:])), texts(SENT[n0:])[:3])

# назад на русский
n0 = len(SENT)
run("/lang ru", B.handle, msg(OWNER, "/lang ru"))
new = SENT[n0:]
check("/lang ru — ответ по-русски", any(p.get("text") == "🌐 Язык: русский." for m, p in new), [p.get("text") for m, p in new])
check("/lang ru — клавиатура как до перевода", any(mk(p) == snap["kb_owner"] for m, p in new), [mk(p) for m, p in new][:1])
n0 = len(SENT)
run("кнопка lang:en", B.handle_button, {"id": "q1", "from": {"id": OWNER}, "data": "lang:en", "message": {"message_id": 5, "chat": {"id": OWNER, "type": "private"}}})
check("кнопка «English» переключает", B.lang_of(OWNER) == "en" and any(p.get("text") == "🌐 Language: English." for m, p in SENT[n0:]))
B.lang_set(OWNER, "ru")
n0 = len(SENT)
run("/help по-русски", B.handle, msg(OWNER, "/help"))
check("после /lang ru справка снова по-русски, без перевода", any(p.get("text") == B.help_text(OWNER) and p["text"].startswith("Я ") for m, p in SENT[n0:]))

# голос: английский — Whisper с языком en и английский голос Piper
check("подсказка распознаванию по-английски", B.stt_prompt("en").startswith("Conversation with") and not CYR.search(B.stt_prompt("en")))
URLS = []
import urllib.request as _ur


class _R:
    def __init__(self, b):
        self.b = b
    def read(self):
        return self.b
    def __enter__(self):
        return self
    def __exit__(self, *a):
        return False


class _Local:
    def open(self, r, *a, **k):
        URLS.append((r.full_url, r.data[:2000] if isinstance(r.data, bytes) else b""))
        return _R(json.dumps({"text": "hello"}).encode() if "/stt" in r.full_url else b"hello")


wav = os.path.join(D, "t.wav")
open(wav, "wb").write(b"RIFF0000WAVE")
real_local, real_up = B.LOCAL, B.espeech_up
B.LOCAL = _Local()
B.espeech_up = lambda *a, **k: {"stt": True, "ver": B.tts_ver()}
try:
    B.stt_gpu(wav, "en")
    B.stt_server(wav, "en")
finally:
    B.LOCAL, B.espeech_up = real_local, real_up
URLS = [u + " " + d.decode("utf-8", "replace").replace("\r\n", " ") for u, d in URLS]
check("распознавание на видеокарте: английскому — lang=en", any("/stt?" in u and "lang=en" in u for u in URLS), URLS)
check("распознавание whisper-server: английскому — language=en", any("/inference" in u and 'name="language"  en' in u for u in URLS), URLS)
RUNS = []
vd = os.path.join(D, "voice")
os.makedirs(vd, exist_ok=True)
open(os.path.join(vd, B.TTS_VOICE_EN + ".onnx"), "wb").write(b"x")
B.VOICE_DIR = vd
B.voice_tools = lambda *a, **k: {"piper": "piper", "ffmpeg": "ffmpeg", "whisper": "whisper", "wmodel": "m", "voice": os.path.join(vd, "ru.onnx")}


def fake_run(cmd, *a, **k):
    RUNS.append(cmd)
    for i, x in enumerate(cmd):
        if x in ("-f", "--output_file") and i + 1 < len(cmd):
            open(cmd[i + 1], "wb").write(b"RIFF")
    import subprocess
    return subprocess.CompletedProcess(cmd, 0, b"", b"")


B._run = fake_run
B.espeech = lambda *a, **k: (_ for _ in ()).throw(AssertionError("русский синтез для английского"))
try:
    B.tts("Hello there.", "wav", lang="en")
except Exception as e:
    RUNS.append(["ошибка", repr(e)])
check("синтез: английскому — английский голос Piper", any(B.TTS_VOICE_EN in " ".join(map(str, c)) for c in RUNS), RUNS[:3])

# сервер голоса: английский всегда Whisper с language=en
sys.path.insert(0, ROOT)
os.environ.pop("STT_ENGINE", None)
import tts_server as TS
WH = []
TS.log = lambda *a: None
TS.whisper_transcribe = lambda data, prompt="", lang="ru": (WH.append(lang), "hello")[1]
TS.gigaam_wanted = lambda: True
TS.gigaam_transcribe = lambda *a, **k: (WH.append("gigaam"), "привет")[1]
check("сервер голоса: en — Whisper, не GigaAM", TS.transcribe(b"", "", "en") == "hello" and WH == ["en"], WH)

# ---------- приложение ----------
B.ENV["APP_LOCAL_PORT"] = "18096"
import app as A
A.start(B)
B.APP = A
time.sleep(0.5)
U = "http://127.0.0.1:18096/"


def get(path, hdr=None):
    with _ur.urlopen(_ur.Request(U + path, headers=hdr or {}), timeout=20) as f:
        return f.read()


raw = open(os.path.join(D, "web", "index.html"), "rb").read()
page = get("")
check("страница по-русски — без переводчика", b"i18n.js" not in page and len(page) > 1000)
check("страница по-русски — байт в байт из файла", page == raw.replace(b"__UI_VER__", A.ui_ver().encode()))
check("?lang=en — подключён переводчик", b'<script src="i18n.js' in get("?lang=en"))
check("кука tlang=en — подключён переводчик", b'<script src="i18n.js' in get("", {"Cookie": "tlang=en"}))
js = get("i18n.js")
check("i18n.js отдаётся вместе со словарём", js.startswith(b"window.TI_DICT={") and b"TI_TR" in js)
B.add_owner(OWNER)
lo, pw = A.issue_password(OWNER, "Owner")
tok = json.loads(_ur.urlopen(_ur.Request(U + "api/login", data=json.dumps({"login": lo, "password": pw}).encode(),
                                          headers={"Content-Type": "application/json"}), timeout=20).read())["token"]
B.lang_set(OWNER, "en")
me = json.loads(_ur.urlopen(_ur.Request(U + "api/me", headers={"X-Token": tok}), timeout=20).read())
check("api/me сообщает язык человека", me.get("lang") == "en", me.get("lang"))

# окно программы: английский встроенный чат, русский — как был, /lang в Telegram не переписывается
B.lang_set(OWNER, "ru")


def _req(path, hdr=None, data=None):
    r = _ur.Request(U + path, data=data, headers=hdr or {})
    with _ur.urlopen(r, timeout=30) as f:
        return dict(f.headers.items()), f.read()


h, body = _req("?lang=en&win=1")
check("окно EN: на странице переводчик", b'<script src="i18n.js' in body)
check("окно EN: ставит куку wlang", "wlang=en" in h.get("Set-Cookie", ""), h.get("Set-Cookie"))
h, body = _req("?win=0", {"Cookie": "wlang=en"})
check("окно RU (?win=0): страница байт в байт", body == page)
check("окно RU: кука wlang снимается", h.get("Set-Cookie", "").startswith("wlang=") and "Max-Age=0" in h.get("Set-Cookie", ""), h.get("Set-Cookie"))
check("разбор сценария наследует английское окно", b"i18n.js" in get("work.html", {"Cookie": "wlang=en"}))
wru = get("work.html?win=0", {"Cookie": "wlang=en"})
check("разбор сценария при русском окне — без переводчика", b"i18n.js" not in wru and wru == get("work.html"))
me_w = json.loads(_ur.urlopen(_ur.Request(U + "api/me", headers={"X-Token": tok, "Cookie": "wlang=en"}), timeout=20).read())
check("api/me при английском окне говорит en, человек остаётся ru", me_w.get("lang") == "en" and B.lang_of(OWNER) == "ru", me_w.get("lang"))
check("окно не пишет lang.json", json.load(open(B.LANG_FILE))["users"].get(str(OWNER)) == "ru")
n_pr = len(PROMPTS)
_ur.urlopen(_ur.Request(U + "api/send", data=json.dumps({"text": "what is an anamorphic lens?"}).encode(),
                        headers={"Content-Type": "application/json", "X-Token": tok, "Cookie": "wlang=en"}), timeout=20)
check("английское окно: ответ досчитался", wait_idle(30))
en_pr = PROMPTS[n_pr:]
check("английское окно: подсказка модели по-английски",
      any("answer in English" in (s or "") for pr in en_pr for s in (pr or [])), [str(p)[:240] for p in en_pr[:2]])
check("после ответа окна /lang человека всё ещё ru",
      B.lang_of(OWNER) == "ru" and json.load(open(B.LANG_FILE))["users"].get(str(OWNER)) == "ru")
n_pr = len(PROMPTS)
run("телеграм после английского окна", B.handle, msg(OWNER, "что такое объектив"))
check("Telegram не перенял язык окна",
      not any("answer in English" in (s or "") for pr in PROMPTS[n_pr:] for s in (pr or [])))
n_pr = len(PROMPTS)
_ur.urlopen(_ur.Request(U + "api/send", data=json.dumps({"text": "что такое объектив"}).encode(),
                        headers={"Content-Type": "application/json", "X-Token": tok}), timeout=20)
check("русское окно: ответ досчитался", wait_idle(30))
check("русское окно: подсказка модели как раньше, без английской",
      PROMPTS[n_pr:] and not any("answer in English" in (s or "") for pr in PROMPTS[n_pr:] for s in (pr or [])))
B.lang_set(OWNER, "en")

SCAN = """() => { const out = []; const w = document.createTreeWalker(document.documentElement, NodeFilter.SHOW_TEXT);
  let n; while ((n = w.nextNode())) { const p = n.parentElement; if (!p || /^(SCRIPT|STYLE|NOSCRIPT|TEXTAREA)$/.test(p.tagName)) continue;
    if (p.closest('[contenteditable], .b, .mine, #log .msg')) continue; if (/[А-Яа-яЁё]/.test(n.nodeValue)) out.push(p.tagName + ': ' + n.nodeValue.trim().slice(0, 100)); }
  for (const e of document.querySelectorAll('[placeholder],[title],[aria-label],[alt],input[type=button],input[type=submit]'))
    for (const a of ['placeholder', 'title', 'aria-label', 'alt', 'value']) { const v = e.getAttribute(a); if (v && /[А-Яа-яЁё]/.test(v)) out.push(e.tagName + '@' + a + ': ' + v.slice(0, 100)); }
  if (/[А-Яа-яЁё]/.test(document.title)) out.push('title: ' + document.title);
  return out; }"""
TRALL = """(d) => { const bad = []; for (const k of Object.keys(d)) { let i = 0; const s = k.replace(/\\{\\w*\\}/g, () => String(7 + i++));
  const r = window.TI_TR(s); if (/[А-Яа-яЁё]/.test(r)) bad.push(s.slice(0, 80) + ' → ' + r.slice(0, 80)); } return bad; }"""
try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None
    check("playwright установлен (проверка страниц)", False)
if sync_playwright:
    with sync_playwright() as P:
        br = P.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
        ctx = br.new_context(viewport={"width": 1280, "height": 800})
        pg = ctx.new_page()
        jserr = []
        pg.on("pageerror", lambda e: jserr.append(str(e)))
        pg.goto(U + "?lang=en")
        pg.wait_for_timeout(1200)
        bad = pg.evaluate(SCAN)
        check("веб (вход) по-английски: нет кириллицы", not bad, bad[:20])
        bad = pg.evaluate(TRALL, en)
        check(f"веб: переводчик страницы переводит все {len(en)} строк словаря", not bad, bad[:10])
        pg.evaluate(f"localStorage.setItem('tib.token', JSON.stringify({json.dumps(tok)}))")
        pg.goto(U)  # русская страница → api/me говорит en → сама перезагрузится по-английски
        pg.wait_for_timeout(3500)
        check("веб: страница сама перешла на английский по /lang", "lang=en" in pg.url and pg.evaluate("window.TI_LANG") == "en", pg.url)
        bad = [x for x in pg.evaluate(SCAN) if not any(d in x for d in DATA)]
        check("веб (чат) по-английски: нет кириллицы", not bad, bad[:30])
        B.lang_switch(f"app:{OWNER}", OWNER, "ru")
        pg.wait_for_timeout(4000)
        check("веб: /lang ru — страница вернулась на русский", not pg.evaluate("window.TI_LANG || ''") and "lang=ru" in pg.url, pg.url)
        B.lang_set(OWNER, "en")
        pg.goto(U + "work.html?lang=en")
        pg.wait_for_timeout(2500)
        bad = pg.evaluate(SCAN)
        check("разбор сценария (work.html) по-английски: нет кириллицы", not bad, bad[:30])
        check("веб: без ошибок JavaScript", not jserr, jserr[:5])
        g = ctx.new_page()
        gerr = []
        g.on("pageerror", lambda e: gerr.append(str(e)))
        g.goto("file://" + os.path.abspath(os.path.join(ROOT, "studio", "gui.html")))
        g.evaluate("localStorage.setItem('tib.lang', 'en')")
        g.reload()
        g.wait_for_timeout(1500)
        bad = g.evaluate(SCAN)
        check("установщик по-английски: нет кириллицы", not bad, bad[:30])
        check("установщик: без ошибок JavaScript", not gerr, gerr[:5])
        fu = g.evaluate("frameUrl('http://127.0.0.1:8095/')")
        check("английское окно добавляет язык в адрес чата", "lang=en" in fu and "win=1" in fu, fu)
        g.evaluate("localStorage.removeItem('tib.lang')")
        fu = g.evaluate("frameUrl('http://127.0.0.1:8095/')")
        check("русское окно не кладёт lang в адрес чата", "lang=" not in fu and fu.endswith("?win=0"), fu)
        g.reload()
        g.wait_for_timeout(800)
        ru_txt = g.evaluate("document.body.innerText")
        check("установщик по умолчанию — русский", g.evaluate("!window.TI_LANG") and len(g.evaluate(SCAN)) > 0, [g.evaluate("window.TI_LANG || ''"), ru_txt[:200]])
        B.lang_set(OWNER, "ru")
        c2 = br.new_context(viewport={"width": 1400, "height": 900})
        p2 = c2.new_page()
        p2.goto(U + "?lang=en&win=1")
        p2.evaluate(f"localStorage.setItem('tib.token', JSON.stringify({json.dumps(tok)}))")
        p2.goto(U + "?lang=en&win=1")
        p2.wait_for_timeout(2500)
        ph = p2.evaluate("document.getElementById('inp') ? document.getElementById('inp').placeholder : ''")
        check("встроенный чат английского окна остаётся английским",
              "lang=en" in p2.url and p2.evaluate("window.TI_LANG") == "en" and ph == "Ask anything", [p2.url, ph])
        bad = [x for x in p2.evaluate(SCAN) if not any(d in x for d in DATA)]
        check("встроенный чат английского окна: нет кириллицы", not bad, bad[:25])
        p2.goto(U + "work.html")
        p2.wait_for_timeout(2000)
        check("разбор сценария открытый из английского окна — английский", p2.evaluate("window.TI_LANG") == "en", p2.url)
        p2.goto(U + "?win=0")
        p2.wait_for_timeout(2000)
        ph = p2.evaluate("document.getElementById('inp') ? document.getElementById('inp').placeholder : ''")
        check("русское окно возвращает русский чат", not p2.evaluate("window.TI_LANG || ''") and ph == "Спросите что-нибудь", [p2.url, ph])
        c2.close()
        br.close()

print(f"\n{len(PROB)} провалов")
os._exit(0)
