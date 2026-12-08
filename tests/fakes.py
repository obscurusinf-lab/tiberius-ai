"""Фейковые Ollama (:11499) и ComfyUI (:8199) для офлайн-прогона бота."""
import base64, io, json, struct, threading, time, zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def png(w=64, h=64):
    raw = b"".join(b"\x00" + bytes([200, 120, 40]) * w for _ in range(h))
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


PNG = png()
CALLS = []
# скорость как у настоящей Ollama: 5 токенов за 0,25 с = 20 ток/с, запрос 300 токенов за 0,5 с = 600 ток/с (приборы, apptest)
TIMINGS = {"eval_count": 5, "eval_duration": 250_000_000, "prompt_eval_count": 300, "prompt_eval_duration": 500_000_000, "load_duration": 10_000_000}
LANG = "ru"  # en — фейковая модель отвечает по-английски (проверка английской версии)
MODELS = ["gemma4:12b", "qwen3.5:9b", "bge-m3:latest", "gigachat-lightning:q4", "hf.co/ISTA-DASLab/Qwen3.8-27B-GSQ-RCO-GGUF:IQ3_XXS"]


class Base(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def out(self, obj, ctype="application/json", code=200):
        b = obj if isinstance(obj, bytes) else json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if n else b""


class Ollama(Base):
    def do_GET(self):
        CALLS.append(("ollama", self.path))
        if self.path.startswith("/api/tags"):
            return self.out({"models": [{"name": m, "model": m, "size": 5e9, "digest": "abc", "details": {}} for m in MODELS]})
        if self.path.startswith("/api/ps"):
            return self.out({"models": [{"name": "gemma4:12b", "size_vram": 8e9}]})
        if self.path.startswith("/api/version"):
            return self.out({"version": "0.13.0"})
        self.out({}, code=404)

    do_HEAD = do_GET

    def do_POST(self):
        b = self.body()
        try:
            j = json.loads(b or b"{}")
        except Exception:
            j = {}
        CALLS.append(("ollama", self.path, {k: v for k, v in j.items() if k in ("model", "stream", "format")}))
        p = self.path
        if p.startswith("/api/embed"):
            inp = j.get("input") or [""]
            inp = inp if isinstance(inp, list) else [inp]
            return self.out({"embeddings": [[((hash(t) >> i) & 7) / 7 + 0.01 for i in range(16)] for t in inp]})
        if p.startswith("/api/chat"):  # TIMINGS — цифры скорости, как у настоящей Ollama (приборы)
            msgs = j.get("messages") or []
            last = asked(msgs)
            if j.get("format") or "JSON" in json.dumps(msgs, ensure_ascii=False)[-3000:]:
                txt = json.dumps({"route": "chat", "prompt": "a cat in a space helmet", "answer": "ок" if LANG == "ru" else "ok", "tags": [],
                                  "title": "Тест" if LANG == "ru" else "Test"}, ensure_ascii=False)
            else:
                txt = "Тестовый ответ модели. " + last[:40] if LANG == "ru" else "Test model answer."
            if j.get("stream"):
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                for piece in (txt[:10], txt[10:]):
                    line = (json.dumps({"message": {"role": "assistant", "content": piece}, "done": False}, ensure_ascii=False) + "\n").encode()
                    self.wfile.write(b"%x\r\n%s\r\n" % (len(line), line))
                line = (json.dumps({"message": {"role": "assistant", "content": ""}, "done": True, **TIMINGS}) + "\n").encode()
                self.wfile.write(b"%x\r\n%s\r\n0\r\n\r\n" % (len(line), line))
                return
            return self.out({"message": {"role": "assistant", "content": txt}, "done": True, **TIMINGS})
        if p.startswith("/api/generate"):
            return self.out({"response": "Тестовый ответ." if LANG == "ru" else "Test answer.", "done": True})
        if p.startswith("/api/pull") or p.startswith("/api/create"):
            return self.out({"status": "success"})
        if p.startswith("/api/show"):
            return self.out({"details": {"parameter_size": "12B"}, "capabilities": ["completion", "vision"]})
        self.out({})


def asked(msgs):
    """что «ответить»: вопрос человека. Выдержка из базы и поиск заранее — второе пользовательское сообщение
    в хвосте; раньше они были в системном, и последним шёл вопрос. Берём его, чтобы заглушка вела себя как раньше."""
    texts = [(m.get("role"), m.get("content")) for m in msgs or [] if isinstance(m.get("content"), str)]
    if len(texts) >= 2 and texts[-1][0] == "user" and texts[-2][0] == "user":
        return texts[-2][1]
    return texts[-1][1] if texts else ""


HIST = {}


class Comfy(Base):
    def do_GET(self):
        CALLS.append(("comfy", self.path))
        p = self.path
        if p.startswith("/system_stats"):
            return self.out({"system": {"comfyui_version": "0.4"}, "devices": [{"name": "cuda", "vram_total": 12e9, "vram_free": 9e9}]})
        if p.startswith("/object_info/"):
            node = p.split("/")[-1]
            files = ["z_image_turbo_bf16.safetensors", "qwen_image_fp8.safetensors", "flux-2-klein.safetensors", "qwen_3_4b.safetensors",
                     "ae.safetensors", "qwen_image_vae.safetensors", "qwen_2.5_vl_7b_fp8_scaled.safetensors", "lora.safetensors"]
            key = {"UNETLoader": "unet_name", "CLIPLoader": "clip_name", "VAELoader": "vae_name", "LoraLoaderModelOnly": "lora_name"}.get(node, "x")
            return self.out({node: {"input": {"required": {key: [files]}}}})
        if p.startswith("/history/"):
            pid = p.split("/")[-1].split("?")[0]
            return self.out({pid: {"status": {"status_str": "success"}, "outputs": {"9": {"images": [{"filename": "a.png", "subfolder": "", "type": "output"}]}}}})
        if p.startswith("/view"):
            return self.out(PNG, "image/png")
        if p.startswith("/models"):
            return self.out([])
        self.out({}, code=404)

    def do_POST(self):
        self.body()
        CALLS.append(("comfy", self.path))
        if self.path.startswith("/prompt"):
            return self.out({"prompt_id": f"p{len(CALLS)}"})
        if self.path.startswith("/upload/image"):
            return self.out({"name": "in.png", "subfolder": "", "type": "input"})
        self.out({})


def start():
    for port, H in ((11499, Ollama), (8199, Comfy)):
        s = ThreadingHTTPServer(("127.0.0.1", port), H)
        threading.Thread(target=s.serve_forever, daemon=True).start()


if __name__ == "__main__":
    start()
    while True:
        time.sleep(3600)
