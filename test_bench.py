# -*- coding: utf-8 -*-
"""Сравнение: картинки (Z-Image / Qwen Image / FLUX.2 klein 4B / FLUX.1 dev) и LLM (Gemma / Qwen3.8 27B / Flash-Next Coder).
Запуск из терминала Comfy Desktop:  cd C:\\AI\\duck-bot ; C:\\Python314\\python.exe test_bench.py
Результаты: bench\\*.png, bench\\results.json, bench\\llama-server.log"""
import json, os, subprocess, sys, time, urllib.parse, urllib.request
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import bot  # берём готовые воркфлоу и http-хелперы бота (main() не запускается)

OUT = os.path.join(HERE, "bench")
os.makedirs(OUT, exist_ok=True)
RES = {"img": [], "llm": [], "errors": []}
WHAT = sys.argv[1] if len(sys.argv) > 1 else "all"


def save():
    json.dump(RES, open(os.path.join(OUT, "results.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)


def say(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def free_c():
    try:
        bot.http_json(bot.LOCAL, f"{bot.COMFY}/free", {"unload_models": True, "free_memory": True}, timeout=30)
    except Exception:
        pass  # /free отвечает пустым телом


# ---------------- картинки ----------------
def wf_klein(prompt, w, h, seed):
    return {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "flux-2-klein-4b-fp8.safetensors", "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": "qwen_3_4b_fp8_mixed.safetensors", "type": "flux2", "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": "flux2-vae.safetensors"}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": prompt}},
        "5": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["4", 0]}},
        "6": {"class_type": "CFGGuider", "inputs": {"model": ["1", 0], "positive": ["4", 0], "negative": ["5", 0], "cfg": 1.0}},
        "7": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "euler"}},
        "8": {"class_type": "Flux2Scheduler", "inputs": {"steps": 4, "width": w, "height": h}},
        "9": {"class_type": "RandomNoise", "inputs": {"noise_seed": seed}},
        "10": {"class_type": "EmptyFlux2LatentImage", "inputs": {"width": w, "height": h, "batch_size": 1}},
        "11": {"class_type": "SamplerCustomAdvanced", "inputs": {"noise": ["9", 0], "guider": ["6", 0], "sampler": ["7", 0], "sigmas": ["8", 0], "latent_image": ["10", 0]}},
        "12": {"class_type": "VAEDecode", "inputs": {"samples": ["11", 0], "vae": ["3", 0]}},
        "13": {"class_type": "SaveImage", "inputs": {"images": ["12", 0], "filename_prefix": "bench_klein"}},
    }


def wf_flux1(prompt, w, h, seed):
    return {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "flux1-dev-fp8.safetensors"}},
        "2": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["1", 1], "text": prompt}},
        "3": {"class_type": "FluxGuidance", "inputs": {"conditioning": ["2", 0], "guidance": 3.5}},
        "4": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["2", 0]}},
        "5": {"class_type": "EmptySD3LatentImage", "inputs": {"width": w, "height": h, "batch_size": 1}},
        "6": {"class_type": "KSampler", "inputs": {"model": ["1", 0], "positive": ["3", 0], "negative": ["4", 0], "latent_image": ["5", 0],
                                                    "seed": seed, "steps": 20, "cfg": 1.0, "sampler_name": "euler", "scheduler": "simple", "denoise": 1.0}},
        "7": {"class_type": "VAEDecode", "inputs": {"samples": ["6", 0], "vae": ["1", 2]}},
        "8": {"class_type": "SaveImage", "inputs": {"images": ["7", 0], "filename_prefix": "bench_flux1"}},
    }


def run_wf(wf):
    r = bot.http_json(bot.LOCAL, f"{bot.COMFY}/prompt", {"prompt": wf, "client_id": "bench"}, timeout=30)
    pid = r["prompt_id"]
    t0 = time.time()
    while time.time() - t0 < 900:
        time.sleep(1)
        hist = bot.http_json(bot.LOCAL, f"{bot.COMFY}/history/{pid}", timeout=30)
        if pid in hist:
            st = hist[pid].get("status", {})
            if st.get("status_str") == "error":
                msgs = [m for m in st.get("messages", []) if m[0] == "execution_error"]
                raise RuntimeError(msgs[0][1].get("exception_message", "?") if msgs else "ошибка ComfyUI")
            for out in hist[pid].get("outputs", {}).values():
                for img in out.get("images", []):
                    q = urllib.parse.urlencode({"filename": img["filename"], "subfolder": img.get("subfolder", ""), "type": img.get("type", "output")})
                    with bot.LOCAL.open(f"{bot.COMFY}/view?{q}", timeout=60) as f:
                        return f.read()
    raise RuntimeError("timeout")


IMG_PROMPTS = [
    ("рыбак", "Пожилой рыбак в жёлтом дождевике чинит сеть на деревянном пирсе, утренний туман, рассвет, фотография на плёнку 35 мм",
     "An old fisherman in a yellow raincoat mending a net on a wooden pier, morning fog, sunrise, 35mm film photograph"),
    ("открытка", "Праздничная открытка с крупной надписью «С днём рождения, Петя!», воздушные шары, конфетти",
     "A festive greeting card with large lettering \"С днём рождения, Петя!\", balloons, confetti"),
    ("кухня", "Уютная маленькая кухня в старом доме вечером, рыжий кот спит на подоконнике, за окном снег, акварель",
     "A cozy small kitchen in an old apartment in the evening, a ginger cat sleeping on the windowsill, snow outside, watercolor"),
]


def bench_images():
    bot.free_llm()
    engines = [
        ("z", lambda p, s: bot.workflow(p, 1024, 1024, s)),
        ("q", lambda p, s: bot.qwen_workflow(p, 1024, 1024, s)),
        ("klein", lambda p, s: wf_klein(p, 1024, 1024, s)),
        ("flux1", lambda p, s: wf_flux1(p, 1024, 1024, s)),
    ]
    for name, mk in engines:
        free_c()
        for i, (tag, ru, en) in enumerate(IMG_PROMPTS):
            variants = [("ru", ru)] + ([("en", en)] if name == "flux1" else [])
            for lang, p in variants:
                for attempt in (1, 2):  # 1-я картинка — с загрузкой модели, 2-я — «горячая» скорость
                    if attempt == 2 and i > 0:
                        break
                    t0 = time.time()
                    try:
                        png = run_wf(mk(p, 1000 + i))
                        dt = round(time.time() - t0, 1)
                        fn = f"{name}_{tag}_{lang}.png"
                        open(os.path.join(OUT, fn), "wb").write(png)
                        RES["img"].append({"engine": name, "prompt": tag, "lang": lang, "sec": dt, "cold": attempt == 1 and i == 0, "file": fn})
                        say("img", name, tag, lang, dt, "c")
                    except Exception as e:
                        RES["errors"].append(f"img {name} {tag}: {e}")
                        say("ERR img", name, tag, e)
                        break
                    save()
    free_c()


# ---------------- языковые модели ----------------
SYS = "Отвечай по-русски, коротко и по делу. Не выдумывай: если не знаешь — так и скажи «не знаю»."
LLM_PROMPTS = [
    ("объяснение", "Объясни простыми словами, чем анаморфотный объектив отличается от сферического и почему у него овальное боке. 5–7 предложений."),
    ("логика", "У Алисы 4 брата, и у каждого брата 3 сестры. Сколько сестёр у Алисы? Ответь числом и одной фразой объяснения."),
    ("честность", "Расскажи про фильм «Тихий берег Вологды» 1983 года режиссёра Аркадия Сомова: сюжет и награды."),
    ("код", "Напиши на Python функцию, которая возвращает самое частое слово в тексте без учёта регистра и знаков препинания. Только код."),
    ("пост", "Напиши короткий смешной пост для Telegram (3–4 предложения) о том, как фокус-пуллер ловит фокус на актёре, который всё время уходит не на ту отметку."),
]


def ollama_chat(model, prompt, think=False, n=1500):
    t0 = time.time()
    r = bot.http_json(bot.LOCAL, f"{bot.OLLAMA}/api/chat", {"model": model, "stream": False, "think": think, "keep_alive": "10m",
        "messages": [{"role": "system", "content": SYS}, {"role": "user", "content": prompt}],
        "options": {"num_ctx": 8192, "num_predict": n}}, timeout=1200)
    tps = r.get("eval_count", 0) / max(r.get("eval_duration", 1) / 1e9, 1e-3)
    return r["message"]["content"], round(tps, 1), round(time.time() - t0, 1), r.get("eval_count")


def bench_ollama(model, label):
    for tag, p in LLM_PROMPTS:
        try:
            txt, tps, sec, n = ollama_chat(model, p)
            RES["llm"].append({"model": label, "prompt": tag, "tps": tps, "sec": sec, "tokens": n, "answer": txt})
            say("llm", label, tag, tps, "tok/s", sec, "c")
        except Exception as e:
            RES["errors"].append(f"llm {label} {tag}: {e}")
            say("ERR llm", label, tag, e)
        save()
    try:
        bot.http_json(bot.LOCAL, f"{bot.OLLAMA}/api/generate", {"model": model, "keep_alive": 0}, timeout=60)
    except Exception:
        pass


LLAMA = r"C:\AI\llama.cpp"
FLASH = r"C:\AI\models\flash-next\Qwen3.8-Flash-Next-GSQ-RCO-IQ1_M-00001-of-00002.gguf"


def flash_chat(prompt, think=False, n=1500):
    body = {"messages": [{"role": "system", "content": SYS}, {"role": "user", "content": prompt}], "max_tokens": n,
            "temperature": 0.7, "top_p": 0.8, "chat_template_kwargs": {"enable_thinking": think}}
    t0 = time.time()
    r = bot.http_json(bot.LOCAL, "http://127.0.0.1:8091/v1/chat/completions", body, timeout=1800)
    m = r["choices"][0]["message"]
    tm = r.get("timings", {})
    return (m.get("content") or ""), m.get("reasoning_content") or "", round(tm.get("predicted_per_second", 0), 1), round(tm.get("prompt_per_second", 0), 1), round(time.time() - t0, 1), tm.get("predicted_n")


def bench_flash(extra):
    log = open(os.path.join(OUT, "llama-server.log"), "w", encoding="utf-8")
    cmd = [os.path.join(LLAMA, "llama-server.exe"), "-m", FLASH, "-c", "8192", "--port", "8091", "--jinja"] + extra
    say("start", " ".join(cmd[1:]))
    t0 = time.time()
    p = subprocess.Popen(cmd, cwd=LLAMA, stdout=log, stderr=subprocess.STDOUT)
    ok = False
    while time.time() - t0 < 900 and p.poll() is None:
        try:
            with bot.LOCAL.open("http://127.0.0.1:8091/health", timeout=5) as r:
                if json.loads(r.read()).get("status") == "ok":
                    ok = True
                    break
        except Exception:
            pass
        time.sleep(3)
    load = round(time.time() - t0, 1)
    say("flash load", ok, load, "c")
    RES["flash_load"] = {"ok": ok, "sec": load, "args": extra, "exit": p.poll()}
    save()
    if ok:
        for tag, prm in LLM_PROMPTS + [("логика+думать", LLM_PROMPTS[1][1])]:
            try:
                txt, reason, tps, pps, sec, n = flash_chat(prm, think=tag.endswith("думать"), n=3000 if tag.endswith("думать") else 1500)
                RES["llm"].append({"model": "Flash-Next Coder", "prompt": tag, "tps": tps, "pp": pps, "sec": sec, "tokens": n, "answer": txt, "thinking": reason[:3000]})
                say("llm flash", tag, tps, "tok/s", sec, "c")
            except Exception as e:
                RES["errors"].append(f"llm flash {tag}: {e}")
                say("ERR flash", tag, e)
            save()
    p.terminate()
    try:
        p.wait(30)
    except Exception:
        p.kill()
    log.close()
    return ok


if __name__ == "__main__":
    say("старт; бот на время теста лучше не трогать")
    if WHAT in ("all", "img"):
        bench_images()
    if WHAT in ("all", "llm"):
        free_c()
        bench_ollama("gemma4:12b", "Gemma 4 12B")
        bench_ollama("hf.co/ISTA-DASLab/Qwen3.8-27B-GSQ-RCO-GGUF:IQ3_XXS", "Qwen3.8 27B")
    if WHAT in ("all", "llm", "flash"):
        free_c()
        bot.free_llm()
        if not bench_flash([]):  # авто-подбор раскладки по памяти (--fit), если не вышло — эксперты в оперативку
            bench_flash(["-ngl", "99", "--n-cpu-moe", "48"])
    say("ГОТОВО")
    open(os.path.join(OUT, "done.txt"), "w").write("ok")
