"""Профиль клиента (profile.json): имя, обращение, модули, графы поэпизодника, поля карточки; битый файл и удаление."""
import json, os, sys, time
sys.argv = [sys.argv[0], sys.argv[1]]
D = sys.argv[1]
exec(open("harness.py").read().split('if __name__ == "__main__":')[0])
B.STATE["game"] = False
FAIL = []


def check(name, cond, extra=""):
    if not cond:
        FAIL.append(f"{name} {extra}".strip())


def write(obj):
    txt = obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False)
    open(B.PROFILE_FILE, "w", encoding="utf-8").write(txt)
    t = time.time() + 1 + len(FAIL) * 0.01
    os.utime(B.PROFILE_FILE, (t, t))


def said(new):
    return "\n".join(str(p.get("text", "")) for m, p in new if m in ("sendMessage", "editMessageText"))


base_cats = list(B.BD_CATS)
check("без профиля — по умолчанию", B.profile() == {} and B.module_on("scenes") and B.BD_CATS == base_cats)
check("обновления профиль не трогают", not B.supd_safe("profile.json"))

write(B.PROFILE_EXAMPLE)
B.profile()
check("имя", B.NAME == "Ассистент Соколов", B.NAME)
keys = [k for k, _ in B.BD_CATS]
check("графы: убраны", "weapons" not in keys and "kids" not in keys, str(keys))
check("графы: добавлена", ("fx_makeup", "Грим спецэффектов") in B.BD_CATS, str(B.BD_CATS))
sch = B.bd_schema()["properties"]
check("схема разметки", "fx_makeup" in sch and "weapons" not in sch)
pr = B.bd_prompt(B.BD_PROMPT)
check("инструкция разметки", "Грим спецэффектов" in pr and "раны, кровь" in pr and "Оружие" in pr.split("не ведутся")[0][-80:], pr[-400:])
sm = B.profile_prompt(B.CHAT_SYSTEM)
check("обращение на вы", "на «вы»" in sm and "на «ты», живо" not in sm)
check("о компании", "Небольшой кинопродакшен" in sm)
check("модули", not B.module_on("draw") and not B.module_on("search") and B.module_on("scenes") and B.module_on("docs"))
check("рисование выключено", not B.can_draw())
cs = B.card_schema()
check("поля карточки в схеме", "Сроки оплаты" in cs["properties"] and "Права" in cs["required"] and "Права" not in B.CARD_SCHEMA["properties"])
card = B.card_check({"суммы": [], "даты_и_сроки": [], "Сроки оплаты": "через 99999 дней", "Права": "у студии"}, "права у студии, оплата 10 дней")
check("выдуманная цифра в поле — выкинута", card["Сроки оплаты"] == "" and card["Права"] == "у студии", str(card))
check("подпись полей", B.card_sig() == "Сроки оплаты|Права")
for a_, b_ in (("«16» октября 2017 г.", "16.10.2017"), ("до 11 октября 2017 года 10:00", "до 11.10.2017 10:00"), ("11.10.17", "11.10.2017"),
               ("2017-10-11", "11.10.2017"), ("16 октября", "16 октября"), ("30 календарных дней", "30 календарных дней"), ("15.13.2020", "15.13.2020")):
    check(f"дата {a_}", B.norm_dates(a_) == b_, B.norm_dates(a_))
xl = B.bd_xlsx  # таблица берёт графы из профиля
t = said(run("хозяин: профиль", B.handle, msg(OWNER, "профиль")))
check("команда «профиль»", "Ассистент Соколов" in t and "Грим спецэффектов" in t and "рисование ❌" in t, t[:300])
t = said(run("гость: профиль", B.handle, msg(GUEST, "профиль")))
check("гостю профиль не показывается", "Профиль этой установки" not in t)
kb = [b["text"] for r in B.main_kb(OWNER)["keyboard"] for b in r]
check("нет кнопки рисования", B.B_DRAW not in kb, str(kb))
run("ответ с профилем", B.handle, msg(OWNER, "расскажи коротко про кино"))

# модуль сцен выключен — команды сцен молчат, инструмент не предлагается
p2 = dict(B.PROFILE_EXAMPLE, modules={"scenes": False})
write(p2)
B.profile()
check("сцены выключены", not B.module_on("scenes"))
t = said(run("сцена при выключенных сценах", B.handle, msg(OWNER, "сцена 1-1")))
check("карточки сцены нет", "🎬" not in t, t[:200])

# битый файл — остаётся прошлый
write("{ это не json")
B.profile()
check("битый файл — прошлый профиль", B.NAME == "Ассистент Соколов" and not B.module_on("scenes") and B._PROF["err"], str(B._PROF))
check("битый файл — предупреждение", "не читается" in B.profile_view())

# файл убрали — всё по умолчанию
os.rename(B.PROFILE_FILE, B.PROFILE_FILE + ".off")
B.profile()
check("без файла — графы по умолчанию", B.BD_CATS == base_cats and B.module_on("draw") and B.card_fields() == [])

# отчёт о состоянии: только обезличенное
os.makedirs(os.path.join(B.KB_DIR, "Секретный проект"), exist_ok=True)
open(os.path.join(B.KB_DIR, "Секретный проект", "договор_СЕКРЕТ.txt"), "w", encoding="utf-8").write("Сумма СЕКРЕТНАЯ 777 рублей. " * 50)
B.kb_sync()
rep = B.fleet_report()
blob = json.dumps(rep, ensure_ascii=False)
check("отчёт: нужные поля", all(k in rep for k in ("id", "name", "version", "gpu", "vram_gb", "checks", "errors_24h", "profile", "kb_files")), list(rep))
check("отчёт: без имён файлов и текста", "СЕКРЕТ" not in blob and "Секретный" not in blob and "777" not in blob, blob[:300])
check("отчёт: номер установки стабилен", rep["id"] == B.fleet_report()["id"] and len(rep["id"]) == 12)
now = time.time()
st = lambda **kw: B.fleet_status({"last": now - kw.pop("h", 1) * 3600, "r": {"version": B.CODE_VERSION, "checks": [], **kw}}, now)
check("статус: в порядке", st()[0] == "green")
check("статус: молчит", st(h=30)[0] == "red" and "молчит" in st(h=30)[1])
check("статус: ❌ в самопроверке", st(checks=[["bad", "голос не поднимается"]]) == ("warn", "голос не поднимается"))
check("статус: старая версия", st(version="1.0.0")[0] == "warn")
B.STUDIO, B.FLEET_URL = False, "http://127.0.0.1:9/x"
check("отчёт у автора не отправляется", B.fleet_send() is False)

# STUDIO: разбор сцен выключен, пока его явно не включили. Без STUDIO — как раньше.
def fresh():
    B._PROF["mt"] = object()
    return B.profile()


if os.path.exists(B.PROFILE_FILE):
    os.remove(B.PROFILE_FILE)
fresh()
B.STUDIO = True
check("студия без профиля: сцены выкл, остальные вкл", not B.module_on("scenes") and B.module_on("docs") and B.module_on("draw") and B.module_on("search"))
t = said(run("студия /breakdown", B.handle, msg(OWNER, "/breakdown")))
check("студия: /breakdown не запускает разбор", "Сценариев в базе нет" not in t and "Разметка" not in t, t[:240])
t = said(run("студия сцена", B.handle, msg(OWNER, "сцена 1-1")))
check("студия: карточки сцены нет", "🎬" not in t and "в сценариях нет" not in t, t[:200])
t = said(run("студия стоп", B.handle, msg(OWNER, "стоп разметка")))
check("студия: «стоп разметка» молчит про разбор", "Разметк" not in t, t[:200])
write({"modules": {"docs": True, "draw": False}})
fresh()
check("студия: ключа scenes нет — выкл", not B.module_on("scenes") and B.module_on("docs") and not B.module_on("draw"))
write({"modules": {"scenes": True}})
fresh()
check("студия: явное scenes true — вкл", B.module_on("scenes") is True)
t = said(run("студия /breakdown явно", B.handle, msg(OWNER, "/breakdown")))
check("студия с явным включением: команда жива", "Сценариев в базе нет" in t, t[:240])
write({"modules": {"scenes": False}})
fresh()
check("студия: явное scenes false — выкл", B.module_on("scenes") is False)
os.remove(B.PROFILE_FILE)
fresh()
B.STUDIO = False
check("без STUDIO и без профиля сцены вкл", B.module_on("scenes") and B.module_on("docs"))
t = said(run("без STUDIO /breakdown", B.handle, msg(OWNER, "/breakdown")))
check("без STUDIO /breakdown как раньше", "Сценариев в базе нет" in t, t[:240])
_sc, _bd, _chat = B.scenes_count, B.bd_docs, B.ollama_chat
B.scenes_count = lambda: 3
B.bd_docs = lambda: ["demo/script.txt"]
_got = {}


def _cap(messages, think=False, tools=None, **kw):
    _got["tools"] = [t["function"]["name"] for t in (tools or [])]
    _got["hint"] = "script_scenes" in " ".join(m.get("content", "") for m in messages if m.get("role") == "system")
    return {"content": "ок", "tool_calls": []}


B.ollama_chat = _cap
B.STUDIO = True
B.chat_answer([{"role": "user", "content": "где пистолет"}], False)
check("студия: инструмент script_scenes не предлагается", "script_scenes" not in _got["tools"] and not _got["hint"], str(_got))
write({"modules": {"scenes": True}})
fresh()
B.chat_answer([{"role": "user", "content": "где пистолет"}], False)
check("студия с явным включением: инструмент есть", "script_scenes" in _got["tools"] and _got["hint"], str(_got))
os.remove(B.PROFILE_FILE)
fresh()
B.STUDIO = False
B.chat_answer([{"role": "user", "content": "где пистолет"}], False)
check("без STUDIO: инструмент script_scenes есть", "script_scenes" in _got["tools"] and _got["hint"], str(_got))
B.scenes_count, B.bd_docs, B.ollama_chat = _sc, _bd, _chat

print("ПРОФИЛЬ: провалов", len(FAIL))
for f in FAIL:
    print("  ✗", f)
print("ошибки:", ERR)
os._exit(0)
