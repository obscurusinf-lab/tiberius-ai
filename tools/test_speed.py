# Где теряется время в живом разговоре: память видеокарты, распознавание и озвучка по 3 раза подряд, с моделью разговора в памяти и без.
# Запуск ботом: run-test.request «test_speed.py». Итог — test_speed.md.
import os, time, json, subprocess, urllib.request, urllib.parse
import bot
L = []
P = bot.TTS_SRV["port"]


def smi():
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=memory.used,memory.total,utilization.gpu", "--format=csv,noheader"],
                           capture_output=True, text=True, timeout=20)
        a = subprocess.run(["nvidia-smi", "--query-compute-apps=pid,process_name,used_memory", "--format=csv,noheader"],
                           capture_output=True, text=True, timeout=20)
        return r.stdout.strip() + " | " + "; ".join(x.strip() for x in a.stdout.splitlines() if x.strip())
    except Exception as e:
        return f"nvidia-smi: {e}"


def post(path, data, ctype="application/json", timeout=180):
    req = urllib.request.Request(f"http://127.0.0.1:{P}{path}", data=data, headers={"Content-Type": ctype})
    with bot.LOCAL.open(req, timeout=timeout) as r:
        return r.read()


def ps():
    m = bot.http_json(bot.LOCAL, f"{bot.OLLAMA}/api/ps", timeout=10).get("models", [])
    return ", ".join(f"{x['name']} {x.get('size_vram', 0) / 1e9:.1f} ГБ" for x in m) or "пусто"


bot.talk_warm()
for _ in range(120):
    if bot.talk_state().get("ready"):
        break
    time.sleep(1)
time.sleep(10)
src = os.path.join(bot.HERE, "voice_test", "omnivoice_16шагов_привет.wav")
wav16 = os.path.join(bot.HERE, "voice_test", "_in16.wav")
t = bot.voice_tools()
subprocess.run([t["ffmpeg"], "-y", "-loglevel", "error", "-i", src, "-ar", "16000", "-ac", "1", wav16])
audio = open(wav16, "rb").read()
dur = (len(audio) - 44) / 32000


def round_(label):
    L.append(f"## {label}")
    L.append(f"- видеокарта: {smi()}")
    L.append(f"- Ollama: {ps()}")
    for i in range(3):
        t0 = time.time()
        txt = json.loads(post("/stt?prompt=" + urllib.parse.quote("Разговор с Тиберий."), audio, "audio/wav")).get("text", "")
        L.append(f"- распознавание {i + 1} ({dur:.1f} с речи): {time.time() - t0:.2f} с — «{txt[:50]}»")
    for steps in (8, 8, 8, 4):
        t0 = time.time()
        w = post("/tts", json.dumps({"text": "Привет! Слушаю тебя, что делаем?", "steps": steps}).encode())
        L.append(f"- озвучка {steps} шагов: {time.time() - t0:.2f} с на {(len(w) - 44) / 48000:.1f} с речи")
    t0 = time.time()
    first = []
    bot.chat_answer([{"role": "user", "content": "Скажи одно короткое предложение про погоду."}], False, False, model=bot.talk_model(),
                    num_predict=80, num_ctx=bot.TALK_CTX, on_text=lambda s, th=False: first or (s.strip() and first.append(time.time() - t0)))
    L.append(f"- модель разговора: первое слово {first[0] if first else 0:.2f} с, ответ {time.time() - t0:.2f} с")


round_("всё загружено, как в разговоре")
bot.http_json(bot.LOCAL, f"{bot.OLLAMA}/api/generate", {"model": bot.talk_model(), "keep_alive": 0}, timeout=60)
time.sleep(5)
L.append("")
L.append("## без модели разговора в видеокарте (только голос)")
L.append(f"- видеокарта: {smi()}")
for i in range(2):
    t0 = time.time()
    post("/stt?prompt=x", audio, "audio/wav")
    L.append(f"- распознавание: {time.time() - t0:.2f} с")
for i in range(2):
    t0 = time.time()
    w = post("/tts", json.dumps({"text": "Привет! Слушаю тебя, что делаем?", "steps": 8}).encode())
    L.append(f"- озвучка 8 шагов: {time.time() - t0:.2f} с на {(len(w) - 44) / 48000:.1f} с речи")
open(os.path.join(bot.HERE, "test_speed.md"), "w", encoding="utf-8").write("# Скорость разговора по частям\n\n" + "\n".join(L) + "\n")
print("\n".join(L))
