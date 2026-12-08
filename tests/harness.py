"""Офлайн-прогон bot.py: фейковые Ollama/ComfyUI, Telegram — заглушка. Нажимает все кнопки, которые бот показывает.
Запуск: python3 harness.py <папка с копией бота>"""
import json, os, re, sys, threading, time, traceback

D = sys.argv[1]
sys.path.insert(0, D)
os.chdir(D)
import fakes
fakes.start()
import bot as B

OWNER, GUEST, STRANGER = 1001, 2002, 3003
SENT, ERR, LOGS = [], [], []
MID = [100]
LOCK = threading.Lock()


def fake_open(path, data=None, headers=None, timeout=70):
    if path.startswith("file/"):
        return fakes.PNG
    method = path.split("/")[-1]
    params = {}
    if data and (headers or {}).get("Content-Type", "").startswith("application/json"):
        params = json.loads(data)
    elif data:
        params = {"_multipart": len(data)}
        m = re.search(rb'name="chat_id"\r\n\r\n(-?\d+)', data)
        if m:
            params["chat_id"] = int(m.group(1))
        m = re.search(rb'name="reply_markup"\r\n\r\n(\{.*?\})\r\n--', data, re.S)
        if m:
            params["reply_markup"] = m.group(1).decode()
    with LOCK:
        SENT.append((method, params))
        MID[0] += 1
        mid = MID[0]
    if method == "getFile":
        res = {"file_id": params.get("file_id"), "file_path": "photos/x.jpg", "file_size": 2000}
    elif method in ("getMe",):
        res = {"username": "testbot", "first_name": "Тиберий"}
    elif method == "getUpdates":
        res = []
    elif method.startswith("send") or method.startswith("edit"):
        res = {"message_id": mid, "chat": {"id": params.get("chat_id")}, "date": int(time.time())}
    else:
        res = True
    return json.dumps({"ok": True, "result": res}).encode()


def fake_log(*a):
    s = " ".join(str(x) for x in a)
    LOGS.append(s)
    if "Traceback" in s or s.startswith("ERROR"):
        ERR.append(s)


B.tg_open = fake_open
B.log = fake_log
B.web_search = lambda q, pages=2: "1. Пример — https://example.com\nПример текста про " + q
B._launch = lambda *a, **k: False
B.BOT_USER = "testbot"
open(B.OWNER_FILE, "w").write(str(OWNER))
json.dump({str(GUEST): {"name": "Гость", "perms": {"chat": True}}}, open(os.path.join(D, "users.json"), "w"), ensure_ascii=False)
B.USERS = None
try:
    B.load_users()
except Exception:
    pass


def wait_idle(t=60):
    end = time.time() + t
    time.sleep(0.05)
    while time.time() < end:
        if B.ACTIVE[0] == 0:
            return True
        time.sleep(0.05)
    return False


def kb_of(params):
    rm = params.get("reply_markup")
    if isinstance(rm, str):
        try:
            rm = json.loads(rm)
        except Exception:
            return [], []
    rm = rm or {}
    cbs = [b.get("callback_data") for row in rm.get("inline_keyboard", []) for b in row if b.get("callback_data")]
    txt = [b.get("text") for row in rm.get("keyboard", []) for b in row if b.get("text")]
    return cbs, txt


SEEN_MSG = {}
UPD = [1]


def msg(uid, text=None, chat=None, **extra):
    UPD[0] += 1
    m = {"message_id": UPD[0], "from": {"id": uid, "first_name": "Т"}, "chat": {"id": chat or uid, "type": "private"}, "date": int(time.time())}
    if text is not None:
        m["text"] = text
    m.update(extra)
    return m


def run(label, fn, arg):
    n0, e0 = len(SENT), len(ERR)
    try:
        fn(arg)
    except SystemExit:
        ERR.append(f"{label}: SystemExit")
    except Exception:
        ERR.append(f"{label}: {traceback.format_exc()}")
    if not wait_idle():
        ERR.append(f"{label}: висит > 60 с")
    new = SENT[n0:]
    for e in ERR[e0:]:
        ERR[ERR.index(e)] = f"[{label}] " + e
    errs = [p.get("text", "") for m, p in new if m == "sendMessage" and str(p.get("text", "")).startswith("Ошибка")]
    for t in errs:
        ERR.append(f"[{label}] бот написал: {t}")
    return new


SKIP = re.compile(r"^(upd|supd|reboot|restart|update|rollback|ms|msdeep)")  # обновления/перезапуск/Мастерская (долгие, сеть)


def explore(uid, starts, max_press=400):
    cbs, texts, last_mid = [], set(), {}
    for t in starts:
        for m, p in run(f"{uid} текст {t!r}", B.handle, msg(uid, t)):
            c, tx = kb_of(p)
            cbs += [(x, p.get("chat_id"), p.get("message_id")) for x in c]
            texts.update(tx)
    for t in sorted(texts):
        for m, p in run(f"{uid} кнопка-меню {t!r}", B.handle, msg(uid, t)):
            c, _ = kb_of(p)
            cbs += [(x, p.get("chat_id"), None) for x in c]
    pressed = set()
    i = 0
    while i < len(cbs) and len(pressed) < max_press:
        data, chat, _ = cbs[i]
        i += 1
        if data in pressed or SKIP.match(data):
            continue
        pressed.add(data)
        q = {"id": f"q{i}", "from": {"id": uid}, "data": data,
             "message": {"message_id": 555, "chat": {"id": chat or uid, "type": "private"}, "text": "x", "date": int(time.time())}}
        for m, p in run(f"{uid} нажал {data!r}", B.handle_button, q):
            c, _ = kb_of(p)
            cbs += [(x, p.get("chat_id"), None) for x in c]
    return pressed, texts


if __name__ == "__main__":
    t0 = time.time()
    starts = ["/start", "/help", "привет, как дела?", "нарисуй кота в шлеме космонавта", "/new", "что такое анаморфот?", "",
              "/chats", "/settings", "/kb", "/users", "/health"]
    p1, tx1 = explore(OWNER, starts)
    print("нажатые:", sorted(p1))
    print(f"владелец: меню {len(tx1)}, нажал {len(p1)} кнопок")
    B.STATE["game"] = False
    # фото, документ, голос
    run("фото", B.handle, msg(OWNER, None, photo=[{"file_id": "ph1", "width": 64, "height": 64, "file_size": 2000}], caption="сделай в стиле акварели"))
    run("фото без подписи", B.handle, msg(OWNER, None, photo=[{"file_id": "ph2", "width": 64, "height": 64, "file_size": 2000}]))
    run("документ", B.handle, msg(OWNER, None, document={"file_id": "d1", "file_name": "сценарий.txt", "mime_type": "text/plain", "file_size": 100}))
    run("голос", B.handle, msg(OWNER, None, voice={"file_id": "v1", "duration": 2, "mime_type": "audio/ogg", "file_size": 1000}))
    run("стикер", B.handle, msg(OWNER, None, sticker={"file_id": "s1"}))
    run("группа без упоминания", B.handle, msg(OWNER, "просто болтаем", chat=-100500, **{}) | {"chat": {"id": -100500, "type": "supergroup"}})
    run("группа с упоминанием", B.handle, msg(OWNER, "@testbot привет", chat=-100500) | {"chat": {"id": -100500, "type": "supergroup"}})
    B.STATE["game"] = False
    json.dump({str(GUEST): {"name": "Гость", "perms": {"chat": True}}}, open(os.path.join(D, "users.json"), "w"), ensure_ascii=False)
    n0 = len(SENT)
    p2, tx2 = explore(GUEST, ["/start", "привет", "нарисуй собаку"])
    print("гостю:", [(m, str(p.get("text", ""))[:70]) for m, p in SENT[n0:]][:8])
    print(f"гость: меню {len(tx2)}, нажал {len(p2)} кнопок")
    n0 = len(SENT)
    p3, _ = explore(STRANGER, ["/start", "привет"])
    leaked = [(m, p.get("text", "")[:80]) for m, p in SENT[n0:] if m == "sendMessage"]
    print("чужой получил:", leaked[:5])
    print("comfy /prompt:", sum(1 for c in fakes.CALLS if c[0] == "comfy" and c[1].startswith("/prompt")),
          "| sendPhoto:", sum(1 for m, p in SENT if m in ("sendPhoto", "sendDocument", "sendMediaGroup")),
          "| ollama chat:", sum(1 for c in fakes.CALLS if c[0] == "ollama" and c[1].startswith("/api/chat")))
    texts = [str(p.get("text", ""))[:90] for m, p in SENT if m in ("sendMessage", "editMessageText")]
    print("\n".join("  " + t.replace("\n", " / ") for t in texts if any(w in t for w in ("Ошибка", "не смог", "не удалось", "⚠️", "❌"))))
    for m, p in SENT:
        if "Самопроверка" in str(p.get("text", "")):
            print(p["text"]); break
    PETR = sorted({str(p.get("text", ""))[:120].replace("\n", " / ") for m, p in SENT if re.search(r"\u041f[\u0451\u0435]\u0442\u0440|\u041f\u0435\u0442\u044e", str(p.get("text", "")))})
    print("упоминания автора:", len(PETR)); print("\n".join("  " + t for t in PETR[:30]))
    print(f"\n{len(ERR)} проблем за {time.time() - t0:.0f} с")
    for e in ERR:
        print("-" * 60)
        print(e[-1500:])
    os._exit(0)
