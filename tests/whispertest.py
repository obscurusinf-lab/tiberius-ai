"""whisper-server не висит в памяти: при старте не поднимается, грузится на запись, выгружается после простоя.
Без настоящего whisper: процесс и порт — заглушки."""
import inspect, os, shutil, sys, tempfile, threading, time, traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
PROB = []


def check(name, cond, extra=""):
    print(("OK   " if cond else "FAIL ") + name + (f"  [{str(extra)[:500]}]" if extra and not cond else ""))
    if not cond:
        PROB.append(name)


T = tempfile.mkdtemp()
shutil.copy(os.path.join(ROOT, "bot.py"), T)
shutil.copy(os.path.join(ROOT, "app.py"), T)
open(os.path.join(T, ".env"), "w").write(
    "TELEGRAM_TOKEN=123:TEST\nTELEGRAM_ENABLED=0\nOLLAMA_URL=http://127.0.0.1:9\nCOMFY_URL=http://127.0.0.1:9\nOLLAMA_MODEL=gemma4:12b\n")
vd = os.path.join(T, "voice")
os.makedirs(vd)
cli, srv, model = os.path.join(vd, "whisper-cli.exe"), os.path.join(vd, "whisper-server.exe"), os.path.join(vd, "m.bin")
for p in (cli, srv, model):
    open(p, "wb").close()
sys.path.insert(0, T)
os.chdir(T)

try:
    import bot as B
    import app as A
except Exception:
    traceback.print_exc()
    print("РАСПОЗНАВАНИЕ WHISPER: провалов 1", ["импорт"])
    os._exit(1)

UP, PROCS, KILLED = [False], [], []
TOOLS = {"ffmpeg": os.path.join(vd, "ffmpeg.exe"), "whisper": cli, "piper": os.path.join(vd, "piper.exe"), "model": model}
_sleep = time.sleep


def fast_sleep(s):
    if s >= 0.5:  # ожидание подъёма модели в тесте мгновенное; короткие паузы оставляем
        return
    _sleep(s)


time.sleep = fast_sleep


class Proc:
    def __init__(self, args, **kw):
        self.args = list(args)
        self.dead = False
        PROCS.append(self)
        UP[0] = True

    def poll(self):
        return 0 if self.dead else None

    def terminate(self):
        self.dead = True

    def kill(self):
        self.dead = True

    def wait(self, timeout=None):
        self.dead = True
        return 0


def fake_kill(port):
    KILLED.append(port)
    UP[0] = False


def fake_run(args, inp=None, timeout=180):
    for a in args:
        if isinstance(a, str) and a.endswith(".wav") and (not os.path.exists(a) or os.path.getsize(a) < 44):
            open(a, "wb").write(b"\0" * 100)
    return "привет".encode()


def wait_arm(t=2):
    end = time.time() + t
    while time.time() < end:
        if not any(th.name == "whisper-arm" and th.is_alive() for th in threading.enumerate()):
            return True
        _sleep(0.02)
    return False


B.subprocess.Popen = Proc
B.kill_port = fake_kill
B.whisper_up = lambda: UP[0]
B.voice_tools = lambda: TOOLS
B._run = fake_run
B.log = lambda *a: None
A.B = B
A.check_token = lambda tok: {"uid": 5, "name": "Тест"} if tok == "t" else None
B.perms_of = lambda uid: {}


def reset_whisper():
    B.WHISPER["proc"] = None
    B.WHISPER["last"] = 0.0
    B.WHISPER["busy"] = 0
    UP[0] = False


try:
    # ---------- старт: не поднимаем, хвост прошлого запуска закрываем ----------
    reset_whisper()
    check("при старте, если whisper молчит, его не запускают", B.whisper_reap() is False and not PROCS and not KILLED)
    check("старт бота зовёт выгрузку хвоста, а не прогрев",
          "whisper_reap" in inspect.getsource(B.whisper_boot) and "whisper_server" not in inspect.getsource(B.whisper_boot))
    check("поток при запуске — whisper_boot, не voice_warm",
          "whisper_boot" in inspect.getsource(B.main) and "voice_warm" not in inspect.getsource(B.main))
    check("health_loop не зовёт whisper_server", "whisper_server" not in inspect.getsource(B.health_loop))
    UP[0] = True
    check("хвост прошлого запуска закрыт по порту, новый не поднят",
          B.whisper_reap() is True and KILLED == [B.WHISPER["port"]] and not UP[0] and not PROCS, (KILLED, PROCS))

    # ---------- веб: нажатие микрофона ----------
    reset_whisper()
    KILLED.clear()
    s, j = A.api("POST", "api/voice/warm", {}, {"x-token": "t"}, {})
    check("api/voice/warm отвечает", s == 200 and j.get("ok") is True, (s, j))
    check("поток прогрева закончился", wait_arm())
    check("микрофон поднимает whisper-server", len(PROCS) == 1 and PROCS[0].args[0].endswith("whisper-server.exe") and UP[0],
          [p.args[0] for p in PROCS])
    last = B.WHISPER["last"]
    check("пока 15 минут не прошли — whisper жив", B.whisper_reap(last + B.WHISPER_IDLE - 1) is False and UP[0])
    B.WHISPER["busy"] = 1
    check("во время распознавания не выгружается даже после простоя",
          B.whisper_reap(last + 10 ** 6) is False and UP[0] and KILLED == [])
    B.WHISPER["busy"] = 0
    check("после 15 минут без голоса whisper выгружен",
          B.whisper_reap(last + B.WHISPER_IDLE) is True and not UP[0] and KILLED == [B.WHISPER["port"]], KILLED)

    # ---------- голосовое уже записано: поднимает само распознавание ----------
    reset_whisper()
    KILLED.clear()
    seen = {}

    def fake_stt_server(wav, lang="ru"):
        seen["busy"] = B.WHISPER["busy"]
        seen["reap"] = B.whisper_reap(time.time() + 10 ** 9)
        seen["up"] = UP[0]
        return "привет".encode()

    B.stt_gpu = lambda *a, **k: None
    B.stt_server = fake_stt_server
    n = len(PROCS)
    text = B.stt(b"OggSfake")
    check("голосовое поднимает whisper и возвращает текст", text == "привет" and len(PROCS) == n + 1, (text, len(PROCS), n))
    check("пока stt_server читает звук, выгрузка не срабатывает", seen.get("busy", 0) >= 1 and seen.get("reap") is False and seen.get("up") is True, seen)
    check("после распознавания счётчик занятости снят", B.WHISPER["busy"] == 0)

    # ---------- GigaAM: заранее не грузим, запасной whisper — когда видеокарта не ответила ----------
    B.ENV["STT_ENGINE"] = "gigaam"
    reset_whisper()
    n = len(PROCS)
    check("GigaAM: микрофон заранее whisper не поднимает", B.whisper_arm() is False and len(PROCS) == n)
    B.stt_gpu = lambda *a, **k: "от гигаам"
    check("GigaAM распознала — whisper молчит", B.stt(b"OggSfake") == "от гигаам" and len(PROCS) == n)
    B.stt_gpu = lambda *a, **k: None
    check("GigaAM не ответила — whisper поднимается как запасной", B.stt(b"OggSfake") == "привет" and len(PROCS) == n + 1, len(PROCS))
    B.ENV.pop("STT_ENGINE", None)

    # ---------- самопроверка не поднимает и не считает сон поломкой ----------
    B._ollama_ok = lambda: True
    B.installed = lambda: list(B.MODELS[:1]) + [B.EMBED_MODEL]
    B.http_json = lambda *a, **k: {"models": []}
    B._comfy_ok = lambda: False
    B.kb_sync = lambda *a, **k: (0, 0)
    reset_whisper()
    n = len(PROCS)
    rep, fixed, bad = B.self_check(fix=True, comfy=False)
    check("самопроверка не запускает whisper", len(PROCS) == n, len(PROCS))
    check("спящий whisper — не поломка",
          any(x.startswith("✅") and "распознавание загрузится с записью" in x for x in rep)
          and not any("whisper" in x.lower() for x in bad) and not any("распознаван" in x for x in fixed), (rep, bad, fixed))
    UP[0] = True
    rep, _, bad = B.self_check(fix=True, comfy=False)
    check("поднятый whisper в самопроверке на месте и снова не запускается",
          any(x.startswith("✅") and "синтез и распознавание на месте" in x for x in rep) and len(PROCS) == n and not any("whisper" in x.lower() for x in bad),
          (rep, bad))
    check("в коде самопроверки нет запуска whisper", "whisper_server" not in inspect.getsource(B.self_check))

    # ---------- шар ----------
    arms = []
    _arm = B.whisper_arm

    def wrapped_arm():
        arms.append(1)
        return _arm()

    B.whisper_arm = wrapped_arm
    B.comfy_sleep = lambda: None
    B.espeech_ready = lambda: False
    B.voice_qwen4 = lambda: True
    B._loaded_models = lambda: []
    B.STATE["game"] = True
    B.talk_warm()
    check("в режиме игры шар whisper не трогает", arms == [])
    B.STATE["game"] = False
    B.talk_warm()
    check("открытие шара греет whisper", arms == [1] and wait_arm(), arms)

    # ---------- страница ----------
    html = open(os.path.join(ROOT, "web", "index.html"), encoding="utf-8").read()
    mic = html.split('$("mic").addEventListener', 1)[1].split("голосовой режим", 1)[0]
    app_src = open(os.path.join(ROOT, "app.py"), encoding="utf-8").read()
    check("веб: прогрев в обработчике микрофона, раньше отправки записи",
          'api("api/voice/warm"' in mic and mic.find('api("api/voice/warm"') < mic.find('api("api/voice",'))
    check("api/voice/warm зовёт whisper_arm", 'path == "api/voice/warm"' in app_src and "whisper_arm" in app_src)
    s, _ = A.api("POST", "api/voice/warm", {}, {}, {})
    check("без входа микрофон не греет", s == 401)
except Exception:
    traceback.print_exc()
    PROB.append("исключение")

print("РАСПОЗНАВАНИЕ WHISPER: провалов", len(PROB), PROB)
os._exit(1 if PROB else 0)
