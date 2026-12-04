#!/usr/bin/env python3
"""Проверить выпуск Tiberius на сервере обновлений: подпись и что каждый файл — ровно тот, что лежит в открытом репо на GitHub.

    python3 tools/verify_release.py                       — сервер из studio/install.py (TIBERIUS_UPDATE_URL)
    python3 tools/verify_release.py --url https://…/tiberius-updates/open

Что делает:
  1. Скачивает manifest.json и manifest.sig, проверяет подпись ключом из bot.py (UPDATE_PUBKEY).
  2. Для каждого файла выпуска: скачивает его с сервера и тот же файл с GitHub из коммита, указанного в выпуске
     (manifest.source), и сравнивает sha256 с манифестом. Не совпал хоть один байт — «НЕ СОВПАДАЕТ» и код выхода 1.
Только стандартная библиотека Python.
"""
import argparse, hashlib, json, os, re, sys, urllib.parse, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "studio"))
import ed25519_min as E  # noqa: E402


def get(url, timeout=120):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "tiberius-verify"}), timeout=timeout) as r:
        return r.read()


def default_url():
    os.environ.setdefault("TIBERIUS_UPDATE_URL", "")
    try:
        import install as I
        return I.UPDATE_URL
    except Exception:
        return ""


def pubkey():
    m = re.search(r'^UPDATE_PUBKEY = "([0-9a-f]{64})"', open(os.path.join(ROOT, "bot.py"), encoding="utf-8").read(), re.M)
    if not m:
        raise SystemExit("в bot.py нет UPDATE_PUBKEY")
    return m.group(1)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default=None, help="адрес канала обновлений")
    ap.add_argument("--pubkey", default=None, help="публичный ключ (hex); по умолчанию — UPDATE_PUBKEY из bot.py")
    ap.add_argument("--raw", default="https://raw.githubusercontent.com", help="откуда брать файлы репозитория")
    a = ap.parse_args(argv)
    base = (a.url or default_url()).rstrip("/")
    if not base:
        raise SystemExit("не знаю адрес сервера обновлений: укажите --url")
    body = get(base + "/manifest.json")
    sig = bytes.fromhex(get(base + "/manifest.sig").decode().strip())
    if not E.verify(bytes.fromhex(a.pubkey or pubkey()), body, sig):
        print("ПОДПИСЬ НЕ СХОДИТСЯ: выпуск подписан не ключом автора или повреждён")
        return 1
    man = json.loads(body)
    print(f"подпись: верна · выпуск {man.get('version')} от {man.get('date')}")
    src = man.get("source") or {}
    if not (src.get("repo") and src.get("commit")):
        print("в выпуске не указан коммит открытого кода — сверить с GitHub нечего")
        return 1
    print(f"код: https://github.com/{src['repo']}/tree/{src['commit']}")
    items = [(rel, rel, meta) for rel, meta in man.get("files", {}).items()]
    items += [("studio/" + rel, "studio/" + rel, meta) for rel, meta in man.get("manager", {}).items()]
    if man.get("catalog"):
        items.append(("catalog.json", "studio/catalog.json", man["catalog"]))
    bad = 0
    for on_server, in_repo, meta in sorted(items):
        a_ = hashlib.sha256(get(base + "/" + man["base"] + urllib.parse.quote(on_server))).hexdigest()
        b_ = hashlib.sha256(get(f"{a.raw.rstrip('/')}/{src['repo']}/{src['commit']}/{urllib.parse.quote(in_repo)}")).hexdigest()
        ok = a_ == b_ == meta["sha256"]
        bad += not ok
        print(("  совпадает      " if ok else "  НЕ СОВПАДАЕТ   ") + in_repo)
    print(f"итог: {len(items) - bad} из {len(items)} файлов совпадают с GitHub" + ("" if not bad else " — СТАВИТЬ НЕЛЬЗЯ"))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
