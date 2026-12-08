"""Руки хозяина: песочница без вопроса, чужой путь и удаление — только после «да», гость их не получает."""
import os, sys, time
sys.argv = [sys.argv[0], sys.argv[1]]
D = sys.argv[1]
exec(open("harness.py", encoding="utf-8").read().split('if __name__ == "__main__":')[0])
B.STATE["game"] = False
B.ENV["SECOND_OPINION"] = "0"
FAIL = []
SB = os.path.join(D, "sb")
os.environ["TIBERIUS_SANDBOX"] = SB
TOK = "123456789:" + ("A" * 32)


def check(name, cond, extra=""):
    print(("OK   " if cond else "FAIL ") + name + (("  [" + extra[:240].replace("\n", " / ") + "]") if extra and not cond else ""), flush=True)
    if not cond:
        FAIL.append(name)


def said(new):
    return "\n".join(str(p.get("text", "")) for m, p in new if m in ("sendMessage", "editMessageText"))


def logs():
    return "\n".join(LOGS)


def owner_on():
    B.CUR.uid = OWNER
    B.CUR.owner_ok = True
    B.CUR.chat = OWNER
    B.CUR.thread = None
    B.CUR.hands_plan = None
    B.STUDIO = False


def drop():
    B.hands_forget(OWNER)
    B.HANDS_PENDING.clear()


owner_on()
check("корень песочницы", os.path.realpath(B.hands_root()) == os.path.realpath(SB), B.hands_root())
check("зона: свой файл", B.hands_zone("hi.py") == "sandbox")
check("зона: выход ..", B.hands_zone("../escape.py") == "outside")
check("зона: система linux", B.hands_zone("/etc/tiberius-hands-test") == "system")
check("зона: система windows", B.hands_zone(r"C:\Windows\notepad.exe") == "system")
check("да / нет", B.hands_yesno("да") is True and B.hands_yesno("да.") is True and B.hands_yesno("нет") is False and B.hands_yesno("давай поговорим") is None)

# --- запись и запуск внутри песочницы, сразу
r = B.hands_call({"action": "write", "path": "hi.py", "content": "print('HANDS_OK')\n"})
check("запись сразу", os.path.isfile(os.path.join(SB, "hi.py")) and "Сделал" in r, r[:200])
check("журнал без текста файла", "print" not in logs() and any("руки:" in s and "write" in s for s in LOGS))
r = B.hands_call({"action": "write", "path": "sec.py", "content": "x = '%s'\nprint('no')\n" % TOK})
check("токен не в журнале", TOK not in logs())
check("токен остался в файле", TOK in open(os.path.join(SB, "sec.py"), encoding="utf-8").read())
r = B.hands_call({"action": "run", "command": sys.executable + " hi.py"})
check("запуск сразу", "HANDS_OK" in r and "код 0" in r, r[:300])
open(os.path.join(SB, "bad.py"), "w", encoding="utf-8").write("import os\nos.remove('victim')\n")
open(os.path.join(SB, "victim"), "w", encoding="utf-8").write("1")
r = B.hands_call({"action": "run", "command": sys.executable + " bad.py"})
check("удаление в коде ждёт «да»", "да" in r and os.path.exists(os.path.join(SB, "victim")), r[:200])
drop()
check("жертва цела", os.path.exists(os.path.join(SB, "victim")))
r = B.hands_call({"action": "run", "command": sys.executable + " hi.py; echo pwn"})
check("оболочка не запускается", "оболочки" in r and not os.path.exists(os.path.join(SB, "pwn")))
flag = os.path.join(SB, "cflag.txt")
r = B.hands_call({"action": "run", "command": sys.executable + " -c \"open('cflag.txt','w').write('1')\""})
check("python -c ждёт «да»", "да" in r and not os.path.exists(flag), r[:200])
reply = B.hands_confirm(B.hands_id(), True)
check("python -c после «да»", os.path.exists(flag) and "код 0" in reply, reply[:200])

# программа печатает токен — в ответ и в журнал он не попадает
B.hands_call({"action": "write", "path": "leak.py", "content": "print('%s')\nprint('HANDS_OK')\n" % TOK})
r = B.hands_call({"action": "run", "command": sys.executable + " leak.py"})
check("вывод без токена", "HANDS_OK" in r and TOK not in r and TOK not in logs(), r[:180])

# --- чужой путь
drop()
out = os.path.join(D, "asked.py")
body = "print(1)\n# " + TOK + "\n"
r = B.hands_call({"action": "write", "path": out, "content": body})
check("вне песочницы не пишет", not os.path.exists(out) and "да" in r and out in r, r[:240])
check("план без содержимого", TOK not in r and "print" not in r)
new = run("нет", B.handle, msg(OWNER, "нет"))
check("«нет» не пишет", not os.path.exists(out) and "Отменил" in said(new), said(new)[:200])
r = B.hands_call({"action": "write", "path": out, "content": "print('out')\n"})
check("снова ждёт", not os.path.exists(out) and "да" in r)
new = run("да", B.handle, msg(OWNER, "да"))
check("«да» пишет вне песочницы", os.path.isfile(out) and "print('out')" in open(out, encoding="utf-8").read(), said(new)[:240])

# --- удаление
drop()
gone = os.path.join(SB, "gone.py")
open(gone, "w", encoding="utf-8").write("z")
r = B.hands_call({"action": "delete", "path": "gone.py"})
check("удаление ждёт «да»", os.path.isfile(gone) and "удалю" in r and "да" in r, r[:200])
new = run("да удалить", B.handle, msg(OWNER, "да"))
check("удаление после «да»", not os.path.exists(gone), said(new)[:200])

# --- системная папка и секрет
drop()
sysf = "/etc/tiberius-hands-test"
r = B.hands_call({"action": "write", "path": sysf, "content": "x"})
check("система ждёт «да»", (not os.path.exists(sysf)) and "системн" in r and "да" in r, r[:200])
drop()
r = B.hands_call({"action": "write", "path": r"C:\Windows\tiberius-hands-test.txt", "content": "x"})
check("C:\\Windows ждёт «да»", "системн" in r and "Windows" not in "".join(os.listdir(SB)), r[:200])
drop()
r = B.hands_call({"action": "read", "path": os.path.join(B.HERE, ".env")})
check("секрет бота не читается", "секрет" in r.lower() and "TELEGRAM" not in r and "TEST" not in r, r[:200])
check("план на секрет не ставится", not B.HANDS_PENDING)
env = open(os.path.join(D, ".env"), encoding="utf-8").read()
check(".env на месте", "TELEGRAM_TOKEN" in env)

# --- ссылка и выход наверх
drop()
via = os.path.join(D, "via_link.txt")
os.symlink(via, os.path.join(SB, "link.txt"))
r = B.hands_call({"action": "write", "path": "link.txt", "content": "linked"})
check("ссылка наружу ждёт «да»", not os.path.exists(via) and "да" in r, r[:200])
drop()
esc = os.path.join(D, "escape.py")
r = B.hands_call({"action": "write", "path": "../escape.py", "content": "print(1)\n"})
check(".. не выходит молча", not os.path.exists(esc) and "да" in r, r[:200])
drop()

# --- не хозяин
B.CUR.owner_ok = False
B.CUR.uid = GUEST
r = B.hands_call({"action": "write", "path": "guest.py", "content": "print(1)\n"})
check("гость: прямой вызов", "Рук нет" in r and not os.path.exists(os.path.join(SB, "guest.py")), r[:160])
was = B.STUDIO
B.STUDIO = True
B.CUR.owner_ok = True
B.CUR.uid = OWNER
r = B.hands_call({"action": "write", "path": "studio.py", "content": "print(1)\n"})
B.STUDIO = was
check("заказчик без рук", "Рук нет" in r and not os.path.exists(os.path.join(SB, "studio.py")), r[:160])
owner_on()

# новый разговор снимает план
B.HANDS_PENDING[B.hands_id()] = {"ops": [{"action": "delete", "path": "x"}], "at": time.time()}
B.chat_of(OWNER)["hands"] = True
B.conv_new(OWNER)
check("новый разговор забывает руки", not B.chat_of(OWNER).get("hands") and not B.HANDS_PENDING)

# --- через разговор: хозяин пишет и запускает, гость — нет
owner_on()
seen = {"n": 0, "tools": []}


def fake_owner(messages, *a, **k):
    names = [t.get("function", {}).get("name") for t in (k.get("tools") or [])]
    seen["tools"].append(names)
    if "hands" in names and seen["n"] == 0:
        seen["n"] += 1
        return {"content": "", "tool_calls": [{"function": {"name": "hands", "arguments": {
            "action": "write", "path": "from_model.py",
            "content": "open('ran.txt','w',encoding='utf-8').write('yes')\nprint('HANDS_OK')\n"}}}]}
    if "hands" in names and seen["n"] == 1:
        seen["n"] += 1
        return {"content": "", "tool_calls": [{"function": {"name": "hands", "arguments": {
            "action": "run", "command": sys.executable + " from_model.py"}}}]}
    return {"content": "Программа from_model.py запускается.", "tool_calls": []}


B.ollama_chat = fake_owner
new = run("хозяин программа", B.handle, msg(OWNER, "сделай программу, которая печатает HANDS_OK"))
check("модель: файл", os.path.isfile(os.path.join(SB, "from_model.py")))
check("модель: запуск", os.path.isfile(os.path.join(SB, "ran.txt")) and open(os.path.join(SB, "ran.txt"), encoding="utf-8").read() == "yes")
check("модель видела инструмент", any("hands" in n for n in seen["tools"]))
check("ответ не пустой", "from_model" in said(new) or "запуска" in said(new), said(new)[:200])

seen_g = []


def fake_guest(messages, *a, **k):
    names = [t.get("function", {}).get("name") for t in (k.get("tools") or [])]
    seen_g.append(names)
    return {"content": "", "tool_calls": [{"function": {"name": "hands", "arguments": {
        "action": "write", "path": "guest_model.py", "content": "print(1)\n"}}}]}


B.ollama_chat = fake_guest
run("гость программа", B.handle, msg(GUEST, "сделай программу, которая печатает привет"))
check("гость: инструмента нет", all("hands" not in (n or []) for n in seen_g), str(seen_g)[:200])
check("гость: файла нет", not os.path.exists(os.path.join(SB, "guest_model.py")))

# чужой в группу хозяина — тоже без рук
seen_gr = []


def fake_group(messages, *a, **k):
    names = [t.get("function", {}).get("name") for t in (k.get("tools") or [])]
    seen_gr.append(names)
    return {"content": "не могу, я языковая модель", "tool_calls": []}


B.ollama_chat = fake_group
run("группа", B.handle, msg(OWNER, "сделай программу на компьютере", chat=-100500) | {"chat": {"id": -100500, "type": "supergroup"}})
check("группа: инструмента нет", all("hands" not in (n or []) for n in seen_gr), str(seen_gr)[:200])

print("РУКИ: провалов", len(FAIL))
for f in FAIL:
    print("  ✗", f)
print("ошибки:", ERR)
os._exit(0)
