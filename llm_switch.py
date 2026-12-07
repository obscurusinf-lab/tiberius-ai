# -*- coding: utf-8 -*-
"""Мозг Тиберия: Qwen4-35B-A3B через llama.cpp (llama-server) <-> Gemma через Ollama (LLM_ENGINE в .env).
Запускают llm-qwen4.bat и llm-gemma.bat; бот берёт отсюда же команду запуска сервера (server_cmd).

  python llm_switch.py qwen4   — один раз качает llama.cpp и модель (~32 ГБ), запускает llama-server, проверяет ответ
                                  и только потом пишет LLM_ENGINE=llamacpp
  python llm_switch.py gemma   — пишет LLM_ENGINE=ollama и закрывает llama-server (ничего не удаляет)

Правится одна строка LLM_ENGINE, остальные байты .env не меняются; перед правкой — копия .env.bak-<время>.
Код выхода: 0 — .env изменён (нужен перезапуск), 10 — уже так и стоит, 1 — ошибка (.env не тронут).

Настройки в .env (все необязательны):
  LLAMA_PORT=8081        порт сервера (только 127.0.0.1)
  LLAMA_CTX=32768        окно контекста (32768–65536; больше — больше памяти)
  LLAMA_CPU_MOE=40       сколько слоёв экспертов держать в обычной памяти (из 40); auto — автоподбор llama.cpp (--fit)
  LLAMA_MOE_CACHE=5120   МиБ видеопамяти под кэш частых экспертов (--moe-cache-mib); 0 — без кэша
  LLAMA_UBATCH=2048      порция чтения запроса (-ub/-b): длинные запросы с базой читаются вдвое быстрее; 0 — как в llama.cpp
  LLAMA_MTP=1            сколько слов угадывать встроенной головой MTP (--spec-type draft-mtp); 0 — выключить
  LLAMA_LOAD_MODE=none   none — веса читаются в память целиком (быстрее ответ); mmap — с диска по требованию; auto — как в llama.cpp
  LLAMA_FIT_TARGET=2048  сколько МиБ видеопамяти оставлять свободными при LLAMA_CPU_MOE=auto
  LLAMA_MODEL=           свой .gguf (первый файл, если их несколько) — тогда модель не качается
  LLAMA_DIR=             куда ставить (по умолчанию папка llm рядом с ботом)
  LLAMA_ARGS=            дополнительные ключи llama-server
  HF_ENDPOINT=           зеркало Hugging Face, если huggingface.co не открывается
"""
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from stt_switch import set_env_line, read_env_value, clean_out  # noqa: E402  правка .env и чистка вывода процессов — как у голоса

KEY = "LLM_ENGINE"
ALIAS = "qwen4"
NAME = "Qwen4-35B-A3B"
NOWIN = 0x08000000 if os.name == "nt" else 0

# llama.cpp: закреплённая сборка (первая с Qwen4 — b12969; b13002 от 05.12.2026). Размеры и sha256 — из выпуска на GitHub.
LLAMA_BUILD = "b13002"
LLAMA_URL = f"https://github.com/ggml-org/llama.cpp/releases/download/{LLAMA_BUILD}/"
# варианты по порядку: CUDA 13.5 (RTX 50xx, нужен свежий драйвер NVIDIA) → Vulkan (если CUDA не завелась)
VARIANTS_WIN = [
    ("cuda-13.5", [("llama-b13002-bin-win-cuda-13.5-x64.zip", 234802822, "6832737cef4694f480438af4bca69c059f439680ef54f900db47fbe606c23b84"),
                   ("cudart-llama-bin-win-cuda-13.5-x64.zip", 426314199, "c2bf4cc202bfbaaa7a0b75f5082457c3811326947bb216059b72839d844e9cba")]),
    ("vulkan", [("llama-b13002-bin-win-vulkan-x64.zip", 38612643, "3729ce9cdafa2d819e2c9cdbbcec3332666170201ce9d6924d84e99046dc124d")]),
]
VARIANTS_LINUX = [  # не для ноута — для проверки на Linux
    ("linux-cpu", [("llama-b13002-bin-ubuntu-x64.tar.gz", 23788288, "8d88cbbc5b1b9aa4071163146145c8099e3fb920c9b95dcb8c2efabc1f3a0bbf")]),
]
# модель: unsloth/Qwen4-35B-A3B-GGUF, сжатие UD-IQ4_XS, закреплённая ревизия. Два файла: веса 20,5 ГБ + таблица engram 11,5 ГБ
HF_REPO = "unsloth/Qwen4-35B-A3B-GGUF"
HF_REV = "85a51187d937d87d799be9a10fa30732ee31432c"
MODEL_FILES = [
    ("UD-IQ4_XS/Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf", 20516282464, "513d029c8c267ee07c9d6742dd9958629bb73d4046604524ce3a6734b813120c"),
    ("UD-IQ4_XS/Qwen4-35B-A3B-UD-IQ4_XS-00002-of-00002.gguf", 11520258240, "419b93856e79a6f2338160d98d3b6b75042c57786af92c3010405b7b808dc4b4"),
]
GB = 1024 ** 3


def say(*a):
    print(*a, flush=True)


def human(n):
    return f"{n / GB:.1f} ГБ" if n >= GB else f"{n / 1024 ** 2:.0f} МБ"


# ---------- настройки ----------
def config(env, here=HERE):
    """ENV (словарь из .env) → настройки сервера"""
    d = env.get("LLAMA_DIR") or os.path.join(here, "llm")
    return {
        "dir": d,
        "model_dir": os.path.join(d, "models"),
        "model": env.get("LLAMA_MODEL") or "",
        "port": int(env.get("LLAMA_PORT") or 8081),
        "ctx": int(env.get("LLAMA_CTX") or 32768),
        "cpu_moe": (env.get("LLAMA_CPU_MOE") or "40").strip(),
        "moe_cache": int(env.get("LLAMA_MOE_CACHE") or 5120),
        "ubatch": int(env.get("LLAMA_UBATCH") or 2048),
        "mtp": int(env.get("LLAMA_MTP") or 1),
        "load_mode": (env.get("LLAMA_LOAD_MODE") or "none").strip().lower(),
        "fit_target": int(env.get("LLAMA_FIT_TARGET") or 2048),
        "args": env.get("LLAMA_ARGS") or "",
        "mmproj": (env.get("LLAMA_MMPROJ") or "").strip(),
        "mmproj_gpu": (env.get("LLAMA_MMPROJ_OFFLOAD") or "").strip() == "1",
        "hf": (env.get("HF_ENDPOINT") or "https://huggingface.co").rstrip("/"),
        "wait": int(env.get("LLAMA_START_WAIT") or 900),
    }


def model_path(cfg):
    return cfg["model"] or os.path.join(cfg["model_dir"], os.path.basename(MODEL_FILES[0][0]))


def variants():
    return VARIANTS_WIN if os.name == "nt" else VARIANTS_LINUX


def exe_name():
    return "llama-server.exe" if os.name == "nt" else "llama-server"


def variant_dir(cfg, name):
    return os.path.join(cfg["dir"], f"llama-{LLAMA_BUILD}-{name}")


def find_server(cfg):
    """путь к llama-server: сначала проверенный вариант (llm/engine.txt), потом любой установленный"""
    names = []
    try:
        names.append(open(os.path.join(cfg["dir"], "engine.txt"), encoding="utf-8").read().strip())
    except OSError:
        pass
    names += [n for n, _ in variants()]
    for n in names:
        root = variant_dir(cfg, n)
        for dp, _, files in os.walk(root):
            if exe_name() in files:
                return os.path.join(dp, exe_name())
    return None


def mmproj_path(cfg):
    """файл зрения (mmproj) из LLAMA_MMPROJ, если он указан и лежит на месте; иначе None — сервер запускается без зрения"""
    p = (cfg.get("mmproj") or "").strip()
    return p if p and os.path.isfile(p) else None


def server_cmd(cfg, exe):
    """команда llama-server: эксперты MoE — в обычной памяти (--n-cpu-moe), частые — в кэше на видеокарте, engram — с диска.
    Автоподбор (--fit) с -ot не работает: llama.cpp пишет «tensor_buft_overrides already set by user, abort» и кладёт
    все слои в видеокарту — на 12 ГБ 7,7 ГБ уезжали в общую память Windows, и ответ шёл 5 ток/с вместо 76 (замер tools/llm_bench.py)"""
    cmd = [exe, "-m", model_path(cfg), "--host", "127.0.0.1", "--port", str(cfg["port"]), "--alias", ALIAS,
           "-c", str(cfg["ctx"]), "--parallel", "1", "--jinja", "-fa", "on", "-ctk", "q8_0", "-ctv", "q8_0",
           *(["--mmproj", mmproj_path(cfg)] + ([] if cfg.get("mmproj_gpu") else ["--no-mmproj-offload"]) if mmproj_path(cfg) else ["--no-mmproj"]),
           "--lazy-mode", "on", "-ot", "per_layer_token_embd=CPU", "--top-k", "20", "--min-p", "0"]
    if cfg["cpu_moe"] and cfg["cpu_moe"] != "auto":
        cmd += ["--fit", "off", "-ngl", "all", "--n-cpu-moe", cfg["cpu_moe"]]
        if cfg.get("moe_cache"):
            cmd += ["--moe-cache-mib", str(cfg["moe_cache"])]
    else:
        cmd += ["--fit", "on", "--fit-target", str(cfg["fit_target"])]
    if cfg.get("ubatch"):
        cmd += ["-ub", str(cfg["ubatch"]), "-b", str(cfg["ubatch"])]
    if cfg.get("mtp"):
        cmd += ["--spec-type", "draft-mtp", "--spec-draft-n-max", str(cfg["mtp"])]
    if cfg.get("load_mode") in ("none", "mmap"):
        cmd += ["--load-mode", cfg["load_mode"]]
    return cmd + shlex.split(cfg["args"], posix=os.name != "nt")


# ---------- .env ----------
def write_env(path, value, key=KEY):
    """→ True, если файл изменён. Копия .env.bak-<время> рядом; запись через временный файл."""
    data = open(path, "rb").read()
    out, changed = set_env_line(data, value, key)
    if not changed:
        return False
    bak = f"{path}.bak-{time.strftime('%Y%m%d-%H%M%S')}"
    shutil.copy2(path, bak)
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(out)
    os.replace(tmp, path)
    say(f"    копия старого .env: {bak}")
    return True


def read_env(path):
    env = {}
    for ln in open(path, "rb").read().decode("utf-8-sig", "replace").splitlines():
        ln = ln.strip()
        if ln and not ln.startswith("#") and "=" in ln:
            k, v = ln.split("=", 1)
            env[k.strip()] = v.strip()
    return env


# ---------- скачивание ----------
def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(8 << 20), b""):
            h.update(b)
    return h.hexdigest()


def is_done(path, size, sha):
    """файл уже скачан и проверен (рядом метка .ok с sha256)"""
    try:
        return os.path.getsize(path) == size and open(path + ".ok", encoding="utf-8").read().strip() == sha
    except OSError:
        return False


def download(url, path, size, sha, opener=None):
    """докачка в .part (продолжает с места обрыва), проверка размера и sha256 → (ok, сообщение)"""
    if is_done(path, size, sha):
        return True, "уже скачан"
    os.makedirs(os.path.dirname(path), exist_ok=True)
    part = path + ".part"
    have = os.path.getsize(part) if os.path.exists(part) else 0
    if have > size:
        os.remove(part)
        have = 0
    opener = opener or urllib.request.build_opener()
    name = os.path.basename(path)
    for attempt in range(6):
        if have >= size:
            break
        req = urllib.request.Request(url, headers={"User-Agent": "tiberius-llm-switch", **({"Range": f"bytes={have}-"} if have else {})})
        try:
            with opener.open(req, timeout=60) as r:
                if have and getattr(r, "status", 200) != 206:
                    have = 0  # сервер не умеет докачку — сначала
                with open(part, "ab" if have else "wb") as f:
                    shown, t0 = -1, time.time()
                    while True:
                        b = r.read(4 << 20)
                        if not b:
                            break
                        f.write(b)
                        have += len(b)
                        pct = int(have * 100 / size)
                        if pct // 5 != shown // 5:
                            shown = pct
                            say(f"    {name}: {pct}% ({human(have)} из {human(size)})")
        except (urllib.error.URLError, OSError, TimeoutError) as e:
            say(f"    обрыв ({e}) — продолжаю с {have / GB:.2f} ГБ")
            time.sleep(min(30, 3 * (attempt + 1)))
    if have != size:
        return False, f"{name}: скачалось {have} байт из {size} (нужен интернет; запусти ещё раз — продолжит с места обрыва)"
    say(f"    проверяю {name} (sha256)…")
    got = sha256(part)
    if got != sha:
        os.remove(part)
        return False, f"{name}: файл битый (sha256 не совпал) — удалил, запусти ещё раз"
    os.replace(part, path)
    with open(path + ".ok", "w", encoding="utf-8") as f:
        f.write(sha)
    return True, "скачан"


def free_bytes(path):
    p = path
    while not os.path.exists(p):
        p = os.path.dirname(p) or "."
    return shutil.disk_usage(p).free


def need_bytes(cfg, files):
    """сколько ещё скачать: [(путь, размер, sha)] — без готовых, с учётом начатых .part"""
    n = 0
    for p, size, sha in files:
        if not is_done(p, size, sha):
            n += size - (os.path.getsize(p + ".part") if os.path.exists(p + ".part") else 0)
    return n


def unpack(archive, dest):
    os.makedirs(dest, exist_ok=True)
    if archive.endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            z.extractall(dest)
    else:
        with tarfile.open(archive) as t:
            t.extractall(dest, filter="data") if hasattr(tarfile, "data_filter") else t.extractall(dest)
    for dp, _, files in os.walk(dest):  # на Linux — права на запуск
        for f in files:
            if f.startswith("llama-server") and os.name != "nt":
                os.chmod(os.path.join(dp, f), 0o755)


def install_variant(cfg, name, assets, dl=download):
    """скачать и распаковать вариант llama.cpp → (путь к llama-server | None, сообщение)"""
    root = variant_dir(cfg, name)
    arch = os.path.join(cfg["dir"], "downloads")
    for fn, size, sha in assets:
        ok, msg = dl(LLAMA_URL + fn, os.path.join(arch, fn), size, sha)
        if not ok:
            return None, msg
        mark = os.path.join(root, fn + ".unpacked")
        if not os.path.exists(mark):
            unpack(os.path.join(arch, fn), root)
            open(mark, "w").close()
    for dp, _, files in os.walk(root):
        if exe_name() in files:
            return os.path.join(dp, exe_name()), "готов"
    return None, f"в архиве {name} нет {exe_name()}"


# ---------- сервер ----------
def _get(url, timeout=5):
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url, timeout=timeout) as r:
        return r.status, r.read()


def health(port):
    try:
        st, b = _get(f"http://127.0.0.1:{port}/health", 3)
        return st == 200 and b'"ok"' in b
    except Exception:
        return False


def test_chat(port, timeout=600):
    """короткий вопрос серверу → (ok, текст ответа или ошибка, скорость ток/с)"""
    body = {"model": ALIAS, "messages": [{"role": "user", "content": "Ответь одним словом: какого цвета небо днём?"}],
            "max_tokens": 64, "temperature": 0, "reasoning_effort": "none", "chat_template_kwargs": {"enable_thinking": False}}
    req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=timeout) as r:
            j = json.loads(r.read().decode("utf-8"))
        text = (j["choices"][0]["message"].get("content") or "").strip()
        speed = (j.get("timings") or {}).get("predicted_per_second")
        return bool(text), text or "пустой ответ", speed
    except Exception as e:
        return False, repr(e), None


def start_server(cfg, exe, log_path=None):
    """запустить llama-server в фоне (без окна) → Popen"""
    log_path = log_path or os.path.join(cfg["dir"], "llama-server.log")
    os.makedirs(os.path.dirname(log_path), exist_ok=True)
    out = open(log_path, "a", encoding="utf-8", errors="replace")
    out.write(f"\n==== {time.strftime('%Y-%m-%d %H:%M:%S')} {' '.join(server_cmd(cfg, exe))}\n")
    out.flush()
    return subprocess.Popen(server_cmd(cfg, exe), cwd=os.path.dirname(exe), stdout=out, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL, creationflags=NOWIN)


def wait_ready(proc, port, sec):
    """→ (ok, причина). Ждёт /health, пока процесс жив"""
    end, last = time.time() + sec, time.time()
    while time.time() < end:
        if health(port):
            return True, ""
        if proc is not None and proc.poll() is not None:
            return False, f"llama-server закрылся с кодом {proc.returncode}"
        if time.time() - last > 20:
            last = time.time()
            say("    загружается…")
        time.sleep(1)
    return False, f"llama-server не ответил за {sec} с"


def log_tail(cfg, n=15):
    try:
        return "\n".join(open(os.path.join(cfg["dir"], "llama-server.log"), encoding="utf-8", errors="replace").read().splitlines()[-n:])
    except OSError:
        return ""


def listening_pids(netstat_out, port):
    """PID процессов, которые слушают порт, из вывода «netstat -ano» (в т.ч. с \r\n, как на Windows)."""
    pids = []
    for ln in clean_out(netstat_out).splitlines():
        f = ln.split()
        if len(f) >= 5 and f[1].endswith(f":{port}") and f[3].upper() == "LISTENING" and f[4].isdigit():
            pids.append(f[4])
    return pids


def stop_server(port, proc=None):
    """закрыть llama-server: свой процесс, а на Windows — того, кто слушает порт"""
    if proc is not None and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(15)
        except Exception:
            proc.kill()
    if os.name == "nt":
        try:
            out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True, encoding="cp866", errors="replace",
                                 timeout=15, creationflags=NOWIN).stdout
            for pid in listening_pids(out, port):
                subprocess.run(["taskkill", "/PID", pid, "/F"], capture_output=True, timeout=15, creationflags=NOWIN)
        except Exception:
            pass


# ---------- команды ----------
def env_path(args):
    for i, a in enumerate(args):
        if a == "--env" and i + 1 < len(args):
            return args[i + 1]
    return os.path.join(HERE, ".env")


def fail(msg, cfg=None):
    say("\nНЕ ВЫШЛО: " + msg)
    if cfg:
        t = log_tail(cfg)
        if t:
            say("\nКонец журнала llama-server (llm/llama-server.log):\n" + t)
    say("\nНастройки не менял — Тиберий остаётся на Gemma, всё работает как раньше.")
    return 1


def cmd_qwen4(env_file, dl=download, start=start_server, ready=wait_ready, chat=test_chat, stop=stop_server, free=free_bytes):
    if not os.path.exists(env_file):
        say(f"Не нашёл {env_file}. Запускай из папки Тиберия (там, где .env).")
        return 1
    cfg = config(read_env(env_file), os.path.dirname(os.path.abspath(env_file)))
    say(f"Включаю мозг {NAME} (llama.cpp {LLAMA_BUILD}, порт {cfg['port']}, окно {cfg['ctx']}).")
    # 1. место на диске
    mfiles = [] if cfg["model"] else [(os.path.join(cfg["model_dir"], os.path.basename(f)), s, h) for f, s, h in MODEL_FILES]
    if cfg["model"] and not os.path.exists(cfg["model"]):
        return fail(f"LLAMA_MODEL={cfg['model']} — такого файла нет")
    vs = variants()
    lfiles = [(os.path.join(cfg["dir"], "downloads", fn), s, h) for fn, s, h in vs[0][1]]
    need = need_bytes(cfg, mfiles + lfiles) + sum(s for _, s, _ in vs[0][1]) * 2  # архивы + распакованное
    have = free(cfg["dir"])
    say(f"    нужно места: {need / GB:.1f} ГБ, свободно: {have / GB:.1f} ГБ")
    if have < need + 2 * GB:
        return fail(f"мало места на диске: нужно ещё {need / GB:.1f} ГБ (+2 ГБ запаса), свободно {have / GB:.1f} ГБ. "
                    f"Освободи место или укажи другую папку строкой LLAMA_DIR в .env")
    # 2. модель
    for (f, size, sha), (rel, _, _) in zip(mfiles, MODEL_FILES):
        say(f"Модель: {os.path.basename(f)} ({size / GB:.1f} ГБ)…")
        ok, msg = dl(f"{cfg['hf']}/{HF_REPO}/resolve/{HF_REV}/{rel}", f, size, sha)
        if not ok:
            return fail(msg)
        say("    " + msg)
    # 3. llama.cpp и пробный запуск: CUDA, не завелась — Vulkan
    err = ""
    for name, assets in vs:
        say(f"llama.cpp ({name})…")
        exe, msg = install_variant(cfg, name, assets, dl)
        if not exe:
            err = msg
            say("    " + msg)
            continue
        if health(cfg["port"]):
            say(f"    на порту {cfg['port']} уже работает сервер — закрываю, чтобы проверить заново")
            stop(cfg["port"])
            time.sleep(2)
        say(f"    запускаю llama-server и жду загрузку модели (до {cfg['wait'] // 60} мин)…")
        proc = start(cfg, exe)
        ok, why = ready(proc, cfg["port"], cfg["wait"])
        if ok:
            say("    сервер готов, задаю пробный вопрос…")
            ok, why, speed = chat(cfg["port"])
            if ok:
                say(f"    ответ: «{why[:80]}»" + (f", {speed:.1f} ток/с" if speed else ""))
        stop(cfg["port"], proc)
        if ok:
            os.makedirs(cfg["dir"], exist_ok=True)
            with open(os.path.join(cfg["dir"], "engine.txt"), "w", encoding="utf-8") as f:
                f.write(name)
            break
        err = f"{name}: {why}"
        say(f"    не вышло ({why})" + (" — пробую следующий вариант" if name != vs[-1][0] else ""))
    else:
        return fail(err or "llama.cpp не запустился", cfg)
    # 4. только теперь — .env
    if not write_env(env_file, "llamacpp"):
        say(f"Мозг {NAME} уже включён (LLM_ENGINE=llamacpp). Сервер проверен — менять нечего.")
        return 10
    say(f"Готово: {NAME} проверен, в .env стоит LLM_ENGINE=llamacpp. Сейчас Тиберий перезапустится.")
    say("Если Qwen4 не поднимется или ошибётся, Тиберий сам ответит через Gemma. Назад насовсем — ярлык «Тиберий - мозг Gemma».")
    return 0


def cmd_gemma(env_file, stop=stop_server):
    if not os.path.exists(env_file):
        say(f"Не нашёл {env_file}. Запускай из папки Тиберия (там, где .env).")
        return 1
    cfg = config(read_env(env_file), os.path.dirname(os.path.abspath(env_file)))
    cur = (read_env_value(open(env_file, "rb").read(), KEY) or "ollama").lower()
    stop(cfg["port"])
    if cur == "ollama":
        say("Уже стоит Gemma (LLM_ENGINE=ollama или строки нет). llama-server закрыт. Менять нечего.")
        return 10
    write_env(env_file, "ollama")
    say("Готово: в .env стоит LLM_ENGINE=ollama — отвечает Gemma, как раньше. Qwen4 не удалялась (папка llm). Сейчас Тиберий перезапустится.")
    return 0


def main(argv):
    if not argv or argv[0] not in ("qwen4", "gemma"):
        say(__doc__)
        return 1
    env = env_path(argv)
    try:
        return cmd_qwen4(env) if argv[0] == "qwen4" else cmd_gemma(env)
    except Exception as e:
        say(f"\nНЕ ВЫШЛО: непредвиденная ошибка {e!r}. .env мог остаться как был — копия лежит рядом (.env.bak-…).")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
