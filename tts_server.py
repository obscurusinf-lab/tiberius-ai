"""Сервер голоса Tiberius: ESpeech (F5-TTS, русская модель) на видеокарте.

Живёт в своём окружении Python с PyTorch (бот — без него), слушает только 127.0.0.1.
Модель грузится при первой фразе и выгружается из видеокарты после простоя — видеопамять нужна и Gemma, и картинкам.

  GET  /        → {"ok": true, "loaded": …, "voices": […]}
  POST /tts     {"text": "…", "voice": "peter", "speed": 0.9, "pause": 0.7} → audio/wav (24 кГц, 16 бит, моно)
  POST /stt     wav (16 кГц, моно) → {"text": "…"} — whisper-large-v3-turbo на видеокарте (папка STT_MODEL_DIR);
                с STT_ENGINE=gigaam — GigaAM-v4 Сбера (RNN-T, сразу с пунктуацией), не вышло — сам распознаёт Whisper
  POST /warm    {"tts": true, "stt": true} — загрузить заранее (бот зовёт при открытии шара)
  POST /rerank  {"query": "…", "docs": ["…", …]} → {"scores": [...]} — bge-reranker-v2-m3 (RERANK_MODEL_DIR): точная оценка,
                насколько кусок документа отвечает на вопрос; бот так пересортировывает найденное поиском

Голос — образец в voices/<имя>.wav (8–12 с) и его текст в voices/<имя>.txt; настройки — voices/<имя>.json.
"""
import io
import json
import os
import re
import sys
import threading
import time
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
PORT = int(os.environ.get("TTS_PORT", "8791"))
MODEL_DIR = os.environ.get("TTS_MODEL_DIR", r"C:\AI\tts")  # espeech_tts_rlv2.pt, vocab.txt, hf\ (ударения и вокодер)
VOICES_DIR = os.environ.get("TTS_VOICES", os.path.join(HERE, "voices"))
# движок синтеза: espeech (F5, русская модель) или omnivoice (k2-fsa, 0.6B; автор выбрал его по звучанию 26.11.2026)
ENGINE = os.environ.get("TTS_ENGINE", "espeech").lower()
OV_DIR = os.environ.get("OMNIVOICE_DIR", os.path.join(MODEL_DIR, "omnivoice"))
OV_STEPS = int(os.environ.get("TTS_OV_STEPS", "32"))
import hashlib as _h
VER = _h.md5(open(os.path.abspath(__file__), "rb").read()).hexdigest()[:12]  # бот сверяет: файл обновился — сервер перезапустить
IDLE = int(os.environ.get("TTS_IDLE", "300"))  # с простоя — выгрузить из видеокарты
DEFAULTS = {"speed": 0.9, "pause": 0.7, "cfg": 2.0, "seed": 11, "steps": 32}

os.environ.setdefault("HF_HOME", os.path.join(MODEL_DIR, "hf"))
os.environ.setdefault("HF_HUB_OFFLINE", "1")  # всё уже лежит локально; из России HF часто не отвечает

STT_DIR = os.environ.get("STT_MODEL_DIR", os.path.join(MODEL_DIR, "whisper-turbo"))
STT_LOCK = threading.Lock()
# движок распознавания: whisper (по умолчанию) или gigaam — GigaAM-v4 (Сбер, MIT, RNN-T с пунктуацией; pip install gigaam в окружение голоса).
# GigaAM не поставлена, не загрузилась или упала на фразе — распознаём Whisper и пишем причину в tts.log. Откат: STT_ENGINE=whisper.
STT_ENGINE = os.environ.get("STT_ENGINE", "whisper").strip().lower()
GIGAAM_MODEL = os.environ.get("GIGAAM_MODEL", "v4_rnnt")
GIGAAM_DIR = os.environ.get("GIGAAM_DIR", os.path.join(MODEL_DIR, "gigaam"))  # сюда GigaAM сама скачает веса (~0.5 ГБ) при первой загрузке
G = {"model": None, "failed": "", "last": 0.0}
RR_DIR = os.environ.get("RERANK_MODEL_DIR", os.path.join(MODEL_DIR, "reranker"))
RR_LOCK = threading.Lock()
R = {"model": None, "tok": None, "last": 0.0}
S = {"model": None, "proc": None, "last": 0.0}
LOCK = threading.Lock()
M = {"model": None, "voc": None, "acc": None, "last": 0.0, "refs": {}}


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def ov_ready():
    return os.path.exists(os.path.join(OV_DIR, "model.safetensors"))


def load():
    if M["model"] is not None:
        return
    t = time.time()
    if ENGINE == "omnivoice" and ov_ready():
        import torch
        from omnivoice import OmniVoice
        dev = "cuda:0" if torch.cuda.is_available() else "cpu"
        M["model"] = OmniVoice.from_pretrained(OV_DIR, device_map=dev, dtype=torch.float16 if dev != "cpu" else torch.float32)
        M["ov"], M["ovp"], M["dev"], M["refs"] = True, {}, dev, {}
        log("OmniVoice загружена за", round(time.time() - t, 1), "с на", dev)
        return
    import torch
    import torchaudio
    import soundfile as sf

    def _load(p, *a, **k):  # torchaudio 2.9+ хочет torchcodec; читаем wav сами
        d, sr = sf.read(p, dtype="float32", always_2d=True)
        return torch.from_numpy(d.T.copy()), sr
    torchaudio.load = _load
    from ruaccent import RUAccent
    from f5_tts.infer.utils_infer import load_model, load_vocoder
    from f5_tts.model import DiT
    acc = RUAccent()
    acc.load(omograph_model_size="turbo3.1", use_dictionary=True, tiny_mode=False)
    dev = "cuda" if torch.cuda.is_available() else "cpu"
    M["model"] = load_model(DiT, dict(dim=1024, depth=22, heads=16, ff_mult=2, text_dim=512, conv_layers=4),
                            os.path.join(MODEL_DIR, "espeech_tts_rlv2.pt"), vocab_file=os.path.join(MODEL_DIR, "vocab.txt"), device=dev)
    M["voc"], M["acc"], M["dev"], M["refs"] = load_vocoder(device=dev), acc, dev, {}
    log("модель загружена за", round(time.time() - t, 1), "с на", dev)


def unload():
    if M["model"] is None:
        return
    M["model"] = M["voc"] = M["acc"] = None
    M["refs"], M["ovp"], M["ov"], M["warmed"] = {}, {}, False, False
    import gc
    gc.collect()
    try:
        import torch
        torch.cuda.empty_cache()
    except Exception:
        pass
    log("выгрузил из видеокарты после простоя")


def stt_load():
    if S["model"] is not None:
        return
    t = time.time()
    import torch
    from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor
    dev = "cuda" if torch.cuda.is_available() else "cpu"
    dt = torch.float16 if dev == "cuda" else torch.float32
    S["proc"] = AutoProcessor.from_pretrained(STT_DIR)
    S["model"] = AutoModelForSpeechSeq2Seq.from_pretrained(STT_DIR, dtype=dt, low_cpu_mem_usage=True).to(dev).eval()
    S["dev"], S["dt"] = dev, dt
    log("распознавание загружено за", round(time.time() - t, 1), "с на", dev)


def stt_unload():
    if S["model"] is None:
        return
    S["model"] = S["proc"] = None
    S["warmed"] = False
    import gc
    gc.collect()
    try:
        import torch
        torch.cuda.empty_cache()
    except Exception:
        pass
    log("распознавание выгружено после простоя")


def whisper_ready():
    return os.path.exists(os.path.join(STT_DIR, "model.safetensors"))


def gigaam_wanted():
    """GigaAM выбрана в настройке и ещё не отказала"""
    return STT_ENGINE == "gigaam" and not G["failed"]


def stt_engine():
    return "gigaam" if gigaam_wanted() else "whisper"


def stt_ready():
    if whisper_ready():
        return True
    if not gigaam_wanted():
        return False
    import importlib.util
    return importlib.util.find_spec("gigaam") is not None


def _gigaam_audio(path, sample_rate=16000):
    """GigaAM читает звук через ffmpeg из PATH; у нас wav и так 16 кГц — читаем сами (как torchaudio.load для ESpeech)"""
    import numpy as np
    import soundfile as sf
    import torch
    a, sr = sf.read(path, dtype="float32", always_2d=True)
    a = a.mean(axis=1)
    if sr != sample_rate:
        a = np.interp(np.linspace(0, len(a), int(len(a) * sample_rate / sr), endpoint=False), np.arange(len(a)), a).astype("float32")
    return torch.from_numpy(np.ascontiguousarray(a))


def gigaam_load():
    if G["model"] is not None:
        return
    t = time.time()
    try:
        import gigaam
        for mod in ("gigaam.model", "gigaam.vad_utils", "gigaam.utils"):
            m = sys.modules.get(mod)
            if m is not None and hasattr(m, "load_audio"):
                m.load_audio = _gigaam_audio
        try:
            import torch
            dev = "cuda" if torch.cuda.is_available() else "cpu"
        except Exception:
            dev = "cpu"
        os.makedirs(GIGAAM_DIR, exist_ok=True)
        G["model"] = gigaam.load_model(GIGAAM_MODEL, fp16_encoder=dev == "cuda", device=dev, download_root=GIGAAM_DIR)
        G["dev"], G["mod"] = dev, gigaam
    except Exception as e:
        G["model"], G["failed"] = None, repr(e)[:300]
        log("GigaAM не загрузилась — распознаю Whisper:", G["failed"])
        raise
    log(f"распознавание GigaAM ({GIGAAM_MODEL}) загружено за {time.time() - t:.1f} с на {dev}")


def gigaam_unload():
    if G["model"] is None:
        return
    G["model"] = None
    import gc
    gc.collect()
    try:
        import torch
        torch.cuda.empty_cache()
    except Exception:
        pass
    log("GigaAM выгружена после простоя")


def _wav_seconds(data):
    try:
        with wave.open(io.BytesIO(data)) as w:
            return w.getnframes() / float(w.getframerate() or 16000)
    except Exception:
        return 0.0


def _head_text(r):
    """результат GigaAM: {"e2e": …, "raw": …} (две головы) или один результат; берём e2e — с пунктуацией"""
    if isinstance(r, dict):
        r = r.get("e2e") or r.get("raw") or next(iter(r.values()), "")
    return getattr(r, "text", r if isinstance(r, str) else "")


def gigaam_transcribe(data):
    import tempfile
    with STT_LOCK:
        gigaam_load()
        G["last"] = time.time()
        fd, path = tempfile.mkstemp(suffix=".wav")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            if _wav_seconds(data) > 25:  # больше ~30 с GigaAM за раз не берёт — режет по паузам своим VAD
                vad = os.path.join(GIGAAM_DIR, "vad.ckpt")  # детектор речи (~5 МБ) — в ту же папку, что и модель
                if not os.path.exists(vad):
                    G["mod"].load_model("vad", device="cpu", download_root=GIGAAM_DIR)
                r = G["model"].transcribe_longform(path, vad_model_path=vad)
                segs = r.get("e2e") or r.get("raw") if isinstance(r, dict) else r
                text = " ".join(_head_text(s) for s in getattr(segs, "segments", segs or []))
            else:
                text = _head_text(G["model"].transcribe(path))
        finally:
            try:
                os.remove(path)
            except OSError:
                pass
        G["last"] = time.time()
    return re.sub(r"\s+", " ", text or "").strip()


def transcribe(data, prompt="", lang="ru"):
    """распознать wav → текст; движок — STT_ENGINE, при любой беде GigaAM — Whisper. lang=en — всегда Whisper (GigaAM только русский)"""
    if lang == "en":
        return whisper_transcribe(data, prompt, "en")
    if gigaam_wanted():
        try:
            return gigaam_transcribe(data)
        except Exception as e:
            if not G["failed"]:
                log("GigaAM не распознала фразу — эту распознаю Whisper:", repr(e)[:300])
    return whisper_transcribe(data, prompt)


def whisper_transcribe(data, prompt="", lang="ru"):
    import numpy as np
    import soundfile as sf
    import torch
    a, sr = sf.read(io.BytesIO(data), dtype="float32", always_2d=True)
    a = a.mean(axis=1)
    if sr != 16000:  # бот шлёт 16 кГц; на всякий случай — простая передискретизация
        a = np.interp(np.linspace(0, len(a), int(len(a) * 16000 / sr), endpoint=False), np.arange(len(a)), a).astype("float32")
    with STT_LOCK:
        stt_load()
        S["last"] = time.time()
        p, m = S["proc"], S["model"]
        long = len(a) > 30 * 16000
        kw = dict(truncation=False, padding="longest", return_attention_mask=True) if long else {}
        x = p(a, sampling_rate=16000, return_tensors="pt", **kw)
        feats = x.input_features.to(S["dev"], S["dt"])
        gen = dict(language="en" if lang == "en" else "ru", task="transcribe")
        if long:
            gen.update(attention_mask=x.attention_mask.to(S["dev"]), return_timestamps=True)
        if prompt:
            try:
                gen["prompt_ids"] = torch.tensor(p.get_prompt_ids(prompt)).to(S["dev"])
            except Exception:
                pass
        with torch.inference_mode():
            ids = m.generate(feats, **gen)
        S["last"] = time.time()
    text = p.batch_decode(ids, skip_special_tokens=True)[0]
    if prompt and text.strip().startswith(prompt.strip()):  # некоторые версии возвращают подсказку в начале
        text = text.strip()[len(prompt.strip()):]
    return re.sub(r"\s+", " ", text).strip()


def rr_ready():
    return os.path.exists(os.path.join(RR_DIR, "model.safetensors"))


def rr_load():
    if R["model"] is not None:
        return
    t = time.time()
    import torch
    from transformers import AutoModelForSequenceClassification, AutoTokenizer
    dev = "cuda" if torch.cuda.is_available() else "cpu"
    R["tok"] = AutoTokenizer.from_pretrained(RR_DIR)
    R["model"] = AutoModelForSequenceClassification.from_pretrained(RR_DIR, dtype=torch.float16 if dev == "cuda" else torch.float32).to(dev).eval()
    R["dev"] = dev
    log("реранкер загружен за", round(time.time() - t, 1), "с на", dev)


def rr_unload():
    if R["model"] is None:
        return
    R["model"] = R["tok"] = None
    import gc
    gc.collect()
    try:
        import torch
        torch.cuda.empty_cache()
    except Exception:
        pass
    log("реранкер выгружен после простоя")


def rerank(query, docs):
    import torch
    with RR_LOCK:
        rr_load()
        R["last"] = time.time()
        out = []
        for i in range(0, len(docs), 16):
            pairs = [[query, d] for d in docs[i:i + 16]]
            x = R["tok"](pairs, padding=True, truncation=True, max_length=512, return_tensors="pt").to(R["dev"])
            with torch.inference_mode():
                out += torch.sigmoid(R["model"](**x).logits.view(-1).float()).tolist()
        R["last"] = time.time()
    return [round(v, 4) for v in out]


RERANK_IDLE = int(os.environ.get("RERANK_IDLE", "1800"))  # реранкер маленький (~1 ГБ) и грузится 25 с — держим полчаса
HOLD = {"idle": IDLE}  # разговор с шаром держит голос дольше (бот сам выгружает его перед рисованием и большой моделью: /unload)


def idle_watch():
    while True:
        time.sleep(20)
        IDLE = HOLD["idle"]
        if M["model"] is None and S["model"] is None and G["model"] is None:
            HOLD["idle"] = globals()["IDLE"]
        if M["model"] is not None and time.time() - M["last"] > IDLE and LOCK.acquire(timeout=1):
            try:
                unload()
            finally:
                LOCK.release()
        if S["model"] is not None and time.time() - S["last"] > IDLE and STT_LOCK.acquire(timeout=1):
            try:
                stt_unload()
            finally:
                STT_LOCK.release()
        if G["model"] is not None and time.time() - G["last"] > IDLE and STT_LOCK.acquire(timeout=1):
            try:
                gigaam_unload()
                S["warmed"] = False
            finally:
                STT_LOCK.release()
        if R["model"] is not None and time.time() - R["last"] > max(IDLE, RERANK_IDLE) and RR_LOCK.acquire(timeout=1):
            try:
                rr_unload()
            finally:
                RR_LOCK.release()


def voices():
    try:
        return sorted(f[:-4] for f in os.listdir(VOICES_DIR) if f.endswith(".wav") and os.path.exists(os.path.join(VOICES_DIR, f[:-4] + ".txt")))
    except OSError:
        return []


def voice_conf(name):
    c = dict(DEFAULTS)
    try:
        c.update(json.load(open(os.path.join(VOICES_DIR, name + ".json"), encoding="utf-8")))
    except Exception:
        pass
    return c


def ref(name):
    """образец голоса, подготовленный для модели (кэш, пока модель загружена)"""
    if name not in M["refs"]:
        from f5_tts.infer.utils_infer import preprocess_ref_audio_text
        wav = os.path.join(VOICES_DIR, name + ".wav")
        txt = open(os.path.join(VOICES_DIR, name + ".txt"), encoding="utf-8").read().strip()
        M["refs"][name] = preprocess_ref_audio_text(wav, M["acc"].process_all(txt), show_info=lambda *a: None)
    return M["refs"][name]


# ---------- текст → то, что модель прочитает правильно ----------
UNITS = {"%": " процентов", "₽": " рублей", "$": " долларов", "€": " евро", "°": " градусов", "№": "номер "}


def say_num(m):
    s = m.group(0).replace(" ", "").replace("\u00a0", "")
    try:
        from num2words import num2words
        return " " + num2words(float(s.replace(",", ".")) if re.search(r"[.,]", s) else int(s), lang="ru") + " "
    except Exception:
        return m.group(0)


def clean(text):
    text = re.sub(r"https?://\S+", " ", text)
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"[*_#`>|\[\]{}]|[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F]", "", text)
    text = re.sub(r"^\s*[-•]\s+", "", text, flags=re.M)  # пункты списка — просто фразы
    for k, v in UNITS.items():
        text = text.replace(k, v)
    text = re.sub(r"(\d)\s*[–—-]\s*(\d)", r"\1 — \2", text)  # 10–12 → «десять — двенадцать»
    # номер пункта «7.2» — «семь два», а не «семь целых две десятых»
    text = re.sub(r"(?i)\b(пункт\w*|п\.|раздел\w*|глав\w*|стать\w*|сцен\w*|част\w*)\s+(\d+)\.(\d+)(?:\.(\d+))?",
                  lambda m: " ".join(x for x in m.groups() if x), text)
    text = re.sub(r"\d+(?:[ \u00a0]\d{3})*(?:[.,]\d+)?", say_num, text)
    text = re.sub(r"([.!?:;,…])?\s*\n+\s*", lambda m: (m.group(1) or ".") + " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return re.sub(r"\.\s*\.", ".", text)


def sentences(text, limit=220):
    out = []
    for s in re.split(r"(?<=[.!?…])\s+", text):
        s = s.strip()
        while len(s) > limit:  # длинную фразу режем по запятой — модель лучше держит короткие
            cut = s.rfind(",", 0, limit)
            cut = cut if cut > 40 else s.rfind(" ", 0, limit)
            out.append(s[:cut + 1].strip())
            s = s[cut + 1:].strip()
        if re.search(r"\w", s):
            out.append(s)
    return out


def synth_ov(text, name, speed=None, pause=None, steps=None):
    """OmniVoice: голос по образцу voices/<name>.wav + .txt (подсказка образца считается один раз), куски до ~400 знаков"""
    import numpy as np
    import torch
    c = voice_conf(name)
    pause = float(c["pause"] if pause is None else pause)
    sp = float(speed or c.get("ov_speed", 1.0))
    with LOCK:
        load()
        M["last"] = time.time()
        m = M["model"]
        if name not in M["ovp"]:
            wav = os.path.join(VOICES_DIR, name + ".wav")
            txt = os.path.join(VOICES_DIR, name + ".txt")
            M["ovp"][name] = m.create_voice_clone_prompt(ref_audio=wav, ref_text=open(txt, encoding="utf-8").read().strip()
                                                         if os.path.exists(txt) else None)
        parts, sr = [], 24000
        chunks = []  # предложения склеиваем в куски до 400 знаков: каждый вызов модели заново считает образец голоса,
        for s in sentences(clean(text), limit=400):  # поэтому «по предложению» вдвое медленнее, чем одним куском
            if chunks and len(chunks[-1]) + len(s) < 400:
                chunks[-1] += " " + s
            else:
                chunks.append(s)
        for s in chunks:
            torch.manual_seed(int(c["seed"]))
            a = m.generate(text=s, voice_clone_prompt=M["ovp"][name], speed=None if abs(sp - 1) < 1e-3 else sp,
                           num_step=int(steps or c.get("ov_steps", OV_STEPS)))
            w = a[0]
            if hasattr(w, "detach"):  # в разных версиях omnivoice — тензор или numpy
                w = w.detach().float().cpu().numpy()
            w = np.asarray(w, dtype=np.float32).reshape(-1)
            parts += [w, np.zeros(int(sr * pause), dtype=np.float32)]
        M["last"] = time.time()
    if not parts:
        raise ValueError("нечего озвучивать")
    return _wav(np.clip(np.concatenate(parts[:-1]), -1, 1), sr)


def _wav(a, sr):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((a * 32767).astype("<i2").tobytes())
    return buf.getvalue()


def synth(text, name, speed=None, pause=None, steps=None):
    if ENGINE == "omnivoice" and ov_ready():
        return synth_ov(text, name, speed, pause, steps)
    import numpy as np
    import torch
    from f5_tts.infer.utils_infer import infer_process
    c = voice_conf(name)
    speed = float(speed or c["speed"])
    pause = float(c["pause"] if pause is None else pause)
    with LOCK:
        load()
        M["last"] = time.time()
        ra, rt = ref(name)
        parts, sr = [], 24000
        for s in sentences(clean(text)):
            torch.manual_seed(int(c["seed"]))
            w, sr, _ = infer_process(ra, rt, M["acc"].process_all(s), M["model"], M["voc"], device=M["dev"],
                                     nfe_step=int(c["steps"]), cfg_strength=float(c["cfg"]), speed=speed, show_info=lambda *a: None,
                                     progress=None)
            parts += [w, np.zeros(int(sr * pause), dtype=np.float32)]
        M["last"] = time.time()
    if not parts:
        raise ValueError("нечего озвучивать")
    return _wav(np.clip(np.concatenate(parts[:-1]), -1, 1), sr)


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, code, body, ctype="application/json"):
        if isinstance(body, dict):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.reply(200, {"ok": True, "loaded": M["model"] is not None, "voices": voices(),
                         "stt": stt_ready(), "stt_loaded": (S["model"] is not None or G["model"] is not None) and bool(S.get("warmed")),
                         "stt_engine": stt_engine(), "stt_fallback": G["failed"], "tts_warm": bool(M.get("warmed")) or not M.get("ov"),
                         "rerank": rr_ready(), "rerank_loaded": R["model"] is not None,
                         "engine": "omnivoice" if ENGINE == "omnivoice" and ov_ready() else "espeech", "ver": VER})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b""
        if self.path.startswith("/stt"):
            try:
                from urllib.parse import parse_qs, urlparse
                t = time.time()
                qs = parse_qs(urlparse(self.path).query)
                text = transcribe(raw, (qs.get("prompt") or [""])[0], (qs.get("lang") or ["ru"])[0])
                log(f"распознал за {time.time() - t:.1f} с: {text[:60]}")
                return self.reply(200, {"text": text})
            except Exception as e:
                log("ошибка распознавания:", repr(e))
                return self.reply(500, {"error": repr(e)[:300]})
        if self.path == "/rerank":
            try:
                j = json.loads(raw or b"{}")
                t = time.time()
                sc = rerank(str(j.get("query") or "")[:2000], [str(d)[:4000] for d in (j.get("docs") or [])][:64])
                log(f"реранкер: {len(sc)} кусков за {time.time() - t:.2f} с")
                return self.reply(200, {"scores": sc})
            except Exception as e:
                log("ошибка реранкера:", repr(e))
                return self.reply(500, {"error": repr(e)[:300]})
        if self.path == "/unload":  # видеокарта нужна рисованию или большой модели
            with LOCK:
                unload()
            with STT_LOCK:
                stt_unload()
                gigaam_unload()
                S["warmed"] = False
            HOLD["idle"] = IDLE
            return self.reply(200, {"ok": True})
        if self.path == "/warm":
            j = json.loads(raw or b"{}")
            if str(j.get("idle") or "").isdigit():
                HOLD["idle"] = max(IDLE, int(j["idle"]))

            def warm():
                try:
                    if j.get("stt", True) and stt_ready():
                        with STT_LOCK:
                            if gigaam_wanted():
                                try:
                                    gigaam_load()
                                    G["last"] = time.time()
                                except Exception:
                                    pass  # причина уже в журнале; дальше — Whisper
                            if not gigaam_wanted():
                                stt_load()
                                S["last"] = time.time()
                        if not S.get("warmed"):  # первый прогон на видеокарте — ~20 с; пусть случится до первой фразы, а не на ней
                            import numpy as np
                            t = time.time()
                            transcribe(_wav(np.zeros(16000, dtype=np.float32), 16000))
                            S["warmed"] = True
                            log(f"распознавание прогрето за {time.time() - t:.1f} с")
                    if j.get("tts", True):
                        with LOCK:
                            load()
                            M["last"] = time.time()
                            name = re.sub(r"[^\w-]", "", j.get("voice") or "") or (voices() or [""])[0]
                            if name in voices() and not M.get("ov"):
                                ref(name)  # образец голоса тоже готовим заранее
                    if j.get("tts", True) and M.get("ov") and name in voices() and not M.get("warmed"):
                        st = int(j["steps"]) if str(j.get("steps") or "").isdigit() else None
                        for ph in ("Готов.", "Слушаю тебя, что сегодня делаем?", "Хорошо, сейчас найду это в сценарии и расскажу, что там по сменам."):
                            t = time.time()  # первые 2–3 прогона на видеокарте в 2–3 раза медленнее обычных — пусть пройдут до разговора
                            synth_ov(ph, name, steps=st)
                            log(f"прогрев голоса: {time.time() - t:.1f} с")
                        M["warmed"] = True
                except Exception as e:
                    log("прогрев не удался:", repr(e))
            threading.Thread(target=warm, daemon=True).start()
            return self.reply(200, {"ok": True})
        if self.path != "/tts":
            return self.reply(404, {"error": "нет такого"})
        try:
            j = json.loads(raw or b"{}")
            name = re.sub(r"[^\w-]", "", j.get("voice") or "") or (voices() or [""])[0]
            if name not in voices():
                return self.reply(400, {"error": f"нет голоса «{name}»"})
            t = time.time()
            data = synth(str(j.get("text") or "")[:3000], name, j.get("speed"), j.get("pause"),
                         int(j["steps"]) if str(j.get("steps") or "").isdigit() else None)
            log(f"озвучил за {time.time() - t:.1f} с ({len(data) / 48000:.1f} с речи)")
            self.reply(200, data, "audio/wav")
        except ValueError as e:
            self.reply(400, {"error": str(e)})
        except Exception as e:
            log("ошибка:", repr(e))
            self.reply(500, {"error": repr(e)[:300]})


if __name__ == "__main__":
    threading.Thread(target=idle_watch, daemon=True).start()
    if "--warm" in sys.argv:
        with LOCK:
            load()
            M["last"] = time.time()
    log(f"сервер голоса на 127.0.0.1:{PORT}, голоса: {', '.join(voices()) or 'нет'}")
    ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
