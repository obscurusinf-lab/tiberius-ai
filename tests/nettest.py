"""Установщик: наглядный ход скачивания (скорость, сколько осталось, состояние связи), проверка связи до старта,
pip с показом хода, продолжение незаконченной установки новой версией установщика. Без интернета."""
import http.server, json, os, re, subprocess, sys, tempfile, textwrap, threading, time

HERE = os.path.dirname(os.path.abspath(__file__))
ST = os.path.join(HERE, "..", "studio")
sys.path.insert(0, ST)
T = tempfile.mkdtemp(prefix="nettest-")
os.environ.update(HOME=T, APPDATA=T, TIBERIUS_UPDATE_URL="http://127.0.0.1:9/none")
PROB = []


def check(name, cond, extra=""):
    print(("OK   " if cond else "FAIL ") + name + (f"  [{str(extra)[:500]}]" if extra and not cond else ""))
    if not cond:
        PROB.append(name)


import install as I  # noqa: E402
import install_gui as G  # noqa: E402

MB = 1024 ** 2

# ---------- 1. Meter: скорость, сколько осталось, состояние связи ----------
m = G.Meter(total_bytes=100 * MB, now=1000)
s0 = m.snapshot(active=False, now=1000)
check("до начала: ничего не качаю", s0["state"] == "idle" and s0["done"] == 0 and s0["speed"] == 0, s0)
m.progress("a.safetensors", 30 * MB, 50 * MB, now=1001)  # докачка: 30 МБ лежали с прошлого раза
for i in range(1, 11):
    m.progress("a.safetensors", 30 * MB + i * 2 * MB, 50 * MB, now=1001 + i)  # 2 МБ/с
s = m.snapshot(active=True, now=1011)
check("скорость ~2 МБ/с (докачанное с прошлого раза — не скорость)", 1.7 <= s["speed"] <= 2.3, s["speed"])
check("всего скачано: 50 МБ (вместе с прошлым разом)", s["done"] == 50 * MB, s["done"])
check("связь в порядке", s["state"] == "ok", s["state"])
check("файл: 100%, осталось ~0", s["cur"]["have"] == 50 * MB and s["cur"]["eta"] is not None and s["cur"]["eta"] < 1, s["cur"])
check("до конца всего: (100−50) МБ / 2 МБ/с ≈ 25 с", s["eta"] is not None and 15 <= s["eta"] <= 40, s["eta"])
check("график скорости: 30 точек, последние не нули", len(s["spark"]) == 30 and sum(s["spark"][-4:]) > 0, s["spark"])
m.skip(20 * MB)
check("файл «уже есть» засчитан во «всего»", m.snapshot(True, now=1011)["done"] == 70 * MB)
s = m.snapshot(active=True, now=1040)
check("29 с без новых байт → «данные не идут», скорость 0", s["state"] == "stall" and s["note"] == "29" and s["speed"] == 0, s)
m.net("retry", "huggingface.co: обрыв, повтор 1/30 через 10 с", now=1041)
s = m.snapshot(active=True, now=1045)
check("обрыв → «повторяю», с текстом", s["state"] == "retry" and "повтор 1/30" in s["note"], s)
check("через 30 с после обрыва — снова по байтам", m.snapshot(True, now=1080)["state"] == "stall")
m.progress("b.gguf", 0, 1000 * MB, now=1081)
m.progress("b.gguf", 0.2 * MB, 1000 * MB, now=1086)
check("медленно (<0,5 МБ/с) → «медленная связь»", m.snapshot(True, now=1086)["state"] == "slow", m.snapshot(True, now=1086))
check("не качаем (ставим пакеты) → «сейчас ничего не качаю», без файла", m.snapshot(False, now=1086)["state"] == "idle" and m.snapshot(False, now=1086)["cur"] is None)
m2 = G.Meter(now=0)
m2.progress("tag", 5 * MB, 10 * MB, now=1)
m2.progress("tag", 8 * MB, 10 * MB, now=2)
m2.progress("tag", 1 * MB, 40 * MB, now=3)  # Ollama: следующий слой того же тега
check("слои Ollama: новый слой не «отматывает» скачанное", m2.snapshot(True, now=3)["done"] == 9 * MB, m2.snapshot(True, now=3)["done"])

# ---------- 2. pip: ход скачивания из вывода и запасной путь для старого pip ----------
seen, nets, idles = [], [], []
I.HOOK.update(progress=lambda n, h, t, sp: seen.append((n, h, t)), net=lambda k, n: nets.append((k, n)), say=lambda *a: None, step=None, skip=None,
              idle=lambda: idles.append(len(seen)))
w = I.pip_watch()
for ln in ["Collecting torch", "Downloading torch-2.9.1+cu128-cp314-cp314-win_amd64.whl (2508.6 MB)", "Progress 0 of 2508600000",
           "Progress 1048576 of 2508600000", "WARNING: Retrying (Retry(total=9)) after connection broken by 'ReadTimeoutError(\"HTTPSConnectionPool\")'",
           "Downloading numpy-2.5.5-cp314-cp314-win_amd64.whl (15.7 MB)", "Progress 15700000 of 15700000"]:
    w(ln)
check("pip: имя пакета и размер из «Downloading»", seen[0][0] == "torch 2.9.1+cu128" and seen[1] == ("torch 2.9.1+cu128", 1048576, 2508600000), seen[:2])
check("pip: следующий пакет — своё имя", seen[-1][0] == "numpy 2.5.5" and seen[-1][1] == seen[-1][2], seen[-1])
check("pip: «Retrying … ReadTimeout» → событие обрыва", nets and nets[0][0] == "retry" and "pypi" in nets[0][1], nets)
check("pip: файл докачан → «сейчас не качаю» (распаковка torch не выглядит как обрыв)", idles == [len(seen)], (idles, len(seen)))

fake = os.path.join(T, "fakepy.py")
open(fake, "w").write("#!" + sys.executable + "\n" + textwrap.dedent('''
    import sys, time
    args = sys.argv[1:]
    if "raw" in args and "OLD" in args:
        print("ERROR: invalid choice: 'raw' (choose from 'on', 'off')"); sys.exit(2)
    print("Collecting pkg")
    print("Downloading pkg-1.0-py3-none-any.whl (2.0 MB)", flush=True)
    if "raw" in args:
        for i in range(5):
            sys.stdout.write(f"Progress {i * 500000} of 2000000\\r"); sys.stdout.flush(); time.sleep(0.05)
    print("Successfully installed pkg-1.0")
'''))
os.chmod(fake, 0o755)
seen.clear()
c, o = I.pip(fake, ["-q", "pkg"])  # вместо python — наш скрипт: «-m pip install …» он получит аргументами
check("pip: команда прошла, -q убран (вывод нужен для показа хода)", c == 0 and "-q" not in o, o[-300:])
check("pip: ход скачивания пришёл в окно по ходу дела (строки через \\r)", len(seen) >= 4 and seen[0][0] == "pkg 1.0", seen)
seen.clear()
c, o = I.pip(fake, ["OLD", "pkg"])
check("старый pip без «raw» → ставит без показа хода, не падает", c == 0 and "Successfully installed" in o and not seen, (c, o[-200:]))
c, o = I.run_stream([sys.executable, "-c", "import time; time.sleep(30)"], 1, lambda l: None)
check("run_stream: зависшая команда убивается по таймауту", c != 0)

# ---------- 3. проверка связи до старта ----------
BIG = os.urandom(1 << 20)


class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path.startswith("/big"):
            self.send_response(206)
            self.send_header("Content-Length", str(len(BIG) * 64))
            self.end_headers()
            try:
                for _ in range(64):
                    self.wfile.write(BIG)
            except OSError:
                pass
            return
        self.send_response(401 if self.path == "/v2/" else 200)  # реестр отвечает 401 без входа — это «связь есть»
        self.end_headers()
        self.wfile.write(b"x")


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{srv.server_address[1]}"
hosts = [("Hugging Face", "модели картинок и голоса", base + "/api"), ("Ollama", "языковые модели", base + "/v2/"), ("PyPI", "пакеты Python", "http://127.0.0.1:9/simple/")]
r = I.net_test(speed_url=base + "/big", seconds=1.0, hosts=hosts)
check("связь: отвечающие — с мс, 401 тоже «отвечает»", r["hosts"][0]["ms"] is not None and r["hosts"][1]["ms"] is not None, r["hosts"])
check("связь: недоступный — «не отвечает», ok=false", r["hosts"][2]["ms"] is None and r["ok"] is False, r)
check("связь: скорость измерена", r["mbs"] and r["mbs"] > 1, r["mbs"])
check("скорость: недоступный адрес → None, без исключения", I.speed_test("http://127.0.0.1:9/x", 0.5) is None)

# ---------- 4. незаконченная установка: новая версия установщика продолжает с того же места ----------
D = os.path.join(T, "D", "Tiberius")
os.makedirs(D)
plan = {"project": "tiberius", "dir": D, "models": ["m1", "m2"], "commercial_only": True, "hf": "https://huggingface.co", "name": "Tiberius",
        "admin": "Администратор", "support": "в поддержку", "lang": "ru", "updates": False, "report": False, "mode": "family",
        "port": 8095, "autostart": True, "need_gb": 60, "consent": {"at": "2026-12-07T21:00:00", "actions": ["x"]}}
json.dump(plan, open(os.path.join(D, "plan.json"), "w"))
log = ("2026-12-07 21:04:27 \n--- Код Tiberius\n2026-12-07 21:04:27     bot.py\n2026-12-07 21:12:59 \n--- Языковые модели\n"
       "2026-12-07 21:19:47 \n--- ComfyUI (рисование)\n2026-12-07 21:21:32     ставлю зависимости ComfyUI…\n")
open(os.path.join(D, "install.log"), "w", encoding="utf-8").write(log)
u = G.unfinished_info(D)
check("журнал без «Готово» → незаконченная, шаг — ComfyUI", u and u["step"] == "ComfyUI (рисование)" and u["models"] == 2 and u["dl_gb"] == 60, u)
check("в папке без plan.json — ничего", G.unfinished_info(T) is None)
check("старый установщик (без pending.json): папка не найдена, пока её не назвали", not any(x["dir"] == D for x in G.find_unfinished()))
G.pending_set(D, True)
check("pending.json: незаконченная находится", any(x["dir"] == D for x in G.find_unfinished()), G.find_unfinished())
got = {}
G.do_install = lambda o: got.update(o) or {"ok": True}
check("продолжить: запуск с теми же настройками", G.do_resume({"dir": D}) == {"ok": True} and got["models"] == ["m1", "m2"] and got["dir"] == D
      and got["mode"] == "family" and got["port"] == 8095 and got["consent"]["at"] == "2026-12-07T21:00:00" and not got["tg_on"] and got["hf_mirror"] == "", got)
check("мастер с нуля: папка по умолчанию — незаконченная, а не C:\\Tiberius", (lambda o: (G.find_unfinished()[0]["dir"]))({}) == D)
check("продолжить в чужой папке — понятный отказ", "нет незаконченной" in G.do_resume({"dir": T}).get("error", ""))
open(os.path.join(D, "install.log"), "a", encoding="utf-8").write("2026-12-07 23:40:00 \n=== Готово ===\n")
check("после «=== Готово» — больше не незаконченная", G.unfinished_info(D) is None)
open(os.path.join(D, "install.log"), "a", encoding="utf-8").write("2026-12-08 10:00:00 \n--- Код Tiberius\n")
check("новый запуск после «Готово» и обрыв — снова незаконченная", G.unfinished_info(D) is not None)
G.pending_set(D, False)
check("pending снят", not any(x["dir"] == D for x in G.find_unfinished()))
G.pending_set(D, True)
open(os.path.join(D, "install.log"), "w", encoding="utf-8").write(log)  # для окна — снова оборвалось на ComfyUI

# ---------- 5. окно: экран «продолжить», связь, ход скачивания ----------
SHOTS = os.environ.get("NET_SHOTS")
from playwright.sync_api import sync_playwright  # noqa: E402

env = dict(os.environ, PYTHONUNBUFFERED="1", TIBERIUS_NETTEST_SPEED=base + "/big",
           TIBERIUS_NETTEST_HOSTS=";".join("|".join(h) for h in hosts[:2] + [("PyPI", "пакеты Python", base + "/simple/"),
                                                                              ("PyTorch", "PyTorch для видеокарты", base + "/whl/"), ("GitHub", "ComfyUI и программы", base + "/")]))
p = subprocess.Popen([sys.executable, "install_gui.py", "--no-window"], cwd=ST, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
url = None
for _ in range(60):
    mm = re.search(r"http://127\.0\.0\.1:\d+/", p.stdout.readline() or "")
    if mm:
        url = mm.group(0)
        break
check("окно установщика запустилось", bool(url))
if url:
    errs = []
    with sync_playwright() as P:
        br = P.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
        pg = br.new_page(viewport={"width": 1240, "height": 860})
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.on("console", lambda m: m.type == "error" and errs.append("console: " + m.text))
        pg.goto(url)
        pg.wait_for_selector("h1", timeout=30000)
        pg.wait_for_timeout(800)
        t = pg.inner_text("#main")
        check("главная: «Установка не закончена» с папкой и шагом", "Установка не закончена" in t and D in t and "ComfyUI (рисование)" in t, t[:300])
        pg.wait_for_selector(".nchk", timeout=30000)
        t = pg.inner_text("#netchk")
        check("связь: все пять серверов ✓, скорость и время на скачивание", t.count("✓") == 5 and "МБ/с" in t and "Мбит/с" in t and "займёт" in t, t)
        check("кнопки «Продолжить установку» и «Не сейчас»", pg.locator("#resume").count() == 1 and pg.locator("#later").count() == 1)
        if SHOTS:
            pg.screenshot(path=os.path.join(SHOTS, "resume.png"))
        # ход скачивания — как он выглядит в окне установки
        fake_m = {"state": "ok", "note": "", "speed": 11.8, "avg": 9.6, "done": 18.4 * 1024 ** 3, "total": 46 * 1024 ** 3, "eta": 2900,
                  "spark": [8, 9, 10, 12, 11, 12, 13, 12, 11, 12, 10, 9, 11, 12, 12, 13, 12, 12, 11, 12, 12, 13, 12, 11, 12, 12, 11, 12, 12, 11.8],
                  "cur": {"name": "Qwen3.8-27B-GSQ-RCO-IQ3_XXS.gguf", "have": 6.1 * 1024 ** 3, "total": 11.2 * 1024 ** 3, "eta": 440}, "elapsed": 1500}
        pg.evaluate("installView()")
        pg.evaluate("m => { $('#sl').innerHTML = ['Код Tiberius','Ollama (языковые модели)','Языковые модели','ComfyUI (рисование)'].map((x,i)=>`<div class=\"si ${i<2?'ok':i==2?'run':''}\"><span class=\"d\">${i<2?'✓':''}</span>${x}</div>`).join(''); $('#pg').innerHTML = meterHtml(m); $('#dsum').textContent = dockLine(m); $('#log').textContent = '--- Языковые модели\\n    качаю gpt-oss:20b…'; }", fake_m)
        t = pg.inner_text("#pg")
        check("ход: связь, скорость в МБ/с и Мбит/с, среднее", "Связь в порядке" in t and "11,8 МБ/с" in t and "99 Мбит/с" in t and "в среднем 9,6 МБ/с" in t, t)
        check("ход: файл, проценты, сколько из скольких, сколько осталось", "Qwen3.8-27B" in t and "54%" in t and "6,1 ГБ из 11,2 ГБ" in t and "осталось ≈ 7 мин" in t, t)
        check("ход: всего скачано и до конца", "скачано 18,4 ГБ из ≈ 46 ГБ" in t and "до конца ≈ 48 мин" in t, t)
        check("ход: строка внизу окна", pg.inner_text("#dsum") == "Идёт установка · 18,4 ГБ из ≈ 46 ГБ · ≈ 48 мин", pg.inner_text("#dsum"))
        check("ход: график скорости — 30 столбиков", pg.locator(".spark rect").count() == 30)
        if SHOTS:
            pg.screenshot(path=os.path.join(SHOTS, "meter-ok.png"))
        fake_m.update(state="retry", note="pypi.org: связь оборвалась, повтор 1/2 через 20 с", speed=0, spark=[12] * 20 + [0] * 10)
        pg.evaluate("m => { $('#pg').innerHTML = meterHtml(m); }", fake_m)
        t = pg.inner_text("#pg")
        check("ход: обрыв — красным «Обрыв — повторяю сам» и что именно", "Обрыв — повторяю сам" in t and "повтор 1/2" in t and pg.locator(".net.bad").count() == 1, t)
        if SHOTS:
            pg.screenshot(path=os.path.join(SHOTS, "meter-retry.png"))
        fake_m.update(state="stall", note="45", cur=None)
        pg.evaluate("m => { $('#pg').innerHTML = meterHtml(m); }", fake_m)
        check("ход: нет данных — «Данные не идут · уже 45 с»", "Данные не идут" in pg.inner_text("#pg") and "уже 45 с" in pg.inner_text("#pg"))
        # английский: новые строки переведены
        pg.evaluate("localStorage.setItem('tib.lang','en')")
        pg.goto(url)
        pg.wait_for_selector(".nchk", timeout=30000)
        pg.wait_for_timeout(500)
        t = pg.inner_text("#main")
        check("английский: экран «продолжить» без кириллицы", not re.search(r"[А-Яа-яЁё]", t.replace(D, "")), re.findall(r"[^\n]*[А-Яа-яЁё][^\n]*", t)[:5])
        pg.evaluate("m => { installView(); $('#pg').innerHTML = meterHtml(m); }", dict(fake_m, state="ok", cur={"name": "a.gguf", "have": 1, "total": 2, "eta": 30}, note=""))
        pg.wait_for_timeout(300)
        t = pg.inner_text("#pg")
        check("английский: ход скачивания без кириллицы", not re.search(r"[А-Яа-яЁё]", t), t)
        pg.evaluate("localStorage.removeItem('tib.lang')")
        # «Не сейчас» → обычная главная
        pg.goto(url)
        pg.wait_for_selector("#later", timeout=30000)
        pg.click("#later")
        pg.wait_for_timeout(800)
        check("«Не сейчас» → обычный выбор, что делать", "Что делаем с этим компьютером?" in pg.inner_text("#main"), pg.inner_text("#main")[:200])
        br.close()
    check("в окне нет ошибок JS", not errs, errs)
p.kill()
srv.shutdown()
print("СВЯЗЬ И ХОД УСТАНОВКИ: провалов", len(PROB), PROB)
os._exit(1 if PROB else 0)
