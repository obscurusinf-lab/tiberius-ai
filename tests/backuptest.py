"""Резервная копия данных (backup/data, 14 последних), самопроверка про старую копию и APP_LAN,
поворот bot.log (10 МБ × 5), в журнале нет текста сообщений."""
import json, os, re, shutil, sqlite3, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
PROB = []


def check(name, cond, extra=""):
    print(("OK   " if cond else "FAIL ") + name + (f"  [{str(extra)[:600]}]" if extra and not cond else ""))
    if not cond:
        PROB.append(name)


T = tempfile.mkdtemp()
for f in ("bot.py", "app.py", "llm_switch.py", "stt_switch.py", "stats.py"):
    if os.path.exists(os.path.join(ROOT, f)):
        shutil.copy(os.path.join(ROOT, f), T)
shutil.copytree(os.path.join(ROOT, "web"), os.path.join(T, "web"))
open(os.path.join(T, ".env"), "w").write("TELEGRAM_TOKEN=123:TEST\nOLLAMA_URL=http://127.0.0.1:9\nCOMFY_URL=http://127.0.0.1:9\n"
                                         "OLLAMA_MODEL=gemma4:12b\nTG_OFF=1\n")
os.makedirs(os.path.join(T, "knowledge", "проект"))
sys.path.insert(0, T)
os.chdir(T)
import bot as B  # noqa: E402

# ---------- 1. что попадает в копию ----------
db = sqlite3.connect(B.SCENES_DB)
db.execute("pragma journal_mode=wal")
db.execute("create table scenes (n int, t text)")
db.executemany("insert into scenes values (?, ?)", [(i, f"сцена {i}") for i in range(50)])
db.commit()  # соединение остаётся открытым, как у работающего бота
open(B.OWNER_FILE, "w").write("111")
json.dump({"222": {"name": "гость"}}, open(B.USERS_FILE, "w"))
os.makedirs(B.CONV_DIR, exist_ok=True)
json.dump([{"q": "привет"}], open(os.path.join(B.CONV_DIR, "u111.json"), "w"))
open(os.path.join(B.KB_DIR, B.KB_NOTES), "w").write("заметка")
open(os.path.join(B.KB_DIR, "проект", B.KB_NOTES), "w").write("заметка проекта")
open(os.path.join(B.KB_DIR, "документ.docx"), "wb").write(b"PK")

dst = B.data_backup()
names = {os.path.relpath(os.path.join(r, f), dst).replace("\\", "/") for r, _, fs in os.walk(dst) for f in fs}
check("копия: сцены, хозяин, гости, разговоры, заметки",
      {"scenes.db", "owner.txt", "users.json", "chats/u111.json", f"knowledge/{B.KB_NOTES}", f"knowledge/проект/{B.KB_NOTES}"} <= names, names)
check("копия: секретов (.env) и документов базы нет", ".env" not in names and not any(n.endswith(".docx") for n in names), names)
c = sqlite3.connect(os.path.join(dst, "scenes.db"))
check("копия scenes.db читается, все 50 сцен", c.execute("select count(*) from scenes").fetchone()[0] == 50)
check("копия scenes.db целая (integrity_check)", c.execute("pragma integrity_check").fetchone()[0] == "ok")
c.close()
check("папка копии — по дате", os.path.basename(dst) == time.strftime("%Y-%m-%d"))
check("недоделанной .part не осталось", not any(d.endswith(".part") for d in os.listdir(B.DATA_BACKUP)))

# ---------- 2. раз в сутки и 14 последних ----------
check("за сегодня есть — второй раз не делает", B.data_backup_tick() is None)
day = 86400
for i in range(1, 20):
    B.data_backup(now=time.time() - i * day)
left = [d for d, _ in B.data_backups()]
check("хранится 14 копий", len(left) == 14, left)
check("удалены самые старые", left[-1] == time.strftime("%Y-%m-%d") and
      left[0] == time.strftime("%Y-%m-%d", time.localtime(time.time() - 13 * day)), left)
shutil.rmtree(B.DATA_BACKUP)
check("копий нет — тик делает", B.data_backup_tick() is not None and len(B.data_backups()) == 1)

# ---------- 3. самопроверка: старая копия и APP_LAN ----------
B.kb_sync = lambda *a, **k: (0, 0)
rep, _, bad = B.self_check(fix=False, comfy=False)
check("самопроверка: свежая копия — ✅", any(x.startswith("✅ резервная копия данных: сегодня") for x in rep), rep)
check("самопроверка: про APP_LAN молчит, если выключено", not any("APP_LAN" in x for x in rep))
old = time.time() - 3 * day
for _, p in B.data_backups():
    os.utime(p, (old, old))
rep, _, bad = B.self_check(fix=False, comfy=False)
check("самопроверка: копия 3 дня назад — ❌ и в проблемах", any(x.startswith("❌ резервная копия данных: 3 дн.") for x in rep)
      and any("резервная копия данных не обновлялась 3" in x for x in bad), (rep, bad))
shutil.rmtree(B.DATA_BACKUP)
rep, _, bad = B.self_check(fix=False, comfy=False)
check("самопроверка: копий нет — ⚠️, но не проблема", any(x.startswith("⚠️ резервной копии данных ещё нет") for x in rep)
      and not any("резервн" in x for x in bad), (rep, bad))
B.ENV["APP_LAN"] = "1"
rep, _, _ = B.self_check(fix=False, comfy=False)
check("самопроверка: APP_LAN=1 — предупреждение", any(x.startswith("⚠️ приложение открыто для всей локальной сети") for x in rep), rep)
B.ENV.pop("APP_LAN")

# ---------- 4. поворот журнала ----------
for p in [B.LOG] + [f"{B.LOG}.{i}" for i in range(1, 9)]:
    if os.path.exists(p):
        os.remove(p)
B.LOG_MAX = 2000
B.log("ERROR самая первая ошибка")
for i in range(400):
    B.log("строка", i, "x" * 40)
B.log("ERROR свежая ошибка перед поворотом")
for i in range(5):
    B.log("строка после", i)
have = sorted(f for f in os.listdir(T) if f.startswith("bot.log"))
check("журнал повернулся: bot.log и .1….5, .6 нет", have == ["bot.log"] + [f"bot.log.{i}" for i in range(1, 6)], have)
check("каждый файл журнала не сильно больше предела", all(os.path.getsize(os.path.join(T, f)) < B.LOG_MAX + 500 for f in have))
n, last = B.recent_errors(24)
check("ошибки видны и после поворота (хвост bot.log.1)", n >= 1 and "свежая ошибка" in last, (n, last))
check("в хвосте журнала строки по порядку", B.log_tail(400)[-1].endswith("строка после 4"))

# ---------- 5. текст сообщений в журнал не пишется ----------
B.LOG_MAX = 10_000_000
secret = "Встреча по проекту Альфа в 15:00 у Ивана"
check("said: вместо текста — длина", B.said(secret) == f"сообщение, {len(secret)} зн.")
check("said: команда — без аргументов", B.said("/github ghp_секретныйтокен") == "/github")
B.ENV["LOG_TEXT"] = "1"
check("said: LOG_TEXT=1 — текст для отладки", B.said(secret).startswith("Встреча"))
B.ENV.pop("LOG_TEXT")
src = open(os.path.join(T, "bot.py"), encoding="utf-8").read()
leaks = [ln.strip() for ln in src.splitlines()
         if re.search(r"\blog\(", ln) and re.search(r"\b(text|cap|t|fixed|q|question)\[:\d+\]", ln)]
check("в bot.py нет log(… text[:N] …)", not leaks, leaks)

sent = []
B.send = lambda chat, t, *a, **k: sent.append(t) or {"message_id": 1}
B.tg = lambda *a, **k: {"ok": True, "result": {"message_id": 1}}
B.chat_answer = lambda *a, **k: "ответ"
shutil.rmtree(B.CONV_DIR, ignore_errors=True)  # там была подделка для копии
before = os.path.getsize(B.LOG) if os.path.exists(B.LOG) else 0
try:
    B.handle({"message_id": 5, "chat": {"id": 111, "type": "private"}, "from": {"id": 111, "first_name": "П"}, "text": secret})
except Exception:  # ответ модели тут не важен — важна строка «<<» в журнале
    import traceback; print("   (handle упал:", traceback.format_exc()[-400:], ")")
tail = open(B.LOG, "rb").read()[before:].decode("utf-8", "replace")
check("входящее сообщение в журнале — без текста", "<<" in tail and "Альфа" not in tail and "Ивана" not in tail, tail[-600:])
check("в журнале есть длина сообщения", f"сообщение, {len(secret)} зн." in tail, tail[-600:])

shutil.rmtree(T, ignore_errors=True)
print("КОПИИ И ЖУРНАЛ: провалов", len(PROB), PROB)
os._exit(1 if PROB else 0)
