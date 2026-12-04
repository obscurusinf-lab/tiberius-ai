"""Песочницы: гость с папкой «Соколов» не видит чужие сценарии и документы; гость без права базы — ничего из базы."""
import json, os, sys, time
sys.argv = [sys.argv[0], sys.argv[1]]
D = sys.argv[1]
exec(open("harness.py").read().split('if __name__ == "__main__":')[0])
B.STATE["game"] = False
B.KB_MIN = -10.0                      # фейковые векторы случайные — пусть поиск отдаёт всё, что ему разрешено
B.kb_rerank = lambda q, c: None
FAIL = []


def check(name, cond, extra=""):
    if not cond:
        FAIL.append(f"{name} {extra}".strip())


KB = os.path.join(D, "knowledge")
SCRIPT = ("{n}. ИНТ. КУХНЯ — ДЕНЬ\n\n{who} заходит на кухню.\n\n{WHO}\nСекретное слово {w}.\n\n"
          "{n2}. НАТ. ДВОР — НОЧЬ\n\n{who} выходит во двор.\n\n{WHO}\nЕщё раз {w}.\n\n"
          "{n3}. ИНТ. ПОДЪЕЗД — НОЧЬ\n\n{who} поднимается по лестнице.\n")
for folder, who, w, n in (("Гроза", "Орлов", "ГРОЗАСЕКРЕТ", "2"), ("Соколов", "Вера", "СОКОЛОВТЕКСТ", "1")):
    os.makedirs(os.path.join(KB, folder), exist_ok=True)
    open(os.path.join(KB, folder, "сценарий.txt"), "w", encoding="utf-8").write(
        SCRIPT.format(n=f"{n}-1", n2=f"{n}-2", n3=f"{n}-3", who=who, WHO=who.upper(), w=w))
open(os.path.join(KB, "общий.md"), "w", encoding="utf-8").write("# Общий\n\nОБЩИЙСЕКРЕТ лежит в корне базы.\n")
B.kb_sync()
check("сцены разобраны", sorted(B.bd_docs()) == sorted(["Соколов/сценарий.txt", "Гроза/сценарий.txt"]), str(B.bd_docs()))

# --- функции под разными песочницами
B.CUR.kbs = ["Соколов"]
check("kb_ok своя", B.kb_ok("Соколов/x.pdf"))
check("kb_ok чужая", not B.kb_ok("Гроза/x.pdf"))
check("kb_ok корень", not B.kb_ok("общий.md"))
check("bd_docs", B.bd_docs() == ["Соколов/сценарий.txt"], str(B.bd_docs()))
srcs = {c["src"] for _, c in B.kb_search("секретное слово", k=10)}
check("поиск только своё", srcs and all(s.startswith("Соколов/") for s in srcs), str(srcs))
check("сцена чужая", B.scene_find("2-1") == [], str(B.scene_find("2-1")))
check("сцена своя", [d for d, _ in B.scene_find("1-1")] == ["Соколов/сценарий.txt"])
ov = B.script_scenes(overview=True) + B.script_scenes(character="Орлов") + B.script_scenes(text="секрет")
check("инструмент сцен", "Гроза" not in ov and "ГРОЗАСЕКРЕТ" not in ov.upper() and "Орлов" not in ov, ov[:300])
check("ответ: кнопки только к своим сценам", B.scenes_in_answer("сц. 2-1 и 1-1") == [("Соколов/сценарий.txt", 0, "1-1")],
      str(B.scenes_in_answer("сц. 2-1 и 1-1")))
check("find_doc", (B.find_doc("гроза сценарий") or "").startswith("Соколов/"), str(B.find_doc("гроза сценарий")))
B.CITES["groza"] = "Гроза/сценарий.txt"
n0 = len(SENT)
B.doc_open(GUEST, "groza")
check("открыть чужой документ", not any(m == "sendDocument" for m, _ in SENT[n0:]))
B.CUR.kbs = []
check("без права базы: поиск пуст", B.kb_search("секретное слово") == [])
check("без права базы: сцен нет", B.bd_docs() == [] and B.scene_find("1-1") == [])
B.CUR.kbs = None
check("хозяин видит всё", len(B.bd_docs()) == 2 and B.kb_ok("общий.md"))

# --- гость через бота
us = B.load_users()
us[GUEST] = {"name": "Соколов", "perms": {"chat": True, "kb": True, "scope": ["Соколов"]}}
B.save_users(us)


def said(new):
    return "\n".join(str(p.get("text", "")) for m, p in new if m in ("sendMessage", "editMessageText"))


t = said(run("гость: сцена 2-1", B.handle, msg(GUEST, "сцена 2-1")))
check("гость: чужая сцена", "Орлов" not in t and "ГРОЗА" not in t.upper(), t[:200])
t = said(run("гость: сцена 1-1", B.handle, msg(GUEST, "сцена 1-1")))
check("гость: своя сцена", "Вера" in t or "ВЕРА" in t, t[:200])
t = said(run("гость: разметка", B.handle, msg(GUEST, "стоп разметка")))
json.dump({"Гроза/сценарий.txt": OWNER, "Соколов/сценарий.txt": GUEST}, open(B.BD_FILE, "w", encoding="utf-8"), ensure_ascii=False)
run("гость: стоп разметка", B.handle, msg(GUEST, "стоп разметка"))
check("стоп только своей разметки", list(json.load(open(B.BD_FILE, encoding="utf-8"))) == ["Гроза/сценарий.txt"])
json.dump({}, open(B.BD_FILE, "w"))
run("гость: запомни", B.handle, msg(GUEST, "запомни: съёмки Соколова в марте"))
np = os.path.join(KB, "Соколов", B.KB_NOTES)
check("запомни гостя — в его папке", os.path.exists(np) and "марте" in open(np, encoding="utf-8").read())
check("запомни гостя — не в общих", not os.path.exists(os.path.join(KB, B.KB_NOTES)) or "марте" not in open(os.path.join(KB, B.KB_NOTES), encoding="utf-8").read())
run("гость: файл", B.handle, msg(GUEST, document={"file_id": "f1", "file_name": "договор.txt", "file_size": 100, "mime_type": "text/plain"}))
check("файл гостя — в его папке", os.path.exists(os.path.join(KB, "Соколов", "договор.txt")) and not os.path.exists(os.path.join(KB, "загрузки", "договор.txt")))

# гость без ограничения папкой файлы не грузит, без права базы — сцен не видит
us = B.load_users()
us[GUEST]["perms"] = {"chat": True, "kb": False}
B.save_users(us)
t = said(run("гость без базы: сцена", B.handle, msg(GUEST, "сцена 2-1")))
check("гость без базы: сцена", "Орлов" not in t, t[:200])
B.CUR.kbs = B.kb_scope(GUEST)
check("гость без базы: инструмент сцен не предлагается", B.kb_scope(GUEST) == [] and B.bd_docs() == [])
B.CUR.kbs = None

# --- хозяин настраивает песочницу кнопками
us = B.load_users()
us[GUEST] = {"name": "Соколов @sokolov", "perms": {"chat": True, "kb": True}}
B.save_users(us)


def press(uid, data):
    q = {"id": "q", "from": {"id": uid}, "data": data, "message": {"message_id": 5, "chat": {"id": uid, "type": "private"}, "text": "x"}}
    return run(f"{uid} {data}", B.handle_button, q)


t = said(press(OWNER, f"user:{GUEST}"))
check("карточка гостя предупреждает о всей базе", "ВСЮ базу" in t, t[:300])
t = said(press(OWNER, f"scope:{GUEST}"))
check("список папок", "Гроза" in json.dumps(SENT[-1][1], ensure_ascii=False), t[:200])
dirs = B.kb_dirs()
press(OWNER, f"scopet:{GUEST}:{dirs.index('Гроза')}")
check("отметил папку", B.load_users()[GUEST]["perms"].get("scope") == ["Гроза"])
press(OWNER, f"scopet:{GUEST}:{dirs.index('Гроза')}")
check("снял папку", B.load_users()[GUEST]["perms"].get("scope") == [])
os.rename(os.path.join(KB, "Соколов"), os.path.join(KB, "_kr"))
press(OWNER, f"scopet:{GUEST}:new")
check("своя папка по имени", B.load_users()[GUEST]["perms"].get("scope") == ["Соколов"] and os.path.isdir(os.path.join(KB, "Соколов")),
      str(B.load_users()[GUEST]["perms"]))
press(OWNER, f"scopet:{GUEST}:all")
check("вся база", B.load_users()[GUEST]["perms"].get("scope") == [])
before = json.dumps(B.load_users(), sort_keys=True)
press(GUEST, f"scopet:{GUEST}:new")
press(GUEST, f"scope:{GUEST}")
check("гость сам себе папки не меняет", json.dumps(B.load_users(), sort_keys=True) == before)

print("ПЕСОЧНИЦЫ: провалов", len(FAIL))
for f in FAIL:
    print("  ✗", f)
print("ошибки:", ERR)
os._exit(0)
