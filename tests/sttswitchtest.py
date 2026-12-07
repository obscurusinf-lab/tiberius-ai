"""Переключатель распознавания (stt_switch.py + voice-*.bat): правка одной строки .env, откат при неудачной установке, состав файлов.
Без Windows и без PyTorch: pip и python окружения голоса подменяются заглушкой."""
import os, re, shutil, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
sys.path.insert(0, ROOT)
import stt_switch as W  # noqa: E402

PROB = []


def check(name, cond, extra=""):
    print(("OK   " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
    if not cond:
        PROB.append(name)


say_log = []
W.say = lambda *a: say_log.append(" ".join(str(x) for x in a))

# 1. правка строки
base = "TELEGRAM_TOKEN=123:ABC\r\n# комментарий STT_ENGINE=whisper\r\nOLLAMA_MODEL=gemma4:12b\r\nTHINK=1\r\n".encode("utf-8")
out, ch = W.set_env_line(base, "gigaam")
check("добавление: строка в конце, остальное байт в байт", ch and out == base + b"STT_ENGINE=gigaam\r\n", out)
out2, ch2 = W.set_env_line(out, "gigaam")
check("повтор того же — без изменений (идемпотентно)", not ch2 and out2 == out)
out3, ch3 = W.set_env_line(out, "whisper")
check("замена: меняется только эта строка", ch3 and out3 == base + b"STT_ENGINE=whisper\r\n", out3)
check("комментарий с STT_ENGINE не тронут", b"# \xd0\xba\xd0\xbe\xd0\xbc\xd0\xbc\xd0\xb5\xd0\xbd\xd1\x82\xd0\xb0\xd1\x80\xd0\xb8\xd0\xb9 STT_ENGINE=whisper\r\n" in out3)
mid = b"A=1\nSTT_ENGINE=whisper\nB=2\n"
check("замена посреди файла: порядок и LF сохраняются", W.set_env_line(mid, "gigaam")[0] == b"A=1\nSTT_ENGINE=gigaam\nB=2\n")
check("пробелы вокруг = понимает", W.set_env_line(b"STT_ENGINE = whisper\r\nX=1\r\n", "gigaam")[0] == b"STT_ENGINE=gigaam\r\nX=1\r\n")
check("похожий ключ (STT_ENGINE2) не трогает", W.set_env_line(b"STT_ENGINE2=x\r\n", "gigaam")[0] == b"STT_ENGINE2=x\r\nSTT_ENGINE=gigaam\r\n")
check("нет перевода строки в конце — добавляется тем же стилем", W.set_env_line(b"A=1\r\nB=2", "gigaam")[0] == b"A=1\r\nB=2\r\nSTT_ENGINE=gigaam\r\n")
check("пустой файл", W.set_env_line(b"", "whisper")[0] == b"STT_ENGINE=whisper\r\n")
check("дубль строки — обе получают значение", W.set_env_line(b"STT_ENGINE=a\r\nX=1\r\nSTT_ENGINE=b\r\n", "gigaam")[0] == b"STT_ENGINE=gigaam\r\nX=1\r\nSTT_ENGINE=gigaam\r\n")
check("чтение значения — как в bot.py (последнее активное)", W.read_env_value(b"STT_ENGINE=a\r\n# STT_ENGINE=z\r\nSTT_ENGINE=b\r\n") == "b" and W.read_env_value(b"A=1") is None)

# 2. файл .env: копия, запись, идемпотентность
d = tempfile.mkdtemp()
env = os.path.join(d, ".env")
open(env, "wb").write(base)
check("write_env: добавил", W.write_env(env, "gigaam") and open(env, "rb").read() == base + b"STT_ENGINE=gigaam\r\n")
baks = [f for f in os.listdir(d) if f.startswith(".env.bak-")]
check("write_env: копия старого .env рядом, байт в байт", len(baks) == 1 and open(os.path.join(d, baks[0]), "rb").read() == base)
check("write_env: повтор — файл не меняется, лишней копии нет", not W.write_env(env, "gigaam") and len([f for f in os.listdir(d) if f.startswith(".env.bak-")]) == 1)
check("write_env: нет временных файлов", not os.path.exists(env + ".tmp"))

# 3. установка: заглушка вместо python/pip
class R:
    def __init__(self, code=0, out=""):
        self.returncode, self.stdout, self.stderr = code, out.encode(), b""


def fake_runner(fail_on=None, have=()):
    """заглушка python окружения голоса: `-c код` — проверки импорта, `-m pip install …` — установка; после успешной установки GigaAM импортируется"""
    calls, st = [], {"gigaam": "gigaam" in have, "torchaudio": "torchaudio" in have}

    def run(cmd, **kw):
        calls.append(cmd)
        s = " ".join(cmd[1:])
        if fail_on and fail_on in s:
            return R(1, f"ERROR при «{fail_on}»")
        if cmd[1] == "-c":
            code = cmd[2]
            if code.startswith("import torch;"):
                return R(0, "UserWarning: что-то про 1.2.3 torch\n2.9.1+cu128\n")
            if code.startswith("import gigaam"):
                return R(0, "ok") if st["gigaam"] and st["torchaudio"] else R(1, "ModuleNotFoundError: gigaam")
            if code == "import torchaudio":
                return R(0) if st["torchaudio"] else R(1, "No module named torchaudio")
        if "pip install" in s:
            if "torchaudio==" in s:
                st["torchaudio"] = True
            if "GigaAM" in s and ".zip" in s:
                st["gigaam"] = True
        return R(0)
    return run, calls


py = sys.executable  # любой существующий файл
base0 = base
base = base0 + b"TTS_PY=" + py.encode() + b"\r\n"  # дальше .env указывает на «окружение голоса» (существующий файл)
run, calls = fake_runner()
ok, msg = W.install_gigaam(py, run)
joined = [" ".join(c) for c in calls]
check("установка: успех", ok, msg)
check("установка: zip с коммитом e9bbf2e и --no-deps", any("--no-deps" in j and "archive/e9bbf2e773eedd217c6f0d3b89b9728c41332b7d.zip" in j for j in joined), joined)
check("установка: нужные зависимости", any(all(x in j for x in ("hydra-core==1.3.*", "omegaconf==2.3.*", "sentencepiece", "tqdm", "soundfile")) for j in joined))
check("установка: torchaudio в тон torch с индексом CUDA (--no-deps)", any("torchaudio==2.9.1" in j and "--no-deps" in j and "whl/cu128" in j for j in joined), joined)
check("установка: в конце проверка импорта", "import gigaam" in joined[-1])

run, calls = fake_runner(have=("torchaudio",))
W.install_gigaam(py, run)
check("torchaudio есть — не ставится", not any("torchaudio==" in " ".join(c) for c in calls))
run, calls = fake_runner(have=("gigaam", "torchaudio"))
ok, msg = W.install_gigaam(py, run)
check("GigaAM уже стоит — pip не зовём (идемпотентно)", ok and not any(" install " in " ".join(c) for c in calls), [" ".join(c) for c in calls])
check("torch 2.9.1+cpu: индекс cpu", "https://download.pytorch.org/whl/cpu" in W.torchaudio_cmd(py, "2.9.1+cpu"))
check("torch без CUDA-суффикса: индекс не добавляется", "--index-url" not in W.torchaudio_cmd(py, "2.9.1") and "torchaudio==2.9.1" in W.torchaudio_cmd(py, "2.9.1"))

# регрессия: на Windows вывод процесса — «2.11.0+cu128\r\n»; старый re.M + $ его не видел
crlf = "2.11.0+cu128\r\n"
check("регрессия: старый якорь $ не видит версию перед \r", __import__("re").findall(r"^\d+\.\d+(?:\.\d+)?(?:\+\w+)?$", crlf, __import__("re").M) == [])
check("версия PyTorch из CRLF (как на ноуте, 2.11.0+cu128)", W.torch_version(crlf) == "2.11.0+cu128")
check("версия PyTorch из предупреждения + CRLF", W.torch_version("UserWarning: Failed to initialize NumPy\r\n2.11.0+cu128\r\n") == "2.11.0+cu128")
check("clean_out: байты с CRLF → обычные переводы строк", W.clean_out(b"2.11.0+cu128\r\n") == "2.11.0+cu128\n")
check("has_line: «ok» с CRLF", W.has_line("ok\r\n") and W.has_line(b"ok\r\n") and not W.has_line("book\r\n") and not W.has_line("not ok\r\n"))

def crlf_runner():
    """как Windows: stdout процесса заканчивается на \r\n"""
    run, calls = fake_runner()
    def wrap(cmd, **kw):
        r = run(cmd, **kw)
        if isinstance(r.stdout, bytes) and b"\n" in r.stdout and b"\r\n" not in r.stdout:
            r.stdout = r.stdout.replace(b"\n", b"\r\n")
        return r
    return wrap, calls

run, calls = crlf_runner()
ok, msg = W.install_gigaam(py, run)
joined = [" ".join(c) for c in calls]
check("установка при CRLF в выводе torch: успех, torchaudio==2.11 нет, стоит 2.9.1+cu128", ok and any("torchaudio==2.9.1" in j and "whl/cu128" in j for j in joined), (ok, msg, joined))
run, calls = fake_runner(have=("gigaam", "torchaudio"))
def crlf_ok(cmd, **kw):
    r = run(cmd, **kw)
    if isinstance(r.stdout, bytes):
        r.stdout = r.stdout.replace(b"\n", b"\r\n") if r.stdout else b"ok\r\n"
    return r
ok, msg = W.install_gigaam(py, crlf_ok)
check("уже установлена: ok с CRLF считается успехом, pip не зовём", ok and msg == "уже установлена" and not any(" install " in " ".join(c) for c in calls), (ok, msg))

ok, msg = W.install_gigaam(os.path.join(d, "нет", "python.exe"), fake_runner()[0])
check("нет окружения голоса — отказ с русским сообщением", not ok and "TTS_PY" in msg and "Не нашёл" in msg, msg)

# сбои установки → .env не меняется, код 1, сообщение по-русски
for label, failing in [("zip", "e9bbf2e773eedd217c6f0d3b89b9728c41332b7d.zip"), ("зависимости", "hydra-core"), ("torchaudio", "torchaudio==")]:
    open(env, "wb").write(base)
    for f in os.listdir(d):
        if f.startswith(".env.bak"):
            os.remove(os.path.join(d, f))
    say_log.clear()
    run, _ = fake_runner(fail_on=failing)
    rc = W.cmd_gigaam(env, run)
    check(f"сбой установки ({label}): код 1, .env не тронут, копий нет",
          rc == 1 and open(env, "rb").read() == base and not [f for f in os.listdir(d) if f.startswith(".env.bak")], (rc, say_log))
    check(f"сбой установки ({label}): понятное сообщение", any("НЕ ВЫШЛО" in l for l in say_log) and any("остаётся на Whisper" in l for l in say_log), say_log)

# импорт не прошёл после установки
open(env, "wb").write(base)
state = {"n": 0}


def bad_import(cmd, **kw):
    if cmd[1] == "-c" and cmd[2].startswith("import torch;"):
        return R(0, "2.9.1+cu128")
    if cmd[1] == "-c" and cmd[2].startswith("import gigaam"):
        return R(1, "ImportError: DLL load failed")
    return R(0)


say_log.clear()
check("импорт после установки не прошёл: .env не тронут, код 1",
      W.cmd_gigaam(env, bad_import) == 1 and open(env, "rb").read() == base and any("не импортируется" in l for l in say_log), say_log)

# успех: .env переключён, код 0; повтор — 10
open(env, "wb").write(base)
run, _ = fake_runner()
check("успех: код 0, STT_ENGINE=gigaam", W.cmd_gigaam(env, run) == 0 and W.read_env_value(open(env, "rb").read()) == "gigaam")
run, _ = fake_runner(have=("gigaam", "torchaudio"))
check("повтор: код 10 (уже включена)", W.cmd_gigaam(env, run) == 10)
check("откат на Whisper: код 0, одна строка", W.cmd_whisper(env) == 0 and open(env, "rb").read() == base + b"STT_ENGINE=whisper\r\n")
check("откат повторно: код 10", W.cmd_whisper(env) == 10)
check("TTS_PY из .env берётся, иначе путь по умолчанию",
      W.read_env_value(b"TTS_PY=D:\\v\\python.exe\r\n", "TTS_PY") == "D:\\v\\python.exe" and W.DEFAULT_PY == r"C:\AI\tts\venv\Scripts\python.exe")
check("нет .env — код 1, файл не создаётся", W.cmd_gigaam(os.path.join(d, "нет.env")) == 1 and W.cmd_whisper(os.path.join(d, "нет.env")) == 1 and not os.path.exists(os.path.join(d, "нет.env")))

# 4. через командную строку, как зовёт .bat
open(env, "wb").write(base)
r = subprocess.run([sys.executable, os.path.join(ROOT, "stt_switch.py"), "whisper", "--env", env], capture_output=True)
check("командная строка: whisper → код 0, русский вывод", r.returncode == 0 and "Готово" in r.stdout.decode("utf-8"), r.stdout[-200:])
r = subprocess.run([sys.executable, os.path.join(ROOT, "stt_switch.py"), "whisper", "--env", env], capture_output=True)
check("командная строка: повтор → код 10", r.returncode == 10)
r = subprocess.run([sys.executable, os.path.join(ROOT, "stt_switch.py"), "gigaam", "--env", env], capture_output=True, env=dict(os.environ, PYTHONIOENCODING="utf-8"))
open(env, "rb").read()
shutil.rmtree(d, ignore_errors=True)

# 5. .bat: кодировка, вызовы, перезапуск
def bat(n):
    return open(os.path.join(ROOT, n), "rb").read()


names = ["voice-gigaam.bat", "voice-whisper.bat", "voice-shortcuts.bat", "restart-stop-all-start-all.bat"]
for n in names:
    b = bat(n)
    t = b.decode("utf-8")
    check(f"{n}: UTF-8 без BOM, переводы строк CRLF, chcp 65001", not b.startswith(b"\xef\xbb\xbf") and b.count(b"\n") == b.count(b"\r\n") and "chcp 65001" in t.splitlines()[1])
g, w, rs = bat("voice-gigaam.bat").decode(), bat("voice-whisper.bat").decode(), bat("restart-stop-all-start-all.bat").decode()
check("voice-gigaam.bat зовёт stt_switch.py gigaam и перезапускает только при коде 0",
      "stt_switch.py gigaam" in g and 'if "%RC%"=="0" goto ok' in g and g.index(":ok") > g.index("pause") and "restart-stop-all-start-all.bat" in g.split(":ok")[1] and "restart-stop-all-start-all" not in g.split(":ok")[0])
check("voice-whisper.bat зовёт stt_switch.py whisper и перезапускает только при коде 0",
      "stt_switch.py whisper" in w and 'if "%RC%"=="0" goto ok' in w and "restart-stop-all-start-all.bat" in w.split(":ok")[1] and "restart-stop-all-start-all" not in w.split(":ok")[0])
check("перезапуск: как ярлыки — stop-all.bat, потом start-all.bat; в имени есть stop-all (stop-all.bat не убивает такой процесс)",
      rs.index("stop-all.bat") < rs.index("start-all.bat") and "stop-all" in "restart-stop-all-start-all.bat")
check("UTF-8 в консоли: PYTHONUTF8 и PYTHONIOENCODING", all("PYTHONUTF8=1" in x and "PYTHONIOENCODING=utf-8" in x for x in (g, w)))
check("ярлыки: GigaAM и Whisper на рабочем столе", all(x in bat("voice-shortcuts.bat").decode() for x in ("Тиберий - голос GigaAM.lnk", "Тиберий - голос Whisper.lnk", "voice-gigaam.bat", "voice-whisper.bat")))

# 6. файлы доезжают на ноут обновлением с GitHub (CODE_FILES в bot.py)
botsrc = open(os.path.join(ROOT, "bot.py"), encoding="utf-8").read()
m = re.search(r"^CODE_FILES = \((.*?)\)", botsrc, re.S | re.M)
listed = re.findall(r'"([^"]+)"', m.group(1)) if m else []
check("CODE_FILES: сервер голоса, переключатель и .bat", all(n in listed for n in ["tts_server.py", "stt_switch.py"] + names), listed)
check("все эти файлы лежат в репозитории и меньше 5 МБ", all(os.path.exists(os.path.join(ROOT, n)) and os.path.getsize(os.path.join(ROOT, n)) < 5 * 1024 * 1024 for n in ["tts_server.py", "stt_switch.py"] + names))

print("ПЕРЕКЛЮЧАТЕЛЬ ГОЛОСА: провалов", len(PROB), PROB)
os._exit(1 if PROB else 0)
