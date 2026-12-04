# Сводка разметки по сценариям: сколько меток надёжных (обе модели), спорных, отброшенных; правил ли человек. Итог — test_bdstat.md.
import os, json, sqlite3, sys
import bot
# proj=<начало названия папки проекта> — чьи сцены показать примером; без него — самый большой проект
PROJ = next((a[5:] for a in sys.argv[1:] if a.startswith("proj=")), "")
db = sqlite3.connect(bot.SCENES_DB)
L = []
for (proj,) in db.execute("SELECT DISTINCT substr(doc,1,instr(doc,'/')-1) FROM scenes"):
    st = dict(db.execute("SELECT st, COUNT(*) FROM tags WHERE doc LIKE ? GROUP BY st", (proj + "/%",)).fetchall())
    sc = db.execute("SELECT COUNT(*) FROM scenes WHERE doc LIKE ?", (proj + "/%",)).fetchone()[0]
    who = dict(db.execute("SELECT who, COUNT(*) FROM tagged WHERE doc LIKE ? GROUP BY who", (proj + "/%",)).fetchall())
    cats = db.execute("SELECT cat, st, COUNT(*) FROM tags WHERE doc LIKE ? GROUP BY cat, st ORDER BY cat", (proj + "/%",)).fetchall()
    L.append(f"## {proj}: {sc} сцен, разметили {who}\nметки: {st}\n" + "\n".join(f"- {c} {s}: {n}" for c, s, n in cats))
    for o, n in db.execute("SELECT ord, n FROM scenes WHERE doc LIKE ? ORDER BY random() LIMIT 2", (proj + "/%",)).fetchall():
        pass
if not PROJ:
    PROJ = (db.execute("SELECT substr(doc,1,instr(doc,'/')-1) p FROM scenes GROUP BY p ORDER BY COUNT(*) DESC LIMIT 1").fetchone() or [""])[0]
# пример: 3 случайные сцены проекта с метками
for doc, o, n, text in db.execute("SELECT doc, ord, n, substr(text,1,700) FROM scenes WHERE doc LIKE ? ORDER BY random() LIMIT 3", (PROJ + "%",)).fetchall():
    tags = db.execute("SELECT cat, val, st, quote FROM tags WHERE doc=? AND ord=?", (doc, o)).fetchall()
    L.append(f"### {doc} сц. {n}\n```\n{text}\n```\n" + "\n".join(f"- {c}: {v} [{s}] «{(q or '')[:60]}»" for c, v, s, q in tags))
open(os.path.join(bot.HERE, "test_bdstat.md"), "w", encoding="utf-8").write("# Разметка — сводка\n\n" + "\n\n".join(L) + "\n")
print("\n".join(L)[:3000])
