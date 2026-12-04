# Замер живого разговора на этом компьютере: прогрев → распознавание фразы → ответ модели разговора → первая озвученная фраза.
# Запуск ботом: run-test.request «test_talk.py». Итог — test_talk.md.
import os, time, json, types
import sys
import bot
A = dict(x.split('=', 1) for x in sys.argv[1:] if '=' in x)
if A.get('model'):
    bot.ENV['TALK_MODEL'] = A['model']  # замер с другой моделью разговора
if A.get('ctx'):
    bot.TALK_CTX = int(A['ctx'])  # замер с другим окном разговора
L = [f"модель разговора: {bot.talk_model()}, окно {bot.TALK_CTX}"]
T0 = time.time()
bot.talk_warm()
ready = None
for _ in range(120):
    st = bot.talk_state()
    if st.get("ready"):
        ready = round(time.time() - T0, 1)
        break
    time.sleep(1)
L.append(f"прогрев до «готово»: {ready} с ({st})")
time.sleep(8)  # дать допрогреться голосу («Готов.»)
ps = bot.http_json(bot.LOCAL, f"{bot.OLLAMA}/api/ps", timeout=10).get("models", [])
L.append("в памяти Ollama: " + ", ".join(f"{m['name']} {m.get('size_vram', 0) / 1e9:.1f}/{m.get('size', 0) / 1e9:.1f} ГБ" for m in ps))
wav = os.path.join(bot.HERE, "voice_test", "omnivoice_16шагов_привет.wav")
events = []


class FakeApp:
    @staticmethod
    def talk(chat, data, last, err=None):
        events.append((round(time.time() - t_end, 2), bool(data), last, err))


bot.APP = FakeApp
bot.is_app = lambda chat: True
for q in ["привет", "Расскажи в двух словах, чем ты можешь помочь на съёмочной площадке?",
          "Объясни подробнее, как ты ищешь по документам и почему тебе можно верить в цифрах."]:
    events.clear()
    t_end = time.time()  # «закончил говорить»
    heard = ""
    if q == "привет" and os.path.exists(wav):
        heard = bot.stt(open(wav, "rb").read())
        t_stt = round(time.time() - t_end, 2)
    else:
        heard, t_stt = q, 0
    sp = bot.TalkSpeaker("app:test", t_end)
    first_tok = []

    def on_text(t, thinking=False):
        if not first_tok and t.strip():
            first_tok.append(round(time.time() - t_end, 2))
        if not thinking:
            sp.feed(t)
    sysmsg = ("Ты Тиберий. Сейчас живой разговор голосом: твой ответ озвучивают по ходу. Первое предложение — короткое. "
              "Отвечай одно-три предложения, без списков.")
    ans = bot.chat_answer([{"role": "system", "content": sysmsg}, {"role": "user", "content": heard}], False, False,
                          model=bot.talk_model(), num_predict=400, num_ctx=bot.TALK_CTX, on_text=on_text)
    t_ans = round(time.time() - t_end, 2)
    sp.finish(ans)
    sp.th.join(60)
    try:
        import subprocess
        L.append("видеокарта: " + subprocess.run(["nvidia-smi", "--query-gpu=memory.used,memory.total", "--format=csv,noheader"],
                                                 capture_output=True, text=True, timeout=20).stdout.strip())
    except Exception:
        pass
    first_audio = next((e[0] for e in events if e[1]), None)
    L.append(f"«{q[:40]}»: распознал за {t_stt} с («{heard[:40]}»), первое слово модели {first_tok[0] if first_tok else '—'} с, "
             f"ответ целиком {t_ans} с, **первая фраза голосом {first_audio} с**, всё озвучено {events[-1][0] if events else '—'} с, "
             f"кусков {sum(1 for e in events if e[1])}. Ответ: {ans[:120]}")
open(os.path.join(bot.HERE, f"test_talk{A.get('tag', '')}.md"), "w", encoding="utf-8").write("# Живой разговор — замер\n\nВремя — от конца фразы человека.\n\n"
                                                                           + "\n".join("- " + x for x in L) + "\n")
print("\n".join(L))
