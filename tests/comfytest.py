"""Рисовалка: почему ComfyUI сейчас не работает (спит с запуска / закрыт ради разговора / упал / не найден / завис на запуске),
причина видна в самопроверке, /stats и «Приборах»; кнопка «Запустить рисовалку» (при Qwen4 — сначала освобождает видеокарту);
COMFY_AT_BOOT=1 поднимает ComfyUI при старте, но не при Qwen4. Без GPU: ComfyUI и Ollama — фейковые."""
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


class Ollama(H):
    def do_GET(self):
        if self.path.startswith("/api/tags"):
            return self.out({"models": [{"name": "gemma4:12b"}, {"name": "bge-m3"}]})
        if self.path.startswith("/api/ps"):
            return self.out({"models": []})
        self.out({}, 404)

    def do_POST(self):
        self.out({"message": {"role": "assistant", "content": "ок"}, "done": True})


COMFY_UP = {"on": False}


class Comfy(H):
    def do_GET(self):
        if not COMFY_UP["on"]:
            return self.out({}, 503)
        if self.path.startswith("/system_stats"):
            return self.out({"devices": [{"vram_free": 9e9, "vram_total": 12e9}]})
        if self.path.startswith("/object_info"):
            return self.out({})
        self.out({}, 404)


def serve(cls, port):
    srv = ThreadingHTTPServer(("127.0.0.1", port), cls)
    threading.Thread(target=srv.serve_forever, daemon=True).start()


OPORT, CPORT = free_port(), free_port()
serve(Ollama, OPORT)
serve(Comfy, CPORT)

T = tempfile.mkdtemp()
for f in ("bot.py", "llm_switch.py", "stt_switch.py", "stats.py"):
    shutil.copy(os.path.join(ROOT, f), T)
FAKE_EXE = os.path.join(T, "Comfy Desktop.exe")
open(FAKE_EXE, "w").write("")
open(os.path.join(T, ".env"), "w").write(f"TELEGRAM_TOKEN=123:TEST\nOLLAMA_URL=http://127.0.0.1:{OPORT}\nOLLAMA_MODEL=gemma4:12b\n"
                                         f"COMFY_URL=http://127.0.0.1:{CPORT}\nCOMFY_EXE={FAKE_EXE}\n")
sys.path.insert(0, T)
os.chdir(T)
import bot as B  # noqa: E402

LOG, SENT = [], []
B.log = lambda *a: LOG.append(" ".join(str(x) for x in a))
B.send = lambda chat, text, *a, **k: SENT.append(text)
B.llama_kick = lambda: None


def wait_sent(n, sec=10):
    end = time.time() + sec
    while len(SENT) < n and time.time() < end:
        time.sleep(0.05)


# 1. спит с запуска — это не поломка
st = B.comfy_status()
check("с запуска: «спит с запуска», не поломка", st["state"] == "boot" and st["ok"] is None, st)
check("с запуска: строка объясняет, когда поднимется", "спит с запуска" in B.comfy_line(st) and "картинку" in B.comfy_line(st), B.comfy_line(st))
rep = B.self_check(fix=False, comfy=False)[0]
txt = "\n".join(rep) if isinstance(rep, (list, tuple)) else str(rep)
check("самопроверка в фоне: та же причина, без ❌", "спит с запуска" in txt and "❌ ComfyUI" not in txt, txt[-600:])

# 2. закрыт ради разговора — со временем
B.comfy_mark("slept")
st = B.comfy_status()
hm = time.strftime("%H:%M")
check("закрыт ради разговора: причина и время", st["state"] == "slept" and "закрыл ради разговора" in B.comfy_line(st) and hm in B.comfy_line(st), B.comfy_line(st))

# 3. упал при запуске — код выхода и строка из журнала ComfyUI
open(os.path.join(T, "comfyui.log"), "w").write("Starting server\nTraceback (most recent call last):\ntorch.OutOfMemoryError: CUDA out of memory. Tried to allocate 2.00 GiB\n")
p = subprocess.Popen([sys.executable, "-c", "import sys; sys.exit(3)"])
p.wait()
B.SERVICES["comfy_proc"] = p
st = B.comfy_status()
line = B.comfy_line(st)
check("упал: поломка, код выхода 3", st["state"] == "crashed" and st["ok"] is False and st["code"] == 3, st)
check("упал: в строке — ошибка из журнала ComfyUI", "упал при запуске" in line and "(код 3)" in line and "out of memory" in line.lower(), line)
rep = B.self_check(fix=False, comfy=False)[0]
txt = "\n".join(rep) if isinstance(rep, (list, tuple)) else str(rep)
check("самопроверка в фоне: упавший ComfyUI — ❌ с причиной", "❌ ComfyUI упал при запуске" in txt, txt[-600:])
B.SERVICES["comfy_proc"] = None

# 4. запускал, но не ответил за 3 минуты
B.comfy_mark("starting")
check("только что запущен: «запускается», не поломка", B.comfy_status()["state"] == "starting" and B.comfy_status()["ok"] is None)
B.COMFY_STATE["at"] = time.time() - 400
st = B.comfy_status()
check("запускал 7 минут назад и тишина: «не ответил», поломка", st["state"] == "stuck" and st["ok"] is False and "не ответил" in B.comfy_line(st), st)

# 5. не найден
os.remove(FAKE_EXE)
_cd = B.comfy_desktop
B.comfy_desktop = lambda: None
B.comfy_mark("boot")
st = B.comfy_status()
check("нет ни Comfy Desktop, ни своей установки: «не найден»", st["state"] == "missing" and st["ok"] is False, st)
open(FAKE_EXE, "w").write("")

# 6. работает
COMFY_UP["on"] = True
st = B.comfy_status()
check("ComfyUI отвечает: «работает»", st["state"] == "up" and st["ok"] is True, st)
kb = json.dumps(B.settings_view()[1], ensure_ascii=False)
check("настройки: работает — кнопки «Запустить рисовалку» нет", "set:comfy" not in kb)
COMFY_UP["on"] = False
kb = json.dumps(B.settings_view()[1], ensure_ascii=False)
check("настройки: не работает — кнопка «Запустить рисовалку» есть", "set:comfy" in kb and "Запустить рисовалку" in kb)

# 7. /stats и «Приборы» (api/stats)
B.comfy_mark("slept")
d = B.stats_data()
check("api/stats: состояние рисовалки для «Приборов»", d.get("comfy", {}).get("state") == "slept" and d["comfy"]["ok"] is None, d.get("comfy"))
v = B.stats_view()
v = v if isinstance(v, str) else "\n".join(v)
check("/stats: строка о рисовалке", "💤 ComfyUI спит: закрыл ради разговора" in v, v[-400:])
html = open(os.path.join(ROOT, "web", "index.html"), encoding="utf-8").read()
check("«Приборы» в приложении: раздел о рисовалке и все состояния", "Рисовалка (ComfyUI)" in html
      and all(f"{k}:" in html.split("const PRB_COMFY", 1)[1].split("};", 1)[0] for k in B.COMFY_TEXT))
en = json.load(open(os.path.join(ROOT, "web", "i18n-en.json"), encoding="utf-8"))
check("английский: все строки о рисовалке переведены", all(t in en for t in B.COMFY_TEXT.values()))

# 8. COMFY_AT_BOOT
started = []
B.ensure_comfy = lambda wait=180: started.append(1) or True
B.ENV.pop("COMFY_AT_BOOT", None)
check("COMFY_AT_BOOT нет — при старте ComfyUI не трогаю (как раньше)", B.comfy_boot() is False and not started)
B.ENV["COMFY_AT_BOOT"] = "1"
B.LLM_ENGINE = "ollama"
ok = B.comfy_boot()
time.sleep(0.3)
check("COMFY_AT_BOOT=1 и Gemma — поднимаю ComfyUI при старте", ok is True and started == [1], started)
B.LLM_ENGINE = "llamacpp"
started.clear()
ok = B.comfy_boot()
time.sleep(0.3)
check("COMFY_AT_BOOT=1 и Qwen4 — не поднимаю, причина «видеопамяти на двоих не хватает»",
      ok is False and not started and B.comfy_status(probe=False)["state"] == "llama"
      and "видеопамяти на двоих не хватает" in B.comfy_line(B.comfy_status(probe=False)))
B.ENV.pop("COMFY_AT_BOOT", None)

# 9. кнопка «Запустить рисовалку»: при Qwen4 — сначала освободить видеокарту
freed = []
B.free_llm = lambda: freed.append(1)
B.llama_ok = lambda: True
SENT.clear()
B.comfy_launch_now(1)
wait_sent(2)
check("кнопка при Qwen4: предупреждает, освобождает видеокарту, запускает",
      freed == [1] and started and "Освобождаю видеокарту от Qwen4" in SENT[0] and SENT[-1] == "🎨 ComfyUI работает.", SENT)
B.LLM_ENGINE = "ollama"
freed.clear(); started.clear(); SENT.clear()
B.comfy_launch_now(1)
wait_sent(2)
check("кнопка при Gemma: Qwen4 не трогает, просто запускает", not freed and started and SENT[0].startswith("Запускаю рисовалку"), SENT)
B.ensure_comfy = lambda wait=180: False
B.SERVICES["comfy_proc"] = p  # «упал»
SENT.clear()
B.comfy_launch_now(1)
wait_sent(2)
check("кнопка: не поднялся — пишет почему", SENT[-1].startswith("❌ ComfyUI упал при запуске") and "out of memory" in SENT[-1].lower(), SENT)
B.SERVICES["comfy_proc"] = None
B.ensure_comfy = lambda wait=180: started.append(1) or True
started.clear(); SENT.clear()
B.GPU_LOCK.acquire_or_busy()  # «идёт ответ»
B.comfy_launch_now(1)
wait_sent(1)
time.sleep(0.5)
busy_ok = len(SENT) == 1 and "занята" in SENT[0] and not started
B.GPU_LOCK.release()  # ответ дописан
wait_sent(3)
check("кнопка: видеокарта занята ответом — не рвёт его, запускает, когда ответ закончился",
      busy_ok and started and SENT[-1] == "🎨 ComfyUI работает.", SENT)
COMFY_UP["on"] = True
SENT.clear()
B.comfy_launch_now(1)
check("кнопка: уже работает — так и говорит", SENT == ["ComfyUI уже работает."], SENT)

# 10. режим игры
COMFY_UP["on"] = False
B.free_comfy = lambda: None
B.set_game(True)
check("режим игры: «спит: режим игры»", B.comfy_status()["state"] == "game")
B.BD_EVENT = threading.Event()
B.set_game(False)
check("вышел из режима игры: снова «спит с запуска — по картинке»", B.comfy_status()["state"] == "boot")

print("РИСОВАЛКА: провалов", len(PROB), PROB)
os._exit(1 if PROB else 0)
