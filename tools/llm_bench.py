# -*- coding: utf-8 -*-
"""Замер скорости Qwen4 (llama-server) на разных ключах запуска.

  python tools/llm_bench.py [имя_набора ...] [--port 8091] [--out llm/bench] [--set имя '{"cpu_moe": "34"}']
  без имён — один замер того, что запускает бот сейчас («default»); имена наборов — в SETS ниже

Закрывает llama-server бота (порт LLAMA_PORT), по очереди поднимает свой на запасном порту с каждым набором ключей,
задаёт один и тот же русский вопрос и вопрос с длинной «выдержкой из базы» (~3000 токенов), записывает
скорость ответа и чтения запроса, время до первого слова, видеопамять и свободную память; потом закрывает сервер.
Бот поднимет свой llama-server сам при следующем разговоре. Результаты — llm/bench/results.jsonl и таблица в конце.
"""
import ctypes
import json
import os
import subprocess
import sys
import threading
import time
import urllib.request

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import llm_switch as LS  # noqa: E402

# наборы считаются от старого запуска (до 06.12.2026: автоподбор --fit, без кэша экспертов, MTP и прочего), кроме
# «default» — это ровно то, что сейчас запускает бот (llm_switch.config + .env)
BASE = {"ctx": 32768, "cpu_moe": "auto", "moe_cache": 0, "ubatch": 0, "mtp": 0, "load_mode": "", "args": ""}
# имя → изменения настроек (ключи config() из llm_switch); args — дополнительные ключи llama-server
SETS = {
    "default": None,
    "base": {},
    "moe40": {"cpu_moe": "40"},
    "moe34": {"cpu_moe": "34"},
    "moe28": {"cpu_moe": "28"},
    "moe22": {"cpu_moe": "22"},
    "moe40c4": {"cpu_moe": "40", "args": "--moe-cache-mib 4096"},
    "moe40c6": {"cpu_moe": "40", "args": "--moe-cache-mib 6144"},
    "moe40c7": {"cpu_moe": "40", "args": "--moe-cache-mib 7168"},
    "moe34c4": {"cpu_moe": "34", "args": "--moe-cache-mib 4096"},
    "c6-mtp1": {"cpu_moe": "40", "args": "--moe-cache-mib 6144 --spec-type draft-mtp --spec-draft-n-max 1"},
    "c6-mtp2": {"cpu_moe": "40", "args": "--moe-cache-mib 6144 --spec-type draft-mtp --spec-draft-n-max 2"},
    "c6-ub2048": {"cpu_moe": "40", "args": "--moe-cache-mib 6144 -ub 2048 -b 2048"},
    "c6-t8": {"cpu_moe": "40", "args": "--moe-cache-mib 6144 -t 8"},
    "c6-t16": {"cpu_moe": "40", "args": "--moe-cache-mib 6144 -t 16 -tb 24"},
    "c6-ctx16k": {"cpu_moe": "40", "ctx": 16384, "args": "--moe-cache-mib 6144"},
    "c6-ctx8k": {"cpu_moe": "40", "ctx": 8192, "args": "--moe-cache-mib 6144"},
    "c6-nommap": {"cpu_moe": "40", "args": "--moe-cache-mib 6144 --load-mode none"},
    "c6-share02": {"cpu_moe": "40", "args": "--moe-cache-mib 6144 --moe-cache-cpu-share 0.2"},
    "c6-ub-mtp1": {"cpu_moe": "40", "args": "--moe-cache-mib 6144 -ub 2048 -b 2048 --spec-type draft-mtp --spec-draft-n-max 1"},
    "c5-ub-mtp1": {"cpu_moe": "40", "args": "--moe-cache-mib 5120 -ub 2048 -b 2048 --spec-type draft-mtp --spec-draft-n-max 1"},
    "c5-ub": {"cpu_moe": "40", "args": "--moe-cache-mib 5120 -ub 2048 -b 2048"},
    "c5-ub-mtp1-nommap": {"cpu_moe": "40", "args": "--moe-cache-mib 5120 -ub 2048 -b 2048 --spec-type draft-mtp --spec-draft-n-max 1 --load-mode none"},
    "c5-ub-nommap": {"cpu_moe": "40", "args": "--moe-cache-mib 5120 -ub 2048 -b 2048 --load-mode none"},
}
QUESTION = "Объясни, чем сценарий отличается от синопсиса, и придумай короткий синопсис для выдуманного фильма про маяк."
FACTS = [
    "Сцена {n}. Маяк на мысе Серый Камень. Смотритель Орест Луговой записывает в журнал, что лампа мигнула {n} раз.",
    "Его помощница Вера Тихонравова приносит ящик с запчастями и говорит, что катер придёт только через {n} дней.",
    "Ночью в бухте появляется чужая лодка без огней; Орест считает удары волн и насчитывает {n}.",
    "Утром на ступенях находят мокрый конверт с картой острова, на обороте — цифра {n} и слово «прилив».",
]


def rag_prompt(n_scenes=28):
    parts = []
    for i in range(1, n_scenes + 1):
        parts.append(" ".join(f.format(n=i) for f in FACTS))
    ctx = "\n".join(parts)
    return [{"role": "system", "content": "Ты помощник сценариста. Отвечай по-русски, опираясь только на выдержки из базы.\n\nВыдержки из базы:\n" + ctx},
            {"role": "user", "content": "Кратко перескажи, что происходило в сценах 7, 19 и 26, и что общего у этих сцен."}]


def avail_ram():
    if os.name != "nt":
        try:
            for ln in open("/proc/meminfo"):
                if ln.startswith("MemAvailable"):
                    return int(ln.split()[1]) * 1024
        except OSError:
            return 0

    class MS(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong), ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong), ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong), ("x", ctypes.c_ulonglong)]
    m = MS()
    m.dwLength = ctypes.sizeof(MS)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return m.ullAvailPhys


def vram_used():
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"], capture_output=True,
                             text=True, timeout=15, creationflags=LS.NOWIN).stdout
        return int(out.strip().splitlines()[0]) * 1024 ** 2
    except Exception:
        return 0


def gpu_shared(pid):
    """видеопамять процесса: (своя, «общая» — из обычной памяти, если не влезло) по счётчикам Windows"""
    if os.name != "nt":
        return 0, 0
    ps = ("$s=(Get-Counter '\\GPU Process Memory(pid_%d_*)\\Shared Usage','\\GPU Process Memory(pid_%d_*)\\Dedicated Usage' "
          "-ErrorAction SilentlyContinue).CounterSamples; "
          "$d=($s|?{$_.Path -like '*dedicated*'}|Measure-Object CookedValue -Sum).Sum; "
          "$h=($s|?{$_.Path -like '*shared*'}|Measure-Object CookedValue -Sum).Sum; \"$d $h\"") % (pid, pid)
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True, timeout=60,
                             creationflags=LS.NOWIN).stdout.split()
        return int(float(out[0] or 0)), int(float(out[1] or 0))
    except Exception:
        return 0, 0


class Watch:
    """минимум свободной памяти, пока идёт замер"""
    def __init__(self):
        self.low, self.stop = avail_ram(), False
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        while not self.stop:
            self.low = min(self.low, avail_ram())
            time.sleep(0.5)


def ask(port, messages, max_tokens, timeout=900):
    """потоковый запрос → (текст, время до первого слова, timings сервера)"""
    body = {"model": LS.ALIAS, "messages": messages, "max_tokens": max_tokens, "temperature": 0, "stream": True,
            "cache_prompt": False, "reasoning_effort": "none", "chat_template_kwargs": {"enable_thinking": False},
            "stream_options": {"include_usage": True}}
    req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    t0, first, text, timings = time.time(), None, "", {}
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=timeout) as r:
        for line in r:
            line = line.strip()
            if not line.startswith(b"data:") or line[5:].strip() == b"[DONE]":
                continue
            ch = json.loads(line[5:])
            timings = ch.get("timings") or timings
            for c in ch.get("choices") or []:
                d = c.get("delta") or {}
                if d.get("content"):
                    if first is None:
                        first = time.time() - t0
                    text += d["content"]
    return text, first, timings


def run_set(name, change, exe, env, port, out_dir):
    cfg = LS.config(env, HERE)
    if change is not None:
        cfg.update(BASE)
        cfg.update(change)
        cfg["args"] = " ".join(x for x in (env.get("LLAMA_ARGS") or "", cfg["args"]) if x)
    cfg["port"] = port
    log = os.path.join(out_dir, f"{name}.log")
    if os.path.exists(log):
        os.remove(log)
    res = {"name": name, "cmd": " ".join(LS.server_cmd(cfg, exe)[3:]), "ram_before": avail_ram()}
    w = Watch()
    t = time.time()
    proc = LS.start_server(cfg, exe, log)
    try:
        ok, why = LS.wait_ready(proc, port, 900)
        res["load_s"] = round(time.time() - t, 1)
        if not ok:
            res["error"] = why
            return res
        res["vram_loaded"] = vram_used()
        res["ram_loaded"] = avail_ram()
        for key, msgs, mt in (("q", [{"role": "user", "content": QUESTION}], 400), ("rag", rag_prompt(), 200)):
            try:
                text, first, tm = ask(port, msgs, mt)
            except Exception as e:
                res[key + "_error"] = repr(e)
                continue
            res[key] = {"gen_tps": round(tm.get("predicted_per_second") or 0, 2), "pp_tps": round(tm.get("prompt_per_second") or 0, 1),
                        "prompt_n": tm.get("prompt_n"), "gen_n": tm.get("predicted_n"), "ttft_s": round(first or 0, 2),
                        "draft_n": tm.get("draft_n"), "draft_acc": tm.get("draft_n_accepted"), "text": text}
        res["vram_used"] = vram_used()
        res["gpu_dedicated"], res["gpu_shared"] = gpu_shared(proc.pid)
        res["ram_after"] = avail_ram()
    finally:
        w.stop = True
        res["ram_low"] = w.low
        LS.stop_server(port, proc)
        time.sleep(3)
    return res


def gb(n):
    return f"{(n or 0) / 1024 ** 3:.1f}"


def table(rows):
    head = "| набор | загрузка, с | ответ ток/с | чтение ток/с | 1-е слово, с | RAG: ответ ток/с | RAG: чтение ток/с | RAG: 1-е слово, с | VRAM, ГБ | общая VRAM, ГБ | своб. RAM мин, ГБ |"
    out = [head, "|" + "---|" * 11]
    for r in rows:
        q, g = r.get("q") or {}, r.get("rag") or {}
        if r.get("error"):
            out.append(f"| {r['name']} | {r.get('load_s')} | ошибка: {r['error']} |||||||||")
            continue
        out.append(f"| {r['name']} | {r.get('load_s')} | {q.get('gen_tps')} | {q.get('pp_tps')} | {q.get('ttft_s')} | {g.get('gen_tps')} | "
                   f"{g.get('pp_tps')} ({g.get('prompt_n')} ток) | {g.get('ttft_s')} | {gb(r.get('vram_used'))} | {gb(r.get('gpu_shared'))} | {gb(r.get('ram_low'))} |")
    return "\n".join(out)


def main(argv):
    port, out_dir, names, extra = 8091, os.path.join(HERE, "llm", "bench"), [], {}
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--port":
            port, i = int(argv[i + 1]), i + 2
            continue
        if a == "--out":
            out_dir, i = argv[i + 1], i + 2
            continue
        if a == "--set":  # --set имя 'json с изменениями'
            extra[argv[i + 1]] = json.loads(argv[i + 2])
            names.append(argv[i + 1])
            i += 3
            continue
        names.append(a)
        i += 1
    sets = dict(SETS, **extra)
    names = names or ["default"]
    bad = [n for n in names if n not in sets]
    if bad:
        print("нет таких наборов:", ", ".join(bad), "\nесть:", ", ".join(sets))
        return 2
    env = LS.read_env(os.path.join(HERE, ".env")) if os.path.exists(os.path.join(HERE, ".env")) else {}
    cfg = LS.config(env, HERE)
    exe = LS.find_server(cfg)
    if not exe:
        print("llama-server не найден — сначала llm-qwen4.bat")
        return 1
    os.makedirs(out_dir, exist_ok=True)
    print(f"Закрываю llama-server бота (порт {cfg['port']}) на время замеров.", flush=True)
    LS.stop_server(cfg["port"])
    time.sleep(3)
    rows = []
    for n in names:
        print(f"== {n}", flush=True)
        r = run_set(n, sets[n], exe, env, port, out_dir)
        rows.append(r)
        with open(os.path.join(out_dir, "results.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(dict(r, time=time.strftime("%Y-%m-%d %H:%M:%S")), ensure_ascii=False) + "\n")
        print(table([r]).splitlines()[-1], flush=True)
    print("\n" + table(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
