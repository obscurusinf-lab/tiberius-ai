#!/usr/bin/env python3
"""Установщик Tiberius — локальный ИИ на машине заказчика.

    python install.py                 — всё по шагам: разведка → набор моделей → подтверждение → установка
    python install.py probe           — только разведка: что за машина, что уже стоит, хватит ли места
    python install.py plan [--all]    — подобрать набор под железо (по умолчанию только коммерческие лицензии)
    python install.py install [--yes] [--dry-run]
    python install.py status          — что из плана уже стоит, чего нет (повторный запуск = докачать/починить)

Опции: --dir ПАПКА (куда ставить), --project ИМЯ, --only id1,id2 / --skip id3 (ручной выбор моделей),
--hf-mirror https://... (если huggingface.co недоступен), --proxy http://...

Только стандартная библиотека Python 3.9+. Работает на Windows, Linux и macOS.
Результаты: probe.json, plan.json и install.log в папке проекта.
"""
import argparse, ctypes, datetime, hashlib, json, os, platform, re, shutil, socket, subprocess, sys, threading, time, urllib.error, urllib.parse, urllib.request, zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)  # код Tiberius рядом с папкой studio
CATALOG = os.path.join(HERE, "catalog.json")
OS = {"Windows": "windows", "Linux": "linux", "Darwin": "mac"}.get(platform.system(), "other")
PORTS = {"ollama": 11434, "comfyui": 8188, "app": 8095}
COMFY_ZIP = "https://github.com/comfyanonymous/ComfyUI/archive/refs/heads/master.zip"
UPDATE_URL = os.environ.get("TIBERIUS_UPDATE_URL") or "https://129-101-125-92.sslip.io/tiberius-updates/open"  # сервер обновлений автора (выпуски подписаны, см. studio/release.py)


def update_host(url=None):
    """адрес сервера обновлений для честного предупреждения в мастере"""
    return urllib.parse.urlsplit(url or UPDATE_URL).netloc if (url or UPDATE_URL) else ""
TORCH_CUDA = "https://download.pytorch.org/whl/cu128"
HF_HOSTS = ["https://huggingface.co", "https://hf-mirror.com"]  # из России huggingface.co бывает недоступен — тогда зеркало
OLLAMA_SETUP = {"windows": ["https://ollama.com/download/OllamaSetup.exe",
                            "https://github.com/ollama/ollama/releases/latest/download/OllamaSetup.exe"],
                "mac": ["https://ollama.com/download/Ollama-darwin.zip",
                        "https://github.com/ollama/ollama/releases/latest/download/Ollama-darwin.zip"]}  # cu128 — нужен для RTX 50xx, работает и на 30/40
# Кто пользуется Тиберием (вопрос «кто ты» в мастере). Пишется в .env как TIBERIUS_MODE. Нет строки — как раньше (ведёт себя как «энтузиаст»).
MODES = ("family", "enthusiast")
MODE_TITLES = {"family": "Для дома и семьи", "enthusiast": "Я энтузиаст"}


def norm_mode(v):
    """'' / None → None (режим не выбран); 'family' / 'enthusiast' → как есть; всё остальное — ошибка"""
    v = v.strip().lower() if isinstance(v, str) else v
    if not v:
        return None
    if v not in MODES:
        raise ValueError(f"Неизвестный режим «{v}». Есть: {', '.join(MODES)}")
    return v


LOG = [None]
HOOK = {"say": None, "step": None, "progress": None, "net": None, "skip": None, "idle": None}  # графический установщик подписывается сюда


def net(kind, note=""):
    """событие связи для окна установки: retry — оборвалось и повторяем; ok — снова пошло"""
    if HOOK["net"]:
        HOOK["net"](kind, note)


def idle():
    """скачивание закончилось — дальше распаковка и установка: окно не должно думать, что «данные не идут»"""
    if HOOK["idle"]:
        HOOK["idle"]()


def skipped(nbytes):
    """этот файл уже скачан раньше — окно установки засчитывает его в общий объём"""
    if HOOK["skip"] and nbytes:
        HOOK["skip"](nbytes)


def say(*a):
    line = " ".join(str(x) for x in a)
    print(line, flush=True)
    if HOOK["say"]:
        HOOK["say"](line)
    if LOG[0]:
        with open(LOG[0], "a", encoding="utf-8") as f:
            f.write(datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S ") + line + "\n")


# окно без консоли (pythonw из Setup.exe) — для venv и pip нужен консольный python.exe рядом
PYEXE = sys.executable[:-5] + ".exe" if sys.executable.lower().endswith("pythonw.exe") else sys.executable
NOWIN = 0x08000000 if os.name == "nt" else 0


def run(cmd, timeout=30, **kw):
    if NOWIN:
        kw.setdefault("creationflags", NOWIN)
    if cmd and os.path.basename(str(cmd[0])).lower().startswith("python"):
        # наш же Python: пусть пишет в UTF-8, а мы так и читаем. Иначе на Windows вывод в трубу идёт в cp1251,
        # и любой символ вне неё («←», эмодзи в именах) роняет команду — так «Люди» показывали «Пока никого»
        kw["env"] = {**(kw.get("env") or os.environ), "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
        kw.setdefault("encoding", "utf-8")
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, errors="replace", **kw)
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except (OSError, subprocess.SubprocessError) as e:
        return -1, str(e)


PIP_NET = re.compile(r"Read ?timed out|ReadTimeoutError|ConnectTimeoutError|ConnectionError|Connection (reset|aborted|refused)|"
                     r"HTTPSConnectionPool|IncompleteRead|ProtocolError|Temporary failure in name resolution|"
                     r"getaddrinfo failed|SSLError|hash.{0,40}do(es)? not match", re.I)


def run_stream(cmd, timeout, on_line):
    """как run(), но вывод — по строке в on_line, пока команда идёт (\r тоже считается концом строки). → (код, весь вывод)"""
    kw = {"creationflags": NOWIN} if NOWIN else {}
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1", "PYTHONUNBUFFERED": "1"}
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, **kw)
    except OSError as e:
        return -1, str(e)
    out, buf = [], b""
    killer = threading.Timer(timeout, p.kill)
    killer.start()
    try:
        while True:
            ch = p.stdout.read1(65536) if hasattr(p.stdout, "read1") else p.stdout.read(4096)
            if not ch:
                break
            buf += ch
            parts = re.split(rb"[\r\n]", buf)
            buf = parts.pop()
            for ln in parts:
                t = ln.decode("utf-8", "replace")
                if t.strip():
                    out.append(t)
                    try:
                        on_line(t)
                    except Exception:
                        pass
        if buf.strip():
            out.append(buf.decode("utf-8", "replace"))
        code = p.wait()
    finally:
        killer.cancel()
    del out[:-400]
    return code, "\n".join(out)


PIP_NET = re.compile(r"Read ?timed out|ReadTimeoutError|ConnectTimeoutError|ConnectionError|Connection (reset|aborted|refused)|"
                     r"HTTPSConnectionPool|IncompleteRead|ProtocolError|Temporary failure in name resolution|"
                     r"getaddrinfo failed|SSLError|hash.{0,40}do(es)? not match", re.I)


def pip_watch():
    """разбор вывода pip --progress-bar raw: что качается, сколько из скольких, обрывы → окно установки"""
    cur = {"name": "", "total": 0}

    def on(line):
        t = line.strip()
        m = re.match(r"Downloading (\S+?)(?:\.whl|\.tar\.gz|\.zip)?\s+\(([\d.]+)\s*([kMG]?B)\)", t)
        if m:
            parts = m.group(1).rsplit("/", 1)[-1].split("-")
            cur["name"] = parts[0] + (" " + parts[1] if len(parts) > 1 else "")
            k = {"B": 1, "kB": 1e3, "MB": 1e6, "GB": 1e9}[m.group(3)]
            cur["total"] = int(float(m.group(2)) * k)
            return
        m = re.match(r"Progress (\d+) of (\d+)", t)
        if m and HOOK["progress"]:
            HOOK["progress"](cur["name"] or "пакет Python", int(m.group(1)), int(m.group(2)), 0)
            if m.group(1) == m.group(2):
                idle()
            return
        if t.startswith(("Installing collected", "Successfully installed")):
            idle()
        if "Retrying" in t and PIP_NET.search(t):
            net("retry", "pypi.org: связь рвётся, pip повторяет сам")
    return on


def pip(py, args, timeout=3600, tries=3, wait=20):
    """pip install с запасом на плохую связь: длинный таймаут и свои повторы pip, а если сеть всё-таки оборвалась —
    вся команда ещё раз (скачанное лежит в кэше pip и заново не качается). Ход скачивания — в окно установки. → (код, вывод)"""
    args = [a for a in args if a != "-q"]  # вывод нужен: по нему видно, что и сколько качается
    base = [py, "-m", "pip", "install", "--timeout", "60", "--retries", "10", "--disable-pip-version-check"]
    bar = ["--progress-bar", "raw"]
    for n in range(1, tries + 1):
        c, o = run_stream(base + bar + list(args), timeout, pip_watch())
        if c and bar and re.search(r"invalid choice: 'raw'|no such option.*progress", o or "", re.I):
            bar = []  # старый pip без «raw» — ставим без показа хода
            c, o = run_stream(base + list(args), timeout, pip_watch())
        if not c or n == tries or not PIP_NET.search(o or ""):
            if c and PIP_NET.search(o or ""):
                o = ("связь с сервером пакетов Python (pypi.org) рвётся — проверь интернет и запусти установку ещё раз, "
                     "скачанное заново не качается. Не помогает — запусти установщик от имени администратора: антивирус или брандмауэр "
                     "иногда не пускают программу в сеть. Подробности: " + o[-400:])
            return c, o
        net("retry", f"pypi.org: связь оборвалась, повтор {n}/{tries - 1} через {wait} с")
        say(f"    связь оборвалась, повтор {n}/{tries - 1} через {wait} с")
        time.sleep(wait)

def gb(n):
    return round(n / 1024 ** 3, 1)


# ---------------------------------------------------------------- разведка
def probe_ram():
    try:
        if OS == "windows":
            class MS(ctypes.Structure):
                _fields_ = [("l", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong), ("avail", ctypes.c_ulonglong),
                            ("tp", ctypes.c_ulonglong), ("ap", ctypes.c_ulonglong), ("tv", ctypes.c_ulonglong), ("av", ctypes.c_ulonglong), ("x", ctypes.c_ulonglong)]
            m = MS(); m.l = ctypes.sizeof(MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return gb(m.total)
        if OS == "linux":
            kb = int(re.search(r"MemTotal:\s+(\d+)", open("/proc/meminfo").read()).group(1))
            return gb(kb * 1024)
        if OS == "mac":
            return gb(int(run(["sysctl", "-n", "hw.memsize"])[1].strip()))
    except Exception:
        pass
    return 0


def probe_cpu():
    if OS == "windows":
        c, o = run(["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_Processor).Name"])
        if c == 0 and o.strip():
            return o.strip().splitlines()[0]
    if OS == "linux":
        m = re.search(r"model name\s*:\s*(.+)", open("/proc/cpuinfo").read()) if os.path.exists("/proc/cpuinfo") else None
        if m:
            return m.group(1).strip()
    if OS == "mac":
        c, o = run(["sysctl", "-n", "machdep.cpu.brand_string"])
        if c == 0:
            return o.strip()
    return platform.processor() or platform.machine()


def probe_gpus(ram):
    gpus = []
    smi = shutil.which("nvidia-smi") or (r"C:\Windows\System32\nvidia-smi.exe" if OS == "windows" else None)
    if smi and os.path.exists(smi):
        c, o = run([smi, "--query-gpu=name,memory.total,driver_version,compute_cap", "--format=csv,noheader,nounits"])
        if c == 0:
            for ln in o.strip().splitlines():
                p = [x.strip() for x in ln.split(",")]
                if len(p) >= 4:
                    cc = float(p[3]) if re.match(r"^\d+(\.\d+)?$", p[3]) else 0
                    gpus.append({"vendor": "nvidia", "name": p[0], "vram_gb": round(float(p[1]) / 1024, 1), "driver": p[2],
                                 "compute": cc, "blackwell": cc >= 12})
    if not gpus and OS == "mac" and platform.machine() == "arm64":
        chip = run(["sysctl", "-n", "machdep.cpu.brand_string"])[1].strip()
        gpus.append({"vendor": "apple", "name": chip, "vram_gb": round(ram * 0.7, 1), "unified": True,
                     "note": "общая память: модели берут до ~70% оперативки"})
    if not gpus and shutil.which("rocm-smi"):
        gpus.append({"vendor": "amd", "name": "AMD (ROCm)", "vram_gb": 0, "note": "AMD пока не поддерживаем в установщике"})
    return gpus


def probe_disks(target):
    out, seen = [], set()
    paths = [target]
    if OS == "windows":
        paths += [f"{d}:\\" for d in "CDEFGHIJ" if os.path.exists(f"{d}:\\")]
    else:
        paths += [os.path.expanduser("~"), "/"]
    for p in paths:
        q = p
        while q and not os.path.exists(q):
            q = os.path.dirname(q.rstrip("\\/")) or None
        if not q:
            continue
        try:
            u = shutil.disk_usage(q)
        except OSError:
            continue
        key = (u.total, u.free)
        if key in seen:
            continue
        seen.add(key)
        out.append({"path": q, "free_gb": gb(u.free), "total_gb": gb(u.total), "target": p == target})
    return out


def port_busy(port):
    s = socket.socket()
    s.settimeout(0.5)
    try:
        return s.connect_ex(("127.0.0.1", port)) == 0
    finally:
        s.close()


def http_ok(url, timeout=6):
    try:
        req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "tiberius-installer"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status < 500
    except urllib.error.HTTPError as e:
        return e.code < 500
    except Exception:
        return False



def net_hosts(hf_base="https://huggingface.co"):
    """откуда установщик качает — для проверки связи перед стартом: (имя, что оттуда, адрес)"""
    return [("Hugging Face", "модели картинок и голоса", hf_base.rstrip("/") + "/api/models?limit=1"),
            ("Ollama", "языковые модели", "https://registry.ollama.ai/v2/"),
            ("PyPI", "пакеты Python", "https://pypi.org/simple/pip/"),
            ("PyTorch", "PyTorch для видеокарты", TORCH_CUDA + "/"),
            ("GitHub", "ComfyUI и программы", "https://github.com")]


def ping(url, timeout=8):
    """отвечает ли сервер и за сколько мс (любой HTTP-ответ, даже 401/404, — значит, связь есть). → мс или None"""
    t = time.time()
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "tiberius-installer"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            r.read(1)
    except urllib.error.HTTPError as e:
        if e.code >= 500:
            return None
    except Exception:
        return None
    return int((time.time() - t) * 1000)


def speed_test(url, seconds=5.0, timeout=10):
    """скорость скачивания: тянем кусок большого файла seconds секунд. → МБ/с или None"""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "tiberius-installer", "Range": "bytes=0-524287999"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            got, t0 = 0, time.time()
            while time.time() - t0 < seconds:
                ch = r.read(1 << 18)
                if not ch:
                    break
                got += len(ch)
            dt = max(0.2, time.time() - t0)
        return round(got / dt / 1024 ** 2, 2) if got else None
    except Exception:
        return None


def net_test(hf_base="https://huggingface.co", speed_url=None, seconds=5.0, hosts=None):
    """проверка связи перед установкой: какие серверы отвечают и с какой скоростью качается"""
    hosts = hosts or net_hosts(hf_base)
    res = [None] * len(hosts)

    def one(i, h):
        res[i] = {"name": h[0], "what": h[1], "ms": ping(h[2])}
    th = [threading.Thread(target=one, args=(i, h), daemon=True) for i, h in enumerate(hosts)]
    [t.start() for t in th]
    [t.join(15) for t in th]
    res = [r or {"name": h[0], "what": h[1], "ms": None} for r, h in zip(res, hosts)]
    if speed_url is None:
        cat = load_catalog()
        f = next((m["files"][0]["url"] for m in cat if m.get("files")), None)
        speed_url = f.replace("https://huggingface.co", hf_base.rstrip("/"), 1) if f else None
    mbs = speed_test(speed_url, seconds) if speed_url else None
    return {"hosts": res, "mbs": mbs, "ok": all(r["ms"] is not None for r in res)}


def find_ollama():
    cand = [shutil.which("ollama")]
    if OS == "windows":
        cand.append(os.path.expandvars(r"%LOCALAPPDATA%\Programs\Ollama\ollama.exe"))
    if OS == "mac":
        cand.append("/Applications/Ollama.app/Contents/Resources/ollama")
    return next((c for c in cand if c and os.path.exists(c)), None)


def probe_software(target):
    sw = {"python": f"{platform.python_version()} ({sys.executable})"}
    sw["git"] = shutil.which("git")
    sw["ffmpeg"] = shutil.which("ffmpeg")
    sw["ollama"] = find_ollama()
    sw["ollama_running"] = port_busy(PORTS["ollama"])
    if sw["ollama_running"]:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{PORTS['ollama']}/api/tags", timeout=5) as r:
                sw["ollama_models"] = [m["name"] for m in json.load(r).get("models", [])]
        except Exception:
            sw["ollama_models"] = []
    comfy = [os.path.join(target, "ComfyUI")]
    if OS == "windows":
        comfy.append(os.path.expandvars(r"%LOCALAPPDATA%\Comfy-Desktop"))
    sw["comfyui_dir"] = next((c for c in comfy if os.path.isdir(c)), None)
    sw["comfyui_running"] = port_busy(PORTS["comfyui"])
    sw["tiberius_dir"] = target if os.path.exists(os.path.join(target, "bot.py")) else None
    return sw


def probe(args):
    target = args.dir
    ram = probe_ram()
    info = {
        "when": datetime.datetime.now().isoformat(timespec="seconds"),
        "host": socket.gethostname(),
        "os": {"name": OS, "release": platform.release(), "version": platform.version(), "arch": platform.machine()},
        "cpu": probe_cpu(), "cores": os.cpu_count(), "ram_gb": ram,
        "gpus": probe_gpus(ram), "disks": probe_disks(target),
        "software": probe_software(target),
        "ports_busy": {k: port_busy(v) for k, v in PORTS.items()},
        "net": {h: http_ok(u) for h, u in (("huggingface", (args.hf_mirror or "https://huggingface.co") + "/api/models?limit=1"),
                                            ("ollama", "https://ollama.com"), ("github", "https://github.com"),
                                            ("pytorch", TORCH_CUDA + "/"))},
    }
    return info


def show_probe(p):
    say(f"\n=== Машина «{p['host']}» ===")
    say(f"Система: {p['os']['name']} {p['os']['release']} ({p['os']['arch']})")
    say(f"Процессор: {p['cpu']}, ядер: {p['cores']}; оперативка: {p['ram_gb']} ГБ")
    if p["gpus"]:
        for g in p["gpus"]:
            extra = f", драйвер {g['driver']}, compute {g['compute']}" if g["vendor"] == "nvidia" else ""
            say(f"Видеокарта: {g['name']} — {g['vram_gb']} ГБ{extra}" + (f" ({g['note']})" if g.get("note") else ""))
    else:
        say("Видеокарта: не нашёл NVIDIA/Apple — модели пойдут на процессоре, рисование будет очень медленным")
    for d in p["disks"]:
        say(f"Диск {d['path']}: свободно {d['free_gb']} из {d['total_gb']} ГБ" + ("  ← сюда ставим" if d["target"] else ""))
    s = p["software"]
    say("Уже стоит: " + (", ".join(k for k in ("git", "ffmpeg", "ollama") if s.get(k)) or "ничего из нужного"))
    if s.get("ollama_models"):
        say("  модели Ollama: " + ", ".join(s["ollama_models"]))
    if s.get("comfyui_dir"):
        say(f"  ComfyUI: {s['comfyui_dir']}" + (" (запущен)" if s["comfyui_running"] else ""))
    busy = [f"{k}:{PORTS[k]}" for k, v in p["ports_busy"].items() if v]
    if busy:
        say("Порты заняты: " + ", ".join(busy) + " (это нормально, если там уже наш Ollama/ComfyUI)")
    bad = [k for k, v in p["net"].items() if not v]
    say("Сеть: " + ("всё доступно" if not bad else "НЕДОСТУПНО: " + ", ".join(bad) +
                   (" — для huggingface укажи --hf-mirror или --proxy" if "huggingface" in bad else "")))


# ---------------------------------------------------------------- подбор моделей
def load_catalog():
    return json.load(open(CATALOG, encoding="utf-8"))["models"]


def gpu_budget(p):
    nv = [g for g in p["gpus"] if g["vendor"] in ("nvidia", "apple")]
    return (max(g["vram_gb"] for g in nv), nv[0]) if nv else (0, None)


def fits(m, p, vram, gpu):
    """причины, по которым модель на этой машине не поставить (пусто — можно)"""
    why = []
    if m.get("integration") == "manual":
        why.append("ставится вручную инженером — в мастере только для обзора")
    if OS not in m.get("platforms", []):
        why.append({"windows": "не для Windows", "linux": "не для Linux", "mac": "не для Mac"}.get(OS, f"не для {OS}"))
    if m.get("gpu") == "blackwell" and not (gpu and gpu.get("blackwell")):
        why.append("нужна RTX 50xx")
    if m["kind"] in ("llm", "embed"):
        have = vram if (gpu or {}).get("unified") else vram + p["ram_gb"] * 0.75  # на ПК часть модели можно держать в оперативке; на Mac память и так общая
        if m.get("mem_gb", 0) > have + 0.5:
            why.append(f"нужно ~{m['mem_gb']} ГБ памяти (видео + оперативка), есть ~{round(have)}")
    elif m.get("vram_gb", 0) > vram + 0.5 and m["kind"] not in ("voice", "stt", "tts"):
        why.append(f"нужно {m['vram_gb']} ГБ видеопамяти, есть {vram}")
    if m.get("ram_gb", 0) > p["ram_gb"] + 0.5:
        why.append(f"нужно {m['ram_gb']} ГБ оперативки, есть {p['ram_gb']}")
    return why


def warns(m, p, vram):
    """можно, но с оговоркой"""
    w = []
    if m["kind"] == "llm" and m.get("vram_gb", 0) > vram + 0.5:
        w.append("на этой видеокарте будет отвечать " + ("чуть медленнее" if m.get("moe") else "заметно медленнее"))
    return w


def make_plan(p, args):
    cat = load_catalog()
    by = {m["id"]: m for m in cat}
    vram, gpu = gpu_budget(p)
    allow_nc = args.all
    pick, skipped = [], {}

    def ok(m):
        why = fits(m, p, vram, gpu)
        if m.get("commercial") is False and not allow_nc:
            why.append("некоммерческая лицензия (добавить: --all)")
        return why

    def take(mid):
        if mid not in pick:
            pick.append(mid)
            for dep in by[mid].get("needs", []):
                take(dep)

    if args.only:
        for mid in args.only:
            if mid not in by:
                raise SystemExit(f"Нет модели «{mid}» в каталоге. Есть: {', '.join(by)}")
            take(mid)
    else:
        bot = [m for m in cat if m.get("integration") == "bot"]
        # разговор: самая сильная из тех, что целиком влезают в видеопамять; не влезает ничего — самая лёгкая из запускаемых
        llms = [m for m in bot if m["kind"] == "llm" and m.get("role") == "main" and not ok(m)]
        full = [m for m in llms if m["vram_gb"] <= max(vram, 1) + 0.5]
        main = max(full, key=lambda m: (m.get("rank", 0), m["vram_gb"])) if full else (min(llms, key=lambda m: m["size_gb"]) if llms else None)
        if main:
            take(main["id"])
        # «подумать глубже» — только если она сильнее основной
        for m in bot:
            if m.get("role") == "deep":
                if ok(m):
                    skipped[m["id"]] = ok(m)
                elif main and main.get("rank", 0) >= m.get("rank", 0):
                    skipped[m["id"]] = ["основная модель уже не слабее"]
                else:
                    take(m["id"])
            elif m.get("required") or m.get("role") == "voice":
                take(m["id"]) if not ok(m) else skipped.__setitem__(m["id"], ok(m))
        # картинки: по одной на роль, лучшая из подходящих
        for role in ("draw", "fast", "restyle", "edit"):
            if role == "edit" and "qwen-image-21" in pick:
                continue  # Qwen Image 2.1 сама правит фото
            good = [m for m in bot if m.get("role") == role and not ok(m)]
            if good:
                take(max(good, key=lambda m: (m.get("rank", 0), m.get("vram_gb", 0)))["id"])
    for m in cat:
        if m["id"] not in pick and m["kind"] != "part" and m["id"] not in skipped:
            skipped[m["id"]] = ok(m) or ["не выбрана по умолчанию"]
    for mid in args.skip or []:
        if mid in pick:
            pick.remove(mid)
            skipped[mid] = ["убрал вручную (--skip)"]
    tdisk = next((d for d in p["disks"] if d["target"]), None)
    plan = {
        "project": args.project, "dir": args.dir, "os": OS, "commercial_only": not allow_nc,
        "models": pick, "skipped": skipped, "need_gb": need_gb(pick, by), "dl_gb": need_gb(pick, by, programs=4.0),
        "free_gb": tdisk["free_gb"] if tdisk else None,
        "nc": [m for m in pick if by[m].get("commercial") is False],
        "verify": [m for m in pick if by[m].get("commercial") == "verify"],
        "hf": args.hf_mirror or "https://huggingface.co",
        "name": args.name, "support": args.support, "admin": args.admin,
        "updates": bool(getattr(args, "updates", False)), "report": bool(getattr(args, "report", False)),
        "lang": "en" if getattr(args, "lang", "ru") == "en" else "ru",  # язык помощника (LANG в .env); русский — как раньше, строки нет
        "tg_token": getattr(args, "tg_token", None), "tg_name": getattr(args, "tg_name", None), "tg_proxy": getattr(args, "tg_proxy", None),
        "mode": norm_mode(getattr(args, "mode", None)),  # None — не выбран: в .env ничего не пишем
    }
    return plan


def public_plan(plan):
    """plan.json без секретов (токен Telegram живёт только в .env)"""
    return {k: v for k, v in plan.items() if k not in ("tg_token", "owner_code")}


def need_gb(ids, by, programs=12.0):
    """место: общие файлы (энкодеры, VAE) считаются один раз; +12 ГБ — ComfyUI, torch, программы.
    programs=4 — сколько из этого надо СКАЧАТЬ (torch ~3 ГБ в сжатом виде, остальное мелочи)"""
    files = {}
    total = programs if any(by[m].get("files") for m in ids) else 1.0  # ComfyUI + PyTorch нужны только картинкам и видео
    for mid in ids:
        m = by[mid]
        if m.get("files"):
            for f in m["files"]:
                files[f["name"]] = f.get("gb", m.get("size_gb", 0) / max(1, len(m["files"])))
        else:
            total += m.get("size_gb", 0)
    return round(total + sum(files.values()), 1)


def show_plan(plan):
    by = {m["id"]: m for m in load_catalog()}
    say(f"\n=== Набор для проекта «{plan['project']}» → {plan['dir']} ===")
    for mid in plan["models"]:
        m = by[mid]
        lic = {True: "коммерческая ✓", False: "НЕКОММЕРЧЕСКАЯ ✗", "verify": "лицензию проверить ?"}[m.get("commercial")]
        say(f"  [+] {m['title']} — ~{m.get('size_gb', '?')} ГБ, {lic}")
    for mid, why in plan["skipped"].items():
        say(f"  [ ] {by[mid]['title']} — {'; '.join(why)}")
    say(f"Нужно места: ~{plan['need_gb']} ГБ" + (f", свободно {plan['free_gb']} ГБ" if plan["free_gb"] is not None else ""))
    if plan["free_gb"] is not None and plan["free_gb"] < plan["need_gb"]:
        say("  ⚠ МЕСТА НЕ ХВАТИТ — выбери другую папку (--dir) или убери модели (--skip)")
    if plan["nc"]:
        say("  ⚠ В наборе некоммерческие модели: " + ", ".join(plan["nc"]) + ". В коммерческом проекте — только с письменного согласия заказчика.")
    if plan["verify"]:
        say("  ? Лицензию проверить перед сдачей: " + ", ".join(plan["verify"]))


def check_urls(plan):
    """Есть ли файлы на сервере и сколько весят — до того, как начать качать"""
    by = {m["id"]: m for m in load_catalog()}
    bad, total = [], 0
    for mid in plan["models"]:
        for f in by[mid].get("files", []):
            url = hf(f["url"], plan)
            size = remote_size(url)
            if size is None:
                bad.append(f"{mid}: {f['name']}")
            else:
                total += size
    return bad, gb(total)


def hf(url, plan):
    return url.replace("https://huggingface.co", plan["hf"].rstrip("/"), 1)


def hf_all(url, plan):
    """тот же файл со всех адресов Hugging Face: выбранный в плане, официальный, зеркало"""
    if not url.startswith("https://huggingface.co"):
        return [url]
    return list(dict.fromkeys([hf(url, plan)] + [url.replace("https://huggingface.co", h, 1) for h in HF_HOSTS]))


def hf_files(repo, plan, keep=None):
    """список файлов репозитория на Hugging Face (имя, размер, sha256) — с официального адреса или зеркала"""
    for host in dict.fromkeys([plan["hf"].rstrip("/")] + HF_HOSTS):
        try:
            req = urllib.request.Request(f"{host}/api/models/{repo}?blobs=true", headers={"User-Agent": "tiberius-installer"})
            with urllib.request.urlopen(req, timeout=30) as r:
                sib = json.load(r).get("siblings", [])
            out = [(x["rfilename"], x.get("size") or 0, (x.get("lfs") or {}).get("sha256")) for x in sib]
            return [x for x in out if keep is None or keep(x[0])]
        except Exception as e:
            say(f"    {host.split('/')[2]}: список файлов {repo} не получил ({e})")
    raise RuntimeError(f"Hugging Face недоступен (и зеркало тоже): {repo}")


def remote_size(url):
    try:
        req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "tiberius-installer"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return int(r.headers.get("Content-Length") or r.headers.get("X-Linked-Size") or 0)
    except Exception:
        return None


# ---------------------------------------------------------------- Telegram
def tg_api(token, method, proxy=None, timeout=20, **params):
    """вызов Bot API; proxy — http://… если api.telegram.org закрыт"""
    url = f"https://api.telegram.org/bot{token}/{method}"
    data = json.dumps(params).encode() if params else None
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", "User-Agent": "tiberius-installer"})
    handlers = [urllib.request.ProxyHandler({"http": proxy, "https": proxy})] if proxy else []
    try:
        with urllib.request.build_opener(*handlers).open(req, timeout=timeout) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            return json.load(e)
        except Exception:
            return {"ok": False, "description": f"HTTP {e.code}"}


def tg_check(token, proxy=None):
    """проверка токена: {'ok', 'username', 'name'} или {'ok': False, 'error': по-человечески}"""
    token = (token or "").strip()
    if not re.match(r"^\d{5,}:[A-Za-z0-9_-]{30,}$", token):
        return {"ok": False, "error": "Токен выглядит не так. Его выдаёт @BotFather: строка вида 123456789:AAE…, без пробелов."}
    try:
        r = tg_api(token, "getMe", proxy)
    except Exception as e:
        return {"ok": False, "error": f"Не достучался до Telegram ({e.__class__.__name__}). Если Telegram здесь открывается только через VPN — "
                                      "укажите прокси в разделе «Для специалиста» или включите VPN на время установки."}
    if not r.get("ok"):
        return {"ok": False, "error": "Telegram не принял токен: " + (r.get("description") or "неизвестная ошибка") + ". Проверьте, что скопирован целиком, или выпустите новый в @BotFather (/token)."}
    me = r["result"]
    return {"ok": True, "username": me["username"], "name": me.get("first_name", "")}


def setup_telegram(plan, dry):
    step("Telegram-бот")
    token, proxy = plan.get("tg_token"), plan.get("tg_proxy") or None
    if dry:
        say("    проверил бы токен, задал бы имя и описание бота, выдал бы ссылку администратора")
        return
    chk = tg_check(token, proxy)
    if not chk["ok"]:
        raise RuntimeError(chk["error"])
    name = (plan.get("tg_name") or plan.get("name") or "").strip()
    if name and name != chk["name"]:
        r = tg_api(token, "setMyName", proxy, name=name[:64])
        say("    имя бота: " + (name if r.get("ok") else f"не сменилось ({r.get('description')}) — можно в @BotFather"))
    tg_api(token, "setMyShortDescription", proxy, short_description=f"{plan.get('name') or 'Tiberius'} — локальный ИИ проекта. Работает на компьютере студии."[:120])
    tg_api(token, "setMyCommands", proxy, commands=[{"command": "start", "description": "меню и кнопки"}])
    code = plan.get("owner_code") or ""
    plan["tg_user"] = chk["username"]
    say(f"    бот @{chk['username']} готов")
    say(f"Ссылка администратора: https://t.me/{chk['username']}?start={code}")
    say("    Откройте её первым на своём телефоне — бот запомнит вас как администратора. Остальных пускайте кнопкой «👥 Доступ».")


# ---------------------------------------------------------------- установка
def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(8 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download(url, dst, dry, sha256=None):
    """скачать с докачкой. url — адрес или список запасных адресов (официальный, зеркало, GitHub): первый не ответил — следующий.
    sha256 — сверить файл после скачивания (битый — удалить и скачать заново)"""
    urls = [url] if isinstance(url, str) else [u for u in url if u]
    if os.path.exists(dst) and os.path.getsize(dst) > 0:
        if not sha256 or dry or sha256_file(dst) == sha256:
            say(f"    уже есть {os.path.basename(dst)}")
            skipped(os.path.getsize(dst))
            return
        say(f"    {os.path.basename(dst)} лежит битый — качаю заново")
        os.remove(dst)
    if dry:
        say(f"    скачал бы {urls[0]} → {dst}")
        return
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    errs = []
    for i, u in enumerate(urls):
        try:
            _download_one(u, dst, attempts=30 if i == len(urls) - 1 else 6)
        except RuntimeError as e:
            errs.append(str(e))
            if i + 1 < len(urls):
                say(f"    не вышло с {u.split('/')[2]} — пробую запасной адрес {urls[i + 1].split('/')[2]}")
            continue
        if sha256 and sha256_file(dst) != sha256:
            os.remove(dst)
            errs.append(f"контрольная сумма не сошлась ({u.split('/')[2]})")
            say(f"    файл с {u.split('/')[2]} битый — удалил, пробую дальше")
            continue
        return
    raise RuntimeError(f"не скачалось {os.path.basename(dst)}: " + "; ".join(errs))


def _download_one(url, dst, attempts=30):
    part = dst + ".part"
    for attempt in range(1, attempts + 1):
        have = os.path.getsize(part) if os.path.exists(part) else 0
        req = urllib.request.Request(url, headers={"User-Agent": "tiberius-installer", **({"Range": f"bytes={have}-"} if have else {})})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                if have and r.status != 206:
                    have = 0  # сервер не умеет докачку — сначала
                total = have + int(r.headers.get("Content-Length") or 0)
                t0, last, shown, start = time.time(), 0, 0, have
                with open(part, "ab" if have else "wb") as f:
                    while True:
                        chunk = r.read(1 << 20)
                        if not chunk:
                            break
                        f.write(chunk)
                        have += len(chunk)
                        now = time.time()
                        if now - last >= 1:
                            last = now
                            speed = ((have - start) / 1024 ** 2) / max(1, now - t0)
                            if HOOK["progress"]:
                                HOOK["progress"](os.path.basename(dst), have, total, speed)
                            if now - shown >= 5:
                                shown = now
                                print(f"\r    {os.path.basename(dst)}: {gb(have)} / {gb(total)} ГБ, {speed:.0f} МБ/с   ", end="", flush=True)
            print()
            if total and os.path.getsize(part) != total:
                raise RuntimeError(f"размер не сошёлся: {os.path.getsize(part)} из {total}")
            os.replace(part, dst)
            idle()
            say(f"    скачал {os.path.basename(dst)} ({gb(os.path.getsize(dst))} ГБ)")
            return
        except urllib.error.HTTPError as e:
            if e.code == 416 and have:  # просили «с байта N», а файл уже весь — значит, докачано в прошлый раз
                os.replace(part, dst)
                say(f"    {os.path.basename(dst)} уже был докачан")
                return
            if e.code in (401, 403, 404, 410, 451):  # такого файла тут нет или доступ закрыт — повторять бессмысленно
                raise RuntimeError(f"{url.split('/')[2]} ответил {e.code}")
            say(f"\n    обрыв ({e}), повтор {attempt}/{attempts} через 10 с")
            net("retry", f"{url.split('/')[2]}: обрыв, повтор {attempt}/{attempts} через 10 с")
            time.sleep(10)
        except Exception as e:
            say(f"\n    обрыв ({e}), повтор {attempt}/{attempts} через 10 с")
            net("retry", f"{url.split('/')[2]}: обрыв, повтор {attempt}/{attempts} через 10 с")
            time.sleep(10)
    raise RuntimeError(f"не скачалось: {url}")


def step(title):
    if HOOK["step"]:
        HOOK["step"](title)
    say(f"\n--- {title}")


def install_ollama(plan, dry):
    step("Ollama (языковые модели)")
    if find_ollama():
        say("    уже установлен")
        return
    tmp = os.path.join(plan["dir"], "_downloads")
    if OS == "windows":
        exe = os.path.join(tmp, "OllamaSetup.exe")
        download(OLLAMA_SETUP["windows"], exe, dry)
        if not dry:
            run([exe, "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART"], timeout=900)
    elif OS == "linux":
        miss = [t for t in ("curl", "zstd") if not shutil.which(t)]
        if miss and dry:
            say(f"    понадобятся {', '.join(miss)} (sudo apt install {' '.join(miss)})")
        elif miss:
            raise RuntimeError(f"для Ollama нужны {', '.join(miss)}: sudo apt install {' '.join(miss)} (или dnf/pacman) и запусти ещё раз")
        if not dry:
            c, o = run(["sh", "-c", "curl -fsSL https://ollama.com/install.sh | sh"], timeout=1800)
            say(o[-800:])
    elif OS == "mac":
        z = os.path.join(tmp, "Ollama-darwin.zip")
        download(OLLAMA_SETUP["mac"], z, dry)
        if not dry:
            run(["ditto", "-x", "-k", z, "/Applications"], timeout=600)
            run(["open", "-a", "Ollama"])
    if not dry and not find_ollama():
        raise RuntimeError("Ollama не установился — поставь вручную с ollama.com и запусти установщик ещё раз")


def ensure_ollama_running(dry):
    if dry or port_busy(PORTS["ollama"]):
        return
    exe = find_ollama()
    subprocess.Popen([exe, "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     **({"creationflags": 0x08000000} if OS == "windows" else {"start_new_session": True}))
    for _ in range(30):
        if port_busy(PORTS["ollama"]):
            return
        time.sleep(1)
    raise RuntimeError("Ollama не запускается")


def pull_ollama(tag, dry, force=False, size_gb=0):
    have = probe_software("")["ollama_models"] if port_busy(PORTS["ollama"]) else []
    if not force and any(n == tag or n.startswith(tag + ":") or n == tag + ":latest" for n in have or []):
        say(f"    уже есть {tag}")
        skipped(int(size_gb * 1024 ** 3))
        return
    if dry:
        say(f"    скачал бы модель Ollama {tag}")
        return
    say(f"    качаю {tag} (это может быть долго)…")
    p = subprocess.Popen([find_ollama(), "pull", tag], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
    last = ""
    t = 0
    for line in p.stdout:
        line = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]|[\u2800-\u28ff]", "", line).strip()
        if line and line != last and (time.time() - t > 3 or "success" in line):
            print("\r    " + line[-90:].ljust(90), end="", flush=True)
            if re.search(r"timeout|connection|reset|EOF|retry", line, re.I):
                net("retry", "реестр Ollama: " + line[-80:])
            m = re.search(r"(\d+)%.*?([\d.]+)\s*([GM])B\s*/\s*([\d.]+)\s*([GM])B", line)
            if m and HOOK["progress"]:
                k = lambda v, u: float(v) * (1024 ** 3 if u == "G" else 1024 ** 2)
                HOOK["progress"](tag, k(m.group(2), m.group(3)), k(m.group(4), m.group(5)), 0)
            last, t = line, time.time()
    print()
    idle()
    if p.wait():
        raise RuntimeError(f"ollama pull {tag} не удался: {last}")


def ollama_import(tag, path):
    """положить GGUF в Ollama под именем tag (как ollama create), через её API"""
    dig = "sha256:" + sha256_file(path)
    base = f"http://127.0.0.1:{PORTS['ollama']}"
    try:
        urllib.request.urlopen(urllib.request.Request(f"{base}/api/blobs/{dig}", method="HEAD"), timeout=30)
    except urllib.error.HTTPError:
        with open(path, "rb") as f:
            req = urllib.request.Request(f"{base}/api/blobs/{dig}", data=f, method="POST",
                                         headers={"Content-Length": str(os.path.getsize(path)), "Content-Type": "application/octet-stream"})
            urllib.request.urlopen(req, timeout=3600).read()
    body = json.dumps({"model": tag, "files": {os.path.basename(path): dig}, "stream": False}).encode()
    req = urllib.request.Request(f"{base}/api/create", data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=3600) as r:
        return json.load(r).get("status", "")


def get_ollama_model(m, plan, dry):
    """модель для Ollama: обычным путём (ollama pull), а если реестр Ollama недоступен (из России бывает) —
    тот же файл GGUF с Hugging Face или его зеркала и импорт в Ollama под тем же именем"""
    tag = m["ollama"]
    try:
        pull_ollama(tag, dry, size_gb=m.get("size_gb") or 0)
        return
    except RuntimeError as e:
        if not m.get("gguf"):
            raise
        say(f"    реестр Ollama не отдал {tag} ({str(e)[-120:]}) — качаю тот же файл с Hugging Face")
    g = m["gguf"]
    dst = os.path.join(plan["dir"], "models_import", g["url"].rsplit("/", 1)[-1])
    download(hf_all(g["url"], plan), dst, dry, sha256=g.get("sha256"))
    if dry:
        return
    say(f"    кладу в Ollama как {tag}…")
    say("    " + (ollama_import(tag, dst) or "готово"))
    try:
        os.remove(dst)  # копия уже внутри Ollama — второй раз место не занимаем
    except OSError:
        pass


VOICE_KEEP = re.compile(r"^[^/]+\.(json|txt|model|safetensors|tiktoken)$")  # без *.bin, onnx/, flax, tf — только то, что читает transformers


def install_voice_server(plan, p, m, dry):
    """точный поиск (реранкер bge-reranker-v2-m3) и распознавание речи (whisper-large-v3-turbo) на видеокарте —
    отдельное окружение Python с PyTorch, модели в <проект>/voice/models. Бот сам запускает tts_server.py."""
    step(m["title"])
    vdir = os.path.join(plan["dir"], "voice")
    py = os.path.join(vdir, "venv", "Scripts", "python.exe") if OS == "windows" else os.path.join(vdir, "venv", "bin", "python")
    if not os.path.exists(py):
        say("    создаю окружение Python")
        if not dry:
            c, o = run([PYEXE, "-m", "venv", os.path.join(vdir, "venv")], timeout=300)
            if c:
                raise RuntimeError("не создалось окружение: " + o[-400:])
    nvidia = any(g["vendor"] == "nvidia" for g in p["gpus"])
    if dry:
        say("    поставил бы torch " + ("CUDA 12.8" if nvidia else "без видеокарты") + ", transformers и модели: " + ", ".join(m["hf_repos"]))
    else:
        c, o = run([py, "-c", "import torch, transformers, soundfile; print(torch.__version__, transformers.__version__)"], timeout=180)
        if c:
            say("    ставлю torch (~3 ГБ)…")
            c, o = pip(py, ["-q", "torch"] + (["--index-url", TORCH_CUDA] if nvidia else []))
            if c:
                raise RuntimeError("torch не встал: " + o[-600:])
            c, o = pip(py, ["-q", "transformers>=4.57", "soundfile", "numpy", "sentencepiece", "protobuf"], timeout=1800)
            if c:
                raise RuntimeError("transformers не встал: " + o[-600:])
        else:
            say("    окружение уже готово: " + o.strip())
    for repo, sub in m["hf_repos"].items():
        dst = os.path.join(vdir, "models", sub)
        files = [] if dry else hf_files(repo, plan, keep=lambda n: bool(VOICE_KEEP.match(n)))
        say(f"    {repo} → {dst}" + (f" ({gb(sum(x[1] for x in files))} ГБ)" if files else ""))
        for name, size, sha in files:
            download(hf_all(f"https://huggingface.co/{repo}/resolve/main/{name}", plan), os.path.join(dst, name), dry, sha256=sha)
    plan.setdefault("env_extra", {}).update({
        "TTS_PY": py, "TTS_MODEL_DIR": os.path.join(vdir, "models"),
        "STT_MODEL_DIR": os.path.join(vdir, "models", m["hf_repos"].get("openai/whisper-large-v3-turbo", "whisper-turbo")),
        "RERANK_MODEL_DIR": os.path.join(vdir, "models", m["hf_repos"].get("BAAI/bge-reranker-v2-m3", "reranker")),
        "KB_RERANK": "1"})


def comfy_python(cdir):
    return os.path.join(cdir, "venv", "Scripts", "python.exe") if OS == "windows" else os.path.join(cdir, "venv", "bin", "python")


def install_comfy(plan, p, dry):
    step("ComfyUI (рисование)")
    cdir = os.path.join(plan["dir"], "ComfyUI")
    if os.path.exists(os.path.join(cdir, "main.py")):
        say("    код уже есть")
    else:
        z = os.path.join(plan["dir"], "_downloads", "ComfyUI.zip")
        download(COMFY_ZIP, z, dry)
        if not dry:
            with zipfile.ZipFile(z) as zf:
                top = zf.namelist()[0].split("/")[0]
                zf.extractall(plan["dir"])
            os.replace(os.path.join(plan["dir"], top), cdir)
    py = comfy_python(cdir)
    if not os.path.exists(py):
        say("    создаю отдельное окружение Python")
        if not dry:
            c, o = run([PYEXE, "-m", "venv", os.path.join(cdir, "venv")], timeout=300)
            if c:
                raise RuntimeError("не создалось окружение: " + o[-400:])
    nvidia = any(g["vendor"] == "nvidia" for g in p["gpus"])
    if dry:
        say("    поставил бы torch " + ("CUDA 12.8" if nvidia else "для Mac (MPS)" if OS == "mac" else "без видеокарты") + " и зависимости ComfyUI")
        return
    c, o = run([py, "-c", "import torch;print(torch.__version__)"], timeout=120)
    if c:
        say("    ставлю torch (~3 ГБ)…")
        c, o = pip(py, ["torch", "torchvision", "torchaudio"] + (["--index-url", TORCH_CUDA] if nvidia else []))
        if c:
            raise RuntimeError("torch не встал: " + o[-600:])
    say("    ставлю зависимости ComfyUI…")
    c, o = pip(py, ["-r", os.path.join(cdir, "requirements.txt")])
    if c:
        raise RuntimeError("зависимости ComfyUI не встали: " + o[-600:])


def manifest_path(tag):
    """где Ollama хранит описание модели: gemma4:12b → registry.ollama.ai/library/gemma4/12b; hf.co/u/r:Q → hf.co/u/r/Q"""
    root = os.environ.get("OLLAMA_MODELS") or os.path.join(os.path.expanduser("~"), ".ollama", "models")
    name, _, t = tag.partition(":")
    t = t or "latest"
    if name.startswith(("hf.co/", "huggingface.co/")):
        host, rest = name.split("/", 1)
        return os.path.join(root, "manifests", host, *rest.split("/"), t), f"https://huggingface.co/v2/{rest}/manifests/{t}"
    ns, nm = (name.split("/", 1) if "/" in name else ("library", name))
    return os.path.join(root, "manifests", "registry.ollama.ai", ns, nm, t), f"https://registry.ollama.ai/v2/{ns}/{nm}/manifests/{t}"


COMFY_ALIASES = {"diffusion_models": ("diffusion_models", "unet"), "text_encoders": ("text_encoders", "clip")}


def comfy_listed():
    """какие файлы моделей видит запущенный ComfyUI (где бы они ни лежали — Comfy Desktop, общая папка, своя)"""
    out = {}
    if not port_busy(PORTS["comfyui"]):
        return out
    for folder in ("diffusion_models", "unet", "text_encoders", "clip", "vae", "loras", "checkpoints", "upscale_models", "audio_encoders", "model_patches"):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{PORTS['comfyui']}/models/{folder}", timeout=5) as r:
                out[folder] = {os.path.basename(x.replace("\\", "/")) for x in json.load(r)}
        except Exception:
            pass
    return out


def have_model(m, tags, mdir, listed):
    """модель уже стоит: Ollama — по списку моделей или по описанию на диске; файлы — на диске или их видит ComfyUI"""
    if m.get("ollama"):
        t = m["ollama"]
        return any(x == t or x == t + ":latest" for x in tags or []) or os.path.exists(manifest_path(t)[0])
    if m.get("files"):
        def one(f):
            if os.path.exists(os.path.join(mdir, f["dir"], f["name"])):
                return True
            return any(f["name"] in listed.get(d, ()) for d in COMFY_ALIASES.get(f["dir"], (f["dir"],)))
        return all(one(f) for f in m["files"])
    return False


def comfy_models_dir(plan, p):
    # уже есть Comfy Desktop — кладём модели туда же, чтобы не держать две копии по 30 ГБ
    if OS == "windows":
        shared = os.path.expandvars(r"%LOCALAPPDATA%\Comfy-Desktop\ComfyUI-Shared\models")
        if os.path.isdir(shared):
            return shared
    return os.path.join(plan["dir"], "ComfyUI", "models")


def install_code(plan, dry):
    step("Код Tiberius")
    dst = plan["dir"]
    files = ["bot.py", "app.py", "tts_server.py", "tiberius_app.pyw", "supervisor.pyw", "rollback.py", "rollback.bat", "РЕМОНТ.md", "CHANGES.md", "README.md"]
    dirs = ["web"]  # knowledge — у каждого проекта своя, пустая: личная база автора к заказчику не едет
    if os.path.abspath(dst) == os.path.abspath(REPO):
        say("    ставлю поверх папки с кодом — копировать нечего")
        return
    if not dry:
        os.makedirs(os.path.join(dst, "knowledge"), exist_ok=True)
    for f in files:
        if os.path.exists(os.path.join(REPO, f)):
            say(f"    {f}")
            if not dry:
                shutil.copy2(os.path.join(REPO, f), os.path.join(dst, f))
    if not dry:  # каталог моделей — боту, чтобы сам вернул пропавшую модель тем же путём, что ставил установщик
        shutil.copy2(CATALOG, os.path.join(dst, "catalog.json"))
    for d in dirs:
        if os.path.isdir(os.path.join(REPO, d)):
            say(f"    {d}/")
            if not dry:
                shutil.copytree(os.path.join(REPO, d), os.path.join(dst, d), dirs_exist_ok=True,
                                ignore=shutil.ignore_patterns("о_тиберии.md") if d == "knowledge" else None)
    py = bot_python(dst)
    say(f"    окружение Python для бота: {os.path.dirname(os.path.dirname(py))}")
    if not dry:
        if not os.path.exists(py):
            c, o = run([PYEXE, "-m", "venv", os.path.join(dst, ".venv")], timeout=300)
            if c:
                raise RuntimeError("не создалось окружение: " + o[-400:])
        c, o = pip(py, ["-q", "pillow", "pypdf", "fpdf2"], timeout=600)
        say("    Pillow, pypdf, fpdf2 (страницы PDF и выгрузка в PDF): " + ("ок" if c == 0 else o[-300:]))


def bot_python(d, gui=False):
    if OS == "windows":
        return os.path.join(d, ".venv", "Scripts", "pythonw.exe" if gui else "python.exe")
    return os.path.join(d, ".venv", "bin", "python")


def conf_dir():
    base = os.environ.get("APPDATA") if OS == "windows" else os.path.expanduser("~/.config")
    d = os.path.join(base or os.path.expanduser("~"), "Tiberius")
    os.makedirs(d, exist_ok=True)
    return d


def remember(d):
    """список установок на этом компьютере — менеджер показывает их на главной"""
    p = os.path.join(conf_dir(), "installs.json")
    try:
        lst = json.load(open(p, encoding="utf-8"))
    except Exception:
        lst = []
    d = os.path.abspath(d)
    if d not in lst:
        lst.append(d)
        json.dump(lst, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


def write_project(plan, p, dry):
    step("Настройки проекта")
    by = {m["id"]: m for m in load_catalog()}
    env = {"STUDIO": "1", "BOT_NAME": plan.get("name") or "Tiberius", "TELEGRAM_ENABLED": "0", "APP_LOCAL_PORT": str(plan.get("port") or PORTS["app"]),
           "APP_LAN": "1", "SUPPORT": "off", "SUPPORT_CONTACT": plan.get("support") or "в поддержку", "UPDATE_URL": UPDATE_URL,
           # к серверу автора — только с согласия: галочки «Проверять обновления» и «Отчёт о состоянии» в мастере
           "UPDATE_CHECK": "1" if plan.get("updates") else "0", "FLEET_REPORT": "1" if plan.get("updates") and plan.get("report") else "0"}
    tg_keys = ()
    if plan.get("tg_token"):
        env.update(TELEGRAM_ENABLED="1", TELEGRAM_TOKEN=plan["tg_token"].strip(), OWNER_CODE=plan["owner_code"])
        tg_keys = ("TELEGRAM_ENABLED", "TELEGRAM_TOKEN", "OWNER_CODE")
        if plan.get("tg_proxy"):
            env["TELEGRAM_PROXY"] = plan["tg_proxy"].strip()
            tg_keys += ("TELEGRAM_PROXY",)
    for mid in plan["models"]:
        env.update(by[mid].get("env", {}))
    env.update(plan.get("env_extra", {}))
    if plan.get("lang") == "en":
        env["LANG"] = "en"
    if norm_mode(plan.get("mode")):  # выбран явно (в мастере или --mode) — запишем; не выбран — прежний режим в .env остаётся как есть
        env["TIBERIUS_MODE"] = plan["mode"]
    if p["software"].get("comfyui_dir") and "Comfy-Desktop" in (p["software"]["comfyui_dir"] or ""):
        env["COMFY_DESKTOP"] = "1"
    project = {"project": plan["project"], "installed": datetime.datetime.now().isoformat(timespec="seconds"),
               "host": p["host"], "models": plan["models"], "noncommercial_models": plan["nc"],
               "license_verify": plan["verify"], "telegram": ("@" + plan["tg_user"]) if plan.get("tg_user") else False, "support": "off", "consent": plan.get("consent")}
    envp = os.path.join(plan["dir"], ".env")
    say(f"    {envp}: " + ", ".join(f"{k}={'***' if k in ('TELEGRAM_TOKEN', 'OWNER_CODE') else v}" for k, v in env.items()))
    if dry:
        return
    old = {}
    if os.path.exists(envp):  # повторная установка не трёт токены и ручные настройки
        for ln in open(envp, encoding="utf-8"):
            if "=" in ln and not ln.lstrip().startswith("#"):
                k, v = ln.rstrip("\n").split("=", 1)
                old[k.strip()] = v
    old.update({k: v for k, v in env.items() if k not in old or k in ("TTS_PY", "STT_MODEL_DIR", "RERANK_MODEL_DIR", "OLLAMA_MODEL", "DEEP_MODEL", "UNET", "CLIP", "VAE", "QWEN_UNET", "KLEIN_UNET", "UPDATE_CHECK", "FLEET_REPORT", "LANG", "TIBERIUS_MODE") + tg_keys})
    with open(envp, "w", encoding="utf-8") as f:
        f.write("# Tiberius — настройки проекта (секреты сюда, в git не класть)\n")
        f.writelines(f"{k}={v}\n" for k, v in old.items())
    json.dump(project, open(os.path.join(plan["dir"], "project.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    remember(plan["dir"])


def admin_login(plan, dry):
    step("Вход администратора")
    users = os.path.join(plan["dir"], "app_users.json")
    if os.path.exists(users) and os.path.getsize(users) > 2:
        say("    входы уже есть — не трогаю (новый: python app.py adduser «Имя» в папке проекта)")
        return
    if dry:
        say(f"    создал бы вход «{plan.get('admin') or 'Администратор'}» со всеми правами")
        return
    c, o = run([bot_python(plan["dir"]), "app.py", "adduser", plan.get("admin") or "Администратор", "--owner"], cwd=plan["dir"], timeout=60)
    say("    " + o.strip().replace("\n", "\n    "))
    say("    Запиши пароль — он показывается один раз. Остальным: python app.py adduser «Имя» [--perms chat,draw,search,kb]")


def existing_env(d):
    out = {}
    try:
        for ln in open(os.path.join(d, ".env"), encoding="utf-8"):
            if "=" in ln and not ln.lstrip().startswith("#"):
                k, v = ln.rstrip("\n").split("=", 1)
                out[k.strip()] = v.strip()
    except OSError:
        pass
    return out


def autostart(plan, dry, enable=True):
    step("Автозапуск и ярлыки" if enable else "Ярлык запуска")
    d = plan["dir"]
    if OS == "windows":
        # без окон: смотритель supervisor.pyw (поднимает ComfyUI/Ollama, держит бота, управляется из менеджера)
        pyw, sup = bot_python(d, gui=True), os.path.join(d, "supervisor.pyw")
        say("    смотритель supervisor.pyw" + (" + ярлык в «Автозагрузке»" if enable else " (автозапуск выключен — запуск из менеджера)"))
        if dry or not enable:
            return
        q = lambda x: x.replace("'", "''")
        ps = ("$s=New-Object -ComObject WScript.Shell; "
              f"$l=$s.CreateShortcut((Join-Path $s.SpecialFolders('Startup') 'Tiberius - {q(plan['project'])}.lnk')); $l.TargetPath='{q(pyw)}'; "
              f"$l.Arguments='\"{q(sup)}\"'; $l.WorkingDirectory='{q(d)}'; $l.Save()")
        run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps], timeout=60)
    elif OS == "linux":
        unit_dir = os.path.expanduser("~/.config/systemd/user")
        py = comfy_python(os.path.join(d, "ComfyUI"))
        units = {"tiberius-comfy.service": f"[Unit]\nDescription=ComfyUI\n[Service]\nWorkingDirectory={d}/ComfyUI\nExecStart={py} main.py --listen 127.0.0.1 --port 8188\nRestart=always\n[Install]\nWantedBy=default.target\n",
                 "tiberius-bot.service": f"[Unit]\nDescription=Tiberius\nAfter=tiberius-comfy.service\n[Service]\nWorkingDirectory={d}\nExecStart={bot_python(d)} bot.py\nRestart=always\nRestartSec=10\n[Install]\nWantedBy=default.target\n"}
        say(f"    systemd: {', '.join(units)} (+ loginctl enable-linger, чтобы жило без входа)")
        if dry:
            return
        os.makedirs(unit_dir, exist_ok=True)
        for n, t in units.items():
            open(os.path.join(unit_dir, n), "w").write(t)
        c, o = run(["systemctl", "--user", "daemon-reload"])
        if c:
            say("    ⚠ systemd недоступен — автозапуска нет. Запуск вручную: " + f"{bot_python(d)} {d}/bot.py")
            return
        run(["systemctl", "--user", "enable", "--now", *units] if enable else ["systemctl", "--user", "start", *units])
        if enable:
            run(["loginctl", "enable-linger", os.environ.get("USER", "")])
    elif OS == "mac":
        la = os.path.expanduser("~/Library/LaunchAgents")
        py = comfy_python(os.path.join(d, "ComfyUI"))
        items = {"ru.tiberius.comfy": ([py, "main.py", "--listen", "127.0.0.1", "--port", "8188"], os.path.join(d, "ComfyUI")),
                 "ru.tiberius.bot": ([bot_python(d), "bot.py"], d)}
        say("    launchd: " + ", ".join(items))
        if dry:
            return
        os.makedirs(la, exist_ok=True)
        for label, (args, wd) in items.items():
            argx = "".join(f"<string>{a}</string>" for a in args)
            plist = (f'<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict><key>Label</key><string>{label}</string>'
                     f"<key>ProgramArguments</key><array>{argx}</array><key>WorkingDirectory</key><string>{wd}</string>"
                     f"<key>RunAtLoad</key><{'true' if enable else 'false'}/><key>KeepAlive</key><true/></dict></plist>")
            path = os.path.join(la, label + ".plist")
            open(path, "w").write(plist)
            run(["launchctl", "load", "-w", path])


def launch_and_check(plan, by, dry):
    """запустить сразу (не ждать перезагрузки) и проверить, что всё отвечает"""
    step("Запуск и самопроверка")
    d, port = plan["dir"], plan.get("port") or PORTS["app"]
    if dry:
        say("    запустил бы Tiberius и проверил: приложение, Ollama, ответ модели, ComfyUI" + (", Telegram" if plan.get("tg_token") else ""))
        return
    if not port_busy(port):
        if OS == "windows":
            subprocess.Popen([bot_python(d, gui=True), os.path.join(d, "supervisor.pyw")], cwd=d, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=0x00000008 | 0x00000200 | NOWIN)
        elif OS == "linux":
            run(["systemctl", "--user", "start", "tiberius-comfy.service", "tiberius-bot.service"])
        elif OS == "mac":
            for label in ("ru.tiberius.comfy", "ru.tiberius.bot"):
                run(["launchctl", "start", label])
    for _ in range(90):
        if port_busy(port):
            break
        time.sleep(2)
    res = [("приложение", port_busy(port))]
    llm = [by[m]["ollama"] for m in plan["models"] if by[m].get("ollama") and by[m].get("kind") == "llm"]
    if llm:
        try:
            body = json.dumps({"model": llm[0], "prompt": "Ответь одним словом: готов?", "stream": False, "options": {"num_predict": 8}}).encode()
            with urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{PORTS['ollama']}/api/generate", body,
                                                               {"Content-Type": "application/json"}), timeout=600) as r:
                res.append((f"модель {llm[0]} отвечает", bool(json.load(r).get("response", "").strip())))
        except Exception as e:
            res.append((f"модель {llm[0]} ({e.__class__.__name__})", False))
    vpy = plan.get("env_extra", {}).get("TTS_PY")
    if vpy:
        c, o = run([vpy, "-c", "import torch, transformers; print(torch.cuda.is_available())"], timeout=180)
        res.append(("точный поиск и распознавание речи" + ("" if "True" in o else " (видеокарта не видна — будет медленно)"), c == 0))
    if any(by[m].get("files") for m in plan["models"]):
        for _ in range(60):
            if port_busy(PORTS["comfyui"]):
                break
            time.sleep(2)
        res.append(("ComfyUI (картинки)", port_busy(PORTS["comfyui"])))
    for what, ok in res:
        say(f"    {'✓' if ok else '✗'} {what}")
    if not all(ok for _, ok in res):
        say("    Не всё поднялось сразу — так бывает при первом запуске (ComfyUI долго готовится). Перезагрузите компьютер или запустите ярлык "
            f"«Tiberius - {plan['project']}»; если не поможет — пришлите install.log и bot.log.")


def install(plan, p, args):
    dry = args.dry_run
    os.makedirs(plan["dir"], exist_ok=True)
    by = {m["id"]: m for m in load_catalog()}
    if plan["free_gb"] is not None and plan["free_gb"] < plan["need_gb"] and not dry:
        raise SystemExit(f"Не хватает места: нужно ~{plan['need_gb']} ГБ, свободно {plan['free_gb']} ГБ")
    install_code(plan, dry)
    llm = [m for m in plan["models"] if by[m].get("ollama")]
    if llm:
        install_ollama(plan, dry)
        ensure_ollama_running(dry)
        step("Языковые модели")
        for mid in llm:
            get_ollama_model(by[mid], plan, dry)
    img = [m for m in plan["models"] if by[m].get("files")]
    if img:
        if not (OS == "windows" and os.path.isdir(os.path.expandvars(r"%LOCALAPPDATA%\Comfy-Desktop"))):
            install_comfy(plan, p, dry)
        else:
            step("ComfyUI")
            say("    стоит Comfy Desktop — использую его")
        mdir = comfy_models_dir(plan, p)
        step(f"Модели картинок → {mdir}")
        for mid in img:
            for f in by[mid]["files"]:
                download(hf(f["url"], plan), os.path.join(mdir, f["dir"], f["name"]), dry)
    for mid in plan["models"]:
        if by[mid].get("hf_repos"):
            install_voice_server(plan, p, by[mid], dry)
    for mid in plan["models"]:
        if by[mid].get("integration") == "manual":
            step(by[mid]["title"])
            say("    ставится вручную: " + (by[mid].get("source") or by[mid].get("note") or ""))
        if by[mid].get("script"):
            step(by[mid]["title"])
            script = os.path.join(REPO, by[mid]["script"])
            say(f"    {script}")
            if not dry and OS == "windows":
                run(["cmd", "/c", script], timeout=7200)
    if plan.get("consent"):
        say("Разрешение на самостоятельную установку: " + plan["consent"].get("at", "") + "\n  " + "\n  ".join(plan["consent"].get("actions", [])))
    if plan.get("tg_token"):
        plan.setdefault("owner_code", existing_env(plan["dir"]).get("OWNER_CODE") or hashlib.sha256(os.urandom(32)).hexdigest()[:16])
        setup_telegram(plan, dry)
    write_project(plan, p, dry)
    admin_login(plan, dry)
    autostart(plan, dry, enable=plan.get("autostart", True))
    launch_and_check(plan, by, dry)
    say("\n=== Готово" + (" (пробный прогон, ничего не менял)" if dry else "") + " ===")
    say(f"Приложение: http://127.0.0.1:{plan.get('port') or PORTS['app']}/  (в сети студии — по адресу этой машины)")


def status(plan, p):
    by = {m["id"]: m for m in load_catalog()}
    have_llm = p["software"].get("ollama_models") or []
    mdir = comfy_models_dir(plan, p)
    say(f"\n=== Что стоит из плана «{plan['project']}» ===")
    missing = 0
    for mid in plan["models"]:
        m = by[mid]
        if m.get("ollama"):
            ok = any(n == m["ollama"] or n.startswith(m["ollama"] + ":") for n in have_llm)
        elif m.get("files"):
            ok = all(os.path.exists(os.path.join(mdir, f["dir"], f["name"])) for f in m["files"])
        else:
            ok = None
        missing += ok is False
        say(f"  {'✓' if ok else '✗' if ok is False else '·'} {m['title']}")
    say(f"Не хватает: {missing}" + (" — запусти «install», докачает только недостающее" if missing else ""))


# ---------------------------------------------------------------- вход
ISSUES_URL = os.environ.get("TIBERIUS_ISSUES_URL", "https://github.com/obscurusinf-lab/tiberius-ai/issues/new")  # форма ошибок в открытом репо; пусто — только zip-отчёт
ISSUES_CONTACT = "Telegram @zloy_karlik"  # кому писать без аккаунта GitHub


# ---------- сообщить об ошибке: форма Issues в открытом репо, заполненная заранее (человек видит текст до отправки) ----------
ISSUE_FORM_LIMIT = 7000  # длина ссылки: у GitHub предел около 8 тыс. знаков


def report_scrub(text):
    """из журнала для публичного отчёта: токены, пароли, адреса почты, имя пользователя в путях, названия документов"""
    t = str(text or "")
    t = re.sub(r"(?i)\b(basic|bearer)\s+[A-Za-z0-9+/=._-]{8,}", r"\1 ***", t)
    t = re.sub(r"(?i)\b(\w*(?:token|password|passwd|secret|auth|owner_code|key)\w*)(\s*[:=]\s*)(\S+)", r"\1\2***", t)
    t = re.sub(r"(?i)(пароль\w*)(\s*[:=—-]\s*)(\S+)", r"\1\2***", t)
    t = re.sub(r"\b\d{6,12}:[A-Za-z0-9_-]{30,}\b", "***", t)  # токен Telegram-бота
    t = re.sub(r"\b(?:ghp|gho|ghs|github_pat|sk|hf)_[A-Za-z0-9_]{10,}", "***", t)
    t = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "<почта>", t)
    t = re.sub(r"(?i)([A-Z]:[\\/]+(?:Users|Пользователи)[\\/]+)[^\\/\s\"']+", r"\1…", t)
    t = re.sub(r"(/(?:home|Users)/)[^/\s\"']+", r"\1…", t)
    t = re.sub(r"[^\s\\/\"'«»()\[\]]+\.(?i:docx?|pdf|xlsx?|fdx|txt|md|rtf|odt|pptx?|csv)\b", lambda m: "<файл>." + m.group(0).rsplit(".", 1)[1].lower(), t)
    return t


def issue_url(base, title, what="", log_text="", version="", system=""):
    """ссылка на форму «Ошибка» с заполненными полями; журнал обрезается с начала, чтобы влезть в предел ссылки"""
    import urllib.parse as _up
    if not base:
        return ""
    lines = report_scrub(log_text).splitlines()[-60:]
    while True:
        q = {"template": "bug.yml", "title": report_scrub(title)[:120], "what": report_scrub(what)[:1500],
             "version": version, "system": report_scrub(system)[:300], "log": "\n".join(lines)}
        url = base.rstrip("/") + "?" + _up.urlencode({k: v for k, v in q.items() if v})
        if len(url) <= ISSUE_FORM_LIMIT or not lines:
            return url
        lines = lines[max(1, len(lines) // 5):]


def code_ver():
    """версия Tiberius, которую ставит этот установщик (CODE_VERSION из bot.py рядом)"""
    try:
        m = re.search(r'^CODE_VERSION = "([\d.]+)"', open(os.path.join(HERE, "..", "bot.py"), encoding="utf-8").read(), re.M)
        return m.group(1) if m else ""
    except OSError:
        return ""


def system_line(p):
    """ОС, память, видеокарта — без имени компьютера и пользователя"""
    try:
        o = p.get("os") or {}
        gp = ", ".join(f"{g.get('name', '?')} {g.get('vram_gb', '?')} ГБ" for g in (p.get("gpus") or [])) or "нет"
        return f"{o.get('name', OS)} {o.get('release', '')} {o.get('arch', '')}, ОЗУ {p.get('ram_gb', '?')} ГБ, видеокарта: {gp}"
    except Exception:
        return OS


def support_bundle(d, err=""):
    """zip с журналом установки и разведкой (без токенов и паролей) — на рабочий стол, чтобы клиент просто переслал файл"""
    try:
        desk = os.path.join(os.path.expanduser("~"), "Desktop")
        out = os.path.join(desk if os.path.isdir(desk) else d, f"Tiberius-отчёт-{datetime.datetime.now():%Y%m%d-%H%M}.zip")
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            for n in ("install.log", "probe.json", "plan.json", "bot.log", "tts.log", "supervisor.log"):
                f = os.path.join(d, n)
                if os.path.exists(f):
                    txt = open(f, encoding="utf-8", errors="replace").read()[-400000:]
                    txt = re.sub(r"(TOKEN|PASSWORD|OWNER_CODE|Пароль)([\"']?\s*[:=]\s*)\S+", r"\1\2***", txt)
                    z.writestr(n, txt)
            z.writestr("ошибка.txt", err)
        return out
    except Exception:
        return None


def main():
    global OS
    if OS == "windows":
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    default_dir = {"windows": r"C:\Tiberius", "linux": os.path.expanduser("~/tiberius"), "mac": os.path.expanduser("~/Tiberius")}.get(OS, os.path.expanduser("~/tiberius"))
    ap = argparse.ArgumentParser(description="Установщик Tiberius")
    ap.add_argument("cmd", nargs="?", default="wizard", choices=["wizard", "probe", "plan", "install", "status"])
    ap.add_argument("--dir", default=default_dir)
    ap.add_argument("--project", default="studio")
    ap.add_argument("--all", action="store_true", help="разрешить некоммерческие модели")
    ap.add_argument("--name", default="Tiberius", help="как зовут ассистента у заказчика")
    ap.add_argument("--admin", default="Администратор", help="имя администратора (тебя) — получит логин со всеми правами")
    ap.add_argument("--lang", choices=["ru", "en"], default="ru", help="язык помощника: ru (по умолчанию) или en")
    ap.add_argument("--updates", action="store_true", help="проверять обновления на сервере автора (по умолчанию — нет)")
    ap.add_argument("--report", action="store_true", help="отправлять автору отчёт о состоянии (только вместе с --updates)")
    ap.add_argument("--support", default="в поддержку", help="кому писать, если сломалось (покажется в самопроверке)")
    ap.add_argument("--only", type=lambda s: [x.strip() for x in s.split(",") if x.strip()])
    ap.add_argument("--skip", type=lambda s: [x.strip() for x in s.split(",") if x.strip()])
    ap.add_argument("--tg-token", help="токен Telegram-бота от @BotFather (без него Telegram выключен)")
    ap.add_argument("--tg-name", help="имя бота в Telegram (по умолчанию — имя помощника)")
    ap.add_argument("--tg-proxy", help="прокси для api.telegram.org, если он закрыт: http://адрес:порт")
    ap.add_argument("--mode", choices=list(MODES), help="кто пользуется: family (дом и семья) или enthusiast. Не указан — режим не пишется, ведёт себя как enthusiast; на повторной установке прежний режим не меняется")
    ap.add_argument("--hf-mirror")
    ap.add_argument("--proxy")
    ap.add_argument("--yes", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--from-probe", help="взять разведку из probe.json другой машины (подобрать план удалённо)")
    ap.add_argument("--no-net-check", action="store_true", help="не сверять файлы моделей с сервером")
    args = ap.parse_args()
    args.dir = os.path.abspath(os.path.expanduser(args.dir))
    if args.proxy:
        os.environ["HTTPS_PROXY"] = os.environ["HTTP_PROXY"] = args.proxy
    os.makedirs(args.dir, exist_ok=True)
    LOG[0] = os.path.join(args.dir, "install.log")
    say(f"Tiberius — установщик ({args.cmd}), {datetime.datetime.now():%d.%m.%Y %H:%M}")

    if args.from_probe:
        p = json.load(open(args.from_probe, encoding="utf-8"))
        if args.cmd in ("install", "wizard") and not args.dry_run:
            raise SystemExit("--from-probe — только для plan/probe/status или --dry-run: ставить надо на самой машине")
        OS = p["os"]["name"]
        for d in p["disks"]:
            d["target"] = d["target"] or False
    else:
        p = probe(args)
    json.dump(p, open(os.path.join(args.dir, "probe.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    show_probe(p)
    if args.cmd == "probe":
        return
    plan_path = os.path.join(args.dir, "plan.json")
    if args.cmd in ("status", "install") and os.path.exists(plan_path) and not (args.only or args.skip or args.all):
        plan = json.load(open(plan_path, encoding="utf-8"))
        plan["free_gb"] = next((d["free_gb"] for d in p["disks"] if d["target"]), plan.get("free_gb"))
        say(f"\nБеру сохранённый план {plan_path}")
    else:
        plan = make_plan(p, args)
    if args.mode:  # сохранённый план мог быть составлен без режима
        plan["mode"] = args.mode
    show_plan(plan)
    if args.cmd == "status":
        status(plan, p)
        return
    if not args.no_net_check and p["net"].get("huggingface"):
        bad, real = check_urls(plan)
        if real:
            say(f"Файлы картинок по данным сервера: {real} ГБ")
        if bad:
            say("  ⚠ Не нашёл на сервере: " + "; ".join(bad) + " — поправь catalog.json или убери модель (--skip)")
    for k in ("tg_token", "tg_name", "tg_proxy"):
        if getattr(args, k, None):
            plan[k] = getattr(args, k)
    json.dump(public_plan(plan), open(plan_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    say(f"План сохранён: {plan_path}")
    if args.cmd == "plan":
        return
    if not (args.yes or args.dry_run):
        say("\nДальше установщик всё сделает сам: поставит недостающие программы (Ollama, ComfyUI), скачает модели, создаст настройки, вход администратора и автозапуск.")
        if input("Разрешаешь действовать самостоятельно? [д/н] ").strip().lower() not in ("д", "да", "y", "yes"):
            say("Отменил. План можно поправить (--only/--skip/--all) и запустить снова.")
            return
    if not args.dry_run:
        plan["consent"] = {"at": datetime.datetime.now().isoformat(timespec="seconds"), "actions": ["командная строка: " + ("--yes" if args.yes else "подтверждено вручную")]}
    try:
        install(plan, p, args)
    except (RuntimeError, OSError) as e:
        say(f"\n✗ Остановился: {e}\nЗапусти ещё раз — уже скачанное повторно не качается. Журнал: {LOG[0]}")
        rep_ = support_bundle(args.dir, str(e))
        if rep_:
            say(f"Отчёт для поддержки: {rep_} — пришли этот файл, по нему видно, где споткнулось.")
        sys.exit(1)


if __name__ == "__main__":
    main()
