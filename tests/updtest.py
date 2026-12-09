"""Обновления у автора — только по согласию: мастер, программа Tiberius, бот, .env установщика.
Сервер обновлений подменён локальным, который считает обращения: выключено — ни одного запроса."""
import http.server, json, os, re, shutil, socket, subprocess, sys, tempfile, threading, time, types, urllib.request, urllib.error
from playwright.sync_api import sync_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
ST = os.path.join(HERE, "..", "studio")
sys.path.insert(0, ST)
PROB = []


def check(name, cond, extra=""):
    print(("OK   " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
    if not cond:
        PROB.append(name)


# ---- сервер обновлений, который всё считает
HITS = []


class Upd(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        HITS.append(self.path)
        self.send_response(404)
        self.end_headers()


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Upd)
threading.Thread(target=srv.serve_forever, daemon=True).start()
UPD_URL = f"http://127.0.0.1:{srv.server_address[1]}/tiberius-updates/open"

# ---- 1. установщик: что пишет в .env
import install as I  # noqa: E402
I.remember = lambda d: None  # временные папки теста не попадают в список установок программы

for upd, rep, want in ((False, False, ("0", "0")), (True, False, ("1", "0")), (True, True, ("1", "1")), (False, True, ("0", "0"))):
    d = tempfile.mkdtemp()
    plan = {"name": "Тест", "support": "", "admin": "a", "port": 8095, "models": [], "skipped": {}, "nc": [], "verify": [],
            "updates": upd, "report": rep, "project": "t", "dir": d}
    try:
        I.write_project(plan, {"software": {}, "host": {}}, False)
    except Exception as e:  # дальше в write_project идут модели/ярлыки — нам нужен только .env
        pass
    env = dict(l.split("=", 1) for l in open(os.path.join(d, ".env"), encoding="utf-8").read().splitlines() if "=" in l) \
        if os.path.exists(os.path.join(d, ".env")) else {}
    check(f"установщик: обновления={upd}, отчёт={rep} → UPDATE_CHECK={want[0]}, FLEET_REPORT={want[1]}",
          (env.get("UPDATE_CHECK"), env.get("FLEET_REPORT")) == want, env)
    shutil.rmtree(d, ignore_errors=True)
ap_help = subprocess.run([sys.executable, os.path.join(ST, "install.py"), "--help"], capture_output=True, text=True).stdout
check("установщик: флаги --updates и --report есть, по умолчанию выключены", "--updates" in ap_help and "--report" in ap_help)
check("адрес для предупреждения", I.update_host("https://example.org/tiberius-updates/open") == "example.org")

# ---- 1б. выпуск с открытым кодом и tools/verify_release.py
import ed25519_min as E  # noqa: E402

R = tempfile.mkdtemp()
ROOT = os.path.join(HERE, "..")
SHA = "ab" * 20
repo_copy = os.path.join(R, "raw", "own", "repo", SHA)
shutil.copytree(ROOT, repo_copy, ignore=shutil.ignore_patterns(".git", "payload", "*.exe", "*.nupkg", "__pycache__", "docs", "knowledge"))
key = os.urandom(32)
pub = E.public_key(key).hex()
bp = os.path.join(repo_copy, "bot.py")
b = open(bp, encoding="utf-8").read()
open(bp, "w", encoding="utf-8").write(b.replace(b.split('UPDATE_PUBKEY = "')[1].split('"')[0], pub))
open(os.path.join(R, "k.key"), "w").write(key.hex())
out = os.path.join(R, "upd")
r = subprocess.run([sys.executable, os.path.join(repo_copy, "studio", "release.py"), "publish", "--out", out, "--key", os.path.join(R, "k.key"),
                    "--source", f"own/repo@{SHA}", "--notes", "проверка"], capture_output=True, text=True)
check("выпуск с --source собран", r.returncode == 0, (r.stdout + r.stderr)[-300:])
man = json.load(open(os.path.join(out, "manifest.json"), encoding="utf-8"))
check("в манифесте ссылка на коммит", man.get("source", {}).get("url") == f"https://github.com/own/repo/tree/{SHA}", man.get("source"))
fs = subprocess.Popen([sys.executable, "-m", "http.server", "0", "--bind", "127.0.0.1", "--directory", R], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
port = None
for _ in range(30):
    m = re.search(r"port (\d+)", fs.stdout.readline() or "")
    if m:
        port = m.group(1)
        break
VR = [sys.executable, os.path.join(ROOT, "tools", "verify_release.py"), "--url", f"http://127.0.0.1:{port}/upd", "--raw", f"http://127.0.0.1:{port}/raw", "--pubkey", pub]
r = subprocess.run(VR, capture_output=True, text=True)
check("verify_release: всё совпадает с «GitHub»", r.returncode == 0 and "НЕ СОВПАДАЕТ" not in r.stdout, r.stdout[-400:])
open(os.path.join(repo_copy, "app.py"), "a", encoding="utf-8").write("\n# подмена\n")
r = subprocess.run(VR, capture_output=True, text=True)
check("verify_release: файл на сервере не как в репо — ловит", r.returncode == 1 and "НЕ СОВПАДАЕТ   app.py" in r.stdout, r.stdout[-400:])
r = subprocess.run(VR[:-1] + ["00" * 32], capture_output=True, text=True)
check("verify_release: чужой ключ — подпись не сходится", r.returncode == 1 and "ПОДПИСЬ НЕ СХОДИТСЯ" in r.stdout, r.stdout[-200:])
fs.kill()
shutil.rmtree(R, ignore_errors=True)

# ---- 2. программа Tiberius (менеджер)
import manager as M  # noqa: E402

D = tempfile.mkdtemp()
shutil.copy2(os.path.join(HERE, "..", "bot.py"), D)
open(os.path.join(D, ".env"), "w").write(f"STUDIO=1\nUPDATE_URL={UPD_URL}\nUPDATE_CHECK=0\n")
HITS.clear()
st = M.code_status(D)
check("программа: выключено → code_status говорит «выключено»", st.get("off") is True and st.get("host"), st)
try:
    M.code_update(D)
    check("программа: выключено → обновить нельзя", False)
except RuntimeError as e:
    check("программа: выключено → обновить нельзя", "выключена" in str(e), e)
check("программа: выключено → ни одного запроса к серверу", not HITS, HITS)
M.upd_set(D, True)
check("программа: включение пишет UPDATE_CHECK=1", M.read_env(D).get("UPDATE_CHECK") == "1")
try:
    M.code_status(D)
except Exception:
    pass
check("программа: включено → идёт на сервер", any("manifest.json" in h for h in HITS), HITS)
M.upd_set(D, False)
check("программа: выключение пишет UPDATE_CHECK=0", M.read_env(D).get("UPDATE_CHECK") == "0")
open(os.path.join(D, ".env"), "w").write(f"STUDIO=1\nUPDATE_URL={UPD_URL}\n")
check("старые установки без ключа — как раньше, включено", M.upd_on(D))

# ---- 3. бот
T = tempfile.mkdtemp()
for f in ("bot.py", "app.py"):
    shutil.copy2(os.path.join(HERE, "..", f), T)
shutil.copy2(os.path.join(ST, "catalog.json"), T)
shutil.copytree(os.path.join(HERE, "..", "web"), os.path.join(T, "web"))
os.makedirs(os.path.join(T, "knowledge"))
open(os.path.join(T, ".env"), "w").write("TELEGRAM_TOKEN=123:TEST\nOLLAMA_URL=http://127.0.0.1:11499\nCOMFY_URL=http://127.0.0.1:8199\n"
                                         f"OLLAMA_MODEL=gemma4:12b\nSTUDIO=1\nBOT_NAME=Ассистент\nUPDATE_URL={UPD_URL}\nUPDATE_CHECK=0\n")
os.chdir(HERE)
sys.argv = ["x", T]
src = open(os.path.join(HERE, "harness.py"), encoding="utf-8").read().split('if __name__ == "__main__":')[0]
exec(src)
B.add_owner(OWNER)  # noqa: F821
HITS.clear()


def press(data):
    q = {"id": "q", "from": {"id": OWNER}, "data": data, "message": {"message_id": 5, "chat": {"id": OWNER, "type": "private"}, "text": "x"}}  # noqa: F821
    n = len(SENT)  # noqa: F821
    B.handle_button(q)
    time.sleep(0.3)
    return "\n".join(str(p.get("text", "")) for m, p in SENT[n:] if m in ("sendMessage", "editMessageText"))  # noqa: F821


check("бот: upd_on() выключен по .env", B.upd_on() is False)
t = press("supd:check")
check("бот: «Обновления» при выключенной проверке — предупреждение с адресом сервера", "выключена" in t and "127.0.0.1" in t and "IP-адрес" in t, t[:300])
check("бот: выключено → ни одного запроса", not HITS, HITS)
st_text = B.settings_view()[0]
check("бот: в настройках честный текст про сервер автора", "сервер" in st_text and "IP-адрес" in st_text, st_text[-400:])
kb = json.dumps(B.settings_view()[1], ensure_ascii=False)
check("бот: в настройках переключатель (сейчас выкл)", "Проверять обновления у автора: выкл" in kb and "supd:on" in kb, kb[:300])
t = press("supd:on")
check("бот: включил → UPDATE_CHECK=1 в .env", "UPDATE_CHECK=1" in open(os.path.join(T, ".env")).read())
check("бот: включил → проверил на сервере", any("manifest.json" in h for h in HITS), HITS)
t = press("supd:off")
check("бот: выключил → UPDATE_CHECK=0", "UPDATE_CHECK=0" in open(os.path.join(T, ".env")).read() and "выключена" in t, t)
check("бот: адрес отчёта для канала /open", B.FLEET_URL.endswith("/tiberius-fleet/report") and "/open" not in B.FLEET_URL, B.FLEET_URL)

# ---- 4. мастер и экран «Сервер» в программе
MG = os.environ.get("MG_DIR", "/tmp/mg/proj")
p = subprocess.Popen([sys.executable, "install_gui.py", "--no-window"], cwd=ST, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
url = None
for _ in range(50):
    m = re.search(r"http://127\.0\.0\.1:\d+/", p.stdout.readline() or "")
    if m:
        url = m.group(0)
        break
env_bak = open(os.path.join(MG, ".env"), encoding="utf-8").read() if os.path.exists(os.path.join(MG, ".env")) else None
try:
    with sync_playwright() as P:
        br = P.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
        pg = br.new_page(viewport={"width": 1240, "height": 1100})
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto(url); pg.wait_for_timeout(4000)
        managed = pg.evaluate("() => S.mode === 'manage'")  # установка из MG_DIR видна программе
        if env_bak is not None and not managed:
            print("--- экран «Сервер» пропущен: программа не видит установку", MG)
        if env_bak is not None and managed:
            M.set_env(MG, {"UPDATE_CHECK": "0"})
            pg.goto(url); pg.wait_for_timeout(4000)
            pg.locator("#steps > *", has_text="Сервер").first.click(); pg.wait_for_timeout(3000)
            check("«Сервер»: проверка выключена — так и написано", "выключена" in pg.inner_text("#upd"), pg.inner_text("#upd"))
            pg.click("#updon"); pg.wait_for_timeout(500)
            w = pg.inner_text("#updwarn")
            check("«Сервер»: перед включением — предупреждение про сервер автора и IP", "сервер" in w and "IP-адрес" in w, w)
            pg.screenshot(path="/tmp/shots/upd-server-warn.png")
            pg.click("#updno"); pg.wait_for_timeout(1500)
            check("«Сервер»: «Отмена» ничего не включила", M.read_env(MG).get("UPDATE_CHECK") == "0")
        # мастер: шаг «Проект»
        pg.goto(url); pg.wait_for_timeout(3000)
        pg.evaluate("() => newInstall ? newInstall() : null") if pg.evaluate("() => typeof newInstall === 'function'") else None
        more = pg.locator("[data-more]")
        if more.count():
            more.first.click(); pg.wait_for_timeout(800)
            pg.get_by_role("button", name=re.compile("Поставить Tiberius сюда")).first.click()
            pg.wait_for_timeout(8000)
        if pg.evaluate("() => !S.data"):  # чистая машина (сервер GitHub): установок нет — мастер запускаем сами
            pg.evaluate("() => startWizard()"); pg.wait_for_timeout(9000)
        pg.evaluate("() => go(2)"); pg.wait_for_timeout(1500)
        check("мастер: галочка «Проверять обновления у автора» есть и выключена",
              pg.locator("#updsw").count() == 1 and "on" not in pg.get_attribute("#updsw", "class"))
        txt = pg.inner_text("#updsw")
        check("мастер: честный текст — сервер автора, IP, по кнопке, документы не уходят",
              all(w in txt for w in ("сервер", "IP-адрес", "по кнопке", "не передаются")), txt)
        check("мастер: отчёт спрятан, пока обновления выключены", not pg.is_visible("#repsw"))
        pg.click("#updsw"); pg.wait_for_timeout(300)
        check("мастер: включил обновления → видна галочка отчёта, она выключена",
              pg.is_visible("#repsw") and "on" not in pg.get_attribute("#repsw", "class"))
        pg.locator("#updsw").scroll_into_view_if_needed()
        pg.screenshot(path="/tmp/shots/upd-wizard.png", full_page=True)
        cfg = pg.evaluate("() => ({u: S.cfg.updates, r: S.cfg.report})")
        check("мастер: в установку уйдёт updates=true, report=false", cfg == {"u": True, "r": False}, cfg)
        check("без JS-ошибок", not errs, errs[:3])
        br.close()
finally:
    p.kill()
    if env_bak is not None:
        open(os.path.join(MG, ".env"), "w", encoding="utf-8").write(env_bak)

_cv = re.search(r'^CODE_VERSION = "([\d.]+)"', open(os.path.join(ROOT, "bot.py"), encoding="utf-8").read(), re.M).group(1)
_nv = re.search(r'!define VERSION "([\d.]+)"', open(os.path.join(ROOT, "studio", "setup", "tiberius-studio.nsi"), encoding="utf-8").read()).group(1)
check("версия установщика (.nsi) = CODE_VERSION — иначе Tiberius-Setup-<старая>.exe", _cv == _nv, f"{_nv} != {_cv}")
# 09.12: подписанный выпуск обновлял bot.py, а свои модули бота (stats.py) — нет: у автора «Приборы» в программе были пустые
import re as _re, importlib as _il
_rel = _il.import_module("release")
_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_src = open(os.path.join(_root, "bot.py"), encoding="utf-8").read() + open(os.path.join(_root, "app.py"), encoding="utf-8").read()
_own = [f[:-3] for f in os.listdir(_root) if f.endswith(".py") and f not in ("bot.py", "test_bench.py")]
_used = sorted(m for m in _own if _re.search(r"(?m)^\s*(import|from)\s+" + m + r"\b|import " + m + " as", _src))
_miss = [m + ".py" for m in _used if m + ".py" not in _rel.FILES]
check("свои модули бота входят в выпуск: " + ", ".join(_used), not _miss, "нет в FILES: " + ", ".join(_miss))
_code = _re.search(r"CODE_FILES = \(([^)]*)\)", open(os.path.join(_root, "bot.py"), encoding="utf-8").read(), _re.S).group(1)
_py = [x for x in _re.findall(r'"([^"]+\.pyw?)"', _code)]
_miss2 = [x for x in _py if x not in _rel.FILES]
check("всё .py из «Обновиться с GitHub» есть и в подписанном выпуске", not _miss2, ", ".join(_miss2))

print("ОБНОВЛЕНИЯ ПО СОГЛАСИЮ: провалов", len(PROB), PROB)
os._exit(1 if PROB else 0)
