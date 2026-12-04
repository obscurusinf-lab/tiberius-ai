"""«Сообщить об ошибке»: чистка журнала для публичного отчёта, ссылка на форму Issues, кнопки в установщике, боте и приложении."""
import json, os, re, shutil, subprocess, sys, tempfile, time, urllib.parse
from playwright.sync_api import sync_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
ST = os.path.join(ROOT, "studio")
sys.path.insert(0, ST)
PROB = []


def check(name, cond, extra=""):
    print(("OK   " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
    if not cond:
        PROB.append(name)


import install as I  # noqa: E402

BASE = "https://github.com/someone/repo/issues/new"
# 1. один и тот же код в боте и установщике
blk = lambda src: src[src.index("def report_scrub("):src.index("        lines = lines[max(1, len(lines) // 5):]")]
check("чистка одинаковая в bot.py и install.py",
      blk(open(os.path.join(ROOT, "bot.py"), encoding="utf-8").read()) == blk(open(os.path.join(ST, "install.py"), encoding="utf-8").read()))

# 2. что вычищается
dirty = "\n".join([
    "TELEGRAM_" + "TOKEN=123456789:AAEabcdefghijklmnopqrstuvwxyz0123456",
    "bot 123456789:AAEabcdefghijklmnopqrstuvwxyz0123456 ответил 401",
    "OWNER_CODE = 99887766", "Пароль: hunter2", "Authorization: Basic cGV0ZXI6c2VjcmV0MTIz",
    "github_" + "pat_11ABCDEFG0123456789_abcdef", "письмо от ivan.petrov@example.com",
    r"C:\Users\Иван Петров\AppData\Local\Ollama\server.log", "/home/vasya/tiberius/bot.log",
    "открыл «Договор аренды с ООО Ромашка.docx»", "база: Сценарий_финал_v3.pdf — 120 кусков",
    "ошибка CUDA out of memory на 8.0 ГБ"])
clean = I.report_scrub(dirty)
for bad in ("AAEabcdef", "99887766", "hunter2", "cGV0ZXI6", "github_" + "pat_11", "ivan.petrov", "Иван Петров", "vasya", "Ромашка", "Сценарий_финал"):
    check(f"чистка: «{bad}» убрано", bad not in clean, clean)
check("чистка: суть ошибки осталась", "CUDA out of memory" in clean and "server.log" in clean and "<файл>.docx" in clean, clean)

# 3. ссылка на форму
huge = "\n".join(f"строка журнала {i}: " + "x" * 120 for i in range(500))
u = I.issue_url(BASE, "Установка: не скачалась модель", "Остановилась на скачивании", huge + "\n" + dirty, "1.4.81", "Windows 11, ОЗУ 32 ГБ")
q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(u).query))
check("ссылка: не длиннее предела GitHub", len(u) <= I.ISSUE_FORM_LIMIT, len(u))
check("ссылка: форма bug.yml и поля заполнены", q.get("template") == "bug.yml" and q.get("version") == "1.4.81" and "скачивании" in q.get("what", "")
      and q.get("system", "").startswith("Windows"), q.keys())
check("ссылка: в журнал попал конец (самое свежее)", "CUDA out of memory" in q.get("log", "") and "строка журнала 0:" not in q.get("log", ""))
check("ссылка: в журнале нет токенов", "AAEabcdef" not in u and "hunter2" not in u)
check("без адреса формы — ссылки нет", I.issue_url("", "x") == "")
check("система — без имени компьютера", "host" not in I.system_line({"os": {"name": "windows", "release": "11", "arch": "AMD64"}, "ram_gb": 32,
                                                                   "gpus": [{"name": "RTX 4070", "vram_gb": 12}], "host": "IVAN-PC"})
      and "IVAN-PC" not in I.system_line({"host": "IVAN-PC", "gpus": []}))

# 4. установщик: кнопка открывает только собранную им ссылку
import install_gui as G  # noqa: E402

opened = []
import webbrowser  # noqa: E402
webbrowser.open = lambda url: opened.append(url)
G.I.ISSUES_URL = BASE
G.STATE["issue"] = ""
check("установщик: нечего отправлять — отказ", "error" in G.do_open_issue({}))
G.STATE["issue"] = "https://evil.example/x"
check("установщик: чужая ссылка не открывается", "error" in G.do_open_issue({}) and not opened)
G.STATE["issue"] = u
r = G.do_open_issue({})
check("установщик: своя ссылка открывается в браузере", r.get("ok") and opened == [u], r)

# 5. бот: кнопка-ссылка в самопроверке и в приложении
T = tempfile.mkdtemp()
for f in ("bot.py", "app.py"):
    shutil.copy2(os.path.join(ROOT, f), T)
shutil.copy2(os.path.join(ST, "catalog.json"), T)
shutil.copytree(os.path.join(ROOT, "web"), os.path.join(T, "web"))
os.makedirs(os.path.join(T, "knowledge"))
open(os.path.join(T, ".env"), "w").write("TELEGRAM_TOKEN=123:TEST\nOLLAMA_URL=http://127.0.0.1:11499\nCOMFY_URL=http://127.0.0.1:8199\n"
                                         f"OLLAMA_MODEL=gemma4:12b\nISSUES_URL={BASE}\n")
os.chdir(HERE)
sys.argv = ["x", T]
exec(open(os.path.join(HERE, "harness.py"), encoding="utf-8").read().split('if __name__ == "__main__":')[0])
B.add_owner(OWNER)  # noqa: F821
B.self_check = lambda fix=False, **k: (["✅ Ollama работает", "❌ ComfyUI не запускается — C:\\Users\\Иван\\comfy.log"], [], ["ComfyUI не запускается"])
B._ollama_ok = lambda: False
n = len(SENT)  # noqa: F821
B._self_check_report(OWNER)  # noqa: F821
msgs = [p for m, p in SENT[n:] if m == "sendMessage"]  # noqa: F821
kb = (msgs[-1].get("reply_markup") or {}) if msgs else {}
kb = json.loads(kb) if isinstance(kb, str) else kb
urls = [b.get("url") for row in kb.get("inline_keyboard", []) for b in row if b.get("url")]
check("бот: в самопроверке кнопка «Сообщить об ошибке» — ссылка на форму", urls and urls[0].startswith(BASE + "?"), kb)
check("бот: в ссылке нет имени пользователя из пути", urls and "Иван" not in urllib.parse.unquote(urls[0]), urls[:1])
import app as A  # noqa: E402
rows = A.kb_rows(B.ikb([[("ok", "diag"), ("🐞", BASE + "?x=1")]]))
check("приложение: кнопка-ссылка приходит как url:…", rows == [[{"text": "ok", "data": "diag"}, {"text": "🐞", "data": "url:" + BASE + "?x=1"}]], rows)
check("приложение: index.html открывает url:https:// в новой вкладке", "url:https:" in open(os.path.join(ROOT, "web", "index.html"), encoding="utf-8").read())

# 6. экран установщика после ошибки
p = subprocess.Popen([sys.executable, "install_gui.py", "--no-window"], cwd=ST, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
url = None
for _ in range(50):
    m = re.search(r"http://127\.0\.0\.1:\d+/", p.stdout.readline() or "")
    if m:
        url = m.group(0)
        break
try:
    with sync_playwright() as P:
        br = P.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
        pg = br.new_page(viewport={"width": 1240, "height": 820})
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto(url); pg.wait_for_timeout(3000)
        pg.evaluate("""() => { document.querySelector("#main").innerHTML = '<h1 id="ih">Установка</h1><p id="il"></p><div id="fin"></div>';
          finish({error: "Не скачалась модель Gemma 4 12B: соединение прервано (3 попытки).", issue: "https://github.com/x/y/issues/new?template=bug.yml",
                  issue_contact: "Telegram @someone", result: {}, dry: false}); }""")
        pg.wait_for_timeout(500)
        t = pg.inner_text("#issuebox") if pg.locator("#issuebox").count() else ""
        check("установщик: после ошибки — блок «Сообщить об ошибке» с честным текстом",
              all(w in t for w in ("GitHub", "Перед отправкой", "Пароли", "@someone")), t)
        check("установщик: кнопка «Открыть форму»", pg.locator("#issuego").count() == 1)
        pg.screenshot(path="/tmp/shots/issue-installer.png")
        pg.evaluate("""() => { document.querySelector("#main").innerHTML = '<div id="fin"></div>'; finish({error: "x", issue: "", result: {}}); }""")
        check("установщик: без формы (заказчики) — блока нет", pg.locator("#issuebox").count() == 0)
        check("без JS-ошибок", not errs, errs[:3])
        br.close()
finally:
    p.kill()

print("СООБЩИТЬ ОБ ОШИБКЕ: провалов", len(PROB), PROB)
os._exit(1 if PROB else 0)
