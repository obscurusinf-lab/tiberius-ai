# -*- coding: utf-8 -*-
"""Переключатель распознавания речи: GigaAM-v4 <-> Whisper (STT_ENGINE в .env). Запускают voice-gigaam.bat и voice-whisper.bat.

  python stt_switch.py gigaam    — ставит GigaAM в окружение голоса (TTS_PY из .env), проверяет импорт и только потом пишет STT_ENGINE=gigaam
  python stt_switch.py whisper   — пишет STT_ENGINE=whisper (ничего не удаляет)

Правится одна строка STT_ENGINE, остальные байты .env не меняются; перед правкой — копия .env.bak-<время>.
Код выхода: 0 — .env изменён (нужен перезапуск), 10 — уже так и стоит, 1 — ошибка (.env не тронут).
"""
import os
import re
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
KEY = "STT_ENGINE"
DEFAULT_PY = r"C:\AI\tts\venv\Scripts\python.exe"
GIGAAM_ZIP = "https://github.com/salute-developers/GigaAM/archive/e9bbf2e773eedd217c6f0d3b89b9728c41332b7d.zip"
IMPORT_CHECK = "import gigaam, hydra, omegaconf, sentencepiece, tqdm, soundfile, torchaudio; from gigaam import load_model; print('ok')"
LINE = re.compile(rb"^[ \t]*" + KEY.encode() + rb"[ \t]*=")


def say(*a):
    print(*a, flush=True)


# ---------- .env: правка одной строки ----------
def set_env_line(data, value, key=KEY):
    """bytes .env → (новые bytes, изменилось ли). Все активные строки KEY=… получают значение; нет такой — строка добавляется в конец.
    Остальное (в т.ч. BOM, комментарии, переводы строк) не меняется."""
    lines = data.splitlines(keepends=True)
    pat = re.compile(rb"^[ \t]*" + re.escape(key.encode()) + rb"[ \t]*=")
    eol = b"\r\n" if b"\r\n" in data or not data else b"\n"
    new, found = [], False
    for ln in lines:
        if pat.match(ln):
            found = True
            end = ln[len(ln.rstrip(b"\r\n")):] or eol
            new.append(key.encode() + b"=" + value.encode() + end)
        else:
            new.append(ln)
    if not found:
        if new and not new[-1].endswith((b"\n", b"\r")):
            new[-1] += eol
        new.append(key.encode() + b"=" + value.encode() + eol)
    out = b"".join(new)
    return out, out != data


def read_env_value(data, key=KEY):
    """значение последней активной строки KEY=… (как load_env в bot.py) или None"""
    v = None
    for ln in data.decode("utf-8-sig", "replace").splitlines():
        ln = ln.strip()
        if ln and not ln.startswith("#") and "=" in ln:
            k, val = ln.split("=", 1)
            if k.strip() == key:
                v = val.strip()
    return v


def write_env(path, value):
    """→ True, если файл изменён. Копия .env.bak-<время> рядом; запись через временный файл."""
    data = open(path, "rb").read()
    out, changed = set_env_line(data, value)
    if not changed:
        return False
    bak = f"{path}.bak-{time.strftime('%Y%m%d-%H%M%S')}"
    shutil.copy2(path, bak)
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(out)
    os.replace(tmp, path)
    say(f"    копия старого .env: {bak}")
    return True


# ---------- установка GigaAM в окружение голоса ----------
TORCH_VER = re.compile(r"^\d+\.\d+(?:\.\d+)?(?:\+\w+)?$")


def clean_out(out):
    """stdout/stderr процесса → текст с обычными переводами строк.
    На Windows capture_output даёт \r\n; якорь $ в re.M стоит только перед \n, поэтому «2.11.0+cu128\r» не совпадает."""
    if isinstance(out, bytes):
        out = out.decode("utf-8", "replace")
    elif not isinstance(out, str):
        out = str(out)
    return out.replace("\r\n", "\n").replace("\r", "\n")


def torch_version(text):
    """последняя строка, похожая на версию PyTorch (2.11.0+cu128), без предупреждений из stderr"""
    found = [ln.strip() for ln in clean_out(text).splitlines() if TORCH_VER.match(ln.strip())]
    return found[-1] if found else ""


def has_line(text, word="ok"):
    """в выводе есть отдельная строка word (не «book» и не «not ok»); \r не мешает"""
    return word in (ln.strip() for ln in clean_out(text).splitlines())


def _run(cmd, runner, timeout=3600):
    try:
        r = runner(cmd, capture_output=True, timeout=timeout)
    except Exception as e:  # нет файла, таймаут
        return 1, repr(e)
    out = (r.stdout or b"") + (r.stderr or b"")
    return r.returncode, clean_out(out)


def torchaudio_cmd(py, torch_version):
    """pip-команда для torchaudio в тон установленному torch (без --no-deps pip тронул бы сам torch)"""
    base, _, local = torch_version.strip().partition("+")
    cmd = [py, "-m", "pip", "install", "--disable-pip-version-check", "-q", "--no-deps", f"torchaudio=={base}"]
    if local.startswith("cu") or local == "cpu":
        cmd += ["--index-url", f"https://download.pytorch.org/whl/{local}"]
    return cmd


def install_gigaam(py, runner=subprocess.run):
    """→ (получилось, сообщение). Ничего не меняет в .env."""
    if not os.path.exists(py):
        return False, f"Не нашёл окружение голоса: {py}. Голос ещё не установлен? Путь задаётся строкой TTS_PY в .env."
    pip = [py, "-m", "pip", "install", "--disable-pip-version-check", "-q"]
    c, o = _run([py, "-c", "import torch; print(torch.__version__)"], runner, 180)
    if c:
        return False, "В окружении голоса нет PyTorch — GigaAM без него не работает. Сначала нужен установленный голос (download-voice.bat / установщик).\n" + o[-400:]
    tver = torch_version(o)
    if not tver:
        return False, "Не смог узнать версию PyTorch в окружении голоса:\n" + o[-400:]
    c, o = _run([py, "-c", IMPORT_CHECK], runner, 300)
    if not c and has_line(o):
        say("    GigaAM уже установлена и импортируется — пропускаю установку")
        return True, "уже установлена"
    c, _ = _run([py, "-c", "import torchaudio"], runner, 180)
    if c:
        say("    ставлю torchaudio (того же выпуска, что и torch)…")
        c, o = _run(torchaudio_cmd(py, tver), runner)
        if c:
            return False, "torchaudio не встал:\n" + o[-600:]
    say("    ставлю GigaAM (код Сбера с GitHub, без лишних зависимостей)…")
    c, o = _run(pip + ["--no-deps", GIGAAM_ZIP], runner)
    if c:
        return False, "GigaAM не скачалась или не собралась (нужен интернет и доступ к github.com):\n" + o[-600:]
    say("    ставлю мелкие зависимости (hydra-core, omegaconf, sentencepiece, tqdm, soundfile)…")
    c, o = _run(pip + ["hydra-core==1.3.*", "omegaconf==2.3.*", "sentencepiece", "tqdm", "soundfile"], runner)
    if c:
        return False, "Зависимости GigaAM не встали:\n" + o[-600:]
    say("    проверяю, что GigaAM запускается…")
    c, o = _run([py, "-c", IMPORT_CHECK], runner, 300)
    if c or not has_line(o):
        return False, "GigaAM поставилась, но не импортируется:\n" + o[-800:]
    return True, "установлена"


# ---------- команды ----------
def env_path(args):
    for i, a in enumerate(args):
        if a == "--env" and i + 1 < len(args):
            return args[i + 1]
    return os.path.join(HERE, ".env")


def cmd_gigaam(env, runner=subprocess.run):
    if not os.path.exists(env):
        say(f"Не нашёл {env}. Запускай из папки Тиберия (там, где .env).")
        return 1
    py = read_env_value(open(env, "rb").read(), "TTS_PY") or DEFAULT_PY
    say(f"Включаю GigaAM. Окружение голоса: {py}")
    ok, msg = install_gigaam(py, runner)
    if not ok:
        say("\nНЕ ВЫШЛО: " + msg)
        say("\nНастройки не менял — Тиберий остаётся на Whisper, всё работает как раньше.")
        return 1
    if not write_env(env, "gigaam"):
        say("GigaAM уже включена (STT_ENGINE=gigaam). Менять нечего.")
        return 10
    say("Готово: GigaAM установлена, в .env стоит STT_ENGINE=gigaam. Сейчас Тиберий перезапустится.")
    say("Веса (~0.5 ГБ) скачаются при первой голосовой фразе — первая может занять около минуты.")
    return 0


def cmd_whisper(env):
    if not os.path.exists(env):
        say(f"Не нашёл {env}. Запускай из папки Тиберия (там, где .env).")
        return 1
    if not write_env(env, "whisper"):
        say("Уже стоит Whisper (STT_ENGINE=whisper). Менять нечего.")
        return 10
    say("Готово: в .env стоит STT_ENGINE=whisper — распознаёт Whisper, как раньше. GigaAM не удалялась. Сейчас Тиберий перезапустится.")
    return 0


def main(argv):
    if not argv or argv[0] not in ("gigaam", "whisper"):
        say(__doc__)
        return 1
    env = env_path(argv)
    try:
        return cmd_gigaam(env) if argv[0] == "gigaam" else cmd_whisper(env)
    except Exception as e:
        say(f"\nНЕ ВЫШЛО: непредвиденная ошибка {e!r}. .env мог остаться как был — копия лежит рядом (.env.bak-…).")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
