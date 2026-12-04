"""Программа Tiberius: все экраны и маршруты, JS-ошибки, защита от чужих страниц."""
import json, os, re, subprocess, sys, time, urllib.request, urllib.error
from playwright.sync_api import sync_playwright

ST = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "studio")
p = subprocess.Popen([sys.executable, "install_gui.py", "--no-window"], cwd=ST, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
url = None
for _ in range(50):
    line = p.stdout.readline()
    m = re.search(r"http://127\.0\.0\.1:\d+/", line or "")
    if m:
        url = m.group(0)
        break
PROB = []


def check(name, cond, extra=""):
    print(("OK   " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
    if not cond:
        PROB.append(name)


def post(name, body, hdr=None):
    r = urllib.request.Request(url + "api/" + name, data=json.dumps(body).encode(),
                               headers={"Content-Type": "application/json", **({"X-Tiberius": "1"} if hdr is None else hdr)})
    try:
        with urllib.request.urlopen(r, timeout=120) as f:
            return f.status, json.loads(f.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


D = os.environ.get("MG_DIR", "/tmp/mg/proj")  # тестовая установка, записанная в installs.json
s, j = post("home", {}, hdr={"Content-Type": "text/plain"})
check("POST без X-Tiberius отвергнут", s == 403, s)
s, j = post("add_user", {"dir": D, "name": "Хакер", "perms": ["chat"], "owner": True}, hdr={})
check("чужая страница не заводит админа", s == 403, s)
r = urllib.request.Request(url + "api/state", headers={"Host": "evil.example"})
try:
    urllib.request.urlopen(r, timeout=10)
    check("DNS rebinding (чужой Host) отвергнут", False)
except urllib.error.HTTPError as e:
    check("DNS rebinding (чужой Host) отвергнут", e.code == 403, e.code)
for name, body in (("home", {}), ("code_status", {"dir": D}), ("models_status", {"dir": D}), ("users", {"dir": D}), ("svc", {"dir": D, "action": "status"}),
                   ("lan", {"dir": D}), ("remote", {"dir": D}), ("scan", {}), ("find", {}), ("probe", {}), ("disk", {"dir": D}), ("tg", {"token": "123:bad"}),
                   ("remote_connect", {"url": "не адрес"}), ("client", {"url": "javascript:alert(1)"}), ("adopt", {"dir": "/nonexistent"}),
                   ("svc", {"dir": "/nonexistent", "action": "status"}), ("add_user", {"dir": D, "name": "", "perms": []}), ("forget", {"dir": "/nonexistent"})):
    t0 = time.time()
    s, j = post(name, body)
    if name == "code_status" and "нет связи с сервером обновлений" in str(j):
        print(f"SKIP {name}: нет связи с сервером обновлений (в песочнице так и есть)")
        continue
    bad_input = name in ("remote_connect", "client", "adopt", "add_user", "forget", "tg") or "nonexistent" in json.dumps(body)
    check(f"{name} {json.dumps(body, ensure_ascii=False)[:50]} → {s} {time.time() - t0:.1f}с",
          s == 200 or (bad_input and s in (200, 400, 500) and j.get("error") and "Traceback" not in j.get("error", "")), str(j)[:160])
# стук из приложения виден на «Доступ» и решается кнопкой
KP, UP = os.path.join(D, "knocks.json"), os.path.join(D, "users.json")
json.dump({"r1": {"uid": 10 ** 12 + 777, "name": "Тестовый стук", "t": time.time(), "h": "x", "state": "pending"}}, open(KP, "w", encoding="utf-8"), ensure_ascii=False)
bu_before = open(UP).read() if os.path.exists(UP) else None
with sync_playwright() as P:
    br = P.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
    pg = br.new_page(viewport={"width": 1240, "height": 900})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.on("console", lambda m: m.type == "error" and errs.append("console: " + m.text))
    pg.on("response", lambda r: r.status >= 500 and "code_status" not in r.url and errs.append(f"{r.status} {r.url}"))
    pg.goto(url)
    pg.wait_for_timeout(4000)
    pg.screenshot(path="/tmp/shots/m0.png")
    items = pg.locator("#steps > *").all_inner_texts()
    print("меню:", items)
    for i, label in enumerate(items):
        try:
            pg.locator("#steps > *").nth(i).click()
            pg.wait_for_timeout(3500)
            pg.screenshot(path=f"/tmp/shots/m{i + 1}.png", full_page=True)
            body = pg.inner_text("main") if pg.locator("main").count() else pg.inner_text("body")
            check(f"экран «{label.strip()[:20]}» открылся", len(body) > 20 and "undefined" not in body and "[object" not in body,
                  body[:200])
        except Exception as e:
            check(f"экран «{label.strip()[:20]}»", False, str(e)[:200])
    pg.goto(url); pg.wait_for_timeout(2500)
    pg.locator("#steps > *", has_text="Доступ").first.click(); pg.wait_for_timeout(3000)
    check("«Доступ»: виден стук", "Тестовый стук" in pg.inner_text("main"))
    pg.screenshot(path="/tmp/shots/m-knock.png")
    try:
        pg.locator("[data-ok]").first.click(); pg.wait_for_timeout(1500)
        bu = json.load(open(UP, encoding="utf-8"))
        check("«Пустить» записал права", str(10 ** 12 + 777) in bu, bu)
        check("после «Пустить» стук пропал", "Тестовый стук" not in pg.inner_text("#a_knock"))
    except Exception as e:
        check("«Пустить» нажимается", False, str(e)[:150])
    try:  # QR для входа с телефона
        pg.locator("[data-qr]").first.click(); pg.wait_for_timeout(3000)
        check("QR: код нарисован", pg.locator(".qrimg svg").count() == 1, pg.inner_text(".qrcard"))
        check("QR: два адреса (интернет и сеть студии)", pg.locator(".qrwhere [data-u]").count() == 2)
        pg.screenshot(path="/tmp/shots/m-qr.png")
        pg.click("#qr_close")
    except Exception as e:
        check("QR открывается", False, str(e)[:150])
    if bu_before is None:
        os.remove(UP)
    else:
        open(UP, "w").write(bu_before)
    os.remove(KP)
    # «Ещё…» и его пункты
    more = pg.locator("[data-more]")
    if more.count():
        more.first.click()
        pg.wait_for_timeout(1500)
        btns = [b for b in pg.locator("main button").all_inner_texts() if b.strip()]
        print("Ещё…:", btns)
        for b in btns:
            if any(w in b for w in ("Убрать", "Удалить")):
                continue
            pg.goto(url); pg.wait_for_timeout(2500)
            pg.locator("[data-more]").first.click()
            pg.wait_for_timeout(800)
            try:
                pg.get_by_role("button", name=b).first.click()
                pg.wait_for_timeout(3000)
                t = pg.inner_text("body")
                back = [x for x in pg.locator("button, a, #steps > *").all_inner_texts() if any(w in x for w in ("Назад", "Отмена", "Вернуться", "Ещё"))]
                check(f"   из «{b[:20]}» можно вернуться", bool(back), "нет кнопки назад")
                pg.screenshot(path=f"/tmp/shots/more-{b[:6]}.png")
                check(f"«Ещё… → {b[:30]}»", "undefined" not in t and "[object" not in t, t[:150])
            except Exception as e:
                check(f"«Ещё… → {b[:30]}»", False, str(e)[:150])
    errs = [e for e in errs if "500 (Internal Server Error)" not in e]  # 500 по сети — ловим выше по адресам
    check("без JS-ошибок и 500", not errs, errs[:5])
    br.close()
p.kill()
print("ПРОВАЛОВ:", len(PROB), PROB)
