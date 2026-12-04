# Что сейчас видит шар: talk_state, модели в Ollama, сервер голоса. Итог — test_talkstate.md.
import os, json, time
import bot
L = []
t = time.time()
L.append(f"talk_state: {bot.talk_state()} за {time.time() - t:.2f} с")
L.append(f"talk_model: {bot.talk_model()} | installed: {bot.installed()}")
L.append(f"ps: {json.dumps(bot.http_json(bot.LOCAL, f'{bot.OLLAMA}/api/ps', timeout=10), ensure_ascii=False)[:1500]}")
L.append(f"голос: {bot.espeech_up()}")
open(os.path.join(bot.HERE, "test_talkstate.md"), "w", encoding="utf-8").write("\n\n".join(L) + "\n")
print("\n".join(L))
