"""Снимок закрытых документов: какие сценарии уже лежат в базе — те видит только хозяин (2026-12-06).

Запуск один раз рядом с bot.py:  python tools/kb_private_snapshot.py [папка_бота] [--force]
Берёт все документы из scenes.db (разобранные сценарии), которые есть в knowledge/, и пишет kb_private_list.json:
путь, размер и sha256 каждого. Файл живёт только на этой машине (в .gitignore), на GitHub не попадает.
Новые сценарии, загруженные позже, в список не входят — для них обычные права.
Печатает только количество, без названий.
"""
import hashlib
import json
import os
import sqlite3
import sys
import time


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def snapshot(here, force=False):
    out = os.path.join(here, "kb_private_list.json")
    if os.path.exists(out) and not force:
        n = len(json.load(open(out, encoding="utf-8")).get("files", []))
        print(f"список уже есть ({n} файлов) — не трогаю; заново: --force")
        return n
    db = sqlite3.connect(os.path.join(here, "scenes.db"))
    docs = sorted({r[0] for r in db.execute("SELECT DISTINCT doc FROM scenes")})
    db.close()
    files = []
    for d in docs:
        p = os.path.join(here, "knowledge", *d.split("/"))
        if os.path.isfile(p):
            files.append({"path": d, "size": os.path.getsize(p), "sha256": sha256(p)})
    tmp = out + ".tmp"
    json.dump({"created": time.strftime("%Y-%m-%d %H:%M:%S"), "files": files}, open(tmp, "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    os.replace(tmp, out)
    print(f"закрытых документов: {len(files)} (сценариев в scenes.db: {len(docs)})")
    return len(files)


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    here = os.path.abspath(args[0]) if args else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    snapshot(here, "--force" in sys.argv)
