"""Смотритель Tiberius — то же, что start.bat/start-all.bat, но без окон: управляется из менеджера.

Запускается pythonw (без консоли), один на папку. Поднимает Ollama и ComfyUI, если они не запущены,
держит бота (bot.py) и, если настроен, туннель (tunnel.py): упал или обновился — перезапуск через 10 секунд.
Управление — файл supervisor.ctl в папке Tiberius: «stop» (всё остановить и выйти), «restart» (перезапустить бота).
Журнал — supervisor.log. Только стандартная библиотека.
"""
import json, os, socket, subprocess, sys, threading, time

HERE = os.path.dirname(os.path.abspath(__file__))
WIN = os.name == "nt"
NOWIN = 0x08000000 if WIN else 0  # CREATE_NO_WINDOW
PIDF, CTL, LOGF = (os.path.join(HERE, n) for n in ("supervisor.pid", "supervisor.ctl", "supervisor.log"))


def log(*a):
    try:
        if os.path.exists(LOGF) and os.path.getsize(LOGF) > 2_000_000:
            os.replace(LOGF, LOGF + ".old")
        with open(LOGF, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + " ".join(str(x) for x in a) + "\n")
    except OSError:
        pass


def env():
    out = {}
    try:
        for ln in open(os.path.join(HERE, ".env"), encoding="utf-8"):
            if "=" in ln and not ln.lstrip().startswith("#"):
                k, v = ln.rstrip("\n").split("=", 1)
                out[k.strip()] = v.strip()
    except OSError:
        pass
    return out


def project():
    try:
        return json.load(open(os.path.join(HERE, "project.json"), encoding="utf-8"))
    except Exception:
        return {}


def alive(pid):
    if not pid:
        return False
    if WIN:
        import ctypes
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(h)
        return code.value == 259  # STILL_ACTIVE
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False


def port_busy(p):
    s = socket.socket()
    s.settimeout(0.5)
    try:
        return s.connect_ex(("127.0.0.1", p)) == 0
    finally:
        s.close()


def python():
    """чем запускать бота: из project.json (взятый в менеджер Tiberius) → .venv → этот же Python"""
    p = project().get("python")
    if p and os.path.exists(p):
        return p
    v = os.path.join(HERE, ".venv", "Scripts" if WIN else "bin", "python.exe" if WIN else "python")
    if os.path.exists(v):
        return v
    exe = sys.executable
    if WIN and exe.lower().endswith("pythonw.exe"):
        exe = exe[:-11] + "python.exe"
    return exe


def start_services():
    """Ollama — если ещё не запущена (ComfyUI запускает бот)"""
    if not port_busy(11434):
        app = os.path.expandvars(r"%LOCALAPPDATA%\Programs\Ollama\ollama app.exe") if WIN else None
        try:
            if app and os.path.exists(app):
                subprocess.Popen([app], creationflags=NOWIN)
            else:
                subprocess.Popen(["ollama", "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NOWIN)
            log("запустил Ollama")
        except OSError as e:
            log("Ollama не запустилась:", e)
    # ComfyUI поднимает сам бот (services_boot в bot.py): умеет и свою установку, и ComfyUI из Comfy Desktop без окна —
    # если запускать здесь же, двое стартуют его одновременно


class Child:
    def __init__(self, name, script):
        self.name, self.script, self.proc, self.stop = name, script, None, False

    def run(self):
        while not self.stop:
            outf = os.path.join(HERE, f"{self.name}.out")
            try:  # вывод процесса (падения, traceback) — не больше 10 МБ, одна старая копия
                if os.path.getsize(outf) > 10_000_000:
                    os.replace(outf, outf + ".old")
            except OSError:
                pass
            out = open(outf, "a", encoding="utf-8")
            try:
                self.proc = subprocess.Popen([python(), "-u", self.script], cwd=HERE, stdout=out, stderr=subprocess.STDOUT,
                                             env={**os.environ, "PYTHONIOENCODING": "utf-8"}, creationflags=NOWIN)
                log(f"{self.name}: запущен (pid {self.proc.pid})")
                code = self.proc.wait()
                log(f"{self.name}: остановился (код {code})")
            except OSError as e:
                log(f"{self.name}: не запустился:", e)
            finally:
                out.close()
            for _ in range(10):
                if self.stop:
                    break
                time.sleep(1)

    def kill(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(15)
            except subprocess.TimeoutExpired:
                self.proc.kill()


def main():
    try:
        old = int(open(PIDF).read().strip())
    except Exception:
        old = 0
    if old and old != os.getpid() and alive(old):
        return  # уже работает
    open(PIDF, "w").write(str(os.getpid()))
    try:
        os.remove(CTL)
    except OSError:
        pass
    log("смотритель запущен, папка", HERE)
    start_services()
    kids = [Child("bot", "bot.py")]
    if os.path.exists(os.path.join(HERE, "tunnel.py")) and env().get("TUNNEL_SERVER"):
        kids.append(Child("tunnel", "tunnel.py"))
    for k in kids:
        threading.Thread(target=k.run, daemon=True).start()
    while True:
        time.sleep(1)
        try:
            cmd = open(CTL, encoding="utf-8").read().strip()
            os.remove(CTL)
        except OSError:
            continue
        log("команда:", cmd)
        if cmd == "restart":
            kids[0].kill()
        elif cmd == "stop":
            for k in kids:
                k.stop = True
                k.kill()
            break
    try:
        os.remove(PIDF)
    except OSError:
        pass
    log("смотритель остановлен")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        log("смотритель упал:", repr(e))
