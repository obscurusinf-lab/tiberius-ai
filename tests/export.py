"""Выгрузка: список сцен → Excel/CSV/PDF, разметка → PDF, сценарий → Final Draft (FilmToolz); панель сцены и проверка меток."""
import io, json, os, sys, time, zipfile
import xml.etree.ElementTree as ET
sys.argv = [sys.argv[0], sys.argv[1]]
D = sys.argv[1]
exec(open("harness.py").read().split('if __name__ == "__main__":')[0])
B.STATE["game"] = False
FAIL, DOCS = [], []


def check(name, cond, extra=""):
    if not cond:
        FAIL.append(f"{name} {extra}".strip())


B.tg_doc = lambda chat, data, name, caption="": DOCS.append((chat, data, name, caption))
KB = os.path.join(D, "knowledge")
os.makedirs(os.path.join(KB, "Проект"), exist_ok=True)
open(os.path.join(KB, "Проект", "Серия 01.txt"), "w", encoding="utf-8").write(
    "1-1. ИНТ. КУХНЯ ВЕРЫ — НОЧЬ\n\nВера достаёт пистолет из ящика.\n\nВЕРА\n(шёпотом)\nОн вернётся.\n\n"
    "1-2. НАТ. ДВОР — ДЕНЬ\n\nОлег заводит машину.\n\nОЛЕГ\nПоехали.\n\n"
    "1-3. ИНТ. ПОДЪЕЗД — НОЧЬ\n\nВера прячет пистолет под куртку.\n")
B.kb_sync()
doc = "Проект/Серия 01.txt"
db = B._bd_db()
for o, cat, val, st, q in ((0, "weapons", "пистолет Веры", "ok", "достаёт пистолет из ящика"), (0, "props", "ящик", "one", "из ящика"),
                           (1, "vehicles", "машина Олега", "ok", "заводит машину"), (2, "weapons", "пистолет Веры", "one", "прячет пистолет")):
    db.execute("INSERT INTO tags (doc, ord, cat, val, st, quote) VALUES (?,?,?,?,?,?)", (doc, o, cat, val, st, q))
db.commit()
db.close()
B.CUR.kbs = None

rows = B.scene_select({"tag": "пистолет"})
check("выборка: сцены с пистолетом", [r["n"] for r in rows] == ["1-1", "1-3"], str([r["n"] for r in rows]))
check("выборка: графа", B.scene_select({"category": "транспорт"}) and B.scene_select({"category": "транспорт"})[0]["n"] == "1-2")
x = B.export_xlsx(B.sel_title({"tag": "пистолет"}), rows)
z = zipfile.ZipFile(io.BytesIO(x))
wb = z.read("xl/workbook.xml").decode()
check("excel: открывается, имя листа без «:»", "Сцены  пистолет" in wb or "Сцены пистолет" in wb, wb[:300])
grid = B.xlsx_grid(x)
check("excel: строки", len(grid) == 4 and grid[1][0] == "Сцена" and "Оружие" in grid[1] and grid[2][0] in ("1-1",), str(grid[:3]))
c = B.export_csv("t", rows)
check("csv: BOM и «;»", c.startswith("﻿".encode()) and b";" in c and "Вера".encode() in c)
pdf = B.export_pdf("Сцены: пистолет", rows)
check("pdf", pdf is not None and pdf[:4] == b"%PDF" and len(pdf) > 1000, str(pdf)[:60])
fdx, n = B.script_fdx(doc)
root = ET.fromstring(fdx)
types = [p.get("Type") for p in root.iter("Paragraph")]
check("fdx: сцены", n == 3 and types.count("Scene Heading") == 3, str(types))
check("fdx: персонаж, ремарка, реплика", "Character" in types and "Parenthetical" in types and "Dialogue" in types, str(types))
check("fdx: номер сцены", [p.get("Number") for p in root.iter("Paragraph") if p.get("Type") == "Scene Heading"] == ["1-1", "1-2", "1-3"])


def said(new):
    return "\n".join(str(p.get("text", "")) for m, p in new if m in ("sendMessage", "editMessageText"))


# список сцен отвечает программа, а не модель; «вызываю инструмент» словами — повтор
_oc = B.ollama_chat
calls = []
def fake_chat(messages, **kw):
    calls.append(1)
    if len(calls) == 1:
        return {"content": "Дай секунду. Вызываю script_scenes с фильтром по пистолету… Пистолет в 3 сценах: 1-46, 2-46, 3-37."}
    return {"content": "", "tool_calls": [{"function": {"name": "script_scenes", "arguments": {"tag": "пистолет"}}}]}
B.ollama_chat = fake_chat
B.CUR.chat = OWNER
ans = B.chat_answer([{"role": "system", "content": "x"}, {"role": "user", "content": "в каких сценах пистолет?"}], False, False)
B.ollama_chat = _oc
check("список сцен — программой", ans.startswith("Сцены: пистолет — 2 сцены") and "сц. 1-1" in ans and "сц. 1-3" in ans and "1-46" not in ans, ans[:200])
check("выдуманный вызов — повтор, второго круга модели нет", len(calls) == 2, str(len(calls)))
check("«(?)» объяснено", "(?)" in ans and "проверить" in ans)

# «выгрузи эксель со сценами с пистолетом» после списка — файл сразу, под ответом кнопки
B.LAST_SEL[OWNER] = {"tag": "пистолет", "at": time.time()}
DOCS.clear()
new = run("выгрузи эксель", B.handle, msg(OWNER, "А можешь выгрузить эксель со всеми сценами с пистолетом?"))
check("эксель прислан сразу", any(d[2].endswith(".xlsx") for d in DOCS), str([d[2] for d in DOCS]))
cbs = [cb for m, p in new for cb in kb_of(p)[0]]
check("под ответом кнопки выгрузки", any(cb.startswith("exp:pdf:") for cb in cbs), str(cbs))
DOCS.clear()
k = next(cb for cb in cbs if cb.startswith("exp:pdf:"))
run("кнопка PDF", B.handle_button, {"id": "q", "from": {"id": OWNER}, "data": k, "message": {"message_id": 5, "chat": {"id": OWNER, "type": "private"}}})
check("кнопка PDF — файл", any(d[2].endswith(".pdf") for d in DOCS), str([d[2] for d in DOCS]))
B.LAST_SEL.clear()
DOCS.clear()
run("разметка в pdf", B.handle, msg(OWNER, "выгрузи разметку в pdf"))
check("разметка в PDF", any(d[2].startswith("Разметка_") and d[2].endswith(".pdf") for d in DOCS), str([d[2] for d in DOCS]))
DOCS.clear()
t = said(run("filmtoolz", B.handle, msg(OWNER, "выгрузи сценарий для filmtoolz")))
check("сценарий для FilmToolz", any(d[2].endswith(".fdx") for d in DOCS) and "FilmToolz" in t, str([d[2] for d in DOCS]))
DOCS.clear()
run("обычный вопрос", B.handle, msg(OWNER, "как дела?"))
check("без просьбы файлов нет", not DOCS)

# гость без права базы не выгружает
us = B.load_users()
us[GUEST] = {"name": "Гость", "perms": {"chat": True}}
B.save_users(us)
DOCS.clear()
run("гость filmtoolz", B.handle, msg(GUEST, "выгрузи сценарий для filmtoolz"))
check("гость без базы — без файлов", not DOCS, str([d[2] for d in DOCS]))

# панель сцены: данные, подсветка цитат, соседи, проверка меток
B.CUR.kbs = None
cid = B.scene_ref(doc, 0)
d = B.scene_data(cid)
check("панель: сцена", d and d["n"] == "1-1" and d["next"] and not d["prev"] and d["total"] == 3)
sp = {t["val"]: t["span"] for t in d["tags"]}
check("панель: цитата найдена в тексте", sp.get("пистолет Веры") and d["text"][sp["пистолет Веры"][0]:sp["пистолет Веры"][1]].lower().startswith("достаёт"), str(sp))
one = next(t for t in d["tags"] if t["check"])
check("панель: «проверить» помечено", one["val"] == "ящик")
check("метка: верно", B.scene_tag_verdict(cid, one["id"], True) and not any(t["check"] for t in B.scene_data(cid)["tags"]))
check("метка: неверно — уходит", B.scene_tag_verdict(cid, one["id"], False) and all(t["val"] != "ящик" for t in B.scene_data(cid)["tags"]))
B.CUR.kbs = ["Другой"]
check("панель: чужая песочница", B.scene_data(cid) is None and not B.scene_tag_verdict(cid, 1, True))
B.CUR.kbs = None

# окно сверки
import json as _j
db = B._bd_db()
db.execute("DELETE FROM raw WHERE doc=?", (doc,))
db.execute("INSERT INTO raw VALUES (?,?,?,?,?)", (doc, 0, "A", "hf.co/x/Qwen3.8-27B-GSQ:IQ3", _j.dumps([{"cat": "weapons", "item": "пистолет", "quote": "достаёт пистолет из ящика"}], ensure_ascii=False)))
db.execute("INSERT INTO raw VALUES (?,?,?,?,?)", (doc, 0, "B", "gemma4:12b", _j.dumps([{"cat": "weapons", "item": "пистолет Веры", "quote": "пистолет из ящика"}], ensure_ascii=False)))
db.commit(); db.close()
pr = B.work_projects()
check("сверка: проекты", len(pr) == 1 and pr[0]["scenes"] == 3, str(pr))
did = pr[0]["id"]
sc = B.work_scenes(did)
check("сверка: сцены", [x["n"] for x in sc] == ["1-1", "1-2", "1-3"] and sc[2]["status"] == "check", str(sc))
check("сверка: фильтр «проверить»", [x["n"] for x in B.work_scenes(did, "check")] == ["1-3"])
check("сверка: поиск слова", [x["n"] for x in B.work_scenes(did, "all", "пистолет")] == ["1-1", "1-3"])
ws = B.work_scene(sc[0]["id"])
pis = next(t for t in ws["tags"] if t["val"] == "пистолет Веры")
check("сверка: кто нашёл", pis["a"] is True and pis["b"] is True and ws["models"] == {"A": "Qwen3.8 27B", "B": "Gemma 4 12B"}, str(pis) + str(ws["models"]))
check("сверка: отброшенная видна", any(t.get("bad") for t in ws["tags"]), str([(t["val"], t.get("bad")) for t in ws["tags"]]))
ok_, tid = B.work_tag_add(sc[1]["id"], "props", "мокрая куртка", "заводит машину")
check("сверка: своя метка", ok_ and any(t["id"] == tid and t["by_human"] for t in B.work_scene(sc[1]["id"])["tags"]), str(tid))
check("сверка: метка без цитаты в тексте — нельзя", B.work_tag_add(sc[1]["id"], "props", "зонт", "зонт под дождём")[0] is False)
check("сверка: нет графы — нельзя", B.work_tag_add(sc[1]["id"], "nope", "x", "")[0] is False)
q = B.work_queue(did)
check("сверка: очередь", len(q) == 1 and q[0]["scene"] == sc[2]["id"], str(q))
check("сверка: верно", B.work_tag(q[0]["scene"], q[0]["tag"], "ok") and B.work_queue(did) == [])
check("сверка: массово принять совпавшие", B.work_bulk(did, "accept_agreed") >= 1)
it = B.work_items(did, "cat", "weapons")
check("по предметам", it and it[0]["name"] == "пистолет Веры" and [s_["n"] for s_ in it[0]["scenes"]] == ["1-1", "1-3"], str(it))
pp = B.work_items(did, "people")
check("по персонажам", any(x["name"] == "Вера" for x in pp), str([x["name"] for x in pp]))
ex = B.work_export(did, "weapons", "xlsx")
check("лист цеху", ex and ex[1].startswith("Оружие") and B.xlsx_grid(ex[0])[1][-1] == "Оружие" and len(B.xlsx_grid(ex[0])) == 4, str(ex and B.xlsx_grid(ex[0])[:2]))
check("лист цеху pdf", (B.work_export(did, "weapons", "pdf") or (b"",))[0][:4] == b"%PDF")
w0 = B.work_scene(sc[0]["id"])
t0 = next(t for t in w0["tags"] if not t.get("bad"))
check("разбор: правка — название и чей", B.work_tag(sc[0]["id"], t0["id"], "edit", t0["cat"], "пистолет Стёпы", "Стёпа"), str(t0))
w1 = B.work_scene(sc[0]["id"]); t1 = next(t for t in w1["tags"] if t["id"] == t0["id"])
check("разбор: правка сохранилась", t1["val"] == "пистолет Стёпы" and t1["owner"] == "Стёпа" and t1["st"] in ("human", "added"), str(t1))
tr = B.work_track(sc[0]["id"], t0["id"])
check("разбор: континьюити", tr and tr["owner"] == "Стёпа" and tr["scenes"][0]["cur"] is True, str(tr))
check("разбор: названия — в разметку", "пистолет Стёпы" in B.bd_prompt(B.BD_PROMPT, doc) and "чей: Стёпа" in B.bd_prompt(B.BD_PROMPT, doc))
check("разбор: удалить", B.work_tag(sc[0]["id"], t0["id"], "delete") and all(t["id"] != t0["id"] for t in B.work_scene(sc[0]["id"])["tags"]))
check("разбор: пустое название — нельзя", not B.work_tag(sc[1]["id"], 1, "edit", "props", "", ""))
g_ = B.gear_context("какая техника понадобится по сценарию")
check("техника по сценарию: сцены в контексте", g_.startswith("СЦЕНАРИЙ ПО СЦЕНАМ") and "Сцена 1-1" in g_ and "Разметка:" in g_, g_[:300])
check("техника: вопрос распознаётся", bool(B.GEAR_Q.search("Пройди по сценарию «Ливень» и скажи, какая техника из каталога понадобится")) and not B.GEAR_Q.search("сколько стоит ALEXA"))
check("цена: вопрос распознаётся", bool(B.PRICE_Q.search("Что входит в аренду Teradek Bolt 6 и сколько стоит смена?")))
_ks, _kc = B.kb_search, list(B.KB["chunks"])
B.kb_search = lambda q, k=5: [(0.5, {"src": "Р/Мануал.pdf", "text": "Bolt 6 XT kit: TX, RX, cables", "head": ""})]
B.KB["chunks"] = [{"src": "Р/Прайс.xlsx", "text": "VID-01 | Teradek Bolt 6 XT 750 | Видео | 7000 | 80000", "head": ""},
                  {"src": "Р/Прайс.xlsx", "text": "CAM-01 | ARRI ALEXA 35 | 45000", "head": ""}]
_cx, _ = B.kb_context("Что входит в аренду Teradek Bolt 6 и сколько стоит смена?")
check("цена: строка прайса в контексте", _cx and "7000" in _cx and "ALEXA" not in _cx.split("Bolt 6 XT kit")[0], (_cx or "")[:300])
B.kb_search, B.KB["chunks"] = _ks, _kc
ov = B.work_overview(sc[0]["id"][:0] or B.work_projects()[0]["id"])
check("разделы: персонажи, места, дни, карта", ov and ov["chars"] and ov["places"] and ov["days"] and "nodes" in ov["graph"], str(ov)[:300])
check("разделы: предметы по графам, цитаты по порядку", ov["cats"] and all(i["scenes"] for c in ov["cats"] for i in c["items"]), str(ov["cats"])[:300])
B.OLLAMA_EXE = "/нет/ollama"
_w = B.shutil.which
B.shutil.which = lambda x: None
check("службы: Ollama не установлена — так и сказать", "не установлена" in B.diag_ollama()[0], str(B.diag_ollama()))
B.shutil.which = _w
check("службы: ComfyUI — причина есть", bool(B.diag_comfy()), str(B.diag_comfy()))
ctx = B.scene_context(sc[0]["id"])
check("разбор: контекст сцены для модели", ctx.startswith("[Открыт разбор сценария:") and "пистолет" in ctx and ctx.endswith(B.SCENE_CTX_END), ctx[:200])
B.CHAT_TEST = 777001
B.conv_add(777001, "user", ctx + "что тут с оружием?")
_m = B.conv_cur(777001)["msgs"][-1]["t"]
check("разбор: в истории — без текста сцены", _m.startswith("[Разбор сценария:") and _m.endswith("что тут с оружием?") and "пистолет" not in _m, _m)
B.CUR.kbs = ["Другой"]
check("сверка: чужая песочница", B.work_projects() == [] and B.work_scene(sc[0]["id"]) is None and B.work_scenes(did) is None)
B.CUR.kbs = None

print("ВЫГРУЗКА: провалов", len(FAIL))
for f in FAIL:
    print("  ✗", f)
print("ошибки:", ERR)
os._exit(0)
