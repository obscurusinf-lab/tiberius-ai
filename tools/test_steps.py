# Образцы голоса разговора на разном числе шагов: voice_test/steps_<N>.wav + время. Итог — test_steps.md.
import os, time, json, urllib.request
import bot
P = bot.TTS_SRV["port"]
PH = "Привет! Сегодня у нас по плану разбор сценария: начнём с пятой серии, там три смены на натуре."
bot.espeech_ready()
L = []
for n in (8, 6, 5, 4, 8, 6, 5, 4):
    t = time.time()
    req = urllib.request.Request(f"http://127.0.0.1:{P}/tts", data=json.dumps({"text": PH, "steps": n}).encode(),
                                 headers={"Content-Type": "application/json"})
    with bot.LOCAL.open(req, timeout=180) as r:
        w = r.read()
    open(os.path.join(bot.HERE, "voice_test", f"steps_{n}.wav"), "wb").write(w)
    L.append(f"- {n} шагов: {time.time() - t:.2f} с на {(len(w) - 44) / 48000:.1f} с речи")
open(os.path.join(bot.HERE, "test_steps.md"), "w", encoding="utf-8").write("# Шаги голоса\n\n" + "\n".join(L[4:]) + "\n")
print("\n".join(L))
