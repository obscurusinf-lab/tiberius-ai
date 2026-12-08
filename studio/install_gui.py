#!/usr/bin/env python3
"""Менеджер «Tiberius»: установка, обновления кода и моделей, люди, подключение других компьютеров.

Запуск: «Установщик.bat» (Windows) или `python3 install_gui.py` (Linux/Mac).
Поднимает страницу на 127.0.0.1 и открывает её отдельным окном (Edge/Chrome в режиме приложения, без адресной строки).
Вся работа — функции install.py; окно только показывает и собирает настройки.
Закрыл окно — установщик сам завершится через полминуты (если не идёт установка).
"""
import collections, json, os, re, socket, subprocess, sys, threading, time, types, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import install as I  # noqa: E402
import manager as M  # noqa: E402

PAGE = os.path.join(I.HERE, "gui.html")
STATE = {"running": False, "done": False, "error": None, "steps": [], "log": [], "progress": None,
         "result": {}, "dry": False, "ping": time.time()}
LOCK = threading.Lock()
CACHE = {}


class Meter:
    """ход скачивания для окна: сколько скачано всего, скорость сейчас и в среднем, сколько осталось, состояние связи.
    Источники — progress (файл, сколько, из скольких), skip (уже было скачано раньше), net (обрыв и повтор)."""
    STALL = 20   # с без новых байт при идущем скачивании — «данные не идут»
    SLOW = 0.5   # МБ/с — «медленно»

    def __init__(self, total_bytes=0, now=None):
        self.t0 = now or time.time()
        self.total = int(total_bytes or 0)
        self.items = {}        # (имя, размер) → скачано; у Ollama слои с разными размерами — отдельные ключи
        self.prefill = 0       # байты, которые уже лежали на диске, когда файл начал докачиваться
        self.skipped = 0       # файлы, целиком скачанные в прошлый раз
        self.samples = collections.deque(maxlen=600)  # (время, байт за этот запуск)
        self.last_flow = None  # когда последний раз пришли новые байты
        self.retry = None      # (время, что случилось)
        self.cur = None

    def flow(self):
        return sum(self.items.values()) - self.prefill

    def progress(self, name, have, total, now=None):
        now = now or time.time()
        k = (name, int(total or 0))
        if k not in self.items:
            self.prefill += int(have)  # докачка: то, что уже было на диске, — не скорость этого запуска
            self.items[k] = int(have)
        before = self.flow()
        self.items[k] = max(self.items[k], int(have))
        f = self.flow()
        if f > before or self.last_flow is None:
            self.last_flow = now
        self.cur = {"name": name, "have": int(have), "total": int(total or 0)}
        if not self.samples or now - self.samples[-1][0] >= 0.5:
            self.samples.append((now, f))

    def skip(self, nbytes):
        self.skipped += int(nbytes)

    def net(self, kind, note, now=None):
        if kind == "retry":
            self.retry = (now or time.time(), note)

    def speed(self, now, window):
        """МБ/с за последние window секунд (по замерам; если байты давно не шли — 0)"""
        if not self.samples:
            return 0.0
        f = self.flow()
        old = next(((t, b) for t, b in self.samples if t >= now - window), self.samples[-1])
        if self.last_flow is not None and now - self.last_flow > window:
            return 0.0
        dt = max(1.0, now - old[0])
        return max(0.0, (f - old[1]) / dt / 1024 ** 2)

    def spark(self, now, n=30, step=2.0):
        """скорость по отрезкам за последние n*step секунд — для графика"""
        out = []
        pts = list(self.samples)
        for i in range(n):
            a, b = now - (n - i) * step, now - (n - i - 1) * step

            def at(t):
                v = 0
                for tt, bb in pts:
                    if tt > t:
                        break
                    v = bb
                return v
            out.append(round(max(0, at(b) - at(a)) / step / 1024 ** 2, 2) if pts and pts[0][0] <= b else 0)
        return out

    def snapshot(self, active, now=None):
        """active — идёт ли сейчас скачивание (в окне показан файл с полосой)"""
        now = now or time.time()
        done = sum(self.items.values()) + self.skipped
        total = max(self.total, done)
        sp, sp60 = self.speed(now, 5), self.speed(now, 60)
        avg = self.flow() / max(1.0, (self.last_flow or now) - self.t0) / 1024 ** 2 if self.flow() > 0 else 0
        rate = sp60 or avg
        st, note = "idle", ""
        if self.retry and now - self.retry[0] < 30:
            st, note = "retry", self.retry[1]
        elif active and self.last_flow is not None and now - self.last_flow > self.STALL:
            st, note = "stall", str(int(now - self.last_flow))
        elif active and self.last_flow is None and now - self.t0 > self.STALL:
            st, note = "stall", str(int(now - self.t0))
        elif active and sp < self.SLOW:
            st = "slow"
        elif active:
            st = "ok"
        cur = dict(self.cur) if active and self.cur else None
        if cur:
            left = max(0, cur["total"] - cur["have"])
            cur["eta"] = left / (sp * 1024 ** 2) if sp > 0.01 and cur["total"] else None
        return {"state": st, "note": note, "speed": round(sp, 2), "avg": round(avg, 2), "done": done, "total": total,
                "eta": (total - done) / (rate * 1024 ** 2) if rate > 0.01 and self.total else None,
                "spark": self.spark(now), "cur": cur, "elapsed": int(now - self.t0)}


METER = [Meter()]


def args_ns(o):
    return types.SimpleNamespace(
        dir=os.path.abspath(os.path.expanduser(o.get("dir") or default_dir())), project=o.get("project") or "studio",
        all=bool(o.get("all")), only=o.get("only") or None, skip=o.get("skip") or None,
        hf_mirror=o.get("hf_mirror") or None, name=o.get("name") or "Tiberius",
        admin=o.get("admin") or ("Administrator" if o.get("lang") == "en" else "Администратор"),
        support=o.get("support") or ("support" if o.get("lang") == "en" else "в поддержку"), lang="en" if o.get("lang") == "en" else "ru", dry_run=bool(o.get("dry", False)),
        tg_token=(o.get("tg_token") or "").strip() if o.get("tg_on") else None, tg_name=o.get("tg_name") or None, tg_proxy=o.get("tg_proxy") or None,
        updates=bool(o.get("updates")), report=bool(o.get("updates") and o.get("report")), mode=o.get("mode") if o.get("mode") in I.MODES else None)


def default_dir():
    return {"windows": r"C:\Tiberius", "mac": os.path.expanduser("~/Tiberius")}.get(I.OS, os.path.expanduser("~/tiberius"))


def free_port(start):
    for port in range(start, start + 20):
        if not I.port_busy(port):
            return port
    return start


# ---------------------------------------------------------------- действия
def do_probe(o):
    if not o.get("dir"):  # незаконченная установка — новая ставится туда же, а не в папку по умолчанию на другом диске
        u = find_unfinished()
        if u:
            o = dict(o, dir=u[0]["dir"])
    a = args_ns(o)
    p = I.probe(a)
    CACHE["probe"] = p
    cat = I.load_catalog()
    vram, gpu = I.gpu_budget(p)
    fit = {m["id"]: I.fits(m, p, vram, gpu) for m in cat}
    plan = I.make_plan(p, a)
    mdir = I.comfy_models_dir({"dir": a.dir}, p)
    tags, listed = p["software"].get("ollama_models") or [], I.comfy_listed()
    have = {m["id"]: I.have_model(m, tags, mdir, listed) for m in cat}
    warn = {m["id"]: I.warns(m, p, vram) for m in cat}
    try:  # режим уже стоящей установки — мастер предложит его же (поверх режим сам не меняется)
        mode = I.norm_mode(I.existing_env(a.dir).get("TIBERIUS_MODE"))
    except ValueError:
        mode = None
    return {"probe": p, "catalog": cat, "fit": fit, "warn": warn, "plan": plan, "have": have, "defaults": {"dir": a.dir, "port": free_port(I.PORTS["app"])}, "os": I.OS, "mode": mode,
            "update_host": I.update_host()}


def do_disk(o):
    d = os.path.abspath(os.path.expanduser(o.get("dir") or default_dir()))
    return {"disks": I.probe_disks(d)}


def do_check(o):
    """размеры файлов с сервера и есть ли они — для выбранного набора"""
    a = args_ns(o)
    plan = {"models": o.get("models", []), "hf": a.hf_mirror or "https://huggingface.co"}
    bad, real = I.check_urls(plan)
    return {"missing": bad, "real_gb": real}


def browse(o):
    """системный диалог выбора папки (в отдельном процессе — tkinter в потоке сервера не живёт)"""
    if I.OS == "windows":  # в комплекте Setup.exe Python без tkinter — стандартный диалог Windows
        start = (o.get("dir") or default_dir()).replace("'", "''")
        ps = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; Add-Type -AssemblyName System.Windows.Forms;"
              "$f=New-Object System.Windows.Forms.FolderBrowserDialog; $f.Description='Куда ставить Tiberius'; $f.ShowNewFolderButton=$true;"
              f"if(Test-Path '{start}'){{$f.SelectedPath='{start}'}}; $w=New-Object System.Windows.Forms.Form; $w.TopMost=$true;"
              "if($f.ShowDialog($w) -eq 'OK'){$f.SelectedPath}")
        c, out = I.run(["powershell", "-NoProfile", "-STA", "-Command", ps], timeout=600)
        return {"dir": out.strip().splitlines()[-1] if c == 0 and out.strip() else ""}
    code = ("import tkinter as t, tkinter.filedialog as f; r=t.Tk(); r.withdraw(); r.attributes('-topmost', 1);"
            f"print(f.askdirectory(initialdir={o.get('dir') or default_dir()!r}, title='Куда ставить Tiberius') or '')")
    c, out = I.run([I.PYEXE, "-c", code], timeout=600)
    return {"dir": out.strip().splitlines()[-1] if c == 0 and out.strip() else ""}


def check_input(o):
    """понятные ошибки до старта — вместо падения посреди установки"""
    import re
    try:
        port = int(str(o.get("port") or I.PORTS["app"]).strip())
    except ValueError:
        return "Порт — это число, например 8095 (раздел «Для специалиста»)."
    if not 1024 <= port <= 65535:
        return "Порт должен быть числом от 1024 до 65535 (раздел «Для специалиста»)."
    if not o.get("models"):
        return "Не выбрано ни одной модели — вернитесь на шаг «Модели»."
    known = {m["id"] for m in I.load_catalog()}
    if any(m not in known for m in o["models"]):
        return "В наборе неизвестная модель — вернитесь на шаг «Модели» и выберите заново."
    d = os.path.abspath(os.path.expanduser(o.get("dir") or default_dir()))
    try:
        os.makedirs(d, exist_ok=True)
        t = os.path.join(d, ".tiberius-write-test")
        open(t, "w").write("ok")
        os.remove(t)
    except OSError as e:
        return f"В папку «{d}» нельзя записать ({e.strerror or e}). Выберите другую — например, на другом диске или в своей папке пользователя."
    try:
        o["mode"] = I.norm_mode(o.get("mode"))
    except ValueError:
        return "Непонятно, для кого ставится Tiberius — вернитесь на первый экран и выберите режим заново."
    if o.get("tg_on"):
        if not (o.get("tg_token") or "").strip():
            return "Включён Telegram, но нет токена бота. Вставьте токен от @BotFather или выключите Telegram."
        chk = I.tg_check(o.get("tg_token"), o.get("tg_proxy") or None)
        if not chk["ok"]:
            return chk["error"]
    o["project"] = re.sub(r"[^a-z0-9_-]+", "-", (o.get("project") or "tiberius").lower()).strip("-") or "tiberius"
    o["port"] = port
    return None


def do_install(o):
    if not o.get("dry", False) and not o.get("consent"):
        return {"error": "Нет разрешения на установку."}
    with LOCK:
        if STATE["running"]:
            return {"error": "Установка уже идёт."}
    bad = check_input(o)
    if bad:
        return {"error": bad}
    with LOCK:
        STATE.update(running=True, done=False, error=None, steps=[], log=[], progress=None, result={}, dry=bool(o.get("dry", False)), issue="", issue_contact=I.ISSUES_CONTACT)
    try:
        a = args_ns(o)
        p = CACHE.get("probe") or I.probe(a)
        p = dict(p, disks=I.probe_disks(a.dir))
        a.only = o.get("models") or None
        plan = I.make_plan(p, a)
        plan["port"] = o["port"]
        plan["autostart"] = bool(o.get("autostart", True))
        plan["consent"] = o.get("consent")
        I.LOG[0] = os.path.join(a.dir, "install.log")
        json.dump(I.public_plan(plan), open(os.path.join(a.dir, "plan.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        with LOCK:
            METER[0] = Meter(int((plan.get("dl_gb") or plan.get("need_gb") or 0) * 1024 ** 3))
        if not a.dry_run:
            pending_set(a.dir, True)
    except (Exception, SystemExit) as e:  # что бы ни случилось до старта — не оставлять мастер «вечно занятым»
        with LOCK:
            STATE.update(running=False, done=False)
        return {"error": f"Не получилось начать: {e}"}

    def work():
        try:
            I.install(plan, p, a)
            if not a.dry_run:
                pending_set(a.dir, False)
            with LOCK:
                STATE["result"]["url"] = f"http://127.0.0.1:{plan['port']}/"
                STATE["result"]["dir"] = a.dir
        except SystemExit as e:
            STATE["error"] = str(e)
        except Exception as e:
            STATE["error"] = f"{e}"
        finally:
            if STATE["error"]:  # отчёт для поддержки — на рабочий стол, клиенту остаётся переслать файл
                try:
                    tail = open(os.path.join(a.dir, "install.log"), encoding="utf-8", errors="replace").read()[-20000:]
                except OSError:
                    tail = "\n".join(STATE.get("log", [])[-80:])
                STATE["issue"] = I.issue_url(I.ISSUES_URL, "Установка: " + STATE["error"].splitlines()[0][:100],
                                             "Установка остановилась с ошибкой:\n" + STATE["error"], tail,
                                             I.code_ver(), I.system_line(p)) if I.ISSUES_URL else ""
                rep = I.support_bundle(a.dir, STATE["error"])
                if rep:
                    STATE["error"] += f"\n\nОтчёт для поддержки сохранён: {rep} — пришлите этот файл."
            with LOCK:
                if STATE["steps"]:
                    STATE["steps"][-1]["state"] = "error" if STATE["error"] else "ok"
                STATE.update(running=False, done=True, progress=None)
    threading.Thread(target=work, daemon=True).start()
    return {"ok": True}


def on_say(line):
    with LOCK:
        for ln in line.strip("\n").splitlines():
            STATE["log"].append(ln)
            if ln.strip().startswith("Логин:"):
                STATE["result"]["login"] = ln.split(":", 1)[1].strip()
            if ln.strip().startswith("Ссылка администратора:"):
                STATE["result"]["tg_link"] = ln.split(":", 1)[1].strip()
            if ln.strip().startswith("Пароль:"):
                STATE["result"]["password"] = ln.split(":", 1)[1].strip()
        del STATE["log"][:-400]
    if STATE["dry"]:
        time.sleep(0.05)  # пробный прогон мгновенный — чуть притормозить, чтобы было видно шаги


def on_step(title):
    with LOCK:
        if STATE["steps"]:
            STATE["steps"][-1]["state"] = "ok"
        STATE["steps"].append({"title": title, "state": "run"})
        STATE["progress"] = None
    if STATE["dry"]:
        time.sleep(0.35)


def on_progress(name, have, total, speed):
    with LOCK:
        STATE["progress"] = {"name": name, "have": have, "total": total, "speed": speed}
        METER[0].progress(name, have, total)


def on_idle():
    with LOCK:
        STATE["progress"] = None


def on_net(kind, note):
    with LOCK:
        METER[0].net(kind, note)


def on_skip(nbytes):
    with LOCK:
        METER[0].skip(nbytes)


I.HOOK.update(say=on_say, step=on_step, progress=on_progress, net=on_net, skip=on_skip, idle=on_idle)


# ---------------------------------------------------------------- незаконченная установка
# Установка может оборваться (связь, выключили компьютер, скачали новую версию установщика). Папка с plan.json и
# install.log, где после последнего старта нет «=== Готово», — незаконченная: окно предлагает продолжить с того же места
# (скачанное не качается заново: файлы целиком — пропускаются, недокачанные .part — докачиваются).
def pending_file():
    return os.path.join(I.conf_dir(), "pending.json")


def pending_set(d, on):
    try:
        lst = json.load(open(pending_file(), encoding="utf-8"))
    except Exception:
        lst = []
    d = os.path.abspath(d)
    lst = [x for x in lst if x != d] + ([d] if on else [])
    try:
        json.dump(lst, open(pending_file(), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    except OSError:
        pass


def candidate_dirs():
    try:
        lst = json.load(open(pending_file(), encoding="utf-8"))
    except Exception:
        lst = []
    lst.append(default_dir())
    if I.OS == "windows":  # установщики до 1.4.85 не записывали pending.json — ищем «X:\Tiberius» на всех дисках
        lst += [f"{c}:\\Tiberius" for c in "CDEFGHIJ" if os.path.isdir(f"{c}:\\")]
    return list(dict.fromkeys(os.path.abspath(x) for x in lst))


def unfinished_info(d):
    """→ сведения о незаконченной установке в папке d или None"""
    try:
        plan = json.load(open(os.path.join(d, "plan.json"), encoding="utf-8"))
        log = open(os.path.join(d, "install.log"), encoding="utf-8", errors="replace").read()
    except (OSError, ValueError):
        return None
    start, done = log.rfind("--- Код Tiberius"), log.rfind("=== Готово")
    if start < 0 or done > start:
        return None
    steps = re.findall(r"^--- (.+)$", log[start:], re.M)
    when = time.strftime("%d.%m %H:%M", time.localtime(os.path.getmtime(os.path.join(d, "install.log"))))
    return {"dir": d, "project": plan.get("project") or "", "models": len(plan.get("models") or []),
            "dl_gb": plan.get("dl_gb") or plan.get("need_gb"), "step": steps[-1] if steps else "", "when": when,
            "tg": bool(plan.get("tg_name"))}


def find_unfinished():
    have = {x["dir"] for x in M.installs()}
    out = []
    for d in candidate_dirs():
        if d in have:
            continue
        u = unfinished_info(d)
        if u:
            out.append(u)
    return out


def do_resume(o):
    """продолжить незаконченную установку теми же настройками (из plan.json)"""
    d = os.path.abspath(o.get("dir") or "")
    if not unfinished_info(d):
        return {"error": "В этой папке нет незаконченной установки."}
    plan = json.load(open(os.path.join(d, "plan.json"), encoding="utf-8"))
    hf = plan.get("hf") or ""
    opts = {"dir": d, "project": plan.get("project"), "models": plan.get("models") or [], "all": not plan.get("commercial_only", True),
            "hf_mirror": "" if hf.rstrip("/") == "https://huggingface.co" else hf, "name": plan.get("name"), "admin": plan.get("admin"),
            "support": plan.get("support"), "lang": plan.get("lang") or "ru", "updates": plan.get("updates"), "report": plan.get("report"),
            "mode": plan.get("mode"), "port": plan.get("port") or I.PORTS["app"], "autostart": plan.get("autostart", True),
            "consent": plan.get("consent") or {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "actions": ["продолжение установки"]},
            "tg_on": False}
    return do_install(opts)


def do_nettest(o):
    hf = (o.get("hf_mirror") or "https://huggingface.co").strip() or "https://huggingface.co"
    # для проверок без интернета: свои адреса «имя|что|адрес;…» и файл для замера скорости
    hosts = [tuple(x.split("|", 2)) for x in os.environ.get("TIBERIUS_NETTEST_HOSTS", "").split(";") if x.count("|") == 2] or None
    return I.net_test(hf, speed_url=os.environ.get("TIBERIUS_NETTEST_SPEED") or None, seconds=float(o.get("seconds") or 5), hosts=hosts)
# ---------------------------------------------------------------- менеджер
def do_home(o):
    return {"installs": M.installs(), "client": M.client_info(), "os": I.OS, "me": M.lan_ip(), "unfinished": find_unfinished()}


def need_dir(o):
    d = os.path.abspath(o.get("dir") or "")
    if not any(x["dir"] == d for x in M.installs()):
        raise RuntimeError("Нет такой установки Tiberius на этом компьютере.")
    return d


def job(title, fn):
    """долгая работа в фоне — окно показывает шаги и журнал так же, как при установке"""
    with LOCK:
        if STATE["running"]:
            return {"error": "Уже идёт другая операция — дождитесь её."}
        STATE.update(running=True, done=False, error=None, steps=[], log=[], progress=None, result={}, dry=False, title=title)
        METER[0] = Meter()

    def work():
        try:
            STATE["result"].update(fn() or {})
        except Exception as e:
            STATE["error"] = str(e)
        finally:
            with LOCK:
                if STATE["steps"]:
                    STATE["steps"][-1]["state"] = "error" if STATE["error"] else "ok"
                STATE.update(running=False, done=True, progress=None)
    threading.Thread(target=work, daemon=True).start()
    return {"ok": True}


def do_upd_set(o):
    return M.upd_set(need_dir(o), bool(o.get("on")))


def do_code_status(o):
    return M.code_status(need_dir(o))


def do_code_update(o):
    d = need_dir(o)

    def fn():
        I.step("Обновление Tiberius")
        return M.code_update(d)
    return job("Обновление Tiberius", fn)


def do_models_status(o):
    return M.models_status(need_dir(o), CACHE.get("probe"))


def do_models_update(o):
    d, ids = need_dir(o), [i for i in (o.get("ids") or []) if isinstance(i, str)]
    if not ids:
        return {"error": "Ничего не выбрано."}
    return job("Обновление моделей", lambda: M.models_update(d, ids))


def do_users(o):
    return {"users": M.users(need_dir(o))}


def do_add_user(o):
    return M.add_user(need_dir(o), o.get("name"), o.get("perms") or ["chat"], bool(o.get("admin")))


def do_del_user(o):
    if o.get("uid") and not o.get("login"):
        return M.del_guest(need_dir(o), o["uid"])
    return M.del_user(need_dir(o), o.get("login") or "")


def do_qr(o):
    return M.qr_login(need_dir(o), o.get("login") or "")


def do_knocks(o):
    return {"knocks": M.knocks(need_dir(o))}


def do_knock_answer(o):
    return M.knock_answer(need_dir(o), o.get("uid"), bool(o.get("ok")), o.get("perms"))


def do_find(o):
    return {"found": M.find_existing()}


def do_adopt(o):
    return M.adopt(o.get("dir") or "")


def do_open_issue(o):
    """открыть в браузере форму ошибки — ту, что собрал сервер (чужая страница не подсунет свою ссылку)"""
    url = STATE.get("issue") or ""
    if not url.startswith(I.ISSUES_URL or "\0"):
        return {"error": "нечего отправлять"}
    import webbrowser
    webbrowser.open(url)
    return {"ok": True, "url": url}


def do_open_app(o):
    return M.open_app(o.get("url") or "")


def do_app_shortcut(o):
    d = need_dir(o)
    x = next(i for i in M.installs() if i["dir"] == d)
    return {"made": M.make_shortcut(x["local"], f"Tiberius — {x['name']}")}


def do_svc(o):
    d, a = need_dir(o), o.get("action")
    if a == "start":
        return M.svc_start(d)
    if a == "stop":
        return M.svc_stop(d, bool(o.get("gpu")))
    if a == "restart":
        M.svc_ctl(d, "restart")
        return {"ok": True}
    if a == "takeover":
        return M.svc_takeover(d)
    if a == "autostart":
        return M.svc_autostart(d, bool(o.get("on")))
    return M.svc_status(d)


def do_lan(o):
    d = need_dir(o)
    return M.set_lan(d, bool(o.get("on"))) if "on" in o else M.lan_status(d)


def do_forget(o):
    return M.forget(need_dir(o))


def do_remote(o):
    return M.remote_status(need_dir(o))


def do_remote_connect(o):
    return M.remote_connect(need_dir(o), o.get("server"), o.get("key"))


def do_remote_off(o):
    return M.remote_disconnect(need_dir(o))


def do_scan(o):
    return M.scan()


def do_client(o):
    return M.client_install(o.get("url") or "", o.get("name") or "", bool(o.get("autostart")))


def do_tg(o):
    return I.tg_check(o.get("token"), o.get("proxy") or None)


STATS_MOD = {}  # stats.py установки → модуль (только hw(): видеокарта через nvidia-smi, с кэшем)


def _stats_mod(d):
    p = os.path.join(d, "stats.py")
    if not os.path.exists(p):
        return None
    key = (p, os.path.getmtime(p))
    if key not in STATS_MOD:
        import importlib.util
        spec = importlib.util.spec_from_file_location("tiberius_stats_pult", p)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        STATS_MOD.clear()
        STATS_MOD[key] = mod
    return STATS_MOD[key]


def do_stats(o):
    """Приборы в пульте: те же цифры, что /stats и экран «Приборы» в чате. Скорость — из stats_live.json, который пишет
    stats.py бота после каждого ответа (память бота пульту не видна); видеокарта — nvidia-smi через тот же stats.py.
    → {"state": "off" | "none" | "ok", "last", "hist", "avg_tps", "best_tps", "hw"}"""
    d = need_dir(o)
    env = M.read_env(d)
    port = int(env.get("APP_LOCAL_PORT") or I.PORTS["app"])
    running = I.port_busy(port)
    live, hwm = None, {}
    try:
        mod = _stats_mod(d)
        if mod:
            live = mod.read_live() if hasattr(mod, "read_live") else None
            hwm = mod.hw()
    except Exception:
        pass
    if live and not _pid_alive(live.get("pid")):
        live = None  # снимок прошлого запуска бота
    out = {"state": "off" if not running else ("ok" if live and live.get("last") else "none"), "running": running, "hw": hwm or {},
           "last": None, "hist": [], "count": 0, "avg_tps": 0.0, "best_tps": 0.0, "name": env.get("BOT_NAME") or "Tiberius"}
    if live and running:
        for k in ("last", "hist", "count", "avg_tps", "best_tps"):
            if k in live:
                out[k] = live[k]
    return out


def _pid_alive(pid):
    try:
        return bool(pid) and M.pid_alive(int(pid))
    except Exception:
        return False


ROUTES = {"home": do_home, "code_status": do_code_status, "code_update": do_code_update, "upd_set": do_upd_set, "models_status": do_models_status,
          "models_update": do_models_update, "users": do_users, "add_user": do_add_user, "knocks": do_knocks, "knock_answer": do_knock_answer, "del_user": do_del_user, "qr": do_qr,
          "scan": do_scan, "remote": do_remote, "lan": do_lan, "forget": do_forget, "svc": do_svc, "remote_connect": do_remote_connect, "remote_off": do_remote_off, "open_app": do_open_app, "open_issue": do_open_issue, "app_shortcut": do_app_shortcut, "find": do_find, "adopt": do_adopt, "client": do_client, "tg": do_tg, "stats": do_stats, "probe": do_probe, "disk": do_disk, "check": do_check, "browse": browse, "install": do_install, "resume": do_resume, "nettest": do_nettest}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, code, body, ctype="application/json; charset=utf-8"):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def foreign(self):
        """чужая страница в браузере не должна командовать менеджером: только наш адрес (защита от DNS rebinding)
        и только с заголовком X-Tiberius (чужой сайт не может его поставить без разрешения CORS, а мы его не даём)"""
        host = (self.headers.get("Host") or "").split(":")[0]
        if host not in ("127.0.0.1", "localhost"):
            return True
        return self.command == "POST" and self.headers.get("X-Tiberius") != "1"

    def do_GET(self):
        if self.foreign():
            return self.reply(403, {"error": "чужой адрес"})
        STATE["ping"] = time.time()
        if self.path in ("/", "/index.html"):
            return self.reply(200, open(PAGE, "rb").read(), "text/html; charset=utf-8")
        if self.path == "/api/state":
            with LOCK:
                return self.reply(200, {k: STATE.get(k) for k in ("running", "done", "error", "steps", "progress", "result", "dry", "title")} |
                                  {"log": STATE["log"][-120:], "meter": METER[0].snapshot(bool(STATE["running"] and STATE["progress"]))})
        self.reply(404, {"error": "нет"})

    def do_POST(self):
        if self.foreign():
            return self.reply(403, {"error": "запрос не из окна Tiberius"})
        STATE["ping"] = time.time()
        name = self.path.rsplit("/", 1)[-1]
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        fn = ROUTES.get(name)
        if not fn:
            return self.reply(404, {"error": "нет"})
        try:
            self.reply(200, fn(body))
        except Exception as e:
            self.reply(500, {"error": str(e) or e.__class__.__name__})


def open_window(url):
    """отдельное окно без адресной строки: Edge/Chrome --app; не нашёл — обычный браузер"""
    cands = []
    if I.OS == "windows":
        pf = [os.environ.get(k, "") for k in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
        cands = [os.path.join(b, *p) for b in pf if b for p in (("Microsoft", "Edge", "Application", "msedge.exe"),
                                                               ("Google", "Chrome", "Application", "chrome.exe"))]
    elif I.OS == "mac":
        cands = ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"]
    else:
        cands = [I.shutil.which(n) for n in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge")]
    exe = next((c for c in cands if c and os.path.exists(c)), None)
    if exe:
        prof = os.path.join(os.path.expanduser("~"), ".tiberius-installer-window")
        # свёрнутое/фоновое окно браузер «усыпляет» (таймеры раз в минуту) — без этих флагов менеджер думал, что окно закрыли
        return subprocess.Popen([exe, f"--app={url}", "--window-size=1180,860", f"--user-data-dir={prof}", "--no-first-run",
                                 "--disable-background-timer-throttling", "--disable-renderer-backgrounding",
                                 "--disable-backgrounding-occluded-windows"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    webbrowser.open(url)
    return None


def main():
    if I.OS == "windows":
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    url = f"http://127.0.0.1:{port}/"
    print(f"Tiberius: {url} (окно откроется само; это окно консоли можно свернуть)")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    threading.Thread(target=M.rename_old_links, daemon=True).start()
    win = open_window(url) if "--no-window" not in sys.argv else None
    started = time.time()
    while True:  # окно закрыли и ничего не ставится — выходим
        time.sleep(5)
        if STATE["running"]:
            continue
        if win is not None and win.poll() is None:
            continue  # окно-браузер ещё открыто — живём, даже если оно свёрнуто и не стучится
        # окно отдали уже открытому браузеру (или браузера нет) — ориентируемся по стуку, с большим запасом на «усыпление»
        if time.time() - STATE["ping"] > (600 if time.time() - started > 60 else 120):
            print("Окно закрыто — выхожу.")
            break


if __name__ == "__main__":
    main()
