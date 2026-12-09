#!/usr/bin/env python3
"""Выпуск обновления Tiberius для заказчиков (обновления изнутри программы, без нового .exe).

    python studio/release.py keygen [--key ПУТЬ]           — новый ключ подписи (один раз; публичный — в bot.py UPDATE_PUBKEY)
    python studio/release.py publish --out ПАПКА [--key ПУТЬ] [--notes "что нового"]

Версия берётся из bot.py (CODE_VERSION) — поднять её перед выпуском.
publish кладёт в ПАПКУ: v/<версия>/<файлы>, manifest.json и manifest.sig (Ed25519).
ПАПКА — deploy/tiberius-updates в репозитории server-repo: после пуша в main
сервер сам подхватит (Caddy отдаёт её по https://<сервер>/tiberius-updates/).
Хранятся две последние версии. Закрытый ключ — не в git: на ноуте автора C:\\AI\\release\\tiberius-release.key.
"""
import argparse, datetime, hashlib, json, os, re, shutil, sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import ed25519_min as E  # noqa: E402

# что обновляется у заказчика — ровно то, что ставит install.py (install_code), кроме личной базы
FILES = ["bot.py", "app.py", "tts_server.py", "tiberius_app.pyw", "supervisor.pyw", "rollback.py", "rollback.bat", "РЕМОНТ.md", "CHANGES.md",
         # модули, которые бот подключает сам: без них выпуск обновлял bot.py, а stats.py оставался старым (09.12: пустые «Приборы» в программе)
         "stats.py", "llm_switch.py", "stt_switch.py", "tunnel.py"]
DIRS = ["web"]
# менеджер (studio/) обновляется тем же выпуском: у заказчика он лежит в папке программы, отдельно от проекта
MANAGER = ["install.py", "install_gui.py", "manager.py", "gui.html", "catalog.json", "ed25519_min.py", "README.md", "install.bat", "install.sh"]
DEFAULT_KEY = os.path.expanduser("~/.tiberius/release.key")


def scrubber():
    """tools/scrub.py (есть только в рабочем репо): названия сценариев, имена, личное — в выпуск не пускаем"""
    p = os.path.join(REPO, "tools", "scrub.py")
    if not os.path.exists(p):
        return None
    import importlib.util
    spec = importlib.util.spec_from_file_location("scrub", p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def code_version():
    m = re.search(r'^CODE_VERSION = "([\d.]+)"', open(os.path.join(REPO, "bot.py"), encoding="utf-8").read(), re.M)
    if not m:
        raise SystemExit("в bot.py нет строки CODE_VERSION = \"x.y.z\"")
    return m.group(1)


def file_list():
    out = [f for f in FILES if os.path.exists(os.path.join(REPO, f))]
    for d in DIRS:
        for root, dirs, names in os.walk(os.path.join(REPO, d)):
            dirs[:] = [x for x in dirs if x != "__pycache__"]
            for n in names:
                out.append(os.path.relpath(os.path.join(root, n), REPO).replace("\\", "/"))
    return sorted(out)


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def publish(a):
    key = bytes.fromhex(open(a.key).read().strip())
    pub = E.public_key(key).hex()
    src = open(os.path.join(REPO, "bot.py"), encoding="utf-8").read()
    if f'UPDATE_PUBKEY = "{pub}"' not in src:
        raise SystemExit(f"ключ не совпадает с UPDATE_PUBKEY в bot.py — клиенты отвергнут выпуск. Публичный этого ключа: {pub}")
    ver = code_version()
    nsi = re.search(r'!define VERSION "([\d.]+)"', open(os.path.join(HERE, "setup", "tiberius-studio.nsi"), encoding="utf-8").read())
    if nsi and nsi.group(1) != ver:
        raise SystemExit(f"studio/setup/tiberius-studio.nsi: VERSION {nsi.group(1)}, а CODE_VERSION {ver} — подними обе")
    out = os.path.abspath(a.out)
    vdir = os.path.join(out, "v", ver)
    if os.path.exists(os.path.join(out, "manifest.json")):
        old = json.load(open(os.path.join(out, "manifest.json"), encoding="utf-8"))
        if [int(x) for x in old["version"].split(".")] >= [int(x) for x in ver.split(".")] and not a.force:
            raise SystemExit(f"на сервере уже {old['version']} — подними CODE_VERSION в bot.py (или --force, чтобы перевыпустить ту же)")
    shutil.rmtree(vdir, ignore_errors=True)
    files = {}
    for rel in file_list():
        dst = os.path.join(vdir, *rel.split("/"))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(os.path.join(REPO, *rel.split("/")), dst)
        files[rel] = {"sha256": sha(dst), "size": os.path.getsize(dst)}
    mgr = {}
    for rel in MANAGER:
        src = os.path.join(HERE, rel)
        if os.path.exists(src):
            dst = os.path.join(vdir, "studio", rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)
            mgr[rel] = {"sha256": sha(dst), "size": os.path.getsize(dst)}
    shutil.copy2(os.path.join(HERE, "catalog.json"), os.path.join(vdir, "catalog.json"))
    cat = {"sha256": sha(os.path.join(vdir, "catalog.json")), "size": os.path.getsize(os.path.join(vdir, "catalog.json"))}
    notes = a.notes or changes_for(ver)
    if not notes:
        raise SystemExit(f"нет описания {ver}: допиши раздел «## {ver} — дата» в CHANGES.md (или --notes)")
    try:  # история: что было в прошлых выпусках — программа покажет всё, что человек пропустил
        hist = json.load(open(os.path.join(out, "manifest.json"), encoding="utf-8")).get("history", [])
    except Exception:
        hist = []
    hist = [h for h in hist if h.get("version") != ver]
    S = scrubber()
    if S:  # описания прошлых выпусков тоже чистим: их видит каждый, кто скачает manifest.json
        hist = [dict(h, notes=S.scrub(h.get("notes") or "")) for h in hist]
        hits = S.scan(vdir, skip=(), public=False) + [("manifest: notes", i, w) for i, w in S.scan_text(notes)]
        if hits:
            shutil.rmtree(vdir, ignore_errors=True)
            raise SystemExit("в выпуске запрещённые слова (tools/scrub.py) — не выпускаю:\n" +
                             "\n".join("  %s:%s  %s" % h for h in hits[:30]))
    hist.insert(0, {"version": ver, "date": datetime.datetime.now().strftime("%Y-%m-%d"), "notes": notes})
    man = {"history": hist[:40], "product": "tiberius", "version": ver, "manager": mgr, "catalog": cat, "date": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
           "notes": notes, "base": f"v/{ver}/", "files": files}
    if getattr(a, "source", None):
        repo, _, commit = a.source.partition("@")
        if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo) or not re.fullmatch(r"[0-9a-f]{40}", commit):
            raise SystemExit("--source: нужно owner/repo@<полный sha коммита>")
        man["source"] = {"repo": repo, "commit": commit, "url": f"https://github.com/{repo}/tree/{commit}"}
    body = json.dumps(man, ensure_ascii=False, indent=1, sort_keys=True).encode("utf-8")
    open(os.path.join(out, "manifest.json"), "wb").write(body)
    open(os.path.join(out, "manifest.sig"), "w").write(E.sign(key, body).hex() + "\n")
    assert E.verify(bytes.fromhex(pub), body, bytes.fromhex(open(os.path.join(out, "manifest.sig")).read().strip()))
    rel_dir = os.path.join(out, "relay")  # сервер студии ставится командой curl …/relay/install.sh | sudo bash — всегда последняя версия
    os.makedirs(rel_dir, exist_ok=True)
    for f in ("install.sh", "relay.py"):
        shutil.copy2(os.path.join(REPO, "relay", f), os.path.join(rel_dir, f))
    vers = sorted(os.listdir(os.path.join(out, "v")), key=lambda v: [int(x) for x in v.split(".")])
    for old in vers[:-2]:  # держим две последние
        shutil.rmtree(os.path.join(out, "v", old))
    print(f"выпуск {ver}: {len(files)} файлов → {out}\nтеперь закоммить и запушь {out} (репозиторий server-repo)")


def changes_for(ver):
    """раздел «## ver — …» из CHANGES.md без заголовка"""
    try:
        t = open(os.path.join(REPO, "CHANGES.md"), encoding="utf-8").read()
    except OSError:
        return ""
    m = re.search(r"^## " + re.escape(ver) + r"\b[^\n]*\n(.*?)(?=^## |\Z)", t, re.M | re.S)
    return m.group(1).strip() if m else ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["keygen", "publish"])
    ap.add_argument("--key", default=DEFAULT_KEY)
    ap.add_argument("--out")
    ap.add_argument("--notes")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--source", help="owner/repo@commit открытого кода этого выпуска: программа покажет ссылку, "
                                     "tools/verify_release.py сверит каждый файл с GitHub")
    a = ap.parse_args()
    if a.cmd == "keygen":
        if os.path.exists(a.key):
            raise SystemExit(f"{a.key} уже есть — не перезаписываю (старые установки знают только его публичный ключ)")
        os.makedirs(os.path.dirname(a.key), exist_ok=True)
        k = os.urandom(32)
        open(a.key, "w").write(k.hex() + "\n")
        print("закрытый ключ:", a.key, "\nпубличный (в bot.py UPDATE_PUBKEY):", E.public_key(k).hex())
    else:
        if not a.out:
            raise SystemExit("--out ПАПКА (deploy/tiberius-updates в server-repo)")
        publish(a)


if __name__ == "__main__":
    main()
