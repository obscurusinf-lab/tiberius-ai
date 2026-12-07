# -*- coding: utf-8 -*-
"""Приборы Тиберия: скорость ответов основной модели и железо — для экрана «Приборы» в приложении и /stats в Telegram.

bot.py после каждого ответа модели зовёт record(): из llama-server (Qwen4) берёт его собственные timings
(predicted_per_second, prompt_per_second…), из Ollama — eval_count/eval_duration и prompt_eval_*.
Время до первого слова: при потоковом ответе — от запроса до первого куска, иначе — по цифрам сервера.
hw() — видеокарта (nvidia-smi, если есть) и оперативка; нет nvidia-smi — пусто, без ошибок.
Только стандартная библиотека; данные — в памяти (после перезапуска история пустая). Тексты для людей — в bot.py и web/.
"""
import collections, os, subprocess, threading, time

KEEP = 60                       # ответов в истории (на графике — последние 30)
RING = collections.deque(maxlen=KEEP)
LOCK = threading.Lock()
COUNT = [0]                     # всего записей с запуска — экран понимает, что пришёл новый ответ
HW = {"t": 0.0, "d": {}}        # кэш железа на пару секунд: экран опрашивает часто, nvidia-smi не бесплатный


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _rnd(v, n=2):
    return round(v, n) if v else 0.0


def from_llama(j, t0=None, first=None):
    """ответ llama-server (OpenAI + timings) → запись. j — итоговый ответ или последний кусок потока с timings"""
    tm = j.get("timings") or {}
    gen_n, gen_ms = _num(tm.get("predicted_n")), _num(tm.get("predicted_ms"))
    pr_n, pr_ms = _num(tm.get("prompt_n")), _num(tm.get("prompt_ms"))
    gen_tps = _num(tm.get("predicted_per_second")) or (gen_n / gen_ms * 1000 if gen_ms else 0.0)
    pr_tps = _num(tm.get("prompt_per_second")) or (pr_n / pr_ms * 1000 if pr_ms else 0.0)
    ttft = (first - t0) if (first and t0) else pr_ms / 1000
    return {"engine": "llama.cpp", "model": j.get("model") or "Qwen4", "gen_tps": gen_tps, "prompt_tps": pr_tps, "ttft": ttft,
            "gen_tokens": int(gen_n), "prompt_tokens": int(pr_n), "cached_tokens": int(_num(tm.get("cache_n"))),
            "gen_s": gen_ms / 1000, "prompt_s": pr_ms / 1000}


def from_ollama(j, t0=None, first=None):
    """последний кусок Ollama (done: true) или ответ без потока → запись. Длительности у Ollama — в наносекундах"""
    gen_n, gen_ns = _num(j.get("eval_count")), _num(j.get("eval_duration"))
    pr_n, pr_ns = _num(j.get("prompt_eval_count")), _num(j.get("prompt_eval_duration"))
    load_ns = _num(j.get("load_duration"))
    ttft = (first - t0) if (first and t0) else (load_ns + pr_ns) / 1e9
    return {"engine": "ollama", "model": j.get("model") or "", "gen_tps": gen_n / gen_ns * 1e9 if gen_ns else 0.0,
            "prompt_tps": pr_n / pr_ns * 1e9 if pr_ns else 0.0, "ttft": ttft,
            "gen_tokens": int(gen_n), "prompt_tokens": int(pr_n), "cached_tokens": 0,
            "gen_s": gen_ns / 1e9, "prompt_s": pr_ns / 1e9, "load_s": load_ns / 1e9}


def record(engine, j, t0=None, first=None, model=None, ctx=None, stream=False):
    """записать ответ. engine: "llama.cpp" или "ollama". Пустые (ни одного токена) не пишу. → запись или None"""
    r = from_llama(j, t0, first) if engine == "llama.cpp" else from_ollama(j, t0, first)
    if not r["gen_tokens"] and not r["gen_tps"]:
        return None
    if model and (engine == "ollama" or not j.get("model")):
        r["model"] = model
    for k in ("gen_tps", "prompt_tps", "gen_s", "prompt_s", "load_s"):
        if k in r:
            r[k] = _rnd(r[k])
    r["ttft"] = _rnd(r["ttft"], 3)
    r.update(t=time.time(), ctx=int(ctx or 0), stream=bool(stream), total=_rnd(time.time() - t0, 3) if t0 else 0.0)
    with LOCK:
        RING.append(r)
        COUNT[0] += 1
    return r


def history(n=30):
    with LOCK:
        return list(RING)[-n:]


def last():
    with LOCK:
        return dict(RING[-1]) if RING else None


def reset():
    with LOCK:
        RING.clear()
        COUNT[0] = 0


# ---------- железо ----------
def _nvsmi_exe():
    if os.name == "nt":
        for p in (os.path.expandvars(r"%SystemRoot%\System32\nvidia-smi.exe"), r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe"):
            if os.path.exists(p):
                return p
    return "nvidia-smi"


def parse_nvsmi(out):
    """строка nvidia-smi --query-gpu=name,utilization.gpu,temperature.gpu,memory.used,memory.total,power.draw → словарь (первая карта)"""
    line = next((l for l in (out or "").splitlines() if l.strip()), "")
    p = [x.strip() for x in line.split(",")]
    if len(p) < 5:
        return {}
    num = lambda s: _num(s) if s and "N/A" not in s and "[" not in s else None
    used, total = num(p[3]), num(p[4])
    return {"name": p[0].replace("NVIDIA GeForce ", "").replace("NVIDIA ", ""), "util": num(p[1]), "temp": num(p[2]),
            "vram_used_gb": round(used / 1024, 1) if used is not None else None,
            "vram_total_gb": round(total / 1024, 1) if total is not None else None,
            "power_w": num(p[5]) if len(p) > 5 else None}


def gpu():
    try:
        kw = {"creationflags": 0x08000000} if os.name == "nt" else {}  # без мигающего окна консоли
        out = subprocess.run([_nvsmi_exe(), "--query-gpu=name,utilization.gpu,temperature.gpu,memory.used,memory.total,power.draw",
                              "--format=csv,noheader,nounits"], capture_output=True, timeout=4, **kw)
        return parse_nvsmi(out.stdout.decode("utf-8", "replace")) if out.returncode == 0 else {}
    except Exception:
        return {}


def ram():
    """→ {"ram_used_gb", "ram_total_gb"} или {}"""
    try:
        if os.name == "nt":
            import ctypes

            class MS(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong), ("ullTotalPhys", ctypes.c_ulonglong),
                            ("ullAvailPhys", ctypes.c_ulonglong), ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong), ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            m = MS()
            m.dwLength = ctypes.sizeof(MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            total, avail = m.ullTotalPhys, m.ullAvailPhys
        else:
            mi = {}
            for l in open("/proc/meminfo"):
                k, v = l.split(":", 1)
                mi[k] = int(v.split()[0]) * 1024
            total, avail = mi["MemTotal"], mi.get("MemAvailable", mi.get("MemFree", 0))
        g = 1024 ** 3
        return {"ram_used_gb": round((total - avail) / g, 1), "ram_total_gb": round(total / g, 1)}
    except Exception:
        return {}


def hw(max_age=2.5):
    if time.time() - HW["t"] > max_age:
        d = dict(gpu())
        d.update(ram())
        HW.update(t=time.time(), d=d)
    return dict(HW["d"])


def snapshot(n=30):
    """всё для экрана: последний ответ, история (для графика), средние, железо"""
    hist = history(n)
    sp = [r["gen_tps"] for r in hist if r["gen_tps"]]
    return {"last": hist[-1] if hist else None, "count": COUNT[0], "hist": hist, "hw": hw(),
            "avg_tps": _rnd(sum(sp) / len(sp)) if sp else 0.0, "best_tps": max(sp) if sp else 0.0}
