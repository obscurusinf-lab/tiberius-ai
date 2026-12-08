"""Менеджер Tiberius — всё, что после первой установки.

- какие установки Tiberius есть на этом компьютере и работают ли они;
- обновления кода (подписанные выпуски с сервера автора) и самого менеджера;
- обновления моделей: новая версия той же модели (Ollama/Hugging Face) и рекомендованные замены из свежего каталога;
- люди: входы в приложение;
- клиент: подключить другой компьютер к Tiberius в сети студии (окно-приложение через Edge/Chrome, ярлыки).

Только стандартная библиотека. Окно — install_gui.py + gui.html; установка с нуля — install.py.
"""
import hashlib, json, os, re, shutil, socket, subprocess, sys, threading, time, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor

import install as I
import ed25519_min as E

PUBKEY = "1d1cda16100c386582d04576ef39b4e52c25bdbeb682785e6c0cdbf0e97f2208"  # тот же, что UPDATE_PUBKEY в bot.py
CODE_FILES_OK = ("bot.py", "app.py", "tts_server.py", "tiberius_app.pyw", "supervisor.pyw", "rollback.py", "rollback.bat", "РЕМОНТ.md", "CHANGES.md")
MANAGER_FILES_OK = ("install.py", "install_gui.py", "manager.py", "gui.html", "catalog.json", "ed25519_min.py", "README.md", "install.bat", "install.sh")


conf_dir = I.conf_dir


# ---------------------------------------------------------------- установки на этом компьютере
def read_env(d):
    return I.existing_env(d)


def code_version(d):
    try:
        m = re.search(r'^CODE_VERSION = "([\d.]+)"', open(os.path.join(d, "bot.py"), encoding="utf-8").read(), re.M)
        return m.group(1) if m else "?"
    except OSError:
        return None


def lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return "127.0.0.1"


def installs():
    cand = []
    try:
        cand += json.load(open(os.path.join(conf_dir(), "installs.json"), encoding="utf-8"))
    except Exception:
        pass
    defaults = {"windows": [r"C:\Tiberius"], "mac": [os.path.expanduser("~/Tiberius")]}.get(I.OS, [os.path.expanduser("~/tiberius")])
    cand += [d for d in defaults if d not in cand]
    out = []
    for d in cand:
        if not (os.path.exists(os.path.join(d, "project.json")) and os.path.exists(os.path.join(d, "bot.py"))):
            continue
        env, pj = read_env(d), json.load(open(os.path.join(d, "project.json"), encoding="utf-8"))
        if pj.get("hidden"):
            continue
        port = int(env.get("APP_LOCAL_PORT") or I.PORTS["app"])
        out.append({"dir": d, "project": pj.get("project"), "name": env.get("BOT_NAME") or "Tiberius", "port": port,
                    "version": code_version(d), "running": I.port_busy(port), "lan": f"http://{lan_ip()}:{port}/",
                    "local": f"http://127.0.0.1:{port}/", "telegram": pj.get("telegram") or False, "models": pj.get("models", []),
                    "ollama": I.port_busy(I.PORTS["ollama"]), "comfy": I.port_busy(I.PORTS["comfyui"]),
                    "update_url": env.get("UPDATE_URL") or I.UPDATE_URL, "adopted": bool(pj.get("adopted"))})
    return out


# ---------------------------------------------------------------- сервер обновлений
NOPROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def get(url, timeout=60):
    """скачать с повторами: сеть у нас рвёт TLS через раз (SSL EOF), а системный прокси/VPN бывает то нужен, то мешает —
    пробую по очереди обычный путь (с системным прокси) и напрямую, до 3 кругов"""
    last = None
    for attempt in range(3):
        for opener in (urllib.request.build_opener(), NOPROXY):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "tiberius-manager"})
                with opener.open(req, timeout=timeout) as r:
                    return r.read()
            except urllib.error.HTTPError:
                raise
            except Exception as e:
                last = e
        time.sleep(2 + 3 * attempt)
    raise RuntimeError(f"нет связи с сервером обновлений ({last}). Проверьте интернет/VPN и нажмите ещё раз.")


def remote(base=None):
    """подписанный манифест + каталог моделей из того же выпуска"""
    base = (base or I.UPDATE_URL).rstrip("/")
    body = get(base + "/manifest.json")
    sig = bytes.fromhex(get(base + "/manifest.sig").decode().strip())
    if not E.verify(bytes.fromhex(PUBKEY), body, sig):
        raise RuntimeError("подпись выпуска не сходится — это не выпуск Tiberius или он повреждён")
    man = json.loads(body)
    cat = None
    if man.get("catalog"):
        data = get(base + "/" + man["base"] + "catalog.json")
        if hashlib.sha256(data).hexdigest() != man["catalog"]["sha256"]:
            raise RuntimeError("каталог моделей не совпал с подписанным выпуском")
        cat = json.loads(data)
    return base, man, cat


def sha_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def changed(files, root):
    return [rel for rel, meta in files.items() if not os.path.exists(os.path.join(root, *rel.split("/")))
            or sha_file(os.path.join(root, *rel.split("/"))) != meta["sha256"]]


def upd_on(d):
    """проверять обновления у автора — только если включено (UPDATE_CHECK=0 — выключено; старые установки без ключа — вкл)"""
    env = read_env(d)
    return env.get("UPDATE_CHECK", "1") != "0" and bool(env.get("UPDATE_URL") or I.UPDATE_URL)


def upd_set(d, on):
    set_env(d, {"UPDATE_CHECK": "1" if on else "0"})
    return {"ok": True, "on": upd_on(d)}


def remote_for(d):
    if not upd_on(d):
        raise RuntimeError("проверка обновлений выключена — включите её на экране «Сервер»")
    return remote(read_env(d).get("UPDATE_URL"))


def code_status(d):
    if not upd_on(d):
        return {"off": True, "current": code_version(d), "host": I.update_host(read_env(d).get("UPDATE_URL")), "files": [], "manager_files": []}
    base, man, _ = remote_for(d)
    ch = [r for r in changed(man["files"], d) if r in CODE_FILES_OK or r.startswith("web/")]
    mch = changed(man.get("manager", {}), I.HERE)
    return {"version": man["version"], "date": man.get("date"), "notes": man.get("notes", ""), "current": code_version(d),
            "files": ch, "manager_files": mch, "newer": vt(man["version"]) > vt(code_version(d)),
            "history": [h for h in man.get("history", []) if vt(h.get("version")) > vt(code_version(d))][:15],
            "source": (man.get("source") or {}).get("url") if str((man.get("source") or {}).get("url", "")).startswith("https://github.com/") else None}


def vt(v):
    return tuple(int(x) for x in str(v or "0").split(".") if x.isdigit())


def fetch_verified(base, man, rel, meta):
    data = get(base + "/" + man["base"] + urllib.parse.quote(rel), timeout=300)
    if len(data) != meta["size"] or hashlib.sha256(data).hexdigest() != meta["sha256"]:
        raise RuntimeError(f"{rel}: файл не совпал с подписанным выпуском")
    return data


def code_update(d):
    """код проекта + сам менеджер. Код: проверка компиляции → копия в backup/before_update → замена; бот перезапустится сам"""
    base, man, _ = remote_for(d)
    files = {r: m for r, m in man["files"].items() if r in CODE_FILES_OK or r.startswith("web/")}
    todo = changed(files, d)
    stage = os.path.join(d, "update_stage")
    shutil.rmtree(stage, ignore_errors=True)
    for rel in todo:
        I.say(f"    скачиваю {rel}")
        p = os.path.join(stage, *rel.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "wb").write(fetch_verified(base, man, rel, files[rel]))
        if rel.endswith((".py", ".pyw")):
            c, o = I.run([I.PYEXE, "-m", "py_compile", p], timeout=120)
            if c:
                raise RuntimeError(f"{rel} не компилируется — не ставлю: {o[-300:]}")
    if todo:
        bk = os.path.join(d, "backup", "before_update")
        for rel in todo:
            src = os.path.join(d, *rel.split("/"))
            if os.path.exists(src):
                os.makedirs(os.path.dirname(os.path.join(bk, *rel.split("/"))), exist_ok=True)
                shutil.copy2(src, os.path.join(bk, *rel.split("/")))
        for rel in sorted(todo, key=lambda r: r == "bot.py"):  # bot.py последним — его замена перезапускает бота
            dst = os.path.join(d, *rel.split("/"))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            os.replace(os.path.join(stage, *rel.split("/")), dst)
        if "bot.py" not in todo:
            os.utime(os.path.join(d, "bot.py"))
        I.say(f"    код обновлён до {man['version']}: {len(todo)} файлов (копия прежнего — backup/before_update)")
    shutil.rmtree(stage, ignore_errors=True)
    mfiles = {r: m for r, m in man.get("manager", {}).items() if r in MANAGER_FILES_OK}
    mtodo = changed(mfiles, I.HERE)
    for rel in mtodo:  # менеджер в выпуске лежит в v/<версия>/studio/
        data = fetch_verified(base, {**man, "base": man["base"] + "studio/"}, rel, mfiles[rel])
        tmp = os.path.join(I.HERE, rel + ".new")
        open(tmp, "wb").write(data)
        os.replace(tmp, os.path.join(I.HERE, rel))
    if mtodo:
        I.say(f"    менеджер обновлён ({len(mtodo)} файлов) — закройте и откройте его снова")
    return {"code": todo, "manager": mtodo, "version": man["version"]}


# ---------------------------------------------------------------- модели
manifest_path = I.manifest_path


def ollama_update(tag):
    """None — не скачана; {'update': False} — свежая; {'update': True, 'gb': …} — в реестре новее"""
    local, url = manifest_path(tag)
    if not os.path.exists(local):
        return None
    mine = json.load(open(local, encoding="utf-8"))
    have = {l["digest"] for l in mine.get("layers", [])} | {mine.get("config", {}).get("digest")}
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.docker.distribution.manifest.v2+json", "User-Agent": "tiberius-manager"})
    with urllib.request.urlopen(req, timeout=30) as r:
        theirs = json.load(r)
    model_layers = [l for l in theirs.get("layers", []) if l.get("mediaType", "").endswith((".model", ".projector"))]
    missing = [l for l in model_layers if l["digest"] not in have]
    return {"update": bool(missing), "gb": I.gb(sum(l.get("size", 0) for l in missing))}


def models_status(d, probe=None):
    """установленные модели проекта: стоит ли, есть ли обновление; плюс рекомендации из свежего каталога"""
    pj = json.load(open(os.path.join(d, "project.json"), encoding="utf-8"))
    local_cat = {m["id"]: m for m in I.load_catalog()}
    try:
        _, man, rcat = remote_for(d)
        rby = {m["id"]: m for m in (rcat or {}).get("models", [])}
        net = None
    except Exception as e:  # нет связи с сервером обновлений — показываем то, что стоит, без рекомендаций
        rby, net, rcat = {}, str(e), None
    mdir = I.comfy_models_dir({"dir": d}, {})
    listed = I.comfy_listed()
    rows = []
    for mid in pj.get("models", []):
        m = local_cat.get(mid) or rby.get(mid)
        if not m or m.get("kind") == "part":
            continue
        row = {"id": mid, "title": m["title"], "tech": m.get("tech", ""), "kind": m["kind"], "update": False, "gb": 0, "note": ""}
        if m.get("ollama"):
            try:
                st = ollama_update(m["ollama"])
                if st is None:
                    row.update(state="missing", note="не скачана — можно докачать")
                else:
                    row.update(state="update" if st["update"] else "ok", update=st["update"], gb=st["gb"])
            except Exception as e:
                row.update(state="unknown", note=f"не проверить: {e.__class__.__name__}")
        elif m.get("files"):
            have = I.have_model(m, [], mdir, listed)
            new = rby.get(mid, {}).get("files") or m["files"]
            newf = [f for f in new if not I.have_model({"files": [f]}, [], mdir, listed)]
            if not have:
                row.update(state="missing", note="файлы не все на месте — можно докачать")
            elif newf:
                row.update(state="update", update=True, gb=round(sum(f.get("gb", 0) for f in newf), 1))
            else:
                row["state"] = "ok"
        else:
            row["state"] = "ok"
        rows.append(row)
    # рекомендации: в свежем каталоге есть модель, которая заменяет установленную и подходит этой машине
    recs = []
    if rby:
        p = probe or I.probe(type("A", (), {"dir": d, "hf_mirror": None})())
        vram, gpu = I.gpu_budget(p)
        for m in rby.values():
            rep = [r for r in m.get("replaces", []) if r in pj.get("models", [])]
            if rep and m["id"] not in pj.get("models", []) and not I.fits(m, p, vram, gpu) and m.get("integration") == "bot":
                recs.append({"id": m["id"], "title": m["title"], "use": m.get("use", ""), "gb": m.get("size_gb", 0),
                             "replaces": [rby.get(r, local_cat.get(r, {})).get("title", r) for r in rep],
                             "commercial": m.get("commercial")})
    return {"models": rows, "recommend": recs, "net_error": net, "catalog_date": (rcat or {}).get("updated")}


def models_update(d, ids):
    """обновить/докачать модели проекта (и поставить рекомендованные): старая остаётся, пока новая не скачалась целиком"""
    try:
        _, man, rcat = remote_for(d)
        rby = {m["id"]: m for m in (rcat or {}).get("models", [])}
    except Exception:
        rby, rcat = {}, None
    by = {m["id"]: m for m in I.load_catalog()}
    by.update(rby)
    pj_path = os.path.join(d, "project.json")
    pj = json.load(open(pj_path, encoding="utf-8"))
    env_new = {}
    llm = [i for i in ids if by[i].get("ollama")]
    if llm:
        I.ensure_ollama_running(False)
    for mid in ids:
        m = by[mid]
        I.step(m["title"])
        for dep in m.get("needs", []):
            if dep not in ids and by.get(dep, {}).get("files"):
                for f in by[dep]["files"]:
                    I.download(f["url"], os.path.join(I.comfy_models_dir({"dir": d}, {}), f["dir"], f["name"]), False)
        if m.get("ollama"):
            I.pull_ollama(m["ollama"], False, force=True)
        for f in m.get("files", []):
            I.download(f["url"], os.path.join(I.comfy_models_dir({"dir": d}, {}), f["dir"], f["name"]), False)
        env_new.update(m.get("env", {}))
        if mid not in pj["models"]:
            pj["models"].append(mid)
    if env_new:  # имена файлов и моделей — в .env, бот подхватит после перезапуска
        set_env(d, env_new)
    json.dump(pj, open(pj_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    if rcat:  # свежий каталог — себе, чтобы мастер «Добавить модели» видел новые
        json.dump(rcat, open(I.CATALOG, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    os.utime(os.path.join(d, "bot.py"))  # перезапуск бота с новыми настройками
    I.say("Готово: модели обновлены, Tiberius перезапускается (15–20 секунд).")


# ---------------------------------------------------------------- уже стоящий Tiberius (поставлен не менеджером)
def is_tiberius(d):
    return all(os.path.exists(os.path.join(d, f)) for f in ("bot.py", "app.py")) and \
        "def handle_button" in open(os.path.join(d, "bot.py"), encoding="utf-8", errors="ignore").read()


def find_existing():
    """ищу папки с Tiberius: корни дисков, C:\\AI, домашняя папка, Рабочий стол, Документы — на глубину 2"""
    home = os.path.expanduser("~")
    roots = [home, os.path.join(home, "Desktop"), os.path.join(home, "Documents")]
    if I.OS == "windows":
        roots += [f"{c}:\\" for c in "CDEFG" if os.path.exists(f"{c}:\\")]
    seen, out = set(), []

    def look(d, depth):
        try:
            if is_tiberius(d):
                a = os.path.abspath(d)
                if a not in seen:
                    seen.add(a)
                    env = read_env(a)
                    out.append({"dir": a, "name": env.get("BOT_NAME") or "Tiberius", "version": code_version(a),
                                "managed": os.path.exists(os.path.join(a, "project.json")), "studio": env.get("STUDIO") == "1"})
                return
            if depth == 0:
                return
            for n in os.listdir(d):
                if n.startswith((".", "$")) or n.lower() in ("windows", "program files", "program files (x86)", "programdata", "appdata", "node_modules", ".venv", "venv"):
                    continue
                p = os.path.join(d, n)
                if os.path.isdir(p) and not os.path.islink(p):
                    look(p, depth - 1)
        except (OSError, PermissionError):
            pass
    for r in roots:
        look(r, 2)
    return out


def bat_hints(d):
    """чем запускали раньше (start.bat): путь к Python и к Comfy Desktop — тем же будет запускать смотритель"""
    out = {}
    for bat in ("start.bat", "start-studio.bat"):
        try:
            txt = open(os.path.join(d, bat), encoding="utf-8", errors="ignore").read()
        except OSError:
            continue
        m = re.search(r'"([^"]+python(?:\.exe)?)"\s+bot\.py', txt, re.I)
        if m and os.path.exists(m.group(1)):
            out.setdefault("python", m.group(1))
        m = re.search(r'start\s+""\s+"([^"]+\.exe)"', txt, re.I)
        if m and "comfy" in m.group(1).lower():
            out.setdefault("comfy_exe", m.group(1))
    return out


def adopt(d):
    """взять в менеджер Tiberius, поставленный вручную: ничего не скачиваю и не трогаю .env —
    только project.json (какие модели уже стоят) и запись в список установок"""
    d = os.path.abspath(os.path.expanduser((d or "").strip().strip('"')))
    if not os.path.isdir(d) or not is_tiberius(d):
        raise RuntimeError(f"В папке {d} нет Tiberius (bot.py и app.py).")
    pj_path = os.path.join(d, "project.json")
    pj = json.load(open(pj_path, encoding="utf-8")) if os.path.exists(pj_path) else {}
    env = read_env(d)
    tags = []
    if I.port_busy(I.PORTS["ollama"]):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{I.PORTS['ollama']}/api/tags", timeout=10) as r:
                tags = [m["name"] for m in json.load(r).get("models", [])]
        except Exception:
            pass
    mdir, listed = I.comfy_models_dir({"dir": d}, {}), I.comfy_listed()
    found = [m["id"] for m in I.load_catalog() if m.get("kind") != "part" and I.have_model(m, tags, mdir, listed)]
    pj.setdefault("project", re.sub(r"[^a-z0-9_-]+", "-", os.path.basename(d).lower()) or "tiberius")
    pj["models"] = sorted(set(pj.get("models", [])) | set(found))
    pj.setdefault("telegram", "включён" if env.get("TELEGRAM_TOKEN") and env.get("TELEGRAM_ENABLED", "1") != "0" else False)
    pj.setdefault("adopted", True)
    pj.pop("hidden", None)
    for k, v in bat_hints(d).items():
        pj.setdefault(k, v)
    json.dump(pj, open(pj_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    I.remember(d)
    return {"dir": d, "models": pj["models"], "comfy_seen": bool(listed)}


# ---------------------------------------------------------------- запуск без окон: смотритель (supervisor.pyw в папке Tiberius)
NOWIN = 0x08000000 if I.OS == "windows" else 0
DETACHED = 0x00000008 | 0x00000200 if I.OS == "windows" else 0  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP


def pid_alive(pid):
    if not pid:
        return False
    if I.OS == "windows":
        import ctypes
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))
        if not h:
            return False
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(h)
        return code.value == 259
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False


def sup_pid(d):
    try:
        return int(open(os.path.join(d, "supervisor.pid")).read().strip())
    except Exception:
        return 0


def pythonw(d):
    """чем запускать смотрителя без окна: Python из project.json → .venv → из start.bat (и запомнить в project.json)"""
    pjp = os.path.join(d, "project.json")
    pj = {}
    try:
        pj = json.load(open(pjp, encoding="utf-8"))
    except Exception:
        pass
    py = pj.get("python") if pj.get("python") and os.path.exists(pj["python"]) else None
    if not py and os.path.exists(I.bot_python(d)):
        py = I.bot_python(d)
    if not py:
        h = bat_hints(d)
        if h.get("python") and pj:
            pj.update({k: v for k, v in h.items() if k not in pj})
            json.dump(pj, open(pjp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        py = h.get("python")
    if not py:
        raise RuntimeError(f"Не нашёл, каким Python запускать Tiberius: нет {I.bot_python(d)} и пути в start.bat. "
                           "Впишите в project.json строку \"python\": \"C:\\\\Путь\\\\python.exe\".")
    if I.OS == "windows":
        w = os.path.join(os.path.dirname(py), "pythonw.exe")
        return w if os.path.exists(w) else py
    return py


def console_python(d):
    """python.exe (с консольным выводом) для команд вроде app.py adduser — тот же, что у бота (project.json → .venv → start.bat)"""
    py = pythonw(d)
    if I.OS == "windows" and os.path.basename(py).lower() == "pythonw.exe":
        c = os.path.join(os.path.dirname(py), "python.exe")
        return c if os.path.exists(c) else py
    return py


def startup_links(d):
    """ярлыки в «Автозагрузке», которые запускают Tiberius из этой папки (свои и старые .bat).
    Путь и цель — в base64 от UTF-8: иначе русские имена ярлыков приходят кракозябрами и не удаляются"""
    if I.OS != "windows":
        return []
    import base64
    q = d.replace("'", "''")
    b64 = "[Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes({}))"
    ps = ("$s=New-Object -ComObject WScript.Shell; $f=$s.SpecialFolders('Startup'); "
          "Get-ChildItem -LiteralPath $f -Filter *.lnk | ForEach-Object { $l=$s.CreateShortcut($_.FullName); $t=$l.TargetPath + ' ' + $l.Arguments; "
          f"if (($t + ' ' + $l.WorkingDirectory) -like '*{q}*') {{ {b64.format('$_.FullName')} + '|' + {b64.format('$t')} }} }}")
    c, o = I.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps], timeout=60)
    out = []
    for ln in o.splitlines():
        if "|" in ln:
            try:
                a, b = (base64.b64decode(x.strip()).decode("utf-8") for x in ln.split("|", 1))
                out.append({"path": a, "target": b})
            except Exception:
                pass
    return out


def svc_status(d):
    pid = sup_pid(d)
    env = read_env(d)
    port = int(env.get("APP_LOCAL_PORT") or I.PORTS["app"])
    managed = pid_alive(pid)
    running = I.port_busy(port)
    links = startup_links(d)
    log = []
    try:
        with open(os.path.join(d, "bot.log"), encoding="utf-8", errors="replace") as f:
            log = f.readlines()[-40:]
    except OSError:
        pass
    h = hello(f"http://127.0.0.1:{port}", timeout=3) if running else None
    return {"managed": managed, "running": running, "foreign": running and not managed, "starting": managed and not running,
            "telegram": (h or {}).get("telegram"), "tunnel": (h or {}).get("tunnel"),
            "autostart": any("supervisor.pyw" in l["target"] for l in links),
            "old_autostart": [os.path.basename(l["path"]) for l in links if "supervisor.pyw" not in l["target"]],
            "ollama": I.port_busy(I.PORTS["ollama"]), "comfy": I.port_busy(I.PORTS["comfyui"]),
            "log": "".join(log)[-6000:]}


def svc_start(d):
    if pid_alive(sup_pid(d)):
        return {"ok": True, "already": True}
    if not os.path.exists(os.path.join(d, "supervisor.pyw")):
        raise RuntimeError("В папке нет supervisor.pyw — сначала обновите Tiberius (Обзор → Обновить).")
    kw = {"creationflags": DETACHED | NOWIN} if I.OS == "windows" else {"start_new_session": True}
    subprocess.Popen([pythonw(d), os.path.join(d, "supervisor.pyw")], cwd=d, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True, **kw)
    for _ in range(20):
        time.sleep(0.5)
        if pid_alive(sup_pid(d)):
            return {"ok": True}
    raise RuntimeError("Смотритель не запустился — загляните в supervisor.log в папке Tiberius.")


def svc_ctl(d, cmd):
    open(os.path.join(d, "supervisor.ctl"), "w").write(cmd)


def helper_dirs(d):
    """папки, где лежат серверы этой установки: llama-server (мозг Qwen4), whisper-server, GigaAM, голос"""
    env = read_env(d)
    out = []
    for x in [d] + [env[k] for k in ("LLAMA_DIR", "GIGAAM_DIR") if env.get(k)]:
        x = x if re.match(r"^[A-Za-z]:[\\/]", x) else os.path.abspath(x)
        if x not in out:
            out.append(x)
    return out


def helper_kill_ps(d):
    """PowerShell: закрыть серверы этой установки, которые бот запускает отдельными процессами и которые
    переживают остановку бота — llama-server (Qwen4 держит ~15 ГБ оперативки), whisper-server, tts_server/GigaAM.
    Только из папок этой установки: чужие llama-server не трогаю"""
    q = [x.replace("'", "''") for x in helper_dirs(d)]
    ours = " -or ".join(f"$p -like '{x}*' -or $c -like '*{x}*'" for x in q)
    return ("Get-CimInstance Win32_Process | Where-Object { $p = [string]$_.ExecutablePath; $c = [string]$_.CommandLine; "
            f"(($_.Name -in 'llama-server.exe','whisper-server.exe') -or ($c -match 'tts_server\\.py|gigaam')) -and ({ours}) }} | "
            "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }")


def svc_stop(d, gpu=False):
    if pid_alive(sup_pid(d)):
        svc_ctl(d, "stop")
        for _ in range(40):
            time.sleep(0.5)
            if not pid_alive(sup_pid(d)):
                break
    # бот остановлен — его серверы без него не нужны, а Qwen4 держит видеокарту и ~15 ГБ оперативки (автор, 08.12:
    # «включил тихий режим — из оперативки модель не выгрузилась»)
    if I.OS == "windows":
        I.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", helper_kill_ps(d)], timeout=60)
    else:
        for x in helper_dirs(d):
            I.run(["pkill", "-f", re.escape(os.path.join(x, "")) + ".*(llama-server|whisper-server|tts_server[.]py)"])
    if gpu and I.OS == "windows":  # как stop-all.bat: освободить видеокарту
        q = d.replace("'", "''")
        I.run(["powershell", "-NoProfile", "-Command",
               f"Get-CimInstance Win32_Process | Where-Object {{ $_.CommandLine -like '*{q}*ComfyUI*main.py*' -or $_.CommandLine -like '*Comfy-Desktop*ComfyUI*main.py*' }} | ForEach-Object {{ Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }}"], timeout=60)
        for im in ("Comfy Desktop.exe", "ComfyUI.exe", "ollama app.exe", "ollama.exe"):
            I.run(["taskkill", "/IM", im, "/T", "/F"], timeout=30)
    elif gpu:
        I.run(["pkill", "-f", "ollama serve"])
        I.run(["pkill", "-f", "ComfyUI/main.py"])
    return {"ok": True}


def svc_takeover(d):
    """Tiberius запущен по-старому (окна start.bat/tunnel.bat) — закрыть их и запустить смотрителем"""
    pythonw(d)  # сначала убедиться, что запустить есть чем, — и только потом закрывать старое
    if not os.path.exists(os.path.join(d, "supervisor.pyw")):
        raise RuntimeError("В папке нет supervisor.pyw — сначала обновите Tiberius (Обзор → Обновить).")
    if I.OS == "windows":
        q = d.replace("'", "''")
        ps = ("Get-CimInstance Win32_Process | Where-Object { $_.ProcessId -ne $PID -and $_.CommandLine -like '*" + q + "*' -and "
              "($_.CommandLine -match 'bot\\.py|tunnel\\.py|start(-studio|-all)?\\.bat|tunnel\\.bat') -and $_.CommandLine -notmatch 'supervisor|install_gui' } | "
              "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }")
        I.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps], timeout=60)
        time.sleep(3)
    return svc_start(d)


def svc_autostart(d, on):
    """ярлык смотрителя в «Автозагрузке»; при включении убираю старые .bat-ярлыки этой папки — иначе бот запустится дважды"""
    if I.OS != "windows":
        raise RuntimeError("На Linux и Mac автозапуск настраивает установка (systemd / launchd).")
    pj = json.load(open(os.path.join(d, "project.json"), encoding="utf-8"))
    name = f"Tiberius - {pj.get('project') or 'tiberius'}"
    removed, failed = [], []
    for l in startup_links(d):
        if not on or "supervisor.pyw" not in l["target"]:
            try:
                os.remove(l["path"])
                if on:
                    removed.append(os.path.basename(l["path"]))
            except OSError as e:
                failed.append(f"{os.path.basename(l['path'])} ({e})")
    if on:
        q = lambda x: x.replace("'", "''")
        ps = ("$s=New-Object -ComObject WScript.Shell; "
              f"$l=$s.CreateShortcut((Join-Path $s.SpecialFolders('Startup') '{q(name)}.lnk')); $l.TargetPath='{q(pythonw(d))}'; "
              f"$l.Arguments='\"{q(os.path.join(d, 'supervisor.pyw'))}\"'; $l.WorkingDirectory='{q(d)}'; $l.Save()")
        c, o = I.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps], timeout=60)
        if c:
            raise RuntimeError("Ярлык не создался: " + o[-300:])
    if failed and on:
        raise RuntimeError("Не смог убрать из автозагрузки: " + ", ".join(failed) + ". Удалите вручную: Win+R → shell:startup.")
    return {"ok": True, "removed": [r for r in removed if r != name + ".lnk"]}


# ---------------------------------------------------------------- сеть студии и список установок
def lan_status(d):
    env = read_env(d)
    port = int(env.get("APP_LOCAL_PORT") or I.PORTS["app"])
    return {"on": env.get("APP_LAN") == "1", "url": f"http://{lan_ip()}:{port}/"}


def set_lan(d, on):
    """пускать ли в Tiberius из сети студии (APP_LAN=1 — приложение слушает не только этот компьютер)"""
    set_env(d, {"APP_LAN": "1" if on else "0"})
    os.utime(os.path.join(d, "bot.py"))
    return lan_status(d)


def forget(d):
    """убрать установку из менеджера (сам Tiberius и файлы не трогаю)"""
    p = os.path.join(conf_dir(), "installs.json")
    try:
        lst = json.load(open(p, encoding="utf-8"))
    except Exception:
        lst = []
    lst = [x for x in lst if os.path.abspath(x) != os.path.abspath(d)]
    json.dump(lst, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    try:  # чтобы installs() не нашёл её снова по папке по умолчанию
        pj = json.load(open(os.path.join(d, "project.json"), encoding="utf-8"))
        pj["hidden"] = True
        json.dump(pj, open(os.path.join(d, "project.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    except Exception:
        pass
    return {"ok": True}


# ---------------------------------------------------------------- доступ из интернета через сервер студии (relay/install.sh)
RELAY_CMD = "curl -fsSL https://your-server.example/tiberius-updates/relay/install.sh | sudo bash"


def set_env(d, values, remove=()):
    """поменять/добавить/убрать ключи .env, не трогая остальное"""
    envp = os.path.join(d, ".env")
    lines = open(envp, encoding="utf-8").read().splitlines() if os.path.exists(envp) else []
    out, seen = [], set()
    for ln in lines:
        k = ln.split("=", 1)[0].strip() if "=" in ln and not ln.lstrip().startswith("#") else None
        if k in remove:
            continue
        if k in values:
            out.append(f"{k}={values[k]}")
            seen.add(k)
        else:
            out.append(ln)
    out += [f"{k}={v}" for k, v in values.items() if k not in seen]
    open(envp, "w", encoding="utf-8").write("\n".join(out) + "\n")


def relay_ping(server, auth, timeout=10):
    req = urllib.request.Request(server.rstrip("/") + "/tiberius-app-tunnel/ping", headers={"Authorization": auth, "User-Agent": "tiberius-manager"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        j = json.load(r)
    if j.get("relay") != "tiberius":
        raise RuntimeError("по этому адресу не сервер Tiberius")
    return j


def remote_status(d):
    env = read_env(d)
    pub, tun, auth = env.get("APP_PUBLIC_URL"), env.get("APP_TUNNEL"), env.get("APP_TUNNEL_AUTH")
    out = {"configured": bool(pub and tun and auth), "url": pub, "cmd": RELAY_CMD}
    if env.get("TUNNEL_SERVER") and not pub:  # личная схема автора (сервер игры) — не трогаю, только показываю
        u = env["TUNNEL_SERVER"].replace("/tiberius-tunnel", "/tiberius-app/")
        out.update(legacy=u, url=u)
        try:
            with urllib.request.urlopen(urllib.request.Request(u + "api/hello", headers={"User-Agent": "tiberius-manager"}), timeout=15) as r:
                out.update(server_ok=True, online=bool(json.load(r).get("tiberius")))
        except urllib.error.HTTPError as e:  # 502/504 — ретранслятор жив, Tiberius не подключён; другое — отвечает сам Tiberius (старая версия без /api/hello)
            out.update(server_ok=True, online=e.code < 500, error=f"сервер ответил {e.code}")
        except Exception as e:
            out.update(server_ok=False, online=False, error=str(e)[:200])
    if out["configured"]:
        try:
            j = relay_ping(pub, auth)
            out.update(server_ok=True, online=j.get("tiberius_online", False))
        except Exception as e:
            out.update(server_ok=False, online=False, error=str(e)[:200])
    return out


def remote_connect(d, server, key):
    server = (server or "").strip().rstrip("/")
    if not re.match(r"^https://[^/\s]+$", server):
        raise RuntimeError("Адрес сервера — как его напечатала установка на сервере: https://…")
    key = (key or "").strip()
    if not key:
        raise RuntimeError("Нужен ключ — его напечатала установка на сервере.")
    import base64
    auth = "Basic " + base64.b64encode(f"studio:{key}".encode()).decode()
    try:
        relay_ping(server, auth)
    except urllib.error.HTTPError as e:
        raise RuntimeError("Ключ не подходит." if e.code == 401 else f"Сервер ответил {e.code} — это точно сервер Tiberius?")
    except Exception as e:
        raise RuntimeError(f"Сервер не отвечает ({e.__class__.__name__}). Проверьте адрес и что установка на сервере закончилась словом «Готово».")
    set_env(d, {"APP_TUNNEL": server + "/tiberius-app-tunnel", "APP_TUNNEL_AUTH": auth, "APP_PUBLIC_URL": server + "/"})
    os.utime(os.path.join(d, "bot.py"))  # перезапуск — Tiberius начнёт ходить на сервер
    return {"url": server + "/"}


def remote_disconnect(d):
    set_env(d, {}, remove=("APP_TUNNEL", "APP_TUNNEL_AUTH", "APP_PUBLIC_URL"))
    os.utime(os.path.join(d, "bot.py"))
    return {"ok": True}


# ---------------------------------------------------------------- люди
def users(d):
    """все, кто пользуется: входы приложения (app.py list) + гости Telegram из users.json бота"""
    c, o = I.run([console_python(d), "app.py", "list"], cwd=d, timeout=60)
    out = []
    for ln in o.splitlines():
        m = re.match(r"^(\S+)\s+(.+?)\s+uid=(\d+)(\s+← администратор)?\s*$", ln)
        if m:
            out.append({"login": m.group(1), "name": m.group(2).strip(), "uid": int(m.group(3)), "admin": bool(m.group(4)), "via": "app"})
    if c and not out:
        raise RuntimeError("Не получилось прочитать входы приложения: " + o.strip()[-300:])
    seen = {u["uid"] for u in out}
    try:
        bu = json.load(open(os.path.join(d, "users.json"), encoding="utf-8"))
    except Exception:
        bu = {}
    try:
        owners = {int(x) for x in re.findall(r"\d+", open(os.path.join(d, "owner.txt"), encoding="utf-8").read())}
    except Exception:
        owners = set()
    for k, v in bu.items():
        if k.isdigit() and int(k) not in seen:
            out.append({"login": None, "uid": int(k), "name": v.get("name") or f"id {k}", "admin": int(k) in owners, "via": "telegram"})
    return out


def del_guest(d, uid):
    """убрать гостя Telegram (users.json бота)"""
    up = os.path.join(d, "users.json")
    bu = json.load(open(up, encoding="utf-8"))
    if bu.pop(str(int(uid)), None) is None:
        raise RuntimeError("Такого гостя уже нет.")
    tmp = up + ".tmp"
    json.dump(bu, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    os.replace(tmp, up)
    return {"ok": True}


def add_user(d, name, perms, admin=False):
    name = (name or "").strip()
    if not name:
        raise RuntimeError("Нужно имя.")
    cmd = [console_python(d), "app.py", "adduser", name] + (["--owner"] if admin else ["--perms", ",".join(perms or ["chat"])])
    c, o = I.run(cmd, cwd=d, timeout=60)
    lg, pw = re.search(r"Логин:\s*(\S+)", o), re.search(r"Пароль:\s*(\S+)", o)
    if c or not (lg and pw):
        raise RuntimeError("Не получилось: " + o[-300:])
    return {"login": lg.group(1), "password": pw.group(1)}


def qr_login(d, login):
    """QR для входа с телефона без пароля: одноразовый код (3 минуты) + адреса, по которым телефон дойдёт до Tiberius"""
    if not re.fullmatch(r"[a-z0-9]{1,32}", login or ""):
        raise RuntimeError("Нет логина.")
    c, o = I.run([console_python(d), "app.py", "qr", login], cwd=d, timeout=60)
    m = re.search(r"QR:\s*([\w-]+)", o)
    if c or not m:
        raise RuntimeError("Не получилось: " + o[-300:])
    env, urls = read_env(d), []
    pub = env.get("APP_PUBLIC_URL") or (env["TUNNEL_SERVER"].replace("/tiberius-tunnel", "/tiberius-app/") if env.get("TUNNEL_SERVER") else "")
    if pub:
        urls.append({"where": "из интернета", "url": pub.rstrip("/") + "/"})
    lan = lan_status(d)
    if lan["on"]:
        urls.append({"where": "в сети студии", "url": lan["url"]})
    if not urls:
        raise RuntimeError("Телефону некуда идти: включите «В сети студии» или «Из интернета» ниже на этой странице.")
    return {"code": m.group(1), "ttl": 180, "urls": urls}


def knocks(d):
    """кто стучится из приложения (knocks.json пишет app.py) — ждут ответа не дольше 48 часов"""
    try:
        k = json.load(open(os.path.join(d, "knocks.json"), encoding="utf-8"))
    except Exception:
        return []
    try:
        bu = json.load(open(os.path.join(d, "users.json"), encoding="utf-8"))
    except Exception:
        bu = {}
    now = time.time()
    return sorted(({"uid": v["uid"], "name": v.get("name", ""), "ago": int(now - v.get("t", now))} for v in k.values()
                   if v.get("state") == "pending" and now - v.get("t", 0) < 48 * 3600 and str(v["uid"]) not in bu), key=lambda x: x["ago"])


def knock_answer(d, uid, ok, perms=None):
    """«Пустить» — запись в users.json бота (устройство само получит вход); «Нет» — отметка в knocks.json"""
    uid = int(uid)
    kp = os.path.join(d, "knocks.json")
    k = json.load(open(kp, encoding="utf-8"))
    hit = [v for v in k.values() if v.get("uid") == uid]
    if not hit:
        raise RuntimeError("Этот запрос уже решён или устарел.")
    if ok:
        up = os.path.join(d, "users.json")
        try:
            bu = json.load(open(up, encoding="utf-8"))
        except FileNotFoundError:
            bu = {}
        want = set(perms or ["chat"])
        bu[str(uid)] = {"name": hit[0].get("name", ""), "perms": {p: p in want for p in ("chat", "draw", "search", "kb")}}
        tmp = up + ".tmp"
        json.dump(bu, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        os.replace(tmp, up)
    else:
        for v in hit:
            v["state"] = "denied"
        tmp = kp + ".tmp"
        json.dump(k, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        os.replace(tmp, kp)
    return {"ok": True}


def del_user(d, login):
    c, o = I.run([console_python(d), "app.py", "deluser", login], cwd=d, timeout=60)
    if c:
        raise RuntimeError(o[-300:])
    return {"ok": True}


# ---------------------------------------------------------------- клиент: другой компьютер в сети студии
def hello(url, timeout=1.5):
    try:
        with urllib.request.urlopen(urllib.request.Request(url.rstrip("/") + "/api/hello", headers={"User-Agent": "tiberius-manager"}), timeout=timeout) as r:
            j = json.load(r)
            return j if j.get("tiberius") else None
    except Exception:
        return None


def scan(ports=(8095, 8096, 8097)):
    """Tiberius в той же сети /24: стучусь на порты приложения, отвечает /api/hello — наш"""
    ip = lan_ip()
    hosts = ["127.0.0.1"] + ([f"{ip.rsplit('.', 1)[0]}.{i}" for i in range(1, 255)] if not ip.startswith("127.") else [])

    def knock(hp):
        h, p = hp
        s = socket.socket()
        s.settimeout(0.35)
        try:
            if s.connect_ex((h, p)) != 0:
                return None
        finally:
            s.close()
        j = hello(f"http://{h}:{p}")
        return {"url": f"http://{h}:{p}/", "name": j["name"], "version": j.get("version", ""), "here": h in (ip, "127.0.0.1"), "port": p} if j else None

    found = []
    with ThreadPoolExecutor(96) as ex:
        for r in ex.map(knock, [(h, p) for h in hosts for p in ports]):
            if not r:
                continue
            if r["here"]:  # этот же компьютер: показываю один раз, адресом в сети (его и вводят другие)
                if any(f["here"] and f["port"] == r["port"] for f in found):
                    continue
                r["url"] = f"http://{ip}:{r['port']}/"
            found.append(r)
    return {"me": ip, "found": found}


def browser():
    for c in _browsers():
        if c and os.path.exists(c):
            return c
    return None


def _browsers():
    if I.OS == "windows":
        pf = [os.environ.get(k, "") for k in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
        return [os.path.join(b, *p) for b in pf if b for p in (("Microsoft", "Edge", "Application", "msedge.exe"), ("Google", "Chrome", "Application", "chrome.exe"))]
    if I.OS == "mac":
        return ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"]
    return [shutil.which(n) for n in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge")]


def app_args(url):
    prof = os.path.join(os.environ.get("LOCALAPPDATA") or conf_dir(), "Tiberius", "client-profile")
    return [f"--app={url}", f"--user-data-dir={prof}", "--no-first-run", "--window-size=1100,860"], prof


def open_app(url):
    """чат Tiberius отдельным окном (Edge/Chrome --app); нет браузера — пусть откроет вкладка"""
    exe = browser()
    if not exe:
        return {"ok": False}
    subprocess.Popen([exe] + app_args(url)[0])
    return {"ok": True}


def rename_old_links():
    """с 1.4.12 программа называется просто «Tiberius»: старый ярлык «Tiberius — менеджер» переименовываю
    (установщик это делает сам, а у тех, кто обновился кнопкой, ярлык остался старый)"""
    if I.OS != "windows":
        return
    ps = ("$s=New-Object -ComObject WScript.Shell; foreach($t in @($s.SpecialFolders('Desktop'),(Join-Path $s.SpecialFolders('Programs') 'Tiberius'))){"
          "$o=Join-Path $t 'Tiberius — менеджер.lnk'; $n=Join-Path $t 'Tiberius.lnk'; "
          "if(Test-Path -LiteralPath $o){ if(Test-Path -LiteralPath $n){Remove-Item -LiteralPath $o} else {Rename-Item -LiteralPath $o -NewName 'Tiberius.lnk'} } }")
    try:
        I.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps], timeout=60)
    except Exception:
        pass


def make_shortcut(url, title, autostart=False):
    """ярлык-окно чата: рабочий стол + «Пуск» (+ автозагрузка)"""
    exe, (args, prof) = browser(), app_args(url)
    title = re.sub(r'[\\/:*?"<>|]+', "", title)
    ico = os.path.join(os.path.dirname(I.REPO), "tiberius.ico")
    if I.OS == "windows":
        if not exe:
            raise RuntimeError("Не нашёл Edge или Chrome — поставьте любой из них.")
        q = lambda s: s.replace("'", "''")
        targets = "@($s.SpecialFolders('Desktop'),$s.SpecialFolders('Programs')" + (",$s.SpecialFolders('Startup')" if autostart else "") + ")"
        ps = ("$s=New-Object -ComObject WScript.Shell; foreach($t in " + targets + "){"
              f"$l=$s.CreateShortcut((Join-Path $t '{q(title)}.lnk')); $l.TargetPath='{q(exe)}'; "
              f"$l.Arguments='--app={q(url)} --user-data-dir=\"{q(prof)}\" --no-first-run --window-size=1100,860'; "
              + (f"$l.IconLocation='{q(ico)}'; " if os.path.exists(ico) else "") + "$l.Save()}")
        c, o = I.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps], timeout=60)
        if c:
            raise RuntimeError("Ярлык не создался: " + o[-300:])
        return ["рабочий стол", "меню «Пуск»"] + (["автозагрузка"] if autostart else [])
    if I.OS == "linux":
        cmd = f'{exe} --app={url} --user-data-dir="{prof}" --no-first-run' if exe else f"xdg-open {url}"
        body = f"[Desktop Entry]\nType=Application\nName={title}\nExec={cmd}\nTerminal=false\n"
        made = []
        for p in [os.path.expanduser("~/.local/share/applications"), os.path.expanduser("~/Desktop")] + ([os.path.expanduser("~/.config/autostart")] if autostart else []):
            os.makedirs(p, exist_ok=True)
            f = os.path.join(p, re.sub(r"\W+", "-", title.lower()) + ".desktop")
            open(f, "w").write(body)
            os.chmod(f, 0o755)
            made.append(p)
        return made
    return ["на Mac — откройте адрес в Safari и «Файл → Добавить в Dock»"]


def client_install(url, name, autostart=False):
    """ярлык «Tiberius — <имя>»: окно приложения без адресной строки, свой профиль (вход запоминается)"""
    url = url.strip()
    if not re.match(r"^https?://[^/\s]+(/\S*)?$", url):
        raise RuntimeError("Адрес вида http://192.168.1.20:8095/ или https://сервер/путь/")
    url = url.rstrip("/") + "/"
    j = hello(url, timeout=4)
    if not j:
        raise RuntimeError(f"По адресу {url} Tiberius не ответил. Проверьте, что компьютер с Tiberius включён, и что брандмауэр Windows на нём пускает приложение в частную сеть.")
    name = (name or j["name"] or "Tiberius").strip()
    made = make_shortcut(url, f"Tiberius — {name}", autostart)
    json.dump({"url": url, "name": name}, open(os.path.join(conf_dir(), "client.json"), "w", encoding="utf-8"), ensure_ascii=False)
    return {"url": url, "name": name, "made": made}


def client_info():
    try:
        return json.load(open(os.path.join(conf_dir(), "client.json"), encoding="utf-8"))
    except Exception:
        return None
