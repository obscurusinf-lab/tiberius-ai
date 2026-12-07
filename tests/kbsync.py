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

print("kbsync:", "OK" if not FAIL else "ПРОВАЛ")
for f in FAIL:
    print("  ✗", f)
os._exit(1 if FAIL else 0)
