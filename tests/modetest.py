"""Режимы мастера установки: «Для дома и семьи» / «Я энтузиаст» (TIBERIUS_MODE). Без интернета и без ноута."""
import io, json, os, re, subprocess, sys, tempfile, contextlib, types
from playwright.sync_api import sync_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
ST = os.path.join(HERE, "..", "studio")
sys.path.insert(0, ST)
os.environ.setdefault("TIBERIUS_UPDATE_URL", "http://127.0.0.1:9/none")
PROB = []


def check(name, cond, extra=""):
    print(("OK   " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
    if not cond:
        PROB.append(name)


# разведка «с другой машины»: ни сети, ни видеокарты на коробке не нужно
FAKE = {"when": "2026-12-06T05:00:00", "host": "test-pc", "os": {"name": "linux", "release": "6", "version": "1", "arch": "x86_64"},
        "cpu": "test", "cores": 8, "ram_gb": 32,
        "gpus": [{"vendor": "nvidia", "name": "RTX Test", "vram_gb": 12.0, "driver": "1", "compute": 12.0, "blackwell": True}],
        "disks": [{"path": "/tmp", "free_gb": 500, "total_gb": 900, "target": True}],
        "software": {"python": "3", "git": None, "ffmpeg": None, "ollama": None, "ollama_running": False, "ollama_models": [], "comfyui_dir": None, "comfyui_running": False},
        "ports_busy": {}, "net": {"huggingface": True, "ollama": True, "github": True, "pytorch": True}}

# ---------- 1. install.py: --mode, .env, повторная установка ----------
import install as I  # noqa: E402

check("MODES: два режима", I.MODES == ("family", "enthusiast"), I.MODES)
check("norm_mode: пусто → None", I.norm_mode(None) is None and I.norm_mode("") is None and I.norm_mode("  ") is None)
check("norm_mode: регистр и пробелы", I.norm_mode(" Family ") == "family" and I.norm_mode("enthusiast") == "enthusiast")
try:
    I.norm_mode("admin")
    check("norm_mode: чужое слово отвергнуто", False)
except ValueError:
    check("norm_mode: чужое слово отвергнуто", True)

T = tempfile.mkdtemp(prefix="modetest-")
pj = os.path.join(T, "probe.json")
json.dump(FAKE, open(pj, "w"))


def cli(sub, *extra):
    d = os.path.join(T, sub)
    r = subprocess.run([sys.executable, os.path.join(ST, "install.py"), "install", "--from-probe", pj, "--dry-run", "--yes", "--no-net-check",
                        "--dir", d, "--project", "t", *extra], capture_output=True, text=True, timeout=180, env=dict(os.environ, HOME=T, APPDATA=T, PYTHONIOENCODING="utf-8"))
    return r.returncode, r.stdout + r.stderr


rc, out = cli("fam", "--mode", "family")
check("install --dry-run --mode family: печатает TIBERIUS_MODE=family", rc == 0 and "TIBERIUS_MODE=family" in out, out[-400:])
rc, out = cli("ent", "--mode", "enthusiast")
check("install --dry-run --mode enthusiast: печатает TIBERIUS_MODE=enthusiast", rc == 0 and "TIBERIUS_MODE=enthusiast" in out, out[-400:])
rc, out = cli("none")
check("install --dry-run без --mode: строки TIBERIUS_MODE нет, всё как раньше", rc == 0 and "TIBERIUS_MODE" not in out and "STUDIO=1" in out, out[-400:])
rc, out = cli("bad", "--mode", "boss")
check("--mode с чужим словом: argparse отказывает", rc != 0 and "TIBERIUS_MODE" not in out, out[-200:])
check("пробный прогон ничего не записал в .env", not os.path.exists(os.path.join(T, "fam", ".env")))

I.remember = lambda d: None  # список установок на этом компьютере не трогаем
I.OS = "linux"


def args_for(d, mode=None, **kw):
    return types.SimpleNamespace(dir=d, project="t", all=False, only=None, skip=None, hf_mirror=None, name="Тест", admin="Админ", support="x", lang="ru",
                                 updates=False, report=False, tg_token=None, tg_name=None, tg_proxy=None, mode=mode, **kw)


def env_of(d):
    return I.existing_env(d)


def write(d, mode, **plan_extra):
    a = args_for(d, mode)
    plan = I.make_plan(FAKE, a)
    plan.update(plan_extra)
    with contextlib.redirect_stdout(io.StringIO()):
        I.write_project(plan, FAKE, False)


d1 = os.path.join(T, "w1")
os.makedirs(d1)
write(d1, "family")
e = env_of(d1)
check("write_project: TIBERIUS_MODE=family в .env", e.get("TIBERIUS_MODE") == "family", e)
check("write_project: остальные настройки на месте", e.get("STUDIO") == "1" and e.get("BOT_NAME") == "Тест", e)
with open(os.path.join(d1, ".env"), "a", encoding="utf-8") as f:
    f.write("TELEGRAM_TOKEN=123:секрет-тест\nMY_OWN=1\n")
write(d1, None)
e = env_of(d1)
check("повторная установка без выбора режима: режим не меняется", e.get("TIBERIUS_MODE") == "family", e)
check("повторная установка: чужие строки и токен целы", e.get("MY_OWN") == "1" and e.get("TELEGRAM_TOKEN") == "123:секрет-тест", e)
write(d1, "enthusiast")
check("явный выбор другого режима: меняется", env_of(d1).get("TIBERIUS_MODE") == "enthusiast", env_of(d1))
d2 = os.path.join(T, "w2")
os.makedirs(d2)
write(d2, None)
check("первая установка без режима: строки TIBERIUS_MODE нет", "TIBERIUS_MODE" not in env_of(d2), env_of(d2))
check("project.json и plan: режим не ломает запись", os.path.exists(os.path.join(d1, "project.json")) and I.public_plan(I.make_plan(FAKE, args_for(d1, "family")))["mode"] == "family")

# ---------- 2. install_gui.py: проверка ввода ----------
import install_gui as G  # noqa: E402

known = I.load_catalog()[0]["id"]
base = {"dir": os.path.join(T, "g"), "models": [known], "project": "t"}
o = dict(base, mode="family")
check("check_input: family пропускает", G.check_input(o) is None and o["mode"] == "family")
o = dict(base, mode="enthusiast")
check("check_input: enthusiast пропускает", G.check_input(o) is None and o["mode"] == "enthusiast")
o = dict(base)
check("check_input: без режима — как раньше, mode=None", G.check_input(o) is None and o["mode"] is None)
o = dict(base, mode="boss")
msg = G.check_input(o)
check("check_input: неизвестный режим → понятная ошибка", isinstance(msg, str) and "режим" in msg, msg)
o = dict(base, mode="family", tg_on=True, tg_token="")
msg = G.check_input(o)
check("check_input: Telegram без токена — текст ошибки, не исключение", isinstance(msg, str) and "токен" in msg, msg)
check("args_ns: режим доходит до установщика, чужой отбрасывается", G.args_ns({"mode": "family"}).mode == "family" and G.args_ns({"mode": "boss"}).mode is None and G.args_ns({}).mode is None)

# ---------- 3. окно мастера ----------
SHOTS = os.environ.get("MODE_SHOTS")  # папка для скриншотов (по умолчанию не снимаем)
p = subprocess.Popen([sys.executable, "install_gui.py", "--no-window"], cwd=ST, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                     env=dict(os.environ, HOME=T, APPDATA=T, PYTHONUNBUFFERED="1"))
url = None
for _ in range(50):
    line = p.stdout.readline()
    m = re.search(r"http://127\.0\.0\.1:\d+/", line or "")
    if m:
        url = m.group(0)
        break
check("окно мастера запустилось", bool(url))
if url:
    errs = []
    with sync_playwright() as P:
        br = P.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
        pg = br.new_page(viewport={"width": 1240, "height": 820})
        pg.on("pageerror", lambda e: errs.append(str(e) + " @ " + str(getattr(e, "stack", ""))[:300]))
        pg.on("console", lambda m: m.type == "error" and errs.append("console: " + m.text))

        def shot(name):
            if SHOTS:
                pg.screenshot(path=os.path.join(SHOTS, f"installer-mode-{name}.png"))

        def steps():
            return [re.sub(r"^\S+\s*", "", t).strip() for t in pg.locator("#steps button[data-i]").all_inner_texts()]

        def wizard():
            pg.goto(url)
            pg.wait_for_timeout(1500)
            pg.evaluate("startWizard()")
            pg.wait_for_selector("#who .preset", timeout=120000)

        wizard()
        t = pg.inner_text("#main")
        check("первый экран: вопрос и две карточки", "Как будете пользоваться?" in t and pg.locator("#who .preset").count() == 2 and "Для дома и семьи" in t and "Я энтузиаст" in t, t[:200])
        check("первый экран: пока ничего не выбрано — «Дальше» закрыта", pg.locator("#next").is_disabled())
        check("первый экран: нет списка шагов", not steps(), steps())
        shot("1-who")

        pg.locator('#who .preset[data-k="family"]').click()
        check("выбор карточки включает «Дальше»", not pg.locator("#next").is_disabled())
        shot("2-who-family-picked")
        pg.locator("#next").click()
        pg.wait_for_selector("h1")
        st = steps()
        check("дом: в списке три шага без «Модели»", len(st) == 3 and not any("Модели" in x for x in st) and "Машина" in st[0] and "Проект" in st[1], st)
        shot("3-family-machine")
        hf = pg.evaluate("S.data.probe.net.huggingface")
        pg.locator("#next").click()
        pg.wait_for_selector("#f_name")
        check("дом: «Дальше» с машины ведёт сразу на «Проект»", "Проект" in pg.inner_text("#main h1"), pg.inner_text("#main h1"))
        check("дом: видно, какой набор ставится", "готовый набор" in pg.inner_text("#main"))
        adv = pg.locator("details.adv")
        check("дом: «Для специалиста» скрыт (если Hugging Face открывается)", (not adv.is_visible()) if hf else adv.is_visible(), f"hf={hf}")
        check("Telegram включён по умолчанию", pg.evaluate("S.cfg.tg_on") is True and pg.locator("#tgsw.on").count() == 1)
        check("в блоке Telegram есть «Пропустить»", pg.locator("#tgskip").is_visible())
        shot("4-family-project")
        pg.locator("#next").click()
        pg.wait_for_selector("#tggate")
        check("Telegram без токена: спрашивает «Продолжить без Telegram?»", "Продолжить без Telegram?" in pg.inner_text("#tggate"))
        shot("5-no-telegram-question")
        pg.locator("#tgtoken").click()
        check("«Ввести токен» возвращает к полю", pg.locator("#tggate").count() == 0 and pg.evaluate("S.cfg.tg_on") is True)
        pg.locator("#next").click()
        pg.wait_for_selector("#tggate")
        pg.locator("#tgnone").click()
        pg.wait_for_selector("#agree", timeout=15000)
        check("«Продолжить без Telegram» выключает Telegram и идёт к разрешению", pg.evaluate("S.cfg.tg_on") is False and "Разрешение" in pg.inner_text("#main h1"))
        check("в wizard уходит выбранный режим", pg.evaluate("S.who") == "family")

        wizard()
        pg.locator('#who .preset[data-k="enthusiast"]').click()
        pg.locator("#next").click()
        pg.wait_for_selector("h1")
        st = steps()
        check("энтузиаст: в списке четыре шага", len(st) == 4 and "Модели" in st[1], st)
        shot("6-enthusiast-machine")
        pg.locator("#next").click()
        pg.wait_for_selector("h1")
        check("энтузиаст: «Дальше» ведёт на «Модели»", "Что поставить" in pg.inner_text("#main h1") or "Все модели" in pg.inner_text("#main h1"), pg.inner_text("#main h1"))
        if pg.locator("#next").is_disabled():  # машина без видеокарты (сервер GitHub): мастер ничего не отметил сам — отметим одну модель
            pg.evaluate("() => { S.expert = true; const m = S.data.catalog.find(x => x.kind !== 'part'); S.sel.add(m.id); models(); }"); pg.wait_for_timeout(500)
        pg.locator("#next").click()
        pg.wait_for_selector("#f_name")
        check("энтузиаст: «Для специалиста» раскрыт", pg.evaluate("document.querySelector('details.adv').open") is True and pg.locator("details.adv").is_visible())
        shot("7-enthusiast-project")
        pg.locator("#steps [data-who]").click()
        pg.wait_for_selector("#who .preset")
        check("из шагов можно вернуться к выбору режима, прежний выбор виден", pg.locator("#who .preset.on").get_attribute("data-k") == "enthusiast")
        # ---------- GB-24: машина без видеокарты, режим «Я энтузиаст» — честная строка у серой «Дальше» ----------
        NG = "Видеокарты нет — Тиберий будет очень медленным. Выберите модели вручную или режим «Для дома»"

        def models_step(case, who):
            c = json.loads(json.dumps(FAKE))
            c.update(case)
            wizard()
            pg.evaluate("""c => { Object.assign(S.data, c); S.sel = new Set(S.data.plan.models.filter(id => by(id).kind !== 'part')); S.disks = S.data.probe.disks; S.expert = false; whoView(); }""", c)
            pg.locator(f'#who .preset[data-k="{who}"]').click()
            pg.locator("#next").click()  # → «Машина»
            pg.wait_for_selector("h1")
            if who == "enthusiast":
                pg.locator("#next").click()
                pg.wait_for_selector("h1")
            pg.wait_for_timeout(600)

        def hint_shown():
            return pg.locator("#nogpuHint").count() == 1 and pg.locator("#nogpuHint").is_visible() and pg.inner_text("#nogpuHint").strip() == NG

        def gpu_case(gpus, ram):
            pr = json.loads(json.dumps(FAKE))
            pr["gpus"], pr["ram_gb"] = gpus, ram
            vram, gpu = I.gpu_budget(pr)
            cat = I.load_catalog()
            return {"probe": pr, "fit": {m["id"]: I.fits(m, pr, vram, gpu) for m in cat}, "warn": {m["id"]: I.warns(m, pr, vram) for m in cat},
                    "plan": I.make_plan(pr, args_for("/tmp/x"))}

        models_step(gpu_case([], 8), "enthusiast")
        check("GB-24 энтузиаст, без видеокарты, 8 ГБ ОЗУ: ничего не отмечено само", pg.evaluate("[...S.sel].length") == 0)
        check("GB-24 энтузиаст, без видеокарты: «Дальше» серая", pg.locator("#next").is_disabled())
        check("GB-24 энтузиаст, без видеокарты: строка-объяснение у «Дальше»", hint_shown(), pg.inner_text("#dock"))
        shot("8-nogpu-enthusiast-simple")
        pg.locator("#expert").click()
        pg.wait_for_timeout(600)
        check("GB-24 энтузиаст, без видеокарты, полный список: строка тоже есть, ничего не отмечено",
              hint_shown() and pg.evaluate("[...S.sel].length") == 0 and pg.locator("#next").is_disabled())
        shot("9-nogpu-enthusiast-expert")
        # человек сам отметил модель из «Ещё N — не потянет» — строка остаётся (видеокарты всё равно нет), «Дальше» открывается
        pg.evaluate("() => { const m = S.data.catalog.find(x => x.kind !== 'part'); S.sel.add(m.id); models(); }")
        pg.wait_for_timeout(400)
        check("GB-24 отметил сам: «Дальше» открыта, строка на месте", not pg.locator("#next").is_disabled() and hint_shown())

        models_step(gpu_case([], 32), "enthusiast")
        check("GB-24 энтузиаст, без видеокарты, 32 ГБ ОЗУ: строка есть", hint_shown())

        models_step(gpu_case(FAKE["gpus"], 32), "enthusiast")
        check("GB-24 энтузиаст, с видеокартой: строки нет", pg.locator("#nogpuHint").count() == 0)
        check("GB-24 энтузиаст, с видеокартой: набор отмечен, «Дальше» открыта", pg.evaluate("[...S.sel].length") > 0 and not pg.locator("#next").is_disabled())
        shot("10-gpu-enthusiast")

        models_step(gpu_case([], 8), "family")
        check("GB-24 дом, без видеокарты: на шаге «Машина» строки нет (она только на шаге «Модели»)", pg.locator("#nogpuHint").count() == 0)

        check("без JS-ошибок", not errs, errs[:5])
        br.close()
    p.kill()
print("РЕЖИМЫ: провалов", len(PROB), PROB)
