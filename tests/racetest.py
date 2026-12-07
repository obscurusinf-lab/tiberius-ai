"""Гонки: файлы пользователей (users.json, app_users.json, invites.json, owner.txt) и замок видеокарты.
Параллельные записи из потоков и из отдельных процессов (bot.py и app.py — разные процессы), одноразовое приглашение,
сбой чтения не стирает список, зависший запрос к модели не замораживает остальных. Без GPU: llama-server и Ollama — фейковые."""
import json, os, shutil, socket, subprocess, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
PROB = []


def check(name, cond, extra=""):
    print(("OK   " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
    if not cond:
        PROB.append(name)


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


LL = {"mode": "ok"}


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def out(self, obj, code=200, ctype="application/json"):
        b = obj if isinstance(obj, bytes) else json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")


class Ollama(H):
    def do_GET(self):
        self.out({"models": [{"name": "gemma4:12b"}]} if self.path.startswith("/api/tags") else {"models": []})

    def do_POST(self):
        self.body()
        self.out({"message": {"role": "assistant", "content": "ответ gemma"}, "done": True})


class Llama(H):
    def do_GET(self):
        self.out({"status": "ok"})

    def do_POST(self):
        self.body()
        if LL["mode"] == "hang":  # принял запрос и молчит: модель зависла
            time.sleep(8)
            return
        self.out({"choices": [{"index": 0, "message": {"role": "assistant", "content": "ответ qwen4"}}]})


def serve(cls, port):
    srv = ThreadingHTTPServer(("127.0.0.1", port), cls)
    srv.daemon_threads = True
    threading.Thread(target=serve_forever_safe(srv), daemon=True).start()


def serve_forever_safe(srv):
    return srv.serve_forever


OPORT, LPORT = free_port(), free_port()
serve(Ollama, OPORT)
serve(Llama, LPORT)

T = tempfile.mkdtemp()
for f in ("bot.py", "app.py", "llm_switch.py", "stt_switch.py", "stats.py"):
    if os.path.exists(os.path.join(ROOT, f)):
        shutil.copy(os.path.join(ROOT, f), T)
open(os.path.join(T, ".env"), "w").write(f"TELEGRAM_TOKEN=123:TEST\nOLLAMA_URL=http://127.0.0.1:{OPORT}\nOLLAMA_MODEL=gemma4:12b\n"
                                         f"LLM_ENGINE=llamacpp\nLLAMA_PORT={LPORT}\nLLAMA_CTX=16384\nGPU_WAIT_S=1\nLLAMA_STALL_S=2\n")
sys.path.insert(0, T)
os.chdir(T)
import bot as B  # noqa: E402
import app as A  # noqa: E402

LOG = []
B.log = lambda *a: LOG.append(" ".join(str(x) for x in a))
B.llama_kick = lambda: None
A.B = B
USERS, INV, OWN, AUSERS = B.USERS_FILE, B.INVITES_FILE, B.OWNER_FILE, A.USERS


def par(fns):
    ts = [threading.Thread(target=f) for f in fns]
    [t.start() for t in ts]
    [t.join() for t in ts]


def rd(p):
    return json.load(open(p, encoding="utf-8"))


# 1. двадцать параллельных добавлений гостей — все двадцать на месте, исключений нет
errs = []


def add(i):
    def f():
        try:
            with B.users_tx() as us:
                time.sleep(0.001)  # то самое окно между «прочитал» и «записал»
                us[i] = {"name": f"g{i}", "perms": {}}
        except Exception as e:
            errs.append(repr(e))
    return f


B.save_users({})
par([add(i) for i in range(1, 21)])
check("20 параллельных добавлений → 20 гостей в users.json, без исключений", len(rd(USERS)) == 20 and not errs, (len(rd(USERS)), errs[:2]))
check("после записи не осталось временных файлов", not [f for f in os.listdir(T) if f.endswith(".tmp")], os.listdir(T))

# 1b. то же из отдельных процессов (bot.py и app.py — разные процессы): замок — файл, а не threading.Lock
CHILD = r"""
import sys, json, time
sys.path.insert(0, sys.argv[1])
import app
p, base = sys.argv[2], int(sys.argv[3])
for j in range(8):
    with app.file_lock(p):
        d = json.load(open(p, encoding="utf-8"))
        time.sleep(0.002)
        d[str(base + j)] = {"name": "proc", "perms": {}}
        app.atomic_write(p, json.dumps(d))
"""
B.save_users({})
ps = [subprocess.Popen([sys.executable, "-c", CHILD, T, USERS, str(1000 * (k + 1))]) for k in range(4)]
par([add(100 + i) for i in range(10)])
rc = [p.wait(timeout=120) for p in ps]
check("4 процесса × 8 + 10 потоков → 42 записи, ничего не потеряно", len(rd(USERS)) == 42 and rc == [0] * 4, (len(rd(USERS)), rc))

# 2. одноразовое приглашение — принимается ровно один раз
ok_once = 0
for n in range(30):
    B.save_users({})
    code = B.new_invite("chat")
    res = []
    bar = threading.Barrier(2)

    def red(uid):
        def f():
            bar.wait()
            try:
                res.append(B.use_invite(code, uid, f"u{uid}"))
            except Exception as e:
                res.append(e)
        return f
    par([red(111), red(222)])
    if sum(1 for r in res if isinstance(r, dict)) == 1 and sum(1 for r in res if r is None) == 1 and len(rd(USERS)) == 1:
        ok_once += 1
check("одноразовое приглашение сработало ровно один раз в 30 из 30 одновременных нажатий", ok_once == 30, ok_once)
check("использованное приглашение удалено, новое — создаётся", B.load_invites() == {} and B.new_invite("all") in B.load_invites())

# 3. сбой чтения не превращается в пустой список, который потом сохраняют
B.save_users({5: {"name": "Аня", "perms": {"chat": True}}, 6: {"name": "Боря", "perms": {}}})
good = open(USERS, "rb").read()
_open = open


def broken(path, *a, **k):
    if str(path).endswith("users.json"):
        raise PermissionError("файл занят антивирусом")
    return _open(path, *a, **k)


import builtins  # noqa: E402
builtins.open = broken
try:
    seen = B.load_users()
    try:
        with B.users_tx() as us:
            us[7] = {"name": "Новый", "perms": {}}
        raised = False
    except B.StoreError:
        raised = True
    try:
        B.use_invite("нет-такого", 9, "x")
    except Exception:
        pass
finally:
    builtins.open = _open
check("не прочитался users.json: показан прошлый список (2 гостя), не пустой", set(seen) == {5, 6}, seen)
check("не прочитался users.json: изменение отклонено (StoreError), файл не тронут", raised and open(USERS, "rb").read() == good)
check("не прочитался users.json: ошибка записана в журнал", any("users.json не прочитался" in l for l in LOG))
open(USERS, "w").write("{обрезано")  # оборванная запись стороннего писателя
try:
    with B.users_tx() as us:
        us[7] = {}
    raised = False
except B.StoreError:
    raised = True
check("битый JSON: не затираем (StoreError), файл как есть", raised and open(USERS).read() == "{обрезано")
check("битый JSON: load_users отдаёт прошлый список, а не {}", set(B.load_users()) == {5, 6})
open(USERS, "wb").write(good)
with B.users_tx() as us:
    us[7] = {"name": "Новый", "perms": {}}
check("файл починили — запись снова работает, прежние гости на месте", set(rd(USERS)) == {"5", "6", "7"})
try:
    with B.users_tx() as us:
        us[8] = {}
        raise RuntimeError("упали посередине")
except RuntimeError:
    pass
check("исключение внутри users_tx — ничего не записано", "8" not in rd(USERS))
os.remove(USERS)
open(os.path.join(T, "allowed.txt"), "w").write("42 Вася\n")
check("нет users.json — перенос из allowed.txt по-прежнему работает", B.load_users() == {42: {"name": "Вася", "perms": B.GUEST_DEFAULT}}, B.load_users())

# 4. owner.txt: атомарно, параллельно, читатель не видит пустой файл
if os.path.exists(OWN):
    os.remove(OWN)
stop, empty = [], []


def reader():
    while not stop:
        if os.path.exists(OWN) and not B.owners():
            empty.append(1)


B.add_owner(1)
rt = threading.Thread(target=reader)
rt.start()
par([lambda i=i: B.add_owner(10 + i) for i in range(12)])
stop.append(1)
rt.join()
check("owner.txt: 12 параллельных add_owner → 13 администраторов, без дублей", sorted(B.owners()) == sorted([1] + [10 + i for i in range(12)]), B.owners())
check("owner.txt: читатель ни разу не увидел пустой файл", not empty, len(empty))
used = os.path.join(T, "owner_code.used")
wins = []
par([lambda i=i: wins.append(B._claim_once(used, i)) for i in range(10)])
check("одноразовый код администратора: из 10 одновременных прошёл один", sum(wins) == 1, wins)

# 5. app_users.json (app.py): параллельные выдачи входа, сбой чтения не стирает логины
A.save_users({})
par([lambda i=i: A.issue_password(10 ** 12 + i, f"user{i}") for i in range(20)])
check("app.py: 20 параллельных issue_password → 20 учёток", len(rd(AUSERS)) == 20, len(rd(AUSERS)))
open(AUSERS, "w").write("{")
try:
    A.issue_password(5, "x")
    raised = False
except Exception:
    raised = True
check("app.py: app_users.json не читается — вход не выдан, файл не затёрт", raised and open(AUSERS).read() == "{")
check("app.py: load_users отдаёт прошлый список", len(A.load_users()) == 20)
open(AUSERS, "w").write(json.dumps({"a": {"uid": 1, "name": "a", "salt": "00", "hash": "x", "tokens": {}}}))
A.revoke(1)
check("app.py: после починки revoke работает", rd(AUSERS) == {})
r = subprocess.run([sys.executable, "app.py", "adduser", "Гость", "--perms", "chat"], capture_output=True, text=True, cwd=T, timeout=60)
check("app.py adduser (CLI): запись в users.json бота атомарно, логин выдан", r.returncode == 0 and "Логин:" in r.stdout and any(v["name"] == "Гость" for v in rd(USERS).values()), r.stderr[-300:])

# 6. замок видеокарты: ожидание с таймаутом, освобождение при любой ошибке
check("замок свободен и без владельца", B.GPU_LOCK.depth == 0 and B.GPU_LOCK.owner is None)
hold, rel = threading.Event(), threading.Event()


def holder():
    with B.GPU_LOCK:
        hold.set()
        rel.wait(30)


th = threading.Thread(target=holder)
th.start()
hold.wait(5)
t0 = time.time()
try:
    B.on_gpu(lambda: "ответ")()
    got = "ответ"
except B.GpuBusy as e:
    got = e
check("замок занят: on_gpu ждёт GPU_WAIT_S (1 с) и отказывает GpuBusy, а не висит", isinstance(got, B.GpuBusy) and 0.8 < time.time() - t0 < 4 and got.held, (got, time.time() - t0))
try:
    with B.GPU_LOCK:
        pass
    got = None
except B.GpuBusy as e:
    got = e
check("замок занят: «with GPU_LOCK» тоже отказывает GpuBusy", isinstance(got, B.GpuBusy))
check("отказ не сломал владельца: держит по-прежнему один, глубина 1", B.GPU_LOCK.depth == 1 and B.GPU_LOCK.owner)
rel.set()
th.join()
check("владелец отпустил — замок свободен", B.GPU_LOCK.depth == 0 and B.GPU_LOCK.owner is None)


def boom():
    raise ValueError("упала модель")


try:
    B.on_gpu(boom)()
except ValueError:
    pass
try:
    with B.GPU_LOCK:
        raise ValueError("упали внутри")
except ValueError:
    pass
check("ошибка внутри on_gpu / with GPU_LOCK — замок отпущен (depth 0)", B.GPU_LOCK.depth == 0 and B.GPU_LOCK.acquire(False) and not B.GPU_LOCK.release())
check("тот же поток может взять замок повторно без ожидания (вложенные вызовы)", (B.GPU_LOCK.acquire_or_busy(), B.GPU_LOCK.acquire_or_busy(), B.GPU_LOCK.release(), B.GPU_LOCK.release())[0] and B.GPU_LOCK.depth == 0)

# 7. зависший запрос к llama-server: держатель сам получает ошибку по таймауту тишины и ответ Gemma, остальные — «занят», не молчание
del LOG[:]
LL["mode"] = "hang"
A_res, B_res = {}, {}


def user_a():
    t = time.time()
    try:
        A_res["out"] = B.ollama_chat([{"role": "user", "content": "привет"}], on_text=lambda t_, th_: None)
    except Exception as e:
        A_res["out"] = e
    A_res["t"] = time.time() - t


ta = threading.Thread(target=user_a)
ta.start()
time.sleep(0.4)  # A уже взял замок и ждёт ответа зависшей модели
check("зависание видно: замок держит ollama_chat", bool(B.GPU_LOCK.held()) and "ollama_chat" in (B.GPU_LOCK.owner or ""), B.GPU_LOCK.owner)
t0 = time.time()
SENT = []
B.send = lambda chat, text, kb=None: SENT.append((chat, text))
B.submit(777, lambda arg: B.ollama_chat([{"role": "user", "content": "я второй"}]), None)
for _ in range(60):
    if SENT:
        break
    time.sleep(0.1)
check("второму пользователю: через GPU_WAIT_S короткое «Занят, попробуй через минуту», а не тишина", SENT and SENT[0][0] == 777 and "Занят, попробуй через минуту" in SENT[0][1] and time.time() - t0 < 5, (SENT, time.time() - t0))
check("«занят» — не «Ошибка: …» и без трейсбека в журнале", SENT and not SENT[0][1].startswith("Ошибка") and not any("Traceback" in l for l in LOG))
ta.join(30)
LL["mode"] = "ok"
check("держатель: тишина дольше LLAMA_STALL_S (2 с) оборвана, ответила Gemma", isinstance(A_res.get("out"), dict) and A_res["out"].get("content") == "ответ gemma" and A_res["t"] < 7, A_res)
check("после зависания замок свободен, следующий вопрос отвечает Qwen4", B.GPU_LOCK.depth == 0 and B.ollama_chat([{"role": "user", "content": "ещё раз"}]).get("content") == "ответ qwen4")
check("в журнале видно, кому отказали и кто держал", any("отказал чату 777" in l and "ollama_chat" in l for l in LOG), LOG[-5:])

print("ГОНКИ: провалов", len(PROB), PROB)
os._exit(1 if PROB else 0)
