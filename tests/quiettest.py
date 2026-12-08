"""«Режим тишины» и «Остановить» в программе Tiberius: кроме бота, Ollama и ComfyUI закрывают серверы этой установки,
которые бот запускает отдельно и которые переживают его остановку, — llama-server с Qwen4 (держал ~15 ГБ оперативки,
автор 08.12), whisper-server, сервер голоса. Чужие llama-server (не из папок этой установки) не трогаются."""
import os, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "studio"))
import manager as M  # noqa: E402

PROB = []


def check(name, cond, extra=""):
    print(("OK   " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
    if not cond:
        PROB.append(name)


CALLS = []
M.I.run = lambda cmd, timeout=None, **k: CALLS.append(cmd) or (0, "")
M.sup_pid = lambda d: None
M.read_env = lambda d: {"LLAMA_DIR": r"D:\models\llm"}
D = r"C:\AI\duck-bot"

M.I.OS = "windows"
CALLS.clear()
M.svc_stop(D, gpu=True)
ps = [c[-1] for c in CALLS if c[0] == "powershell"]
kill = next((x for x in ps if "llama-server.exe" in x), "")
check("тишина: закрывает llama-server (Qwen4) и whisper-server", "'llama-server.exe','whisper-server.exe'" in kill and "Stop-Process" in kill, ps)
check("тишина: и сервер голоса / GigaAM", "tts_server" in kill and "gigaam" in kill)
check("только из папок этой установки (и LLAMA_DIR)", r"$p -like 'C:\AI\duck-bot*'" in kill and r"$p -like 'D:\models\llm*'" in kill, kill)
check("чужие процессы не трогаю: без «и» по папке не убивает",
      ") -and ($p -like" in kill.replace("-and ($p -like 'C", ") -and ($p -like 'C"), kill)
check("тишина: Ollama и ComfyUI закрываются, как раньше",
      any(c[:3] == ["taskkill", "/IM", "ollama.exe"] for c in CALLS) and any(c[:3] == ["taskkill", "/IM", "Comfy Desktop.exe"] for c in CALLS))
CALLS.clear()
M.svc_stop(D, gpu=False)
check("«Остановить»: llama-server тоже закрывается, Ollama и ComfyUI — нет",
      any("llama-server.exe" in c[-1] for c in CALLS if c[0] == "powershell") and not any(c[0] == "taskkill" for c in CALLS), CALLS)
M.read_env = lambda d: {"LLAMA_DIR": "C:\\AI\\it's llm"}
check("кавычка в пути не ломает PowerShell", "'C:\\AI\\it''s llm*'" in M.helper_kill_ps(D), M.helper_kill_ps(D))
r = subprocess.run(["pwsh", "-NoProfile", "-Command", "[ScriptBlock]::Create($env:K) | Out-Null; 'ok'"],
                   env=dict(os.environ, K=M.helper_kill_ps(D)), capture_output=True, text=True) if __import__("shutil").which("pwsh") else None
if r is not None:
    check("PowerShell разбирает команду без ошибок", r.stdout.strip() == "ok", r.stderr[-300:])
M.I.OS = "linux"
M.read_env = lambda d: {}
CALLS.clear()
M.svc_stop("/opt/tib", gpu=False)
check("Linux: pkill серверов только из папки установки", any(c[0] == "pkill" and c[2].startswith("/opt/tib/") and "llama-server" in c[2] for c in CALLS), CALLS)
print("ТИШИНА: провалов", len(PROB), PROB)
sys.exit(1 if PROB else 0)
