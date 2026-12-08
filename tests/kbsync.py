"""База знаний и GitHub (07.12.2026, задача от Grok): пишем в отдельный репозиторий базы, а не в main кода;
на GitHub уходит только белый список — заметки «запомни» и отмеченное 🌐. Нераспознанный сценарий не уезжает.
Из репозитория кода только читаем карточку продукта. Данные выдуманные."""
import base64, json, os, sys, time
sys.argv = [sys.argv[0], sys.argv[1]]
D = sys.argv[1]
exec(open("harness.py").read().split('if __name__ == "__main__":')[0])
B.STATE["game"] = False
FAIL = []


def check(name, cond, extra=""):
    if not cond:
        FAIL.append(f"{name} {extra}".strip())


def btn(uid, d):
    return {"id": "q", "from": {"id": uid}, "data": d, "message": {"message_id": 5, "chat": {"id": uid, "type": "private"}, "text": "x"}}


KB = os.path.join(D, "knowledge")
os.makedirs(os.path.join(KB, "загрузки"), exist_ok=True)
# сценарий, который разборщик НЕ узнаёт (без заголовков сцен) — раньше он ушёл бы на GitHub
SECRET = "Черновик. Герой Лаптев признаётся в краже. СЕКРЕТНЫЙСЮЖЕТ. Финал на мосту.\n"
KBR, CODER = B.KB_REPO.split("/")[1], B.GH_REPO.split("/")[1]  # имена репо — из бота (в открытой версии они другие)
calls, remote = [], {KBR: {}, CODER: {"knowledge/о_тиберии.md": "О Тиберии с GitHub", "knowledge/чужое.md": "не тянуть"}}


def fake_gh(method, path, body=None, repo=None):
    r = (repo or B.GH_REPO).split("/")[1]
    calls.append((method, r, path))
    files = remote.setdefault(r, {})
    if path.startswith("git/trees"):
        return {"tree": [{"type": "blob", "path": p, "sha": f"s{hash(v) & 0xffff}"} for p, v in files.items()]}
    if path.startswith("git/blobs/"):
        v = next(v for p, v in files.items() if f"s{hash(v) & 0xffff}" == path.split("/")[-1])
        return {"content": base64.b64encode(v.encode()).decode()}
    if path.startswith("contents/"):
        rel = B.urllib.parse.unquote(path[len("contents/"):])
        if method == "GET":
            if rel in files:
                return {"sha": "x"}
            raise B.urllib.error.HTTPError(path, 404, "nf", {}, None)
        if method == "PUT":
            files[rel] = base64.b64decode(body["content"]).decode()
        if method == "DELETE":
            files.pop(rel, None)
    return {}


B.gh = fake_gh
B.GH_TOKEN = "test"
B.GH_REPO, B.KB_REPO = "obscurusinf-lab/tiberius-ai", "your-github-login/tiberius-kb"
B.CUR.owner_ok = True

# --- загрузка документа: остаётся только на ноуте
rel = B.kb_save_upload("черновик.txt", SECRET.encode())
time.sleep(1)
check("загрузка: на GitHub не ушла", not any(m == "PUT" for m, _, _ in calls), str(calls))
check("нераспознанный сценарий не уехал", "СЕКРЕТНЫЙСЮЖЕТ" not in json.dumps(remote, ensure_ascii=False))

# --- «запомни»: заметки — в репозиторий базы, не в код
run("хозяин: запомни", B.handle, msg(OWNER, "запомни: съёмка в четверг с 8 утра"))
time.sleep(1.5)
puts = [(r, p) for m, r, p in calls if m == "PUT"]
check("заметки ушли", any(r == KBR and B.KB_NOTES in B.urllib.parse.unquote(p) for r, p in puts), str(puts))
check("в репозиторий кода ничего не пишем", all(r != CODER for m, r, _ in calls if m in ("PUT", "DELETE")), str(calls))

# --- кнопка 🌐: отметить загрузку — уходит; снять — убирается с GitHub
files = B.kb_listed()
i = files.index(rel)
t, kb_ = B.kb_view()
check("в «База» есть кнопка 🔒 у загрузки", f"kbpub:{i}" in json.dumps(kb_, ensure_ascii=False), str(kb_)[:300])
run("хозяин: 🔒 → 🌐", B.handle_button, btn(OWNER, f"kbpub:{i}"))
time.sleep(1.5)
check("отмеченное ушло в базу", "knowledge/" + rel in remote[KBR], str(remote[KBR].keys()))
run("хозяин: 🌐 → 🔒", B.handle_button, btn(OWNER, f"kbpub:{i}"))
time.sleep(1.5)
check("снятое убрано с GitHub", "knowledge/" + rel not in remote[KBR], str(remote[KBR].keys()))
n0 = len(calls)
run("гость жмёт 🌐", B.handle_button, btn(GUEST, f"kbpub:{i}"))
time.sleep(0.5)
check("гостю 🌐 нельзя", rel not in B.kb_public() and not any(m in ("PUT", "DELETE") for m, _, _ in calls[n0:]))

# --- подтягивание: из кода только карточка продукта, из базы — всё
remote[KBR]["knowledge/с_гитхаба.md"] = "правка с телефона"
B.gh_pull()
check("карточка продукта подтянута", open(os.path.join(KB, "о_тиберии.md"), encoding="utf-8").read() == "О Тиберии с GitHub")
check("прочее из кода не тянем", not os.path.exists(os.path.join(KB, "чужое.md")))
check("из базы тянем", os.path.exists(os.path.join(KB, "с_гитхаба.md")))
check("пришедшее из базы считается 🌐", "с_гитхаба.md" in B.kb_public())
check("карточку продукта обратно не выгружаем", not B.kb_shareable("о_тиберии.md"))

# --- переезд: старый формат kb_github.json и выгрузка разрешённого, чего нет в базе
json.dump({"a.md": "old"}, open(os.path.join(D, "kb_github.json"), "w"))
remote[KBR].pop("knowledge/" + B.KB_NOTES, None)
n = B.gh_kb_upload_missing()
time.sleep(1.5)
check("переезд: заметки выгружены, документ — нет", n == 1 and "knowledge/" + B.KB_NOTES in remote[KBR]
      and "knowledge/" + rel not in remote[KBR], f"{n} {list(remote[KBR])}")
B.gh_pull()
st = json.load(open(os.path.join(D, "kb_github.json"), encoding="utf-8"))
check("состояние по репозиториям", set(st.get("repos", {})) == {B.GH_REPO, B.KB_REPO}, str(st)[:200])

# --- репозитория базы нет: одна строка в журнале, ничего не падает
B.KB_REPO = "obscurusinf-lab/нет-такого"
remote.pop("нет-такого", None)
real = B.gh
B.gh = lambda m, p, b=None, repo=None: (_ for _ in ()).throw(B.urllib.error.HTTPError(p, 404, "nf", {}, None)) if repo and "нет-такого" in repo else real(m, p, b, repo)
B.KB_GH["missing"] = False
L0 = len(LOGS)
B.gh_pull(); B.gh_pull()
run("хозяин: запомни без репозитория", B.handle, msg(OWNER, "запомни: обед в час"))
time.sleep(1.5)
miss = [l for l in LOGS[L0:] if "нет репозитория базы" in l]
check("нет репозитория — одна строка в журнале", len(miss) == 1, str(LOGS[L0:])[-400:])

# --- GB-42: снятое руками 🔒 не возвращается с 🌐; неудавшееся удаление повторяется; «с GitHub убрал» — только после удаления
def texts():
    return [p.get("text", "") for m, p in SENT if m == "sendMessage"]


def wait_for(cond, t=5):
    end = time.time() + t
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


B.gh = real  # вернуть обычный GitHub и репозиторий базы после проверки «репозитория нет»
B.KB_REPO = "your-github-login/tiberius-kb"
B.KB_GH["missing"] = False
LOCKF = "загрузки/снятый_руками.txt"
open(os.path.join(KB, LOCKF), "w", encoding="utf-8").write("моя правка на ноуте")
B.kb_sync()
files = B.kb_listed()
j = files.index(LOCKF)
run("хозяин: 🔒 → 🌐 (второй файл)", B.handle_button, btn(OWNER, f"kbpub:{j}"))
wait_for(lambda: "knowledge/" + LOCKF in remote[KBR])
check("второй файл ушёл на GitHub", "knowledge/" + LOCKF in remote[KBR], str(list(remote[KBR])))

ok_gh = B.gh
DOWN = {"on": True}


def flaky_gh(method, path, body=None, repo=None):
    if DOWN["on"] and method == "DELETE":
        calls.append((method, (repo or B.GH_REPO).split("/")[1], path))
        raise B.urllib.error.HTTPError(path, 500, "boom", {}, None)
    return ok_gh(method, path, body, repo)


B.gh = flaky_gh
t0 = len(texts())
run("хозяин: 🌐 → 🔒, GitHub отвечает ошибкой", B.handle_button, btn(OWNER, f"kbpub:{j}"))
time.sleep(1.5)
new = texts()[t0:]
check("сразу — честное «убираю…»", any("убираю с GitHub…" in x for x in new), str(new))
check("«с GitHub убрал» до удаления не пишем", not any("с GitHub убрал" in x for x in new), str(new))
check("удаление не прошло — файл ещё на GitHub", "knowledge/" + LOCKF in remote[KBR])
loc = B.kb_local()
check("файл в списке «снято руками»", LOCKF in loc["снято"] and LOCKF in loc["ждём"], str(loc))
check("из отмеченных 🌐 убран", LOCKF not in B.kb_public())

# на GitHub файл тем временем поменяли — локальную правку не трогаем
remote[KBR]["knowledge/" + LOCKF] = "старая версия с GitHub"
B.gh_pull()
check("снятый руками не получил 🌐 при скачивании", LOCKF not in B.kb_public(), str(B.kb_public()))
check("снятый руками не перезаписан с GitHub",
      open(os.path.join(KB, LOCKF), encoding="utf-8").read() == "моя правка на ноуте")
check("удаление повторилось, но снова ошибка — ждём дальше", LOCKF in B.kb_local()["ждём"])

# связь вернулась — следующая синхронизация повторяет удаление и подтверждает хозяину
DOWN["on"] = False
t0 = len(texts())
B.gh_pull()
wait_for(lambda: any("с GitHub убрал" in x for x in texts()[t0:]))
check("повтор: файл удалён с GitHub", "knowledge/" + LOCKF not in remote[KBR], str(list(remote[KBR])))
check("повтор: хозяину сказано «с GitHub убрал»", any("с GitHub убрал" in x and LOCKF in x for x in texts()[t0:]), str(texts()[t0:]))
check("повтор: из «ждём» убран, в «снято» остался", LOCKF not in B.kb_local()["ждём"] and LOCKF in B.kb_local()["снято"])
t0 = len(texts())
B.gh_pull()
time.sleep(0.3)
check("повторное «с GitHub убрал» не шлём", not any("с GitHub убрал" in x for x in texts()[t0:]), str(texts()[t0:]))
check("после удаления снятый руками всё ещё без 🌐", LOCKF not in B.kb_public())
check("локальный файл на месте", os.path.exists(os.path.join(KB, LOCKF)))

# удаление проходит сразу — «убираю…», потом «с GitHub убрал»
run("хозяин: снова 🔒 → 🌐", B.handle_button, btn(OWNER, f"kbpub:{j}"))
wait_for(lambda: "knowledge/" + LOCKF in remote[KBR])
check("снова 🌐 — из «снято руками» убран", LOCKF not in B.kb_local()["снято"] and LOCKF in B.kb_public())
t0 = len(texts())
run("хозяин: 🌐 → 🔒, GitHub работает", B.handle_button, btn(OWNER, f"kbpub:{j}"))
wait_for(lambda: any("с GitHub убрал" in x for x in texts()[t0:]))
new = texts()[t0:]
i_wait = next((k for k, x in enumerate(new) if "убираю с GitHub…" in x), -1)
i_done = next((k for k, x in enumerate(new) if "с GitHub убрал" in x), -1)
check("успех: сначала «убираю…», потом «с GitHub убрал»", 0 <= i_wait < i_done, str(new))
check("успех: файл удалён с GitHub", "knowledge/" + LOCKF not in remote[KBR])

# файла на GitHub и не было — тоже подтверждение; репозитория базы нет — не подтверждение
B.kb_set_local("загрузки/нет_там.txt", True, wait=True)
check("файла нет на GitHub — удаление считается прошедшим", B.gh_kb_delete_now("загрузки/нет_там.txt"))
B.KB_REPO = "obscurusinf-lab/нет-такого"
B.gh = lambda m, p, b=None, repo=None: (_ for _ in ()).throw(B.urllib.error.HTTPError(p, 404, "nf", {}, None)) if repo and "нет-такого" in repo else ok_gh(m, p, b, repo)
check("репозитория базы нет — удаление не подтверждено", not B.gh_kb_delete_now("загрузки/нет_там.txt"))
B.gh = ok_gh
B.KB_REPO = "your-github-login/tiberius-kb"
B.KB_GH["missing"] = False

print("kbsync:", "OK" if not FAIL else "ПРОВАЛ")
for f in FAIL:
    print("  ✗", f)
os._exit(1 if FAIL else 0)
