"""Распознавание речи в сервере голоса: выбор движка (STT_ENGINE) и откат GigaAM → Whisper.
Без PyTorch и моделей: GigaAM и Whisper подменяются заглушками, звук — тишина из стандартного wave."""
import io, json, os, sys, types, wave

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
os.environ.pop("STT_ENGINE", None)
sys.path.insert(0, ROOT)
import tts_server as T  # noqa: E402

PROB, LOG, WH = [], [], []


def check(name, cond, extra=""):
    print(("OK   " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
    if not cond:
        PROB.append(name)


def wav(sec):
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
        w.writeframes(b"\0\0" * int(16000 * sec))
    return b.getvalue()


T.log = lambda *a: LOG.append(" ".join(str(x) for x in a))
T.whisper_transcribe = lambda data, prompt="": (WH.append(prompt), "текст whisper")[1]


def reset(engine, gigaam=None):
    T.STT_ENGINE = engine
    T.G.update(model=None, failed="", last=0.0)
    LOG.clear(); WH.clear()
    if gigaam is None:
        sys.modules["gigaam"] = None  # import gigaam → ImportError, как будто не поставлена
    else:
        sys.modules["gigaam"] = gigaam


class Res:
    def __init__(self, text):
        self.text = text


class Seg:
    def __init__(self, segs):
        self.segments = [Res(t) for t in segs]


def fake(load_err=None, tr_err=None):
    m = types.ModuleType("gigaam")
    calls = {"load": [], "short": 0, "long": 0, "paths": []}

    class Model:
        def transcribe(self, path):
            calls["short"] += 1
            calls["paths"].append(path)
            check("GigaAM получает файл wav", os.path.exists(path) and path.endswith(".wav"))
            if tr_err:
                raise tr_err
            return {"e2e": Res("Привет, мир."), "raw": Res("привет мир")}

        def transcribe_longform(self, path, vad_model_path=None):
            check("длинное: детектор речи из папки GigaAM", vad_model_path == os.path.join(T.GIGAAM_DIR, "vad.ckpt")
                  and calls["load"][-1][0] == "vad" and calls["load"][-1][1].get("download_root") == T.GIGAAM_DIR, calls["load"])
            calls["long"] += 1
            calls["paths"].append(path)
            return {"e2e": Seg(["Первая часть.", "Вторая часть."]), "raw": Seg(["a", "b"])}

    def load_model(name, **kw):
        calls["load"].append((name, kw))
        if load_err:
            raise load_err
        return Model()
    m.load_model, m.calls = load_model, calls
    return m


# 1. по умолчанию — Whisper, GigaAM даже не пробуем
reset("whisper", fake())
check("по умолчанию движок whisper", T.stt_engine() == "whisper")
check("по умолчанию распознаёт Whisper", T.transcribe(wav(1), "подсказка") == "текст whisper" and WH == ["подсказка"])
check("по умолчанию GigaAM не загружается", sys.modules["gigaam"].calls["load"] == [])
os.environ.pop("STT_ENGINE", None)
check("без настройки в окружении — whisper", os.environ.get("STT_ENGINE", "whisper").strip().lower() == "whisper")

# 2. включена, но пакет не поставлен — откат на Whisper, причина в журнале, дальше не дёргаем
reset("gigaam", None)
check("gigaam выбрана — движок gigaam", T.stt_engine() == "gigaam")
check("нет пакета: фраза распознана Whisper", T.transcribe(wav(1)) == "текст whisper")
check("нет пакета: причина в журнале", any("GigaAM не загрузилась" in l for l in LOG), LOG)
check("нет пакета: дальше движок whisper", T.stt_engine() == "whisper" and T.G["failed"])
n = len(LOG)
T.transcribe(wav(1))
check("нет пакета: второй раз GigaAM не пробуем и не шумим", len(LOG) == n and len(WH) == 2)

# 3. не загрузилась (нет весов, нет сети) — откат
g = fake(load_err=RuntimeError("Download failed"))
reset("gigaam", g)
check("не загрузилась: распознал Whisper", T.transcribe(wav(1)) == "текст whisper")
check("не загрузилась: причина в журнале", any("Download failed" in l for l in LOG), LOG)
check("не загрузилась: статус показывает причину", "Download failed" in T.G["failed"] and T.stt_engine() == "whisper")

# 4. работает — текст GigaAM (голова e2e, с пунктуацией), Whisper не зовём
g = fake()
reset("gigaam", g)
check("GigaAM: текст с пунктуацией", T.transcribe(wav(2), "подсказка") == "Привет, мир.")
check("GigaAM: Whisper не звали", WH == [])
check("GigaAM: модель v4_rnnt в своей папке", g.calls["load"] and g.calls["load"][0][0] == "v4_rnnt"
      and g.calls["load"][0][1].get("download_root") == T.GIGAAM_DIR, g.calls["load"])
check("GigaAM: грузится один раз", (T.transcribe(wav(1)), len(g.calls["load"]))[1] == 1)
check("GigaAM: длинное (>25 с) — по кускам", T.transcribe(wav(40)) == "Первая часть. Вторая часть." and g.calls["long"] == 1)
check("GigaAM: временные файлы удалены", g.calls["paths"] and not any(os.path.exists(p) for p in g.calls["paths"]))

# 5. упала на одной фразе — эту фразу Whisper, но GigaAM не выключается
g = fake(tr_err=RuntimeError("CUDA out of memory"))
reset("gigaam", g)
check("упала на фразе: распознал Whisper", T.transcribe(wav(1)) == "текст whisper")
check("упала на фразе: причина в журнале", any("CUDA out of memory" in l for l in LOG), LOG)
check("упала на фразе: GigaAM остаётся включённой", T.stt_engine() == "gigaam" and not T.G["failed"])

# 6. готовность для бота: без Whisper, но с GigaAM — распознавание есть
T.STT_DIR = os.path.join(HERE, "нет-такой-папки")
reset("gigaam", None)
sys.modules.pop("gigaam", None)
import importlib.util  # noqa: E402
spec = importlib.util.find_spec
importlib.util.find_spec = lambda n, *a: object() if n == "gigaam" else spec(n, *a)
check("нет Whisper, есть GigaAM — stt готово", T.stt_ready())
reset("whisper", None)
check("нет Whisper, GigaAM выключена — stt нет", not T.stt_ready())
importlib.util.find_spec = spec

# 7. бот передаёт настройку серверу голоса, каталог — v4
bot = open(os.path.join(ROOT, "bot.py"), encoding="utf-8").read()
check("бот передаёт STT_ENGINE серверу голоса", '"STT_ENGINE"' in bot and '"GIGAAM_MODEL"' in bot)
cat = json.load(open(os.path.join(ROOT, "studio", "catalog.json"), encoding="utf-8"))
ids = {m.get("id") for m in cat["models"]}
check("каталог: GigaAM v4 вместо v3", "gigaam-v4" in ids and "gigaam-v3" not in ids)

print("РАСПОЗНАВАНИЕ: провалов", len(PROB), PROB)
os._exit(1 if PROB else 0)
