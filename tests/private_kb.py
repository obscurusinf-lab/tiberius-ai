"""Закрытые документы: сценарии из снимка видит только хозяин в личке; новый сценарий после снимка — по обычным правам.
Плюс фото: «что изображено» — без документов базы и подвала. Данные выдуманные."""
import base64, json, os, sys, threading, time
sys.argv = [sys.argv[0], sys.argv[1]]
D = sys.argv[1]
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import kb_private_snapshot
exec(open("harness.py").read().split('if __name__ == "__main__":')[0])
B.STATE["game"] = False
B.KB_MIN = -10.0                      # фейковые векторы случайные — пусть поиск отдаёт всё, что ему разрешено
B.kb_rerank = lambda q, c: None
FAIL = []


def check(name, cond, extra=""):
    if not cond:
        FAIL.append(f"{name} {extra}".strip())


KB = os.path.join(D, "knowledge")
SCRIPT = ("{n}-1. ИНТ. КУХНЯ — ДЕНЬ\n\n{who} заходит на кухню.\n\n{WHO}\nСекретное слово {w}.\n\n"
          "{n}-2. НАТ. ДВОР — НОЧЬ\n\n{who} выходит во двор.\n\n{WHO}\nЕщё раз {w}.\n\n"
          "{n}-3. ИНТ. ПОДЪЕЗД — НОЧЬ\n\n{who} поднимается по лестнице.\n")
PRIV_F, NEW_F, DOC_F = "Альфа/эпизод.txt", "Альфа/новинка.txt", "Альфа/смета.md"
os.makedirs(os.path.join(KB, "Альфа"), exist_ok=True)
open(os.path.join(KB, *PRIV_F.split("/")), "w", encoding="utf-8").write(SCRIPT.format(n="5", who="Грачёв", WHO="ГРАЧЁВ", w="ЗАКРЫТОСЛОВО"))
open(os.path.join(KB, *DOC_F.split("/")), "w", encoding="utf-8").write("# Смета\n\nАренда крана — 48750 рублей за смену. СМЕТАОТКРЫТО.\n")
B.kb_sync()
check("сценарий разобран", B.scenes_in(PRIV_F) > 0)

# --- снимок: только то, что уже лежит; новое после снимка — обычное
kb_private_snapshot.snapshot(D)
lst = json.load(open(os.path.join(D, "kb_private_list.json"), encoding="utf-8"))
check("снимок: один файл с sha256", [x["path"] for x in lst["files"]] == [PRIV_F] and len(lst["files"][0]["sha256"]) == 64, str(lst)[:200])
check("снимок не перезаписывается", kb_private_snapshot.snapshot(D) == 1)
open(os.path.join(KB, *NEW_F.split("/")), "w", encoding="utf-8").write(SCRIPT.format(n="7", who="Лаптев", WHO="ЛАПТЕВ", w="НОВОСЛОВО"))
L0 = len(LOGS)
B.kb_sync()
check("режим включён вне студии", B.PRIVATE_MODE)
check("закрыт только снимок", B.PRIV["paths"] == {PRIV_F}, str(B.PRIV["paths"]))
check("новый сценарий разобран и не закрыт", B.scenes_in(NEW_F) > 0 and not B.is_private(NEW_F))

# --- гость с базой и своей папкой: закрытое не видит, новое видит
us = B.load_users()
us[GUEST] = {"name": "Гость", "perms": {"chat": True, "kb": True, "scope": ["Альфа"]}}
B.save_users(us)
B.CUR.kbs, B.CUR.owner_ok = B.kb_scope(GUEST), False
check("kb_ok: закрытое нет", not B.kb_ok(PRIV_F))
check("kb_ok: новое да", B.kb_ok(NEW_F) and B.kb_ok(DOC_F))
srcs = {c["src"] for _, c in B.kb_search("секретное слово ЗАКРЫТОСЛОВО НОВОСЛОВО", k=20)}
check("поиск: закрытого нет", PRIV_F not in srcs and NEW_F in srcs, str(srcs))
check("сцены: закрытых нет", B.bd_docs() == [NEW_F], str(B.bd_docs()))
check("сцена 5-1 не находится", B.scene_find("5-1") == [])
check("сцена 7-1 находится", [d for d, _ in B.scene_find("7-1")] == [NEW_F])
ov = B.script_scenes(overview=True) + B.script_scenes(character="Грачёв") + B.script_scenes(text="ЗАКРЫТОСЛОВО")
check("инструмент сцен: закрытого нет", "ЗАКРЫТОСЛОВО" not in ov.upper() and "ГРАЧЁВ" not in ov.upper() and "эпизод" not in ov, ov[:300])
km, ks = B.kb_context("секретное слово ЗАКРЫТОСЛОВО")
check("kb_context: закрытого нет", PRIV_F not in ks and "ЗАКРЫТОСЛОВО" not in (km or ""), str(ks))
txt, rows = B.cite_block([(PRIV_F, "цитата", None)])
check("подвал и кнопка: закрытого нет", txt == "" and rows == [])
B.CITES["prv"] = PRIV_F
n0 = len(SENT)
B.doc_open(GUEST, "prv")
check("открыть закрытый документ", not any(m == "sendDocument" for m, _ in SENT[n0:]))
check("листинг базы без закрытого", PRIV_F not in json.dumps(B.kb_view(), ensure_ascii=False))
real_search = B.kb_search
B.kb_search = lambda q, k=5: [(1.0, {"src": PRIV_F, "head": "", "text": "ЗАКРЫТОСЛОВО"})]  # фильтр «сломался» — второй замок держит
km, ks = B.kb_context("что угодно")
B.kb_search = real_search
check("второй замок в kb_context", not ks and "ЗАКРЫТОСЛОВО" not in (km or ""), str(ks))

# --- хозяин без отметки (группа, чужой поток) — закрытое не видно; с отметкой — видно
B.CUR.kbs, B.CUR.owner_ok = None, False
check("хозяин в группе: закрытого нет", not B.kb_ok(PRIV_F) and B.kb_ok(NEW_F))
res = {}
th = threading.Thread(target=lambda: res.update(plain=B.kb_ok(PRIV_F), new=B.kb_ok(NEW_F)))
th.start(); th.join()
check("новый поток без отметки: закрыто (fail-closed)", res == {"plain": False, "new": True}, str(res))
th = threading.Thread(target=lambda: (B.bg_access(), res.update(bg=B.kb_ok(PRIV_F))))
th.start(); th.join()
check("фоновый поток с bg_access видит", res.get("bg") is True)
B.CUR.owner_ok = True
check("хозяин в личке видит всё", B.kb_ok(PRIV_F) and sorted(B.bd_docs()) == sorted([PRIV_F, NEW_F]))
check("хозяин: подвал есть", B.cite_block([(PRIV_F, "цитата", None)])[0] != "")
check("хозяин в личке: листинг с закрытым", PRIV_F in json.dumps(B.kb_view(), ensure_ascii=False))
B.CUR.kb_priv = False
km, ks = B.kb_context("секретное слово ЗАКРЫТОСЛОВО")
check("хозяин: закрытое в контексте и поиск выключен", PRIV_F in ks and B.CUR.kb_priv is True, str(ks))

# --- нет поиска в интернете, когда в контексте закрытое
seen_tools, searched = [], []
real_oc, real_ws = B.ollama_chat, B.web_search


def fake_oc(messages, **kw):
    seen_tools.append([t["function"]["name"] for t in (kw.get("tools") or [])])
    if len(seen_tools) % 2 == 1:
        return {"content": "", "tool_calls": [{"function": {"name": "web_search", "arguments": {"query": "ЗАКРЫТОСЛОВО"}}}]}
    return {"content": "ответ"}


B.ollama_chat, B.web_search = fake_oc, (lambda q: searched.append(q) or "нашлось")
B.CUR.kb_priv = True
B.chat_answer([{"role": "system", "content": "s"}, {"role": "user", "content": "q"}], False, True)
check("закрытое в контексте: инструмента поиска нет и не искал", "web_search" not in seen_tools[0] and not searched, str(seen_tools))
B.CUR.kb_priv = False
seen_tools.clear()
B.chat_answer([{"role": "system", "content": "s"}, {"role": "user", "content": "q"}], False, True)
check("без закрытого поиск работает", searched == ["ЗАКРЫТОСЛОВО"], str(searched))
B.ollama_chat, B.web_search = real_oc, real_ws

# --- GitHub: закрытое не выгружается и не тянется
calls = []
B.GH_TOKEN = "test"


def fake_gh(method, path, body=None, repo=None):
    calls.append((method, path))
    if path.startswith("git/trees"):
        return {"tree": [{"type": "blob", "path": "knowledge/" + PRIV_F, "sha": "a1"}, {"type": "blob", "path": "knowledge/_private/x.md", "sha": "a2"},
                         {"type": "blob", "path": "knowledge/открытый.md", "sha": "a3"}]}
    if path.startswith("git/blobs/"):
        return {"content": base64.b64encode("С ГИТХАБА".encode()).decode()}
    if method == "GET":
        raise B.urllib.error.HTTPError(path, 404, "nf", {}, None)
    return {}


B.gh = fake_gh
B.kb_set_public(DOC_F, True)  # с 07.12 на GitHub уходит только отмеченное 🌐
B.kb_set_public(PRIV_F, True)  # даже отмеченное закрытое — нет
B.gh_push(PRIV_F)
B.gh_push(DOC_F)
time.sleep(1.5)
check("gh_push: закрытое нет, обычное да", not any(PRIV_F.split("/")[1] in p for _, p in calls) and any("PUT" == m for m, _ in calls), str(calls))
before = open(os.path.join(KB, *PRIV_F.split("/")), encoding="utf-8").read()
B.gh_pull()
check("gh_pull: закрытое не перезаписано", open(os.path.join(KB, *PRIV_F.split("/")), encoding="utf-8").read() == before)
check("gh_pull: _private не тянет", not os.path.exists(os.path.join(KB, "_private", "x.md")))
check("gh_pull: обычное тянет", os.path.exists(os.path.join(KB, "открытый.md")))

# --- «запомни» про закрытый документ — в _private, без GitHub; про другое — как раньше
calls.clear()
run("хозяин: запомни про закрытое", B.handle, msg(OWNER, "запомни: Грачёву в сцене 5-2 нужна шляпа"))
pn = os.path.join(KB, "_private", B.KB_NOTES)
check("запомни про закрытое — в _private", os.path.exists(pn) and "шляпа" in open(pn, encoding="utf-8").read())
check("запомни про закрытое — не в общих", not os.path.exists(os.path.join(KB, B.KB_NOTES)) or "шляпа" not in open(os.path.join(KB, B.KB_NOTES), encoding="utf-8").read())
run("хозяин: запомни приватно", B.handle, msg(OWNER, "запомни приватно: встреча во вторник"))
check("запомни приватно — в _private", "вторник" in open(pn, encoding="utf-8").read())
run("хозяин: запомни обычное", B.handle, msg(OWNER, "запомни: обед в 13:00"))
time.sleep(1.5)
check("обычное — в общих", "обед" in open(os.path.join(KB, B.KB_NOTES), encoding="utf-8").read())
check("GitHub: только общие заметки", calls and all("_private" not in p for _, p in calls), str(calls))
check("_private не предлагается гостям папкой", "_private" not in B.kb_dirs())
B.CUR.kbs, B.CUR.owner_ok = None, False
check("заметки _private закрыты", B.is_private("_private/" + B.KB_NOTES) and not B.kb_ok("_private/" + B.KB_NOTES))
B.GH_TOKEN = ""

# --- гость через бота: ни текста, ни подвала, ни кнопок закрытого
cap = []
real_ctx = B.kb_context
B.kb_context = lambda q: (lambda r: (cap.append(r), r)[1])(real_ctx(q))


def said(new):
    return "\n".join(str(p.get("text", "")) for m, p in new if m in ("sendMessage", "editMessageText"))


def btns(new):
    return json.dumps([p.get("reply_markup") for m, p in new], ensure_ascii=False)


B.CITES.clear()
new = run("гость: про закрытое", B.handle, msg(GUEST, "секретное слово ЗАКРЫТОСЛОВО 48750, что там?"))
check("гость: контекст без закрытого", cap and all(PRIV_F not in (r[1] or []) and "ЗАКРЫТОСЛОВО" not in (r[0] or "") for r in cap), str(cap)[:200])
check("гость: в ответе нет закрытого файла", "эпизод" not in said(new) and PRIV_F not in B.CITES.values(), said(new)[:200])
t = said(run("гость: сцена 5-1", B.handle, msg(GUEST, "сцена 5-1")))
check("гость: закрытая сцена", "Грачёв" not in t and "ГРАЧЁВ" not in t.upper(), t[:200])
t = said(run("гость: сцена 7-1", B.handle, msg(GUEST, "сцена 7-1")))
check("гость: новая сцена по обычным правам", "ЛАПТЕВ" in t.upper(), t[:200])
B.chat_of(GUEST)["deep"] = {"messages": [{"role": "system", "content": "ЗАКРЫТОСЛОВО"}], "search": False, "ident": None, "priv": True}
q = {"id": "q", "from": {"id": GUEST}, "data": "deep", "message": {"message_id": 5, "chat": {"id": GUEST, "type": "private"}, "text": "x"}}
t = said(run("гость: глубже по закрытому", B.handle_button, q))
check("глубже: закрытое гостю не отдаёт", "не в памяти" in t, t[:200])
us = B.load_users()
us[GUEST]["perms"] = {"chat": True, "kb": True}  # «вся база»
B.save_users(us)
cap.clear()
run("гость вся база: про закрытое", B.handle, msg(GUEST, "секретное слово ЗАКРЫТОСЛОВО"))
check("гость с «всей базой»: закрытого нет", cap and all(PRIV_F not in (r[1] or []) for r in cap), str(cap)[:200])

# --- хозяин в группе: закрытого нет; в личке — есть
cap.clear()
gm = msg(OWNER, "секретное слово ЗАКРЫТОСЛОВО")
gm["chat"] = {"id": -100500, "type": "supergroup"}
run("хозяин в группе", B.handle, gm)
check("хозяин в группе: закрытого нет", cap and all(PRIV_F not in (r[1] or []) for r in cap), str(cap)[:200])
cap.clear()
run("хозяин в личке", B.handle, msg(OWNER, "секретное слово ЗАКРЫТОСЛОВО"))
check("хозяин в личке: закрытое есть", cap and any(PRIV_F in (r[1] or []) for r in cap), str(cap)[:200])
check("глубже у хозяина помнит, что закрытое", B.chat_of(OWNER).get("deep", {}).get("priv") is True
      and B.chat_of(OWNER)["deep"].get("search") is False)

# --- фото: «что изображено» — без базы; про документ — с базой; текст с числом — с подвалом
for label, m_, want in (("фото: что изображено", msg(OWNER, photo=[{"file_id": "ph1", "width": 64, "height": 64}], caption="Что изображено?"), False),
                        ("фото: про документ", msg(OWNER, photo=[{"file_id": "ph2", "width": 64, "height": 64}], caption="Это есть в смете по документу?"), True)):
    cap.clear()
    new = run(label, B.handle, m_)
    check(label, bool(cap) == want and (want or "📄" not in said(new)), f"kb={len(cap)} {said(new)[:150]}")
cap.clear()
new = run("текст с числом из документа", B.handle, msg(OWNER, "48750 за смену — это что в смете?"))
check("текст с числом: база и подвал", cap and "📄" in said(new) and "смета" in said(new), said(new)[:300])
B.kb_context = real_ctx

# --- переименовали закрытый файл — всё равно закрыт (по sha256)
os.makedirs(os.path.join(KB, "Бета"), exist_ok=True)
os.rename(os.path.join(KB, *PRIV_F.split("/")), os.path.join(KB, "Бета", "другое.txt"))
B.kb_sync()
check("перенос: узнал по sha256", B.is_private("Бета/другое.txt") and not B.is_private(NEW_F), str(B.PRIV["paths"]))

# --- журнал: имена закрытых не пишем
leak = [l for l in LOGS[L0:] if "эпизод" in l or "другое.txt" in l]
check("журнал без имён закрытых", not leak, str(leak[:3]))

# --- у заказчика (STUDIO) режим выключен
B.PRIVATE_MODE = False
B.priv_refresh()
check("без режима — закрытых нет", not B.is_private("Бета/другое.txt") and not B.is_private("_private/x.md"))
B.PRIVATE_MODE = True

print("ЗАКРЫТЫЕ ДОКУМЕНТЫ И ФОТО: провалов", len(FAIL) + len(ERR))
for f in FAIL:
    print("  ✗", f)
print("ошибки:", ERR)
os._exit(0)
