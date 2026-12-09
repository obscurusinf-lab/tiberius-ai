"""Запуск мозга Qwen4 (ноут 09.12.2026: «очень долго запускается, модель без цензуры падает»):
— перед запуском ждём свободную видеопамять (закрытый сервер и выгружаемая Gemma отдают её не сразу);
— llama-server, оставшийся от прошлого бота, подхватываем (та же модель) или закрываем (другая);
— модель без цензуры не поднялась → сразу обычный Qwen4, а не Gemma, хозяину сообщение, полчаса без повторов;
— обновление не перезапускает бота, пока мозг грузится.
llama-server и nvidia-smi — фейковые."""
import json, os, shutil, socket, stat, subprocess, sys, tempfile, threading, time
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


LL = {"health": 503, "model_path": ""}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def out(self, obj, code=200):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)


class Llama(H):
    def do_GET(self):
        if self.path == "/health":
            return self.out({}, LL["health"])
        if self.path == "/props":
            return self.out({"model_path": LL["model_path"]})
        self.out({}, 404)


class Ollama(H):
    def do_GET(self):
        self.out({"models": []})

    def do_POST(self):
        self.out({})


OPORT, LPORT = free_port(), free_port()
for cls, port in ((Ollama, OPORT), (Llama, LPORT)):
    srv = ThreadingHTTPServer(("127.0.0.1", port), cls)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

T = tempfile.mkdtemp()
for f in ("bot.py", "llm_switch.py", "stt_switch.py"):
    shutil.copy(os.path.join(ROOT, f), T)
os.makedirs(os.path.join(T, "llm", "models", "uncensored"))
open(os.path.join(T, ".env"), "w").write(f"TELEGRAM_TOKEN=123:TEST\nOLLAMA_URL=http://127.0.0.1:{OPORT}\nOLLAMA_MODEL=gemma4:12b\n"
                                         f"LLM_ENGINE=llamacpp\nLLAMA_PORT={LPORT}\n")
sys.path.insert(0, T)
os.chdir(T)
import bot as B  # noqa: E402
import llm_switch as LS  # noqa: E402

LOG, TOLD = [], []
B.log = lambda *a: LOG.append(" ".join(str(x) for x in a))
B.kb_tell_owner = lambda text: TOLD.append(text)
UNC = B.uncensored_path()
open(UNC, "w").write("gguf")
open(os.path.join(T, "normal.gguf"), "w").write("gguf")
open(os.path.join(T, "llm", "llama-server.log"), "w").write("==== старт\nload_model: loading\nggml-cuda.cu:117: CUDA error: out of memory\n")
check("модель без цензуры доступна (файл есть, не заказчик, Qwen4)", B.uncensored_on())

# фейковый запуск: сценарий по файлам модели — поднимается или падает
STARTED, PLAN = [], {}
LS.find_server = lambda cfg: "/x/llama-server"
LS.model_path = lambda cfg: cfg.get("model") or "normal.gguf"


class Proc:
    def __init__(self, code=None):
        self.code, self.pid = code, 999001

    def poll(self):
        return self.code


def fake_start(cfg, exe, log_path=None):
    m = cfg.get("model") or "normal.gguf"
    STARTED.append("unc" if m == UNC else "normal")
    if PLAN.get(STARTED[-1]) == "ok":
        LL["health"], LL["model_path"] = 200, m
        return Proc()
    return Proc(code=1)  # упал сразу (CUDA error)


LS.start_server = fake_start
B.llama_orphans = lambda exe: []
B.gpu_mem = lambda: (11000, 12227)
KILLED = []
B._kill_pids = lambda pids: KILLED.extend(pids)


def reset(health=503):
    STARTED.clear(); LOG.clear(); TOLD.clear(); KILLED.clear()
    LL["health"], LL["model_path"] = health, ""
    B.LLAMA.update(fail=0.0, proc=None, starting=False)
    B.BRAIN.update(loaded=None, pref="uncensored", unc_fail=0.0)


# 1. без цензуры упала → сразу обычная
reset(); PLAN.update(unc="fail", normal="ok")
ok = B.llama_start(wait=5)
check("без цензуры упала → обычный Qwen4 поднят (не Gemma)", ok is True and STARTED == ["unc", "normal"] and B.BRAIN["loaded"] == "normal", (STARTED, LOG[-3:]))
check("в журнале — причина из llama-server.log", any("без цензуры не поднялась" in x and "out of memory" in x for x in LOG), LOG)
check("хозяину сообщение: упала, работаю на обычной, когда повторю", TOLD and "Модель без цензуры не поднялась" in TOLD[0] and "через полчаса" in TOLD[0], TOLD)
check("ошибка без цензуры не ставит общий откат на Gemma", B.LLAMA["fail"] == 0.0)

# 2. полчаса сами без цензуры не пробуем; кнопка — пробует
B.CUR.uid = None
check("после неудачи: запуск по умолчанию — обычная", B._kick_mode() == "normal" and B._llama_mode(None) == "normal")
check("после неудачи: выбор хозяина не стирается", B.brain_pref() == "uncensored")
check("кнопка «Модель» → без цензуры всё равно пробует", B._llama_mode("uncensored") == "uncensored")
B.BRAIN["unc_fail"] = time.time() - B.UNC_RETRY - 5
check("через полчаса — снова без цензуры", B._kick_mode() == "uncensored")

# 3. обе упали → Gemma, как раньше
reset(); PLAN.update(unc="fail", normal="fail")
ok = B.llama_start(wait=5)
check("обе упали → False, откат на Gemma и пауза перед новой попыткой", ok is False and STARTED == ["unc", "normal"] and B.LLAMA["fail"] > 0, STARTED)

# 4. ждём видеопамять
reset(); PLAN.update(unc="ok")
seq = [(2100, 12227), (6000, 12227), (10400, 12227)]
B.gpu_mem = lambda: seq.pop(0) if len(seq) > 1 else seq[0]
t0 = time.time()
ok = B.llama_start(wait=5)
check("занята видеопамять → ждёт, потом запускает", ok is True and STARTED == ["unc"] and time.time() - t0 >= 1.5
      and any("жду видеопамять" in x for x in LOG) and any("освободилась" in x for x in LOG), LOG)
check("порядок: ждём память, потом запуск", next(i for i, x in enumerate(LOG) if "освободилась" in x) < next(i for i, x in enumerate(LOG) if "запускаю llama-server" in x), LOG)
B.gpu_mem = lambda: (1500, 12227)
LOG.clear()
check("не освободилась за срок → запускает всё равно, пишет почему", B.llama_wait_vram(sec=2) is False and any("так и не освободилась" in x for x in LOG), LOG)
B.gpu_mem = lambda: None
check("нет nvidia-smi → не ждёт", B.llama_wait_vram(sec=5) is True)
B.ENV["LLAMA_NEED_MB"] = "1000"
B.gpu_mem = lambda: (1500, 12227)
check("LLAMA_NEED_MB в .env — своё требование", B.llama_wait_vram(sec=1) is True)
B.ENV.pop("LLAMA_NEED_MB")
B.gpu_mem = lambda: (11000, 12227)

# 5. сервер от прошлого бота
reset(); PLAN.update(unc="ok", normal="ok")
B.llama_orphans = lambda exe: [4242]


def orphan_ready(path):
    time.sleep(1)
    LL["health"], LL["model_path"] = 200, path


threading.Thread(target=orphan_ready, args=(UNC,), daemon=True).start()
ok = B.llama_start(wait=5)
check("остался сервер с нужной моделью → дождался и подхватил, второй не запускал",
      ok is True and STARTED == [] and not KILLED and B.BRAIN["loaded"] == "uncensored", (STARTED, KILLED, LOG))
reset(); PLAN.update(unc="ok")
B.llama_orphans = lambda exe: [4242]
B._kill_pids = lambda pids: (KILLED.extend(pids), LL.update(health=503))
threading.Thread(target=orphan_ready, args=("normal.gguf",), daemon=True).start()
B.BRAIN["loaded"] = None
ok = B.llama_start(wait=5, mode="uncensored")
check("остался сервер с другой моделью → закрыл его, запустил нужную",
      ok is True and KILLED == [4242] and STARTED == ["unc"] and B.BRAIN["loaded"] == "uncensored", (KILLED, STARTED, LOG))
B.llama_orphans = lambda exe: []

# 6. brain_switch на модель без цензуры, а она падает
reset(200); PLAN.update(unc="fail", normal="ok")
LL["model_path"] = "normal.gguf"
B.BRAIN["loaded"] = "normal"
B.llama_stop = lambda why="": (LL.update(health=503), B.BRAIN.update(loaded=None))
B.send = lambda *a, **k: None
got = B.brain_switch("uncensored", wait=True)
check("переключение на без цензуры не удалось → False, отвечает обычная (не Gemma)",
      got is False and B.BRAIN["loaded"] == "normal" and LL["health"] == 200, (got, B.BRAIN["loaded"], STARTED))

# 7. обновление не перезапускает бота посреди загрузки мозга
B.LLAMA.update(proc=Proc(), starting=False)
LL["health"] = 503
check("мозг грузится: llama_loading", B.llama_loading() is True)
LL["health"] = 200
check("мозг готов: не грузится", B.llama_loading() is False)
B.LLAMA.update(proc=None, starting=True)
check("запуск в фоне ещё идёт: грузится", B.llama_loading() is True)
B.LLAMA["starting"] = False
src = open(os.path.join(T, "bot.py"), encoding="utf-8").read()
loop = src[src.index("brain_wait = "):src.index('log("bot.py обновлён — перезапуск")')]
check("цикл: при обновлении ждёт загрузку мозга (до 5 минут)", "llama_loading()" in loop and "< 300" in loop and "not brain_wait" in loop)

# 7б. без цензуры грузится через mmap (с --load-mode none файл падает), обычная — как была
import llm_switch as LSW  # noqa: E402
cu, pu = B.llama_server_cfg("uncensored")
cn, pn = B.llama_server_cfg("normal")
cmd_u = LSW.server_cmd(cu, "llama-server")
cmd_n = LSW.server_cmd(cn, "llama-server")
check("без цензуры: --load-mode mmap", pu == "uncensored" and cmd_u[cmd_u.index("--load-mode") + 1] == "mmap", cmd_u)
check("обычная: --load-mode none, как раньше", pn == "normal" and cmd_n[cmd_n.index("--load-mode") + 1] == "none", cmd_n)
def _strip(c):
    c = list(c)
    c[c.index("-m") + 1] = "M"
    c[c.index("--load-mode") + 1] = "L"
    return c
check("остальное в команде одинаково", _strip(cmd_u) == _strip(cmd_n), (cmd_u, cmd_n))
B.ENV["LLAMA_UNC_LOAD_MODE"] = "none"
check("LLAMA_UNC_LOAD_MODE в .env переопределяет", B.llama_server_cfg("uncensored")[0]["load_mode"] == "none")
del B.ENV["LLAMA_UNC_LOAD_MODE"]

# 8. настоящие pgrep и nvidia-smi
fake = os.path.join(T, "bin")
os.makedirs(fake)
exe = os.path.join(fake, "llama-server")
open(exe, "w").write("#!/bin/sh\nsleep 30\n")
os.chmod(exe, os.stat(exe).st_mode | stat.S_IEXEC)
p = subprocess.Popen([exe])
time.sleep(0.3)


src_fn = src[src.index("def llama_orphans"):src.index("def llama_log_err")]
ns = {"os": os, "re": __import__("re"), "subprocess": subprocess, "LLAMA": {"proc": None}, "NOWIN": 0}
exec(src_fn, ns)
check("llama_orphans находит чужой llama-server из этой папки", p.pid in ns["llama_orphans"](exe), ns["llama_orphans"](exe))
ns["LLAMA"]["proc"] = p
check("и не считает чужим наш собственный", p.pid not in ns["llama_orphans"](exe))
p.kill()
open(os.path.join(fake, "nvidia-smi"), "w").write("#!/bin/sh\necho '10500, 12227'\n")
os.chmod(os.path.join(fake, "nvidia-smi"), 0o755)
os.environ["PATH"] = fake + os.pathsep + os.environ["PATH"]
src_fn = src[src.index("def gpu_mem"):src.index("def llama_wait_vram")]
exec(src_fn, ns)
check("gpu_mem читает nvidia-smi: свободно и всего, МБ", ns["gpu_mem"]() == (10500, 12227), ns["gpu_mem"]())

print("ЗАПУСК МОЗГА: провалов", len(PROB), PROB)
os._exit(1 if PROB else 0)
