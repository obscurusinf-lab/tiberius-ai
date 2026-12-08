# -*- coding: utf-8 -*-
"""
Приложение Тиберия (PWA) — вторая «дверь» к тому же боту, без Telegram.

Телефон → https://<сервер>/tiberius-app/ → relay на сервере игры → этот модуль забирает запросы long-poll'ом
с /tiberius-app-tunnel (как tunnel.py, только внутри бота) и отвечает.

Чат приложения — это chat_id вида "app:<uid>" (uid — тот же Telegram id, что у человека в боте, права те же).
bot.py перехватывает tg()/tg_photo()/tg_file() для таких чатов и зовёт сюда: сообщения превращаются в события,
которые приложение забирает через GET api/events (long-poll).

Вход: главный — «постучаться»: человек пишет имя, администратор пускает кнопкой в Telegram, в программе Tiberius
или в своём чате приложения, и устройство получает токен само (knocks.json). Запасной — логин + пароль
(выдаёт хозяин в «👥 Доступ» / «⚙️ Настройки»). Токен приложение шлёт в заголовке X-Token.
Только стандартная библиотека.
"""
import contextlib, base64, hashlib, hmac, http.client, json, os, re, secrets, threading, time, urllib.parse, uuid

B = None  # модуль бота (bot.py), задаётся в start()
HERE = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(HERE, "web")
USERS = os.path.join(HERE, "app_users.json")
LINK = {"ok": 0.0}  # когда последний раз удалось забрать запросы с сервера (для самопроверки)
EPOCH = str(int(time.time()))  # меняется при перезапуске — приложение понимает, что старые события сервер забыл
LOCK = threading.Lock()        # события и картинки
UL = threading.Lock()          # app_users.json
FEED = {}    # uid -> {"events": [...], "next": int, "cond": Condition}
IMAGES = {}  # id -> (bytes, content-type, uid)
FILES = {}   # "app-file:<id>" -> bytes (присланные фото)
FAILS = {}   # login -> (кол-во, время) — защита от перебора
KNOCKS = os.path.join(HERE, "knocks.json")  # rid -> {uid, name, t, h (sha256 секрета), state: pending|denied}
KL = threading.Lock()
QR = os.path.join(HERE, "qr.json")  # sha256(кода) -> {login, exp}: одноразовый вход по QR со станции
QRL = threading.Lock()
TOKENS_MAX, TOKEN_IDLE = 20, 180 * 86400  # устройств на логин; забыть устройство, если не заходило полгода
KNOCK_IP = {}  # ip -> [время] — не больше 5 стуков в час с адреса
KNOCK_TTL = 48 * 3600
STATIC = {"": "index.html", "index.html": "index.html", "work.html": "work.html", "manifest.json": "manifest.json",
          "icon-192.png": "icon-192.png", "icon-512.png": "icon-512.png", "apple-touch-icon.png": "apple-touch-icon.png",
          "onest-cyr.woff2": "onest-cyr.woff2", "onest-lat.woff2": "onest-lat.woff2",  # шрифт свой: без Google и без интернета
          "i18n.js": "i18n.js"}  # английская версия: переводчик страницы + словарь web/i18n-en.json
CTYPE = {".html": "text/html; charset=utf-8", ".json": "application/manifest+json", ".png": "image/png", ".woff2": "font/woff2",
         ".js": "application/javascript; charset=utf-8"}


def _cookie(headers, name):
    m = re.search(r"(?:^|;\s*)" + re.escape(name) + r"=(\w*)", headers.get("cookie", ""))
    return m.group(1) if m else ""


def window_lang(q, headers):
    """en — английский попросило окно программы (?win=1 или кука wlang). ?win=0 — окно по-русски, куку не смотреть.
    Пусто — как раньше: /lang человека. В lang.json это не пишется."""
    win = (q.get("win") or [""])[0]
    if win == "0":
        return ""
    if win == "1":
        return "en"
    v = getattr(B, "norm_lang", lambda x: "")(_cookie(headers, "wlang"))
    return "en" if v == "en" else ""


def page_lang(q, headers):
    """язык страницы: ?lang= (после выбора /lang) → язык окна программы → кука tlang → LANG из .env.
    Русский без этих сигналов — страница байт в байт как была."""
    v = (q.get("lang") or [""])[0] or window_lang(q, headers) or _cookie(headers, "tlang")
    return getattr(B, "norm_lang", lambda x: "")(v) or getattr(B, "LANG", "ru")


def log(*a):
    B.log("[app]", *a)


# ---------- учётки ----------
# ---------- общие файлы: замок между процессами + атомарная запись ----------
# Такой же блок лежит в bot.py (здесь он нужен, потому что командная строка app.py работает без bot.py) — правьте оба одинаково.
# bot.py и app.py — разные процессы, поэтому замок — файл «<имя>.lock» (fcntl на Linux/macOS, msvcrt на Windows), а не threading.Lock.
import contextlib
try:
    import fcntl as _fcntl
except ImportError:  # Windows
    _fcntl = None
try:
    import msvcrt as _msvcrt
except ImportError:
    _msvcrt = None
_FLOCK_T, _FLOCK_G = {}, threading.Lock()


class StoreError(Exception):
    """файл не прочитался (антивирус, обрыв записи) — менять и сохранять его сейчас нельзя, иначе затрём список"""


@contextlib.contextmanager
def file_lock(path, timeout=20):
    """замок на файл между потоками и процессами; внутри одного потока вложенный вход безопасен"""
    with _FLOCK_G:
        ent = _FLOCK_T.setdefault(path, [threading.RLock(), 0])
    if not ent[0].acquire(timeout=timeout):
        raise StoreError(f"замок {os.path.basename(path)} занят дольше {timeout} с")
    try:
        ent[1] += 1
        fh = None
        if ent[1] == 1:
            fh = open(path + ".lock", "a+b")
            end = time.time() + timeout
            while True:
                try:
                    if _fcntl:
                        _fcntl.flock(fh.fileno(), _fcntl.LOCK_EX | _fcntl.LOCK_NB)
                    elif _msvcrt:
                        fh.seek(0)
                        _msvcrt.locking(fh.fileno(), _msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.time() > end:
                        fh.close()
                        raise StoreError(f"замок {os.path.basename(path)} (другой процесс) занят дольше {timeout} с")
                    time.sleep(0.02)
        try:
            yield
        finally:
            if fh is not None:
                try:
                    if _fcntl:
                        _fcntl.flock(fh.fileno(), _fcntl.LOCK_UN)
                    elif _msvcrt:
                        fh.seek(0)
                        _msvcrt.locking(fh.fileno(), _msvcrt.LK_UNLCK, 1)
                finally:
                    fh.close()
    finally:
        ent[1] -= 1
        ent[0].release()


def atomic_write(path, text):
    """записать файл целиком: свой временный файл у каждого писателя, затем os.replace (читатель видит старое или новое целиком)"""
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass
        for i in range(10):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:  # Windows: файл в этот миг читают
                if i == 9:
                    raise
                time.sleep(0.05 * (i + 1))
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def read_text_retry(path, tries=5):
    """прочитать файл; FileNotFoundError — как есть, остальное — несколько попыток, потом StoreError"""
    err = None
    for i in range(tries):
        try:
            with open(path, encoding="utf-8") as f:
                return f.read()
        except FileNotFoundError:
            raise
        except OSError as e:
            err = e
            time.sleep(0.05 * (i + 1))
    raise StoreError(f"{os.path.basename(path)}: {err!r}")


def read_json_strict(path, tries=4):
    """JSON-файл → объект; нет файла → FileNotFoundError; не читается или не JSON → StoreError (а не пустой словарь)"""
    err = None
    for i in range(tries):
        txt = read_text_retry(path)
        try:
            return json.loads(txt)
        except ValueError as e:
            err = e
            time.sleep(0.05 * (i + 1))
    raise StoreError(f"{os.path.basename(path)}: не JSON ({err})")


_GOOD = {}


def _users_read():
    d = read_json_strict(USERS) if os.path.exists(USERS) else {}
    if not isinstance(d, dict):
        raise StoreError("app_users.json: ожидался объект")
    return d


def load_users():
    """только чтение. Не прочитался → в журнал и последний удачный список (пустым его никто потом не перезапишет)"""
    try:
        d = _users_read()
        _GOOD["users"] = d
        return d
    except Exception as e:
        try:
            log("ERROR app_users.json не прочитался — беру прошлый список, ничего не сохраняю:", repr(e)[:200])
        except Exception:
            pass
        return json.loads(json.dumps(_GOOD.get("users", {})))


def save_users(d):
    """записать весь файл (замок + атомарно). Менять учётки — через users_tx()"""
    with file_lock(USERS):
        atomic_write(USERS, json.dumps(d, ensure_ascii=False, indent=1))
    _GOOD["users"] = json.loads(json.dumps(d))


@contextlib.contextmanager
def users_tx():
    """with UL, users_tx() as us: … — прочитать, поменять, записать под одним замком (потоки и процессы: bot.py, CLI).
    Файл не прочитался → StoreError, ничего не записано. Исключение внутри → не записываем. Не менялось → не пишем."""
    with file_lock(USERS):
        d = _users_read()
        before = json.dumps(d, sort_keys=True)
        yield d
        if json.dumps(d, sort_keys=True) != before:
            atomic_write(USERS, json.dumps(d, ensure_ascii=False, indent=1))
        _GOOD["users"] = json.loads(json.dumps(d))


TR = dict(zip("абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
              ["a", "b", "v", "g", "d", "e", "e", "zh", "z", "i", "y", "k", "l", "m", "n", "o", "p", "r", "s", "t", "u", "f",
               "h", "ts", "ch", "sh", "sch", "", "y", "", "e", "yu", "ya"]))


def slug(name):
    s = "".join(TR.get(ch, ch) for ch in (name or "").lower())
    s = re.sub(r"[^a-z0-9]+", "", s)[:16]
    return s


def pw_hash(pw, salt):
    return hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 120_000).hex()


def issue_password(uid, name):
    """Создать/сбросить вход для uid → (логин, пароль). Старые входы (токены) сбрасываются."""
    with UL, users_tx() as us:
        login = next((k for k, v in us.items() if v.get("uid") == uid), None)
        if not login:
            base = slug(name) or f"user{str(uid)[-4:]}"
            login, n = base, 2
            while login in us:
                login, n = f"{base}{n}", n + 1
        pw = "-".join("".join(secrets.choice("abcdefghkmnpqrstuvwxyz23456789") for _ in range(4)) for _ in range(3))
        salt = secrets.token_hex(16)
        us[login] = {"uid": uid, "name": name or login, "salt": salt, "hash": pw_hash(pw, salt), "tokens": {}}
    log("выдан вход", login, uid)
    return login, pw


def revoke(uid):
    with UL, users_tx() as us:
        for k in [k for k, v in us.items() if v.get("uid") == uid]:
            us.pop(k)


def login_of(uid):
    return next((k for k, v in load_users().items() if v.get("uid") == uid), None)


def check_token(tok):
    if not tok:
        return None
    th = hashlib.sha256(tok.encode()).hexdigest()
    for login, v in load_users().items():
        t = v.get("tokens", {}).get(th)
        if t is not None:
            if time.time() - t > 6 * 3600:  # отметить, что устройство живо (не чаще раза в 6 часов)
                with UL, users_tx() as us:
                    if th in us.get(login, {}).get("tokens", {}):
                        us[login]["tokens"][th] = int(time.time())
            return v
    return None


IP_FAILS = {}  # адрес → [времена неудачных входов]: перебор паролей из интернета (сервер студии)


def new_token(us, login):
    """выдать токен устройству (us — загруженные app_users, сохраняет вызывающий)"""
    tok = secrets.token_urlsafe(32)
    u, now = us[login], int(time.time())
    u.setdefault("tokens", {})[hashlib.sha256(tok.encode()).hexdigest()] = now
    live = [kv for kv in u["tokens"].items() if now - kv[1] < TOKEN_IDLE]  # время — последний заход устройства
    u["tokens"] = dict(sorted(live, key=lambda kv: -kv[1])[:TOKENS_MAX])
    return tok


def qr_code(login, ttl=180):
    """одноразовый код входа для QR на станции (вызывается из CLI на этом же компьютере)"""
    if login not in load_users():
        raise SystemExit("нет такого логина")
    code = secrets.token_urlsafe(18)
    with QRL:
        try:
            d = json.load(open(QR, encoding="utf-8"))
        except Exception:
            d = {}
        now = time.time()
        d = {k: v for k, v in d.items() if v.get("exp", 0) > now}
        d[hashlib.sha256(code.encode()).hexdigest()] = {"login": login, "exp": now + ttl}
        tmp = QR + ".tmp"
        json.dump(d, open(tmp, "w", encoding="utf-8"), indent=1)
        os.replace(tmp, QR)
    return code


def api_qr(body, ip=""):
    """телефон пришёл по QR со станции: код одноразовый, живёт 3 минуты"""
    recent = [x for x in IP_FAILS.get(ip, []) if time.time() - x < 900]
    if ip and len(recent) >= 20:
        return 429, {"error": "Слишком много неудачных входов с этого адреса. Попробуйте через 15 минут."}
    h = hashlib.sha256(str(body.get("code") or "").encode()).hexdigest()
    with QRL:
        try:
            d = json.load(open(QR, encoding="utf-8"))
        except Exception:
            d = {}
        q = d.pop(h, None)
        if q is not None:
            tmp = QR + ".tmp"
            json.dump(d, open(tmp, "w", encoding="utf-8"), indent=1)
            os.replace(tmp, QR)
    if not q or q.get("exp", 0) < time.time():
        if ip:
            IP_FAILS[ip] = recent + [time.time()]
        return 401, {"error": "QR-код устарел или уже использован — покажите новый на станции."}
    with UL, users_tx() as us:
        if q["login"] not in us:
            return 401, {"error": "Этого входа больше нет."}
        tok = new_token(us, q["login"])
        name = us[q["login"]]["name"]
    log("вход по QR", q["login"])
    return 200, {"token": tok, "name": name}


def knocks_load():
    try:
        d = json.load(open(KNOCKS, encoding="utf-8"))
    except Exception:
        return {}
    now = time.time()
    return {k: v for k, v in d.items() if now - v.get("t", 0) < KNOCK_TTL}


def knocks_save(d):
    tmp = KNOCKS + ".tmp"
    json.dump(d, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    os.replace(tmp, KNOCKS)


def api_knock(body, ip=""):
    """новое устройство просит доступ: имя → администратору уходит «🚪 Стучится», устройство ждёт ответа"""
    name = re.sub(r"\s+", " ", str(body.get("name") or "")).strip()[:40]
    if not name:
        return 400, {"error": "Напишите, как вас зовут — администратор увидит это имя."}
    now = time.time()
    recent = [t for t in KNOCK_IP.get(ip, []) if now - t < 3600]
    if len(recent) >= 5:
        return 429, {"error": "Слишком много запросов с этого адреса. Попробуйте через час."}
    with KL:
        d = knocks_load()
        if sum(1 for v in d.values() if v.get("state") == "pending") >= 30:
            return 429, {"error": "Слишком много запросов ждут ответа. Напишите администратору."}
        with UL:
            used = [v.get("uid") for v in load_users().values()] + [v.get("uid") for v in d.values()]
        uid = max([10 ** 12 + 500_000] + [x for x in used if isinstance(x, int)]) + 1  # свой номер, как у входа по паролю
        rid, sec = secrets.token_urlsafe(9), secrets.token_urlsafe(24)
        d[rid] = {"uid": uid, "name": name, "t": now, "h": hashlib.sha256(sec.encode()).hexdigest(), "state": "pending"}
        knocks_save(d)
    KNOCK_IP[ip] = recent + [now]
    if len(KNOCK_IP) > 5000:
        KNOCK_IP.clear()
    log("стучится", name, uid)
    try:
        B.app_knock(uid, name)
    except Exception:
        B.log("ERROR app knock", B.traceback.format_exc())
    return 200, {"rid": rid, "secret": sec}


def api_knock_status(body):
    """устройство спрашивает «пустили?»: пустили → создаю вход и отдаю токен (один раз)"""
    rid, sec = str(body.get("rid") or ""), str(body.get("secret") or "")
    with KL:
        d = knocks_load()
        k = d.get(rid)
        if not k or not hmac.compare_digest(hashlib.sha256(sec.encode()).hexdigest(), k.get("h", "")):
            return 404, {"error": "Запрос не найден или устарел — постучитесь заново."}
        if k.get("state") == "denied":
            d.pop(rid)
            knocks_save(d)
            return 200, {"state": "denied"}
        if B.perms_of(k["uid"]) is None:
            return 200, {"state": "pending"}
        issue_password(k["uid"], k["name"])  # учётка (пароль никому не показываем — вход по токену этого устройства)
        with UL, users_tx() as us:
            login = next(l for l, v in us.items() if v.get("uid") == k["uid"])
            tok = new_token(us, login)
        d.pop(rid)
        knocks_save(d)
    log("впущен по стуку", k["name"], k["uid"])
    return 200, {"state": "ok", "token": tok, "name": k["name"]}


def knock_deny(uid):
    """администратор нажал «Нет» — устройство узнает об этом при следующем вопросе"""
    with KL:
        d = knocks_load()
        for v in d.values():
            if v.get("uid") == uid:
                v["state"] = "denied"
        knocks_save(d)


def knocks_pending():
    return {v["uid"]: v["name"] for v in knocks_load().values() if v.get("state") == "pending"}


def api_login(body, ip=""):
    login = (body.get("login") or "").strip().lower()
    pw = (body.get("password") or "").strip()
    n, t = FAILS.get(login, (0, 0))
    if n >= 5 and time.time() - t < 300:
        return 429, {"error": "Слишком много попыток. Подожди 5 минут."}
    recent = [x for x in IP_FAILS.get(ip, []) if time.time() - x < 900]
    if ip and len(recent) >= 20:
        return 429, {"error": "Слишком много неудачных входов с этого адреса. Попробуйте через 15 минут."}
    with UL, users_tx() as us:
        u = us.get(login)
        if not u or not hmac.compare_digest(pw_hash(pw, u["salt"]), u["hash"]):
            FAILS[login] = (n + 1, time.time())
            if ip:
                IP_FAILS[ip] = recent + [time.time()]
                if len(IP_FAILS) > 5000:
                    IP_FAILS.clear()
            u = None
        else:
            FAILS.pop(login, None)
            tok = new_token(us, login)
    if u is None:
        time.sleep(1)  # притормозить перебор — уже без блокировки, чтобы не задерживать чужие входы
        return 401, {"error": "Неверный логин или пароль."}
    log("вход", login)
    return 200, {"token": tok, "name": u["name"]}


# ---------- события ----------
def feed(uid):
    with LOCK:
        f = FEED.get(uid)
        if not f:
            f = FEED[uid] = {"events": [], "next": 1, "cond": threading.Condition(LOCK)}
        return f


def push(uid, ev):
    f = feed(uid)
    with LOCK:
        ev["id"] = f["next"]
        f["next"] += 1
        ev["t"] = int(time.time())
        f["events"].append(ev)
        f["events"] = f["events"][-300:]
        f["cond"].notify_all()
    return ev["id"]


def kb_rows(kb):
    """inline-клавиатура Telegram → [[{text, data}]]"""
    if not kb or "inline_keyboard" not in kb:
        return None
    return [[{"text": b["text"], "data": b.get("callback_data") or ("url:" + b["url"] if str(b.get("url", "")).startswith("https://") else "")}
             for b in row] for row in kb["inline_keyboard"]]


def uid_of(chat):
    return int(str(chat).split(":", 1)[1])


def answer_perf(uid, text):
    """строка «Qwen4 · 72 ток/с» под ответом бота в веб-чате — только хозяину, только у итогового ответа модели.
    Скорость записана stats.record() в этом же потоке (один чат — один поток) прямо перед итоговым сообщением;
    промежуточные куски потока кончаются на «▍» — под ними не показываю и запись не забираю. В Telegram не попадает:
    туда сообщения идут мимо app.py. → {"model", "engine", "gen_tps"} или None"""
    st = getattr(B, "STATS", None)
    text = text or ""
    if not st or not hasattr(st, "take_pending") or text.rstrip().endswith("▍") or not text.strip():
        return None
    if not B.is_admin(uid):
        return None
    r = st.take_pending()
    if not r or not r.get("gen_tps"):
        return None
    return {"model": st.brain_label(r.get("model"), r.get("engine")), "engine": r.get("engine"), "gen_tps": r.get("gen_tps")}


def tg(method, params):
    """Перехват вызовов Telegram для чатов app:<uid>"""
    chat = params.get("chat_id")
    if method == "answerCallbackQuery" or not chat:
        return {"ok": True, "result": True}
    uid = uid_of(chat)
    kb = params.get("reply_markup")
    if method == "sendMessage":
        if kb and "keyboard" in kb:
            push(uid, {"type": "menu", "rows": [[b["text"] for b in row] for row in kb["keyboard"]]})
        ev = {"type": "msg", "text": params.get("text", ""), "kb": kb_rows(kb)}
        perf = answer_perf(uid, params.get("text", ""))
        if perf:
            ev["perf"] = perf
        mid = push(uid, ev)
        return {"ok": True, "result": {"message_id": mid}}
    if method == "editMessageText":
        ev = {"type": "edit", "mid": params.get("message_id"), "text": params.get("text", ""), "kb": kb_rows(kb)}
        perf = answer_perf(uid, params.get("text", ""))
        if perf:
            ev["perf"] = perf
        push(uid, ev)
        return {"ok": True, "result": True}
    if method == "sendChatAction":
        push(uid, {"type": "typing", "what": params.get("action")})
        return {"ok": True, "result": True}
    if method == "deleteMessage":
        push(uid, {"type": "delete", "mid": params.get("message_id")})
        return {"ok": True, "result": True}
    return {"ok": True, "result": True}


def photo(chat, png, caption, as_file=False, kb=None):
    uid = uid_of(chat)
    iid = secrets.token_urlsafe(9)
    data, ct = (png, "image/png") if as_file else (B.to_jpeg(png, 90), "image/jpeg")
    with LOCK:
        IMAGES[iid] = (data, ct, uid)
        while len(IMAGES) > 60:  # держим последние ~60 картинок (≈100 МБ)
            IMAGES.pop(next(iter(IMAGES)))
    mid = push(uid, {"type": "file" if as_file else "photo", "img": iid, "caption": caption, "kb": kb_rows(kb)})
    return {"ok": True, "result": {"message_id": mid}}


def document(chat, data, fname, caption=""):
    """Файл (страница мастерской) — скачать: тип octet-stream, чтобы чужой HTML не открылся рядом с приложением"""
    uid = uid_of(chat)
    iid = secrets.token_urlsafe(9)
    with LOCK:
        IMAGES[iid] = (data, "application/octet-stream", uid)
        while len(IMAGES) > 60:
            IMAGES.pop(next(iter(IMAGES)))
    mid = push(uid, {"type": "file", "img": iid, "caption": fname + (" — " + caption if caption else "")})
    return {"ok": True, "result": {"message_id": mid}}


def voice(chat, data):
    uid = uid_of(chat)
    iid = secrets.token_urlsafe(9)
    with LOCK:
        IMAGES[iid] = (data, "audio/mp4", uid)
        while len(IMAGES) > 60:
            IMAGES.pop(next(iter(IMAGES)))
    mid = push(uid, {"type": "voice", "audio": iid})
    return {"ok": True, "result": {"message_id": mid}}


def talk(chat, data, last, err=None):
    """голосовой режим: кусок озвученного ответа (wav) — чат сыграет его сразу, без пузыря в переписке"""
    uid = uid_of(chat)
    ev = {"type": "talk", "last": bool(last)}
    if data:
        iid = secrets.token_urlsafe(9)
        with LOCK:
            IMAGES[iid] = (data, "audio/wav", uid)
            while len(IMAGES) > 60:
                IMAGES.pop(next(iter(IMAGES)))
        ev["audio"] = iid
    if err:
        ev["error"] = err
    push(uid, ev)
    return {"ok": True}


def file_bytes(file_id):
    return FILES[file_id]


# ---------- запросы приложения ----------
JOBQ = []
JOBC = threading.Condition()


def run_bot(fn, arg, uid):
    """В очередь чата app:<uid> — по порядку внутри чата, параллельно с другими (видеокарта — по очереди).
    Английское окно (CUR.win_req на этом запросе) просит английский ответ только у встроенного чата."""
    win = getattr(B.CUR, "win_req", "") if hasattr(B, "CUR") else ""
    if win != "en":
        win = ""

    def go(a, _fn=fn, _win=win):
        try:
            if hasattr(B, "CUR"):
                B.CUR.win_lang = _win
            return _fn(a)
        finally:
            if hasattr(B, "CUR"):
                B.CUR.win_lang = ""

    B.submit(f"app:{uid}", go, arg)


def fake_from(u):
    return {"id": u["uid"], "first_name": u["name"]}


def api(method, path, q, headers, body):
    if path == "api/login" and method == "POST":
        fwd = {k.lower(): v for k, v in headers.items()}.get("x-forwarded-for", "")
        return api_login(body, fwd.split(",")[0].strip())
    if path == "api/knock" and method == "POST":  # без входа: «постучаться»
        fwd = {k.lower(): v for k, v in headers.items()}.get("x-forwarded-for", "")
        return api_knock(body, fwd.split(",")[0].strip())
    if path == "api/knock/status" and method == "POST":
        return api_knock_status(body)
    if path == "api/qr" and method == "POST":  # вход по QR со станции
        fwd = {k.lower(): v for k, v in headers.items()}.get("x-forwarded-for", "")
        return api_qr(body, fwd.split(",")[0].strip())
    if path == "api/hello":  # без входа: менеджер Tiberius ищет серверы в сети студии
        now = time.time()
        return 200, {"tiberius": True, "name": B.NAME, "version": getattr(B, "CODE_VERSION", ""),
                     "telegram": {"on": bool(getattr(B, "TG_ON", False)), "user": getattr(B, "BOT_USER", ""),
                                  "ok": now - getattr(B, "TG_OK", {}).get("at", 0) < 120},
                     "tunnel": {"on": bool(B.ENV.get("APP_TUNNEL") or B.ENV.get("TUNNEL_SERVER")), "ok": now - LINK["ok"] < 120}}
    u = check_token(headers.get("x-token") or q.get("t", [""])[0])
    if not u:
        return 401, {"error": "Нужно войти заново."}
    uid = u["uid"]
    if B.perms_of(uid) is None:
        return 403, {"error": "Доступ к Тиберию закрыт."}
    chat = f"app:{uid}"
    if hasattr(B, "CUR"):
        B.CUR.win_req = window_lang(q, headers)  # язык окна — только этот запрос; /lang в Telegram не трогаем
    if path == "api/me":
        kb = B.main_kb(uid)
        _p = B.perms_of(uid) or {}
        return 200, {"name": u["name"], "bot": B.NAME, "epoch": EPOCH, "owner": B.is_admin(uid),
                     "work": bool((B.is_admin(uid) or _p.get("kb")) and B.module_on("scenes")),  # окно разбора сценария (work.html)
                     "talk": getattr(B, "TALK_UI", False),
                     "room": bool(B.is_admin(uid) and getattr(B, "ISSUE_TOKEN", "")),
                     "stats": bool(B.is_admin(uid) and hasattr(B, "stats_data")),  # экран «Приборы» — только хозяину  # комната ИИ (issue #3) — только у автора  # шар разговора спрятан: на 12 ГБ живого разговора не выходит (1.4.57)
                     "menu": [[b["text"] for b in row] for row in kb["keyboard"]],
                     "lang": window_lang(q, headers) or (B.lang_of(chat) if hasattr(B, "lang_of") else "ru")}  # /lang человека; окно программы (wlang) — только встроенный чат
    if path in ("api/scene", "api/scene/tag"):  # панель сцены: одна на все кнопки «Сцена N», листание, проверка меток
        p = B.perms_of(uid) or {}
        if not (B.is_admin(uid) or p.get("kb")):
            return 403, {"error": "Нет доступа к базе."}
        if not B.module_on("scenes"):
            return 403, {"error": "Разбор сцен на этой установке выключен."}
        B.CUR.kbs = B.kb_scope(uid, p)  # песочница гостя — и в этом потоке
        B.CUR.owner_ok = B.is_admin(uid)  # приложение — личное: хозяину видны и закрытые документы
        try:
            if path == "api/scene":
                d = B.scene_data(str(q.get("id", [""])[0])[:12])
                return (200, d) if d else (404, {"error": "Сцена не найдена — спроси её заново."})
            j = body or {}
            ok = B.scene_tag_verdict(str(j.get("id", ""))[:12], int(j.get("tag", 0)), bool(j.get("ok")))
            return (200, {"ok": True}) if ok else (404, {"error": "Метка не найдена."})
        finally:
            B.CUR.kbs, B.CUR.owner_ok = [], False
    if path.startswith("api/work/"):  # окно сверки (work.html): проекты, сцены, метки двух моделей, правка человеком
        p = B.perms_of(uid) or {}
        if not (B.is_admin(uid) or p.get("kb")):
            return 403, {"error": "Нет доступа к базе."}
        if not B.module_on("scenes"):
            return 403, {"error": "Разбор сцен на этой установке выключен."}
        B.CUR.kbs = B.kb_scope(uid, p)
        B.CUR.owner_ok = B.is_admin(uid)
        try:
            return work_api(path[9:], q, body or {})
        finally:
            B.CUR.kbs, B.CUR.owner_ok = [], False
    if path == "api/fleet":  # схема клиентов — только администратору (у автора; отчёты лежат на сервере)
        if not B.is_admin(uid):
            return 403, {"error": "Только для администратора."}
        try:
            return 200, B.fleet_data()
        except Exception as e:
            return 502, {"error": f"Не достал отчёты с сервера: {e}"}
    if path == "api/stats":  # приборы: скорость ответов, мозг, видеокарта — только хозяин (экран «Приборы»)
        if not B.is_admin(uid) or not hasattr(B, "stats_data"):
            return 403, {"error": "Только для администратора."}
        return 200, B.stats_data()
    if path == "api/room":  # режим комнаты ИИ — только хозяин (2026-12-03)
        if not B.is_admin(uid) or not getattr(B, "ISSUE_TOKEN", ""):
            return 403, {"error": "Комната ИИ не подключена."}
        try:
            if method == "POST":
                t = ((body or {}).get("text") or "").strip()
                if not t:
                    return 400, {"error": "Пустое сообщение."}
                B._issue_api(f"issues/{B.ISSUE_NO}/comments", {"body": t[:6000]})
            return 200, B.room_data()
        except Exception as e:
            return 502, {"error": f"GitHub не ответил: {e}"}
    if path == "api/events":
        after = int(q.get("after", ["0"])[0] or 0)
        f = feed(uid)
        deadline = time.time() + 20
        with LOCK:
            while True:
                evs = [e for e in f["events"] if e["id"] > after]
                if evs or time.time() >= deadline:
                    break
                f["cond"].wait(max(0.1, deadline - time.time()))
        return 200, {"epoch": EPOCH, "events": evs, "ui": ui_ver()}
    if path == "api/chats":  # разговоры, как в Claude/ChatGPT
        st = B.conv_store(chat)
        cur = st["cur"].get("app")
        lst = [{"id": c["id"], "title": c["title"] or "без названия", "updated": c["updated"], "n": len(c["msgs"]),
                "tg": bool(c.get("tg_thread")) or bool(c["msgs"] and c["msgs"][-1].get("via") == "tg")}
               for c in sorted(st["list"], key=lambda c: -c["updated"]) if c["msgs"] or c["id"] == cur]
        return 200, {"cur": cur, "list": lst}
    if path == "api/chats/open" and method == "POST":
        cur = B.conv_open(chat, str(body.get("id", "")))
        if not cur:
            return 404, {"error": "разговора уже нет"}
        return 200, {"id": cur["id"], "title": cur["title"], "msgs": [{"r": m["r"], "t": m["t"]} for m in cur["msgs"][-200:]]}
    if path == "api/chats/new" and method == "POST":
        B.conv_new(chat)
        c = B.chat_of(chat)
        c["history"], c["await"], c["deep"] = [], None, None
        return 200, {"ok": True}
    if path == "api/chats/delete" and method == "POST":
        B.conv_delete(chat, str(body.get("id", "")))
        return 200, {"ok": True}
    if path == "api/send" and method == "POST":
        text = (body.get("text") or "").strip()[:8000]
        if not text:
            return 400, {"error": "пусто"}
        mid = push(uid, {"type": "mine", "text": text})
        sc = re.sub(r"[^0-9a-f]", "", str(body.get("scene") or ""))[:10]
        if sc:  # вопрос из окна «Разбор сценария»: модели — текст открытой сцены (в чате видно только сам вопрос)
            try:
                B.CUR.kbs = B.kb_scope(uid, B.perms_of(uid) or {})
                B.CUR.owner_ok = B.is_admin(uid)
                text = B.scene_context(sc) + text
            except Exception as e:
                B.log("scene_context:", e)
            finally:
                B.CUR.kbs, B.CUR.owner_ok = [], False
        run_bot(B.handle, {"chat": {"id": chat}, "from": fake_from(u), "text": text, "message_id": mid}, uid)
        return 200, {"ok": True, "mid": mid}
    if path == "api/button" and method == "POST":
        run_bot(B.handle_button, {"id": "app-cb", "data": body.get("data", ""), "from": fake_from(u),
                                  "message": {"chat": {"id": chat}, "message_id": body.get("mid")}}, uid)
        return 200, {"ok": True}
    if path == "api/photo" and method == "POST":
        try:
            data = base64.b64decode(body.get("b64", ""))
        except Exception:
            return 400, {"error": "битая картинка"}
        if not data or len(data) > 15_000_000:
            return 400, {"error": "картинка пустая или больше 15 МБ"}
        fid = "app-file:" + secrets.token_urlsafe(9)
        with LOCK:
            FILES[fid] = data
            while len(FILES) > 20:
                FILES.pop(next(iter(FILES)))
            iid = secrets.token_urlsafe(9)
            IMAGES[iid] = (data, "image/jpeg", uid)
        cap = (body.get("caption") or "").strip()[:1000]
        mid = push(uid, {"type": "mine", "text": cap, "img": iid})
        run_bot(B.handle, {"chat": {"id": chat}, "from": fake_from(u), "caption": cap, "message_id": mid,
                           "photo": [{"file_id": fid}]}, uid)
        return 200, {"ok": True, "mid": mid}
    if path == "api/doc" and method == "POST":  # документ в базу знаний (сценарий, вызывные, смета)
        try:
            data = base64.b64decode(body.get("b64", ""))
        except Exception:
            return 400, {"error": "битый файл"}
        name = os.path.basename((body.get("name") or "документ.txt").replace("\\", "/"))[:120]
        if not data or len(data) > 30_000_000:
            return 400, {"error": "файл пустой или больше 30 МБ"}
        fid = "app-file:" + secrets.token_urlsafe(9)
        with LOCK:
            FILES[fid] = data
            while len(FILES) > 20:
                FILES.pop(next(iter(FILES)))
        mid = push(uid, {"type": "mine", "text": "📄 " + name})
        run_bot(B.handle, {"chat": {"id": chat}, "from": fake_from(u), "message_id": mid,
                           "document": {"file_id": fid, "file_name": name, "file_size": len(data), "mime_type": "application/octet-stream"}}, uid)
        return 200, {"ok": True, "mid": mid}
    if path == "api/voice/warm" and method == "POST":  # нажали микрофон: грузить распознавание, пока идёт запись
        if hasattr(B, "whisper_arm"):
            B.whisper_arm()
        return 200, {"ok": True}
    if path == "api/talk/warm" and method == "POST":  # открыли шар: видеокарту — голосу, рисовалку — спать
        if hasattr(B, "talk_warm"):
            B.talk_warm()
        return 200, {"ok": True}
    if path == "api/talk/stop" and method == "POST":  # закрыли шар: недоделанный ответ бросить, не озвучивать
        if hasattr(B, "talk_stop"):
            B.talk_stop(chat)
        return 200, {"ok": True}
    if path == "api/talk/fillers":  # короткие отклики голосом («Так.», «Угу.») — шар играет сразу после фразы
        ids = []
        for data in (B.talk_fillers() if hasattr(B, "talk_fillers") and getattr(B, "lang_of", lambda c: "ru")(chat) != "en" else []):  # отклики — русские
            iid = secrets.token_urlsafe(9)
            with LOCK:
                IMAGES[iid] = (data, "audio/wav", uid)
            ids.append(iid)
        return 200, {"ids": ids}
    if path == "api/talk/state":
        return 200, (B.talk_state() if hasattr(B, "talk_state") else {"ready": True})
    if path == "api/voice" and method == "POST":
        try:
            data = base64.b64decode(body.get("b64", ""))
        except Exception:
            return 400, {"error": "битая запись"}
        if not data or len(data) > 20_000_000:
            return 400, {"error": "запись пустая или слишком длинная"}
        fid = "app-file:" + secrets.token_urlsafe(9)
        with LOCK:
            FILES[fid] = data
            while len(FILES) > 20:
                FILES.pop(next(iter(FILES)))
        mid = push(uid, {"type": "mine", "text": "🎤 голосовое"})
        run_bot(B.handle, {"chat": {"id": chat}, "from": fake_from(u), "message_id": mid, "voice": {"file_id": fid},
                           **({"_talk": True} if body.get("talk") else {})}, uid)
        return 200, {"ok": True, "mid": mid}
    if path.startswith("api/img/"):
        with LOCK:
            it = IMAGES.get(path[8:])
        if not it or it[2] != uid:
            return 404, {"error": "картинки уже нет в памяти (бот перезапускался)"}
        return 200, it[:2]  # (байты, тип)
    return 404, {"error": "нет такого"}


# Страницы мастерской: открываются по ссылке без входа (id длинный и случайный), в песочнице — своё «пустое» происхождение,
# поэтому до токенов приложения и чужого localStorage на этом сервере им не дотянуться; сеть закрыта.
PLAY_CSP = ("sandbox allow-scripts allow-modals allow-popups allow-forms; default-src 'none'; script-src 'unsafe-inline'; "
            "style-src 'unsafe-inline'; img-src data: blob:; media-src data: blob:; font-src data:; connect-src 'none'; "
            "base-uri 'none'; frame-ancestors 'none'")
# в песочнице localStorage бросает ошибку — подменяем памятью, чтобы игры с рекордами не падали (рекорд живёт до перезагрузки)
PLAY_SHIM = ("<script>try{localStorage.length}catch(e){(function(){var m={};var s={getItem:function(k){return k in m?m[k]:null},"
             "setItem:function(k,v){m[k]=String(v)},removeItem:function(k){delete m[k]},clear:function(){m={}},"
             "key:function(i){return Object.keys(m)[i]||null},get length(){return Object.keys(m).length}};"
             "try{Object.defineProperty(window,'localStorage',{value:s,configurable:true})}catch(x){}"
             "try{Object.defineProperty(window,'sessionStorage',{value:s,configurable:true})}catch(x){}})()}</script>")


def play(path):
    m = re.fullmatch(r"play/([A-Za-z0-9_-]{6,24})(?:/(\d{1,4}))?/?", path)
    if not m:
        return None
    data = B.ms_file(m.group(1), int(m.group(2)) if m.group(2) else None)
    if data is None:
        return 404, {"Content-Type": "text/plain; charset=utf-8"}, "Такой страницы нет (или Тиберий перезапускается).".encode()
    page = B.ms_inject(data.decode("utf-8", "replace"), PLAY_SHIM).encode("utf-8")
    return 200, {"Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-cache", "Content-Security-Policy": PLAY_CSP,
                 "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer"}, page


def work_api(op, q, body):
    g = lambda k, d="": str(q.get(k, [d])[0])
    if op == "projects":
        return 200, {"projects": B.work_projects(), "cats": [{"key": k, "name": n} for k, n in B.BD_CATS]}
    if op == "scenes":
        r = B.work_scenes(g("doc")[:12], g("filter", "all"), g("q")[:40])
        return (200, {"scenes": r}) if r is not None else (404, {"error": "Проект не найден."})
    if op == "scene":
        r = B.work_scene(g("id")[:12])
        return (200, r) if r else (404, {"error": "Сцена не найдена."})
    if op == "tag":
        ok = B.work_tag(str(body.get("scene", ""))[:12], int(body.get("tag", 0)), str(body.get("action", "")),
                        body.get("cat"), body.get("val"), body.get("owner"), bool(body.get("everywhere")))
        return (200, {"ok": True}) if ok else (404, {"error": "Метка не найдена или пустое название."})
    if op == "overview":
        r = B.work_overview(g("doc")[:12])
        return (200, r) if r else (404, {"error": "Проект не найден."})
    if op == "track":
        r = B.work_track(g("id")[:12], int(g("tag", "0") or 0))
        return (200, r) if r else (404, {"error": "Метка не найдена."})
    if op == "add":
        ok, r = B.work_tag_add(str(body.get("scene", ""))[:12], str(body.get("cat", "")), body.get("val", ""), body.get("quote", ""), body.get("owner", ""))
        return (200, {"ok": True, "id": r}) if ok else (400, {"error": r})
    if op == "bulk":
        n = B.work_bulk(str(body.get("doc", ""))[:12], str(body.get("action", "")), str(body.get("cat", "")))
        return (200, {"ok": True, "n": n}) if n is not None else (400, {"error": "Не вышло."})
    if op == "queue":
        r = B.work_queue(g("doc")[:12])
        return (200, {"queue": r}) if r is not None else (404, {"error": "Проект не найден."})
    if op == "items":
        return 200, {"items": B.work_items(g("doc")[:12], g("kind", "cat"), g("cat", "props"))}
    if op == "export":
        r = B.work_export(g("doc")[:12], g("cat"), g("fmt", "xlsx"))
        if not r:
            return 404, {"error": "Нечего выгружать (или PDF не собрался)."}
        return 200, {"name": r[1], "b64": base64.b64encode(r[0]).decode()}
    return 404, {"error": "нет такого"}


def ui_ver():
    """версия веб-приложения — время изменения index.html; сменилась (обновление с GitHub) — открытые приложения перезагрузятся"""
    try:
        return str(int(os.path.getmtime(os.path.join(WEB, "index.html"))))
    except OSError:
        return ""


def respond(method, raw_path, headers, body_bytes):
    """→ (status, headers, body bytes)"""
    u = urllib.parse.urlsplit(raw_path)
    path = u.path.lstrip("/")
    q = urllib.parse.parse_qs(u.query)
    headers = {k.lower(): v for k, v in headers.items()}
    if path.startswith("play/") and method in ("GET", "HEAD"):
        r = play(path)
        if r:
            return r
    if path == "work.html" and not B.module_on("scenes"):
        return 404, {"Content-Type": "text/plain; charset=utf-8"}, "Разбор сцен на этой установке выключен.".encode()
    if path in STATIC and method in ("GET", "HEAD"):
        fn = os.path.join(WEB, STATIC[path])
        try:
            data = open(fn, "rb").read()
            if STATIC[path] == "i18n.js":  # словарь вместе с переводчиком — одним файлом
                data = b"window.TI_DICT=" + open(os.path.join(WEB, "i18n-en.json"), "rb").read().strip() + b";\n" + data
            if STATIC[path] in ("index.html", "work.html"):
                data = data.replace(b"__UI_VER__", ui_ver().encode())
                if page_lang(q, headers) == "en":
                    data = data.replace(b"<head>", b'<head>\n<script src="i18n.js?v=' + ui_ver().encode() + b'"></script>', 1)
                if B.STUDIO:  # у заказчика — его имя помощника и без автора/Telegram
                    nm = B.NAME.replace("&", "&amp;").replace("<", "&lt;").encode()
                    data = (data.replace("Тиберий".encode(), nm)
                            .replace("которые выдал автор".encode(), "которые выдал администратор".encode())
                            .replace(b'data-studio="0"', b'data-studio="1"'))
        except FileNotFoundError:
            return 404, {"Content-Type": "text/plain; charset=utf-8"}, "нет файла".encode()
        hd = {"Content-Type": CTYPE[os.path.splitext(fn)[1]], "Cache-Control": "no-cache"}
        if STATIC[path] in ("index.html", "work.html"):  # кука языка окна; на тело русской страницы не влияет
            w = (q.get("win") or [""])[0]
            if w == "1":
                hd["Set-Cookie"] = "wlang=en; Path=/; Max-Age=31536000; SameSite=Lax"
            elif w == "0":
                hd["Set-Cookie"] = "wlang=; Path=/; Max-Age=0; SameSite=Lax"
        return 200, hd, data
    try:
        body = json.loads(body_bytes or b"{}") if method == "POST" else {}
    except Exception:
        body = {}
    try:
        status, out = api(method, path, q, headers, body)
    except Exception as e:
        B.log("ERROR app api", B.traceback.format_exc())
        status, out = 500, {"error": str(e)}
    if isinstance(out, tuple):  # картинка
        return status, {"Content-Type": out[1], "Cache-Control": "private, max-age=86400"}, out[0]
    return status, {"Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store"}, \
        json.dumps(out, ensure_ascii=False).encode()


# ---------- связь с сервером: забираем запросы телефона (long-poll), как tunnel.py ----------
def poll_loop(server, auth):
    host = urllib.parse.urlsplit(server)
    base = host.path.rstrip("/")

    def conn(t):
        return http.client.HTTPSConnection(host.hostname, host.port or 443, timeout=t)

    def work(job):
        try:
            st, hd, data = respond(job["method"], job["path"], job.get("headers", {}), base64.b64decode(job.get("body") or ""))
        except Exception as e:
            st, hd, data = 500, {"Content-Type": "text/plain; charset=utf-8"}, str(e).encode()
        payload = (json.dumps({"status": st, "headers": {**hd, "Content-Length": str(len(data))}}) + "\n").encode() + data
        for _ in range(2):
            try:
                c = conn(120)
                c.request("POST", base + "/resp/" + job["id"], body=payload,
                          headers={"Authorization": auth, "Content-Type": "application/octet-stream"})
                c.getresponse().read()
                return
            except Exception as e:
                log("не отдал ответ:", job.get("path"), e)

    log("приложение: жду запросы через", server)
    fails = 0
    while True:
        try:
            c = conn(40)
            c.request("GET", base + "/poll", headers={"Authorization": auth})
            r = c.getresponse()
            data = r.read()
            if r.status == 200:
                threading.Thread(target=work, args=(json.loads(data),), daemon=True).start()
            elif r.status != 204:
                raise RuntimeError(f"сервер ответил {r.status}: {data[:120]!r}")
            if fails:
                log("приложение: связь с сервером восстановлена")
            fails = 0
            LINK["ok"] = time.time()
        except Exception as e:
            fails += 1
            if fails in (1, 10) or fails % 100 == 0:
                log("приложение: нет связи с сервером:", e)
            time.sleep(min(30, 2 * fails))


def url():
    if B.ENV.get("APP_PUBLIC_URL"):  # сервер студии (relay/install.sh): весь сайт — приложение
        return B.ENV["APP_PUBLIC_URL"].rstrip("/") + "/"
    srv = B.ENV.get("TUNNEL_SERVER", "")
    return srv.replace("/tiberius-tunnel", "/tiberius-app/") if srv else ""


def lan_url():
    """адрес приложения в локальной сети (для студии без туннеля)"""
    import socket
    ip = "127.0.0.1"
    if B.ENV.get("APP_LAN") == "1":
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("10.255.255.255", 1))  # пакет никуда не уходит — так ОС выбирает адрес в сети
            ip = s.getsockname()[0]
            s.close()
        except OSError:
            pass
    return f"http://{ip}:{B.ENV.get('APP_LOCAL_PORT', '8095')}/"


def serve_local(port):
    """То же приложение напрямую на ноутбуке: http://127.0.0.1:<port>/ (без сервера и интернета)"""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def go(self):
            n = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(n) if n else b""
            st, hd, data = respond(self.command, self.path, dict(self.headers), body)
            self.send_response(st)
            for k, v in hd.items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)

        do_GET = do_POST = do_HEAD = go

    for attempt in range(30):  # порт ещё держит прошлый экземпляр (перезапуск после обновления) — подождать
        try:
            srv = ThreadingHTTPServer(("0.0.0.0" if B.ENV.get("APP_LAN") == "1" else "127.0.0.1", port), H)
            srv.daemon_threads = True
            break
        except OSError as e:
            if attempt == 29:
                log("локальный вход не поднялся:", e)
                return
            time.sleep(2)
    log(f"приложение на этом компьютере: http://127.0.0.1:{port}/")
    srv.serve_forever()


def start(bot_module):
    global B
    B = bot_module
    try:  # стуки переживают перезапуск: администратор увидит их в «Доступ» и после него
        B.KNOCKED.update(knocks_pending())
    except Exception:
        pass
    port = int(B.ENV.get("APP_LOCAL_PORT", "8095"))
    if port:
        threading.Thread(target=serve_local, args=(port,), daemon=True).start()
    srv = B.ENV.get("TUNNEL_SERVER", "")
    server = B.ENV.get("APP_TUNNEL") or (srv.replace("/tiberius-tunnel", "/tiberius-app-tunnel") if srv else "")
    auth = B.ENV.get("APP_TUNNEL_AUTH") or B.ENV.get("TUNNEL_AUTH", "")
    if not server or not auth:
        B.log("[app] доступ снаружи через сервер не настроен — приложение работает только на этом компьютере и в локальной сети")
        return
    threading.Thread(target=poll_loop, args=(server, auth), daemon=True).start()


# ---------- учётки без Telegram (Тиберий для студии): python app.py adduser «Имя» [--owner] [--perms chat,draw,search,kb] ----------
def _cli():
    import argparse
    global B

    class _B:  # без запущенного бота: только журнал
        @staticmethod
        def log(*a):
            print(*a)
    B = _B
    ap = argparse.ArgumentParser(description="Пользователи приложения")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("adduser", help="создать вход (или сбросить пароль) и напечатать логин/пароль")
    a.add_argument("name")
    a.add_argument("--owner", action="store_true", help="администратор проекта: все права, настройки, самопроверка, обновления")
    a.add_argument("--perms", default="chat,draw,search,kb")
    d = sub.add_parser("deluser")
    d.add_argument("login")
    sub.add_parser("list")
    q = sub.add_parser("qr", help="одноразовый код входа для QR (3 минуты)")
    q.add_argument("login")
    args = ap.parse_args()
    bot_users = os.path.join(HERE, "users.json")  # его же меняет bot.py: тот же замок «users.json.lock», что и там

    def bot_users_edit(fn):
        """прочитать users.json бота, поменять fn(d), записать — под замком и атомарно; не прочитался → ошибка, файл цел"""
        with file_lock(bot_users):
            try:
                bu = read_json_strict(bot_users)
            except FileNotFoundError:
                bu = {}
            fn(bu)
            atomic_write(bot_users, json.dumps(bu, ensure_ascii=False, indent=1))

    if args.cmd == "list":
        own = open(os.path.join(HERE, "owner.txt")).read().split() if os.path.exists(os.path.join(HERE, "owner.txt")) else []
        for login, v in load_users().items():
            print(f"{login:16} {v['name']:20} uid={v['uid']}" + ("  ← администратор" if str(v["uid"]) in own else ""))
        return
    if args.cmd == "qr":
        print("QR:", qr_code(args.login))
        return
    if args.cmd == "deluser":
        u = load_users().get(args.login)
        if not u:
            raise SystemExit("нет такого логина")
        revoke(u["uid"])
        bot_users_edit(lambda bu: bu.pop(str(u["uid"]), None))
        print("удалён", args.login)
        return
    us = load_users()
    uid = next((v["uid"] for v in us.values() if v["name"] == args.name), None)
    if uid is None:  # своё число вместо Telegram id — с запасом выше любых id Telegram
        uid = max([10 ** 12] + [v["uid"] for v in us.values() if isinstance(v.get("uid"), int)]) + 1
    if args.owner:  # администраторов может быть несколько (вход в приложение + Telegram)
        op = os.path.join(HERE, "owner.txt")
        with file_lock(op):
            ids = read_text_retry(op).split() if os.path.exists(op) else []
            if str(uid) not in ids:
                atomic_write(op, "\n".join(ids + [str(uid)]))
    else:
        perms = {k: k in args.perms.split(",") for k in ("chat", "draw", "search", "kb")}
        bot_users_edit(lambda bu: bu.__setitem__(str(uid), {"name": args.name, "perms": perms}))
    login, pw = issue_password(uid, args.name)
    print(f"Логин: {login}\nПароль: {pw}")


if __name__ == "__main__":
    _cli()
