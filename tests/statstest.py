"""Приборы: скорость ответов (stats.py) — цифры берутся из самих серверов (timings llama-server, eval_* Ollama),
запись из ollama_chat/llama_chat (поток и без), железо без nvidia-smi не падает, /stats и CODE_FILES.
Без GPU: llama-server и Ollama — фейковые."""
import json, os, re, shutil, socket, sys, tempfile, threading, time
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


# цифры, какие отдаёт настоящий llama-server (b8xxx) в /v1/chat/completions
TIMINGS = {"cache_n": 120, "prompt_n": 812, "prompt_ms": 1350.4, "prompt_per_second": 601.3, "predicted_n": 233,
           "predicted_ms": 12437.0, "predicted_per_second": 18.73}
OLL = {"eval_count": 120, "eval_duration": 1_600_000_000, "prompt_eval_count": 900, "prompt_eval_duration": 450_000_000,
       "load_duration": 50_000_000, "total_duration": 2_200_000_000}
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
        if self.path.startswith("/api/tags"):
            return self.out({"models": [{"name": n} for n in ("gemma4:12b", "qwen3.5:9b")]})
        if self.path.startswith("/api/ps"):
            return self.out({"models": []})
        self.out({}, 404)

    def do_POST(self):
        b = self.body()
        time.sleep(0.05)  # «думает» — до первого слова не ноль
        if b.get("stream"):
            lines = [{"message": {"content": "ответ "}}, {"message": {"content": "gemma"}}, {"message": {"content": ""}, "done": True, **OLL}]
            return self.out(b"".join(json.dumps(x).encode() + b"\n" for x in lines), ctype="application/x-ndjson")
        self.out({"message": {"role": "assistant", "content": "ответ gemma"}, "done": True, **OLL})


class Llama(H):
    def do_GET(self):
        self.out({"status": "ok"} if LL["mode"] != "down" else {}, 200 if LL["mode"] != "down" else 503)

    def do_POST(self):
        b = self.body()
        if LL["mode"] == "error":
            return self.out({"error": {"code": 500, "message": "boom"}}, 500)
        time.sleep(0.05)
        if not b.get("stream"):
            return self.out({"model": "qwen4-35b-a3b", "choices": [{"index": 0, "message": {"role": "assistant", "content": "ответ qwen4"}, "finish_reason": "stop"}],
                             "timings": TIMINGS})
        ev = [{"choices": [{"index": 0, "delta": {"reasoning_content": "думаю"}}]}]
        ev += [{"choices": [{"index": 0, "delta": {"content": p}}]} for p in ("отв", "ет ", "qwen4")]
        ev.append({"model": "qwen4-35b-a3b", "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}], "timings": TIMINGS})
        self.out(b"".join(b"data: " + json.dumps(d, ensure_ascii=False).encode() + b"\n\n" for d in ev) + b"data: [DONE]\n\n", ctype="text/event-stream")


def serve(cls, port):
    srv = ThreadingHTTPServer(("127.0.0.1", port), cls)
    threading.Thread(target=srv.serve_forever, daemon=True).start()


OPORT, LPORT = free_port(), free_port()
serve(Ollama, OPORT)
serve(Llama, LPORT)

T = tempfile.mkdtemp()
for f in ("bot.py", "llm_switch.py", "stt_switch.py", "stats.py"):
    shutil.copy(os.path.join(ROOT, f), T)
open(os.path.join(T, ".env"), "w").write(f"TELEGRAM_TOKEN=123:TEST\nOLLAMA_URL=http://127.0.0.1:{OPORT}\nOLLAMA_MODEL=gemma4:12b\n"
                                         f"LLM_ENGINE=llamacpp\nLLAMA_PORT={LPORT}\nLLAMA_CTX=16384\n")
sys.path.insert(0, T)
os.chdir(T)
import bot as B  # noqa: E402
import stats as S  # noqa: E402

LOG = []
B.log = lambda *a: LOG.append(" ".join(str(x) for x in a))
B.llama_kick = lambda: None
check("bot.py подхватил stats.py", B.STATS is S)

# 1. разбор цифр серверов
r = S.from_llama({"timings": TIMINGS, "model": "m"})
check("llama-server: скорость ответа и чтения — его же predicted/prompt_per_second",
      r["gen_tps"] == 18.73 and r["prompt_tps"] == 601.3 and r["gen_tokens"] == 233 and r["prompt_tokens"] == 812 and r["cached_tokens"] == 120, r)
check("llama-server без потока: до первого слова = prompt_ms", abs(r["ttft"] - 1.3504) < 1e-6, r["ttft"])
r = S.from_llama({"timings": {"predicted_n": 50, "predicted_ms": 2000, "prompt_n": 100, "prompt_ms": 500}})
check("llama-server: нет *_per_second — считаю из n и ms", r["gen_tps"] == 25 and r["prompt_tps"] == 200, r)
r = S.from_ollama(OLL)
check("Ollama: eval_count/eval_duration и prompt_eval_* (наносекунды)", r["gen_tps"] == 75 and r["prompt_tps"] == 2000 and r["gen_tokens"] == 120, r)
check("Ollama без потока: до первого слова = загрузка + чтение запроса", abs(r["ttft"] - 0.5) < 1e-9, r["ttft"])
r = S.from_ollama(OLL, t0=100.0, first=100.8)
check("при потоке: до первого слова — замер от запроса до первого куска", abs(r["ttft"] - 0.8) < 1e-9, r["ttft"])
S.reset()
check("пустой ответ (0 токенов) не пишу", S.record("ollama", {"done": True}) is None and S.last() is None)
for i in range(70):
    S.record("ollama", OLL, time.time(), model="gemma4:12b", ctx=12288)
check("история не растёт бесконечно (60), на графике — 30", len(S.RING) == 60 and len(S.history()) == 30 and S.COUNT[0] == 70)
snap = S.snapshot()
check("snapshot: последний, средняя и лучшая скорость", snap["last"]["gen_tps"] == 75 and snap["avg_tps"] == 75 and snap["best_tps"] == 75 and snap["count"] == 70)

# 2. железо: nvidia-smi есть/нет
g = S.parse_nvsmi("NVIDIA GeForce RTX 5070 Ti Laptop GPU, 87, 64, 11878, 12227, 92.40\n")
check("nvidia-smi: имя, загрузка, температура, видеопамять в ГБ, питание",
      g == {"name": "RTX 5070 Ti Laptop GPU", "util": 87.0, "temp": 64.0, "vram_used_gb": 11.6, "vram_total_gb": 11.9, "power_w": 92.4}, g)
g = S.parse_nvsmi("NVIDIA GeForce RTX 5070 Ti Laptop GPU, 3, 45, 135, 12227, [N/A]")
check("nvidia-smi: [N/A] у питания — None, не ошибка", g["power_w"] is None and g["util"] == 3.0, g)
check("nvidia-smi: мусор — пусто", S.parse_nvsmi("") == {} and S.parse_nvsmi("error") == {})
_exe = S._nvsmi_exe
S._nvsmi_exe = lambda: "/nonexistent/nvidia-smi"
S.HW["t"] = 0
h = S.hw()
check("нет nvidia-smi — видеокарты нет в данных, ошибок нет", "name" not in h and "util" not in h, h)
check("оперативка считается и без видеокарты", h.get("ram_total_gb", 0) > 0 and 0 <= h.get("ram_used_gb", -1) <= h["ram_total_gb"], h)
S._nvsmi_exe = _exe

# 3. запись из ollama_chat: Qwen4 (llama-server) и Gemma (Ollama), поток и без
S.reset()
B.ollama_chat([{"role": "user", "content": "привет"}])
r = S.last()
check("Qwen4 без потока: записано, цифры = timings llama-server", r and r["engine"] == "llama.cpp" and r["gen_tps"] == 18.73 and r["prompt_tps"] == 601.3
      and r["ctx"] == 16384 and r["model"] == "qwen4-35b-a3b" and not r["stream"], r)
seen = []
B.ollama_chat([{"role": "user", "content": "привет"}], on_text=lambda t, th: seen.append(t))
r = S.last()
check("Qwen4 поток: последний кусок с timings записан, ответ не сломан", r and r["stream"] and r["gen_tps"] == 18.73 and r["gen_tokens"] == 233
      and seen and seen[-1] == "ответ qwen4", (r, seen[-1:]))
check("Qwen4 поток: до первого слова замерено (не из timings) и не больше всего ответа", r and 0 < r["ttft"] <= r["total"] + 0.01 and r["ttft"] != 1.35, r)
B.ollama_chat([{"role": "user", "content": "x"}], model="qwen3.5:9b")
r = S.last()
check("Ollama без потока: модель, движок, окно из num_ctx", r["engine"] == "ollama" and r["model"] == "qwen3.5:9b" and r["gen_tps"] == 75
      and r["prompt_tps"] == 2000 and r["ctx"] == B.MAIN_CTX, r)
B.ollama_chat([{"role": "user", "content": "x"}], model="qwen3.5:9b", on_text=lambda t, th: None)
r = S.last()
check("Ollama поток: done-кусок записан", r["engine"] == "ollama" and r["stream"] and r["gen_tps"] == 75 and r["ttft"] > 0, r)
n0 = S.COUNT[0]
LL["mode"] = "error"
out = B.ollama_chat([{"role": "user", "content": "привет"}])
LL["mode"] = "ok"
check("llama-server упал: ответ Gemma, записан только он (Ollama)", out.get("content") == "ответ gemma" and S.COUNT[0] == n0 + 1 and S.last()["engine"] == "ollama", (out, S.COUNT[0] - n0))
_rec = S.record
S.record = lambda *a, **k: 1 / 0
out = B.ollama_chat([{"role": "user", "content": "привет"}])
S.record = _rec
check("ошибка в приборах не ломает ответ", out.get("content") == "ответ qwen4" and any("приборы" in l for l in LOG), LOG[-2:])
_st = B.STATS
B.STATS = None
out = B.ollama_chat([{"role": "user", "content": "привет"}])
check("нет stats.py (старая установка) — ответ как был", out.get("content") == "ответ qwen4")
B.STATS = _st

# 4. данные для экрана и /stats
S.HW.update(t=time.time(), d={"name": "RTX 5070 Ti Laptop GPU", "util": 87.0, "temp": 64.0, "vram_used_gb": 11.6, "vram_total_gb": 11.9, "ram_used_gb": 21.3, "ram_total_gb": 31.6})
d = B.stats_data()
check("api/stats: мозг сейчас — Qwen4 через llama.cpp, окно 16384", d["brain"] == {"engine": "llama.cpp", "model": "Qwen4", "ctx": 16384} and d["on"], d["brain"])
check("api/stats: история, железо, версия", len(d["hist"]) >= 5 and d["hw"]["name"] and d["version"] == B.CODE_VERSION and json.dumps(d))
LL["mode"] = "down"
check("llama-server молчит — главный мозг Gemma (Ollama)", B.stats_data()["brain"]["engine"] == "ollama")
LL["mode"] = "ok"
S.reset()
B.ollama_chat([{"role": "user", "content": "привет"}])
t = B.stats_view()
check("/stats: скорость ответа и чтения, до первого слова — те же цифры", "18.7 ток/с (233 токенов)" in t and "601 ток/с (812 токенов)" in t and "До первого слова: 1.4 с" in t, t)
check("/stats: мозг и движок, видеокарта, оперативка", "qwen4-35b-a3b (llama.cpp), окно 16384" in t and "RTX 5070 Ti Laptop GPU, память 11.6 из 11.9 ГБ, загрузка 87%, 64°C" in t
      and "Оперативка: 21.3 из 31.6 ГБ" in t, t)
S.reset()
check("/stats без замеров — подсказка, не ошибка", "замеров пока нет" in B.stats_view())

SENT = []
B.send = lambda chat, text, kb=None: SENT.append((chat, text))
B.add_owner(1001)
B.STATE["game"] = False
S.record("llama.cpp", {"timings": TIMINGS, "model": "qwen4"}, time.time())
mk = lambda uid, text: {"message_id": 5, "from": {"id": uid, "first_name": "Т"}, "chat": {"id": uid, "type": "private"}, "date": int(time.time()), "text": text}
try:
    B.handle(mk(1001, "/stats"))
except Exception as e:
    SENT.append((0, repr(e)))
check("/stats хозяину — приборы текстом", any(c == 1001 and "📊 Приборы" in tx and "18.7 ток/с" in tx for c, tx in SENT), SENT[-1:])
check("в справке хозяина есть /stats", "/stats" in B.help_text(1001))

# 5. обновление с GitHub везёт stats.py
src = open(os.path.join(ROOT, "bot.py"), encoding="utf-8").read()
m = re.search(r"^CODE_FILES = \((.*?)\)", src, re.S | re.M)
check("CODE_FILES: stats.py доезжает кнопкой обновления", m and '"stats.py"' in m.group(1))
run = open(os.path.join(HERE, "run.sh"), encoding="utf-8").read()
check("тесты приложения копируют stats.py", run.count("../stats.py") >= 2)

# 6. пульт Tiberius (GB-41): снимок для пульта в stats_live.json, состояния «бот выключен» / «замеров пока нет»
S.reset()
live = S.read_live()
check("пульт: после сброса снимок пустой", live is not None and live.get("last") is None and live.get("pid") == os.getpid(), live)
S.record("llama.cpp", {"timings": TIMINGS, "model": "qwen4"}, time.time())
S.record("ollama", {"model": "gemma4:12b", **OLL}, time.time())
live = S.read_live()
check("пульт: снимок = та же история, что api/stats", live and [r["gen_tps"] for r in live["hist"]] == [r["gen_tps"] for r in S.snapshot()["hist"]]
      and live["last"]["engine"] == "ollama" and live["count"] == 2, live and live.get("count"))
check("пульт: короткие имена мозга", S.brain_label("qwen4", "llama.cpp") == "Qwen4" and S.brain_label("gemma4:12b", "ollama") == "Gemma")
check("stats_live.json не попадёт в git", "stats_live.json" in open(os.path.join(ROOT, ".gitignore"), encoding="utf-8").read())
sys.path.insert(0, os.path.join(ROOT, "studio"))
import install_gui as G  # noqa: E402
PD = tempfile.mkdtemp()
for f in ("bot.py", "stats.py"):
    shutil.copy(os.path.join(T, f), PD)
json.dump({"project": "studio"}, open(os.path.join(PD, "project.json"), "w"))
PP = free_port()
open(os.path.join(PD, ".env"), "w").write(f"APP_LOCAL_PORT={PP}\n")
G.M.installs = lambda: [{"dir": PD}]
st = G.do_stats({"dir": PD})
check("пульт: бот не запущен → «бот выключен»", st["state"] == "off" and st["last"] is None, st)
srv = socket.socket(); srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); srv.bind(("127.0.0.1", PP)); srv.listen(64)
st = G.do_stats({"dir": PD})
check("пульт: бот работает, замеров нет → «замеров пока нет»", st["state"] == "none", st)
shutil.copy(S.LIVE, os.path.join(PD, "stats_live.json"))
st = G.do_stats({"dir": PD})
check("пульт: бот работает, есть замеры → скорость и история", st["state"] == "ok" and st["last"]["engine"] == "ollama" and len(st["hist"]) == 2, st.get("state"))
d = json.load(open(os.path.join(PD, "stats_live.json")))
d["pid"] = 999999999  # снимок прошлого запуска
json.dump(d, open(os.path.join(PD, "stats_live.json"), "w"))
st = G.do_stats({"dir": PD})
check("пульт: снимок прошлого запуска бота не показываю", st["state"] == "none" and st["last"] is None, st.get("state"))
srv.close()
try:
    G.do_stats({"dir": "/nonexistent"})
    check("пульт: чужая папка — отказ", False)
except RuntimeError:
    check("пульт: чужая папка — отказ", True)
gui = open(os.path.join(ROOT, "studio", "gui.html"), encoding="utf-8").read()
check("пульт: пункт «Приборы» в меню и карточка на «Сервере»", '[() => "Приборы", () => pribory()]' in gui and "${prbMiniHtml()}" in gui)

print("ПРИБОРЫ: провалов", len(PROB), PROB)
os._exit(1 if PROB else 0)
