# Сверка разметки Тиберия с эталоном — поэпизодником (таблица Word: ОБЪЕКТ, № СЦЕНЫ, ИНТ/НАТ, РЕЖИМ, …, РОЛИ, АМС, РЕКВИЗИТ, КОММЕНТАРИИ).
# Запуск ботом: run-test.request «test_bdgold.py gold=эталон/гроза.docx proj=Гроза». Итог — test_bdgold.md (с примерами — НЕ в git).
import os, re, sys, json, zipfile, sqlite3, html, random
import bot
A = dict(x.split("=", 1) for x in sys.argv[1:] if "=" in x)
GOLD = os.path.join(bot.HERE, A.get("gold", ""))
PROJ = A.get("proj", "")


def cells(path):
    x = zipfile.ZipFile(path).read("word/document.xml").decode("utf-8")
    rows = []
    for tr in re.findall(r"<w:tr[ >].*?</w:tr>", x, re.S):
        row = []
        for tc in re.findall(r"<w:tc>.*?</w:tc>", tr, re.S):
            paras = [html.unescape(re.sub(r"<[^>]+>", "", p)) for p in re.findall(r"<w:p[ >].*?</w:p>", tc, re.S)]
            row.append("\n".join(p.strip() for p in paras if p.strip()))
        rows.append(row)
    return rows


def norm_n(n):
    n = re.sub(r"\s+", "", n or "").strip(".-")
    return re.sub(r"-0$", "", n)


def items(cell):
    out = []
    for p in re.split(r"[,;\n]+", cell or ""):
        p = re.sub(r"\(.*?\)", "", p).strip(" .-–—")
        if len(p) >= 2 and not re.fullmatch(r"[\d\s.:]+", p):
            out.append(p)
    return out


stems = lambda t: {w[:5] for w in re.findall(r"[а-яёa-z0-9]+", (t or "").lower().replace("ё", "е")) if len(w) >= 3}


def match(a, b):
    sa, sb = stems(a), stems(b)
    return bool(sa & sb)


rows = cells(GOLD)
head = [h.upper() for h in rows[0]]
col = lambda *names: next((i for i, h in enumerate(head) if any(n in h for n in names)), None)
ci = {"n": col("№"), "obj": col("ОБЪЕКТ"), "ie": col("ИНТ"), "time": col("РЕЖИМ"), "roles": col("РОЛИ"), "ams": col("АМС"),
      "props": col("РЕКВИЗИТ"), "notes": col("КОММЕНТ")}
gold = {}
for r in rows[1:]:
    if ci["n"] is None or len(r) <= max(v for v in ci.values() if v is not None):
        continue
    n = norm_n(r[ci["n"]])
    if not re.match(r"^\d", n):
        continue
    g = gold.setdefault(n, {k: "" for k in ci})
    for k, i in ci.items():
        if i is not None:
            g[k] = (g[k] + "\n" + r[i]).strip()
db = sqlite3.connect(bot.SCENES_DB)
sc = {}
for doc, o, n, ie, place, tm, speak, seen in db.execute("SELECT doc, ord, n, ie, place, time, speak, seen FROM scenes WHERE doc LIKE ?", (PROJ + "%",)):
    sc[norm_n(n)] = (doc, o, ie, place, tm, (speak or "").split("|"), (seen or "").split("|"))
common = [n for n in gold if n in sc]
if A.get("series"):  # сравнивать только эти серии (номер сцены «2-15» → серия 2)
    keep = set(A["series"].split(","))
    common = [n for n in common if n.split("-")[0] in keep]
L = [f"Эталон: {os.path.basename(GOLD)} — {len(gold)} сцен; у Тиберия «{PROJ}»: {len(sc)}; совпали номера: {len(common)}",
     f"Нет у Тиберия (примеры): {[n for n in gold if n not in sc][:15]}", f"Нет в эталоне (примеры): {[n for n in sc if n not in gold][:15]}"]
CMP = {"реквизит (props+weapons+vehicles+animals ↔ РЕКВИЗИТ)": (("props", "weapons", "vehicles", "animals"), "props"),
       "только props ↔ РЕКВИЗИТ": (("props",), "props"),
       "массовка (extras ↔ АМС)": (("extras",), "ams")}
ex = {}
for name, (cats, gk) in CMP.items():
    tp_m = fp = tp_g = fn = 0
    by_st = {}
    for n in common:
        doc, o = sc[n][0], sc[n][1]
        mt = db.execute(f"SELECT val, st FROM tags WHERE doc=? AND ord=? AND cat IN ({','.join('?' * len(cats))}) AND st!='bad'", (doc, o, *cats)).fetchall()
        gi = items(gold[n][gk])
        for v, st in mt:
            ok = any(match(v, g) for g in gi)
            tp_m += ok
            fp += not ok
            by_st.setdefault(st, [0, 0])[0 if ok else 1] += 1
            if not ok:
                ex.setdefault(name + " — лишнее", []).append(f"{n}: {v} [{st}]")
        for g in gi:
            ok = any(match(v, g) for v, _ in mt)
            tp_g += ok
            fn += not ok
            if not ok:
                ex.setdefault(name + " — пропущено", []).append(f"{n}: {g}")
    prec = tp_m / max(1, tp_m + fp)
    rec = tp_g / max(1, tp_g + fn)
    L.append(f"\n## {name}\nточность (сколько меток Тиберия есть в эталоне): **{prec:.0%}** ({tp_m} из {tp_m + fp}); "
             f"полнота (сколько из эталона нашёл): **{rec:.0%}** ({tp_g} из {tp_g + fn})\n"
             + "по уверенности: " + ", ".join(f"{k}: {a / max(1, a + b):.0%} верных из {a + b}" for k, (a, b) in by_st.items()))
# роли — разбор кода, не модели
tp = tot_m = tot_g = hit_g = 0
for n in common:
    m = {x.strip() for x in list(sc[n][5]) + list(sc[n][6]) if x and x.strip()}
    gi = items(gold[n]["roles"])
    tot_m += len(m)
    tp += sum(1 for v in m if any(match(v, g) for g in gi))
    tot_g += len(gi)
    hit_g += sum(1 for g in gi if any(match(v, g) for v in m))
L.append(f"\n## роли (разбор заголовка и текста, без модели)\nточность {tp / max(1, tot_m):.0%} ({tp} из {tot_m}), полнота {hit_g / max(1, tot_g):.0%} ({hit_g} из {tot_g})")
ok_ie = sum(1 for n in common if (sc[n][2] or "")[:3].lower().replace("ё", "е") and (sc[n][2] or "")[:3].lower() in gold[n]["ie"].lower().replace(" ", ""))
ok_t = sum(1 for n in common if (sc[n][4] or "") and stems(sc[n][4]) & stems(gold[n]["time"]))
L.append(f"\n## заголовок\nИНТ/НАТ совпало {ok_ie} из {len(common)}; режим (день/ночь…) {ok_t} из {len(common)}")
L.append("\n## Примеры расхождений (случайные)")
random.seed(1)
for k, v in ex.items():
    L.append(f"### {k} ({len(v)})\n" + "\n".join("- " + x for x in random.sample(v, min(25, len(v)))))
out = os.path.join(bot.HERE, f"test_bdgold{A.get('tag', '')}.md")
open(out, "w", encoding="utf-8").write("# Разметка против эталона\n\n" + "\n".join(L) + "\n")
print("\n".join(L[:12]))
