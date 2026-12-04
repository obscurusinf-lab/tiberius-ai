# Карточка сцены, сводка серии, кнопки к номерам сцен — на настоящих сценариях (вывод под NDA — только на этом компьютере). Итог — test_scene.md.
import os, time
import bot
L = []
t = time.time()
f = bot.scene_find("3-28", "гроза")
L.append(f"scene_find 3-28 гроза: {f}")
L.append(bot.scene_card(*f[0]) if f else "—")
L.append(f"scene_find 2-14 (без проекта): {bot.scene_find('2-14')}")
docs = [d for d in bot.bd_docs() if "Гроза" in d and "03" in d]
s = bot.series_summary(docs[0]) if docs else "—"
L.append(s[:2500] + f"\n… всего строк: {s.count(chr(10))}")
L.append(f"scenes_in_answer: {bot.scenes_in_answer('Орлов занят в сц. 3-28, 3-29 и 2-14.')}")
L.append(f"время: {time.time() - t:.2f} с")
open(os.path.join(bot.HERE, "test_scene.md"), "w", encoding="utf-8").write("# Сцены\n\n" + "\n\n".join(L) + "\n")
