# Подготовка перепроверки разметки: образцы из эталона (серия 1) → bd_examples.txt; серии 2–3 — стереть разметку и поставить в очередь.
# Запуск ботом: run-test.request «test_bdprep.py gold=эталон/lyuty.docx proj=Гроза series=2,3». Итог — test_bdprep.md.
import os, re, sys, json, random, sqlite3
import bot
sys.argv = [sys.argv[0]] + sys.argv[1:]
A = dict(x.split("=", 1) for x in sys.argv[1:] if "=" in x)
import importlib.util
spec = importlib.util.spec_from_file_location("g", os.path.join(bot.HERE, "test_bdgold.py"))
L = []
# эталон разбираем тем же кодом, что и сверка (без её подсчётов)
src = open(os.path.join(bot.HERE, "test_bdgold.py"), encoding="utf-8").read().split("db = sqlite3.connect")[0]
g = {"__name__": "x"}
sys.argv = [sys.argv[0], "gold=" + A["gold"], "proj=" + A["proj"]]
exec(src, g)
gold, items = g["gold"], g["items"]
db = sqlite3.connect(bot.SCENES_DB)
sc = {g["norm_n"](n): (doc, o, text) for doc, o, n, text in db.execute("SELECT doc, ord, n, text FROM scenes WHERE doc LIKE ?", (A["proj"] + "%",))}
cand = [n for n in gold if n.startswith("1-") and n in sc and items(gold[n]["props"]) and 150 < len(sc[n][2]) < 900]
random.seed(7)
pick = sorted(random.sample(cand, min(6, len(cand))), key=lambda n: [int(x) if x.isdigit() else 0 for x in n.split("-")])
ex = []
for n in pick:
    t = re.sub(r"\s+", " ", sc[n][2])[:600]
    ex.append(f"Сцена: {t}\nРеквизит: {', '.join(items(gold[n]['props'])) or '—'}\nМассовка: {', '.join(items(gold[n]['ams'])) or '—'}")
open(bot.BD_EXAMPLES, "w", encoding="utf-8").write("\n\n".join(ex) + "\n")
L.append(f"образцы: {len(ex)} сцен серии 1 ({', '.join(pick)}) → {bot.BD_EXAMPLES}, {sum(len(x) for x in ex)} знаков")
# сбросить разметку серий и поставить в очередь
docs = [d for (d,) in db.execute("SELECT DISTINCT doc FROM scenes WHERE doc LIKE ?", (A["proj"] + "%",))
        if any(re.search(rf"Серия 0?{s}\.", d) for s in A.get("series", "").split(",") if s)]
for d in docs:
    for t in ("tags", "raw", "tagged"):
        db.execute(f"DELETE FROM {t} WHERE doc=?", (d,))
db.commit()
q = bot._bd_notify_load()
for d in docs:
    q[d] = None
json.dump(q, open(bot.BD_FILE, "w", encoding="utf-8"), ensure_ascii=False)
L.append(f"разметка стёрта и поставлена в очередь: {docs}")
open(os.path.join(bot.HERE, "test_bdprep.md"), "w", encoding="utf-8").write("# Перепроверка разметки\n\n" + "\n".join("- " + x for x in L) + "\n")
print("\n".join(L))
