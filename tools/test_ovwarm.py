# Почему первые фразы OmniVoice медленнее: одна и та же фраза подряд, другая длина, пауза 20 с. Итог — test_ovwarm.md.
import json, time, urllib.request
import bot
P = bot.TTS_SRV["port"]
L = []


def tts(text, steps=8):
    t = time.time()
    req = urllib.request.Request(f"http://127.0.0.1:{P}/tts", data=json.dumps({"text": text, "steps": steps}).encode(),
                                 headers={"Content-Type": "application/json"})
    with bot.LOCAL.open(req, timeout=180) as r:
        w = r.read()
    L.append(f"- {time.time() - t:.2f} с на {(len(w) - 44) / 48000:.1f} с речи — «{text[:30]}»")


A = "Сегодня работаем со сценами на кухне, там Маша и Дима обсуждают машину."
B = "Хорошо."
C = "Я могу найти любую локацию, персонажа или реквизит по сценарию и посчитать, сколько смен уйдёт на каждую."
bot.espeech_ready()
for x in (A, A, A, B, C, A):
    tts(x)
L.append("- пауза 20 с")
time.sleep(20)
for x in (A, C):
    tts(x)
L.append("- пауза 60 с")
time.sleep(60)
for x in (A, A):
    tts(x)
open(bot.os.path.join(bot.HERE, "test_ovwarm.md"), "w", encoding="utf-8").write("# OmniVoice: прогрев\n\n" + "\n".join(L) + "\n")
print("\n".join(L))
