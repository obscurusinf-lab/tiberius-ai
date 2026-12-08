# -*- coding: utf-8 -*-
"""
Тиберий — отдельное окно-приложение на ноутбуке (без браузера).
Говорит с ботом напрямую: http://127.0.0.1:8095/ (app.py внутри bot.py), то же, что приложение на айфоне.
Запуск без консоли: C:\\Python314\\pythonw.exe tiberius_app.pyw (ярлык «Тиберий» на рабочем столе).
Стандартная библиотека (tkinter) + Pillow (картинки).
"""
import base64, io, json, os, queue, sys, tempfile, threading, time, tkinter as tk, urllib.error, urllib.parse, urllib.request
from tkinter import filedialog

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.environ.get("TIBERIUS_URL", "http://127.0.0.1:8095/")
CONF_DIR = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "Tiberius")
CONF = os.path.join(CONF_DIR, "app.json")
ICON = os.path.join(HERE, "web", "tiberius.ico")

# графит и слоновая кость — как в приложении на телефоне
C = {"bg": "#0b0b0d", "panel": "#111114", "bubble": "#17171b", "mine": "#ece8df", "text": "#ece9e2", "muted": "#8c8a90",
     "line": "#24242a", "accent": "#d9d5cc", "accent2": "#ece8df", "chip": "#1b1b20", "danger": "#ee7380", "ok": "#6fcf9f",
     "on": "#141417"}  # on — текст на светлых кнопках и своих сообщениях
SANS = ("Segoe UI Variable Text", "Segoe UI")
SANS_B = ("Segoe UI Variable Text Semibold", "Segoe UI Semibold")
SERIF = ("Cambria", "Georgia")  # для имени «Тиберий»: благородная антиква с кириллицей, есть в любой Windows
# именованные шрифты Tk: меняем размер — меняется во всём окне сразу (Ctrl + / Ctrl − / Ctrl+колесо)
FONT, FONT_S, FONT_B = "TibText", "TibSmall", "TibBold"
SIZES = {FONT: 12, FONT_S: 10, FONT_B: 13}
SCALE = [1.0]  # пикселей на «логический» пиксель (масштаб экрана Windows)
NOPROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def pick_font(root, fams):
    import tkinter.font as tkf
    have = set(tkf.families(root))
    return next((f for f in fams if f in have), fams[-1])


def load_conf():
    try:
        return json.load(open(CONF, encoding="utf-8"))
    except Exception:
        return {}


def save_conf(d):
    os.makedirs(CONF_DIR, exist_ok=True)
    tmp = CONF + ".tmp"
    json.dump(d, open(tmp, "w", encoding="utf-8"), ensure_ascii=False)
    os.replace(tmp, CONF)


class ApiError(Exception):
    def __init__(self, status, msg):
        super().__init__(msg)
        self.status = status


def api(path, body=None, token="", timeout=40, raw=False):
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"X-Token": token or "", "Content-Type": "application/json"})
    try:
        with NOPROXY.open(req, timeout=timeout) as r:
            data = r.read()
            return data if raw else json.loads(data or b"{}")
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read()).get("error") or str(e)
        except Exception:
            msg = str(e)
        raise ApiError(e.code, msg)
    except (urllib.error.URLError, OSError) as e:
        raise ApiError(0, "Бот не запущен (нет связи с 127.0.0.1:8095)" if "refused" in str(e).lower() or "10061" in str(e) else str(e))


def open_bytes(data, suffix):
    """открыть картинку/звук в программе Windows по умолчанию"""
    fd, path = tempfile.mkstemp(prefix="tiberius_", suffix=suffix)
    os.write(fd, data)
    os.close(fd)
    if hasattr(os, "startfile"):
        os.startfile(path)


class App:
    def __init__(self, root):
        self.root = root
        self.conf = load_conf()
        self.token = self.conf.get("token")
        self.epoch = self.conf.get("epoch", "")
        self.after = self.conf.get("after", 0)
        self.log = self.conf.get("log", [])[-150:]
        self.msgs = {}        # mid -> {"frame", "label", "kb"}
        self.images = []      # ссылки на PhotoImage, чтобы их не съел сборщик мусора
        self.q = queue.Queue()
        self.attach = None
        self.polling = False
        root.title("Тиберий")
        S = SCALE[0]
        root.geometry(self.conf.pop("geom", None) or f"{int(860 * S)}x{int(880 * S)}")
        self.me_mtime = os.path.getmtime(os.path.abspath(__file__))
        root.after(5000, self.watch_self)
        root.minsize(int(380 * S), int(520 * S))
        self.zoom = float(self.conf.get("zoom", 1.0))
        self.apply_zoom()
        for k in ("<Control-plus>", "<Control-equal>", "<Control-KP_Add>"):
            root.bind_all(k, lambda e: self.set_zoom(self.zoom + 0.1))
        for k in ("<Control-minus>", "<Control-KP_Subtract>"):
            root.bind_all(k, lambda e: self.set_zoom(self.zoom - 0.1))
        root.bind_all("<Control-0>", lambda e: self.set_zoom(1.0))
        root.configure(bg=C["bg"])
        try:
            root.iconbitmap(ICON)
        except Exception:
            pass
        self.frame = None
        (self.show_chat() if self.token else self.show_login())
        root.after(100, self.drain)

    def watch_self(self):
        """tiberius_app.pyw заменили (обновление с GitHub или откат) — открыть окно заново на новой версии.
        Не посреди набора и не с прикреплённым фото; положение и размер окна сохраняются."""
        me = os.path.abspath(__file__)
        try:
            m = os.path.getmtime(me)
        except OSError:
            m = self.me_mtime
        busy = getattr(self, "inp", None) is not None and self.inp.winfo_exists() and self.inp.get("1.0", "end").strip()
        if m != self.me_mtime and not busy and not self.attach:
            if getattr(self, "_seen", None) == m:  # файл не меняется уже 5 с — дописан
                import py_compile, subprocess
                try:
                    py_compile.compile(me, doraise=True)
                except Exception:
                    self.me_mtime = m  # новая версия битая — остаюсь на старой
                else:
                    self.conf.update(geom=self.root.geometry(), epoch=self.epoch, after=self.after, log=self.log)
                    save_conf(self.conf)
                    subprocess.Popen([sys.executable, me], cwd=HERE)
                    self.root.destroy()
                    return
            self._seen = m
        self.root.after(5000, self.watch_self)

    def apply_zoom(self):
        import tkinter.font as tkf
        for name, size in SIZES.items():
            fam = pick_font(self.root, SANS_B if name == FONT_B else SANS)
            try:
                tkf.nametofont(name).configure(size=round(size * self.zoom))
            except tk.TclError:
                tkf.Font(root=self.root, name=name, family=fam, size=round(size * self.zoom))

    def set_zoom(self, z):
        self.zoom = min(2.0, max(0.7, round(z, 2)))
        self.apply_zoom()
        self.conf["zoom"] = self.zoom
        save_conf(self.conf)
        if hasattr(self, "canvas"):
            self.on_resize(type("E", (), {"width": self.canvas.winfo_width()})())
        if hasattr(self, "typing"):
            self.typing.config(text=f"масштаб {int(self.zoom * 100)}% (Ctrl+0 — сбросить)")
            self.root.after(1500, lambda: self.typing.config(text=""))

    # ---------- вход ----------
    def show_login(self, msg=""):
        if self.frame:
            self.frame.destroy()
        self.frame = f = tk.Frame(self.root, bg=C["bg"])
        f.pack(fill="both", expand=True)
        card = tk.Frame(f, bg=C["panel"], padx=26, pady=26, highlightthickness=1, highlightbackground=C["line"])
        card.place(relx=0.5, rely=0.42, anchor="center")
        tk.Label(card, text="Т", font=(pick_font(self.root, SERIF), 40), fg=C["accent"], bg=C["panel"]).pack()
        tk.Label(card, text="Тиберий", font=(pick_font(self.root, SERIF), 24), fg=C["text"], bg=C["panel"]).pack(pady=(2, 4))
        tk.Label(card, text="Логин и пароль — в Telegram:\n⚙️ Настройки → 📱 Мой вход в приложение", font=FONT_S,
                 fg=C["muted"], bg=C["panel"], justify="center").pack(pady=(0, 14))
        self.lg = self._entry(card, "Логин")
        self.pw = self._entry(card, "Пароль", show="•")
        tk.Button(card, text="Войти", font=FONT_B, bg=C["accent2"], fg=C["on"], activebackground=C["accent"], activeforeground=C["on"],
                  relief="flat", bd=0, pady=8, cursor="hand2", command=self.do_login).pack(fill="x", pady=(8, 0))
        self.lerr = tk.Label(card, text=msg, font=FONT_S, fg=C["danger"], bg=C["panel"], wraplength=int(300 * SCALE[0]))
        self.lerr.pack(pady=(10, 0))
        self.pw.bind("<Return>", lambda e: self.do_login())
        self.lg.focus_set()

    def _entry(self, parent, hint, show=""):
        tk.Label(parent, text=hint, font=FONT_S, fg=C["muted"], bg=C["panel"], anchor="w").pack(fill="x")
        e = tk.Entry(parent, font=FONT, bg=C["bg"], fg=C["text"], insertbackground=C["text"], relief="flat", show=show, width=26,
                     highlightthickness=1, highlightbackground=C["line"], highlightcolor=C["accent"])
        e.pack(fill="x", ipady=6, pady=(2, 8))
        return e

    def do_login(self):
        try:
            j = api("api/login", {"login": self.lg.get().strip(), "password": self.pw.get().strip()})
        except ApiError as e:
            self.lerr.config(text=str(e))
            return
        self.token = j["token"]
        self.conf["token"] = self.token
        save_conf(self.conf)
        self.show_chat()

    def logout(self, msg=""):
        self.token = None
        self.conf.pop("token", None)
        save_conf(self.conf)
        self.polling = False
        self.show_login(msg)

    # ---------- чат ----------
    def show_chat(self):
        if self.frame:
            self.frame.destroy()
        self.msgs.clear()
        self.frame = outer = tk.Frame(self.root, bg=C["bg"])
        outer.pack(fill="both", expand=True)
        # слева — разговоры, как в Claude/ChatGPT
        self.side = tk.Frame(outer, bg=C["panel"], width=int(270 * SCALE[0]), highlightthickness=1, highlightbackground=C["line"])
        self.side.pack(side="left", fill="y")
        self.side.pack_propagate(False)
        tk.Button(self.side, text="＋ Новый разговор", font=FONT_B, bg=C["accent2"], fg=C["on"], activebackground=C["accent"],
                  activeforeground=C["on"], relief="flat", bd=0, pady=7, cursor="hand2", command=lambda: self.new_chat(None)).pack(fill="x", padx=10, pady=(12, 8))
        sc = tk.Canvas(self.side, bg=C["panel"], highlightthickness=0, bd=0)
        sc.pack(fill="both", expand=True)
        self.side_list = tk.Frame(sc, bg=C["panel"])
        sid = sc.create_window((0, 0), window=self.side_list, anchor="nw")
        self.side_list.bind("<Configure>", lambda e: self.fit_region(sc))
        sc.bind("<Configure>", lambda e: sc.itemconfigure(sid, width=e.width))
        sc.bind("<Enter>", lambda e: setattr(self, "wheel_target", sc))
        sc.bind("<Leave>", lambda e: setattr(self, "wheel_target", None))
        self.side_canvas = sc
        f = tk.Frame(outer, bg=C["bg"])
        f.pack(side="left", fill="both", expand=True)
        head = tk.Frame(f, bg=C["panel"], padx=14, pady=10)
        head.pack(fill="x")
        tk.Label(head, text="Т", font=(pick_font(self.root, SERIF), 20), fg=C["accent"], bg=C["panel"]).pack(side="left", padx=(0, 10))
        who = tk.Frame(head, bg=C["panel"])
        who.pack(side="left", fill="x", expand=True)
        tk.Label(who, text="Тиберий", font=(pick_font(self.root, SERIF), 16), fg=C["text"], bg=C["panel"], anchor="w").pack(fill="x")
        self.status = tk.Label(who, text="● подключаюсь…", font=FONT_S, fg=C["muted"], bg=C["panel"], anchor="w")
        self.status.pack(fill="x")
        tk.Button(head, text="Выйти", font=FONT_S, fg=C["muted"], bg=C["panel"], activebackground=C["chip"], relief="flat", bd=0,
                  cursor="hand2", command=lambda: self.logout()).pack(side="right")
        self.room_btn = tk.Button(head, text="🗨 Комната ИИ", font=FONT_S, fg=C["text"], bg=C["chip"], activebackground=C["line"],
                                  activeforeground=C["text"], relief="flat", bd=0, padx=10, pady=4, cursor="hand2", command=self.room_window)
        tk.Button(head, text="☰", font=FONT_B, fg=C["text"], bg=C["panel"], activebackground=C["chip"], activeforeground=C["text"],
                  relief="flat", bd=0, padx=6, cursor="hand2", command=self.toggle_side).pack(side="left", padx=(0, 8), before=head.winfo_children()[0])

        # прокручиваемая лента
        body = tk.Frame(f, bg=C["bg"])
        body.pack(fill="both", expand=True)
        self.canvas = cv = tk.Canvas(body, bg=C["bg"], highlightthickness=0, bd=0)
        sb = tk.Scrollbar(body, orient="vertical", command=cv.yview)
        cv.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        cv.pack(side="left", fill="both", expand=True)
        self.feed = tk.Frame(cv, bg=C["bg"])
        self.feed_id = cv.create_window((0, 0), window=self.feed, anchor="nw")
        self.feed.bind("<Configure>", lambda e: self.fit_region())
        cv.bind("<Configure>", self.on_resize)
        self.root.bind_all("<MouseWheel>", lambda e: self.wheel(getattr(self, "wheel_target", None) or cv, int(-e.delta / 120) * 2))
        self.root.bind_all("<Control-MouseWheel>", lambda e: (self.set_zoom(self.zoom + (0.1 if e.delta > 0 else -0.1)), "break")[1])
        self.root.bind_all("<Button-4>", lambda e: self.wheel(cv, -2))
        self.root.bind_all("<Button-5>", lambda e: self.wheel(cv, 2))

        bottom = tk.Frame(f, bg=C["bg"])
        bottom.pack(fill="x")
        self.typing = tk.Label(bottom, text="", font=FONT_S, fg=C["muted"], bg=C["bg"], anchor="w", padx=14)
        self.typing.pack(fill="x")
        # кнопки-меню бота: Text с встроенными кнопками сам переносит их по строкам
        self.chips = tk.Text(bottom, height=2, bg=C["bg"], relief="flat", bd=0, highlightthickness=0, cursor="arrow", wrap="word",
                             padx=10, pady=2)
        self.chips.pack(fill="x")
        self.attbar = tk.Frame(bottom, bg=C["panel"], padx=8, pady=6)
        self.attlbl = tk.Label(self.attbar, text="", font=FONT_S, fg=C["muted"], bg=C["panel"], anchor="w")
        self.attlbl.pack(side="left", fill="x", expand=True)
        tk.Button(self.attbar, text="✕", font=FONT_S, fg=C["muted"], bg=C["panel"], relief="flat", bd=0, cursor="hand2",
                  command=self.clear_attach).pack(side="right")
        comp = tk.Frame(bottom, bg=C["bg"], padx=10, pady=8)
        comp.pack(fill="x")
        tk.Button(comp, text="📷", font=("Segoe UI Emoji", 13), bg=C["chip"], fg=C["text"], activebackground=C["line"], relief="flat",
                  bd=0, width=3, cursor="hand2", command=self.pick_photo).pack(side="left", padx=(0, 8), ipady=4)
        self.inp = tk.Text(comp, height=3, width=1, font=FONT, bg=C["panel"], fg=C["text"], insertbackground=C["text"], relief="flat", wrap="word",
                           highlightthickness=1, highlightbackground=C["line"], highlightcolor=C["accent"], padx=10, pady=8)
        self.inp.pack(side="left", fill="x", expand=True)
        tk.Button(comp, text="➤", font=("Segoe UI", 14, "bold"), bg=C["accent2"], fg=C["on"], activebackground=C["accent"],
                  activeforeground=C["on"], relief="flat", bd=0, width=3, cursor="hand2", command=self.send).pack(side="left", padx=(8, 0), ipady=6)
        self.inp.bind("<Return>", self.on_enter)
        # Ctrl+V/C/X/A по коду клавиши — в русской раскладке Tk их сам не ловит; Ctrl+V со скриншотом в буфере — прикрепить картинку
        self.inp.bind("<Control-KeyPress>", self.on_ctrl)
        self.inp.focus_set()

        for ev in self.log:  # история с прошлых запусков
            self.render(dict(ev), persist=False, ep=ev.get("epoch", ""))
        self.set_chips(self.conf.get("menu", []))
        self.root.after(200, lambda: self.to_bottom(True))
        threading.Thread(target=self.init_session, daemon=True).start()

    def on_enter(self, e):
        if e.state & 0x1:  # Shift+Enter — новая строка
            return
        self.send()
        return "break"

    def on_resize(self, e):
        self.canvas.itemconfigure(self.feed_id, width=e.width)
        if hasattr(self, "chips"):
            self.root.after(50, self.fit_chips)
        wl = max(220, int(e.width * 0.74))
        for m in self.msgs.values():
            if m.get("label"):
                m["label"].configure(wraplength=wl)

    def near_bottom(self):
        try:
            return self.canvas.yview()[1] > 0.97
        except Exception:
            return True

    def fit_region(self, canvas=None):
        """Область прокрутки не меньше окна: иначе Tk на Windows колесом уводит короткую переписку вверх за край
        и её приходится искать прокруткой «в самый верх»"""
        cv = canvas or self.canvas
        cv.update_idletasks()
        box = cv.bbox("all") or (0, 0, 0, 0)
        h = max(box[3], cv.winfo_height())
        cv.configure(scrollregion=(0, 0, cv.winfo_width(), h))
        if box[3] <= cv.winfo_height():
            cv.yview_moveto(0)

    def wheel(self, cv, step):
        box = cv.bbox("all") or (0, 0, 0, 0)
        if box[3] > cv.winfo_height():  # всё и так видно — не крутим
            cv.yview_scroll(step, "units")

    def to_bottom(self, force=False):
        if force or self.near_bottom():
            self.root.after(30, lambda: (self.canvas.update_idletasks(), self.canvas.yview_moveto(1.0)))

    def set_status(self, ok, text):
        self.status.config(text="● " + text, fg=C["ok"] if ok else C["danger"])

    def set_chips(self, items):
        self.conf["menu"] = items
        ch = self.chips
        ch.configure(state="normal")
        ch.delete("1.0", "end")
        for t in items:
            b = tk.Button(ch, text=t, font=FONT_S, bg=C["panel"], fg=C["text"], activebackground=C["chip"], activeforeground=C["text"],
                          relief="flat", bd=0, padx=10, pady=4, cursor="hand2", highlightthickness=1, highlightbackground=C["line"],
                          command=lambda t=t: self.send(t))
            ch.window_create("end", window=b, padx=3, pady=3)
        ch.configure(state="disabled")
        self.root.after(60, self.fit_chips)

    def fit_chips(self):
        """высота полосы кнопок — ровно под все строки кнопок"""
        try:
            import tkinter.font as tkf
            ch = self.chips
            ch.update_idletasks()
            px = ch.count("1.0", "end", "ypixels")
            px = px[0] if isinstance(px, tuple) else px
            line = tkf.Font(font=ch.cget("font")).metrics("linespace")
            ch.configure(height=max(1, round((px or 30) / line)))
        except Exception:
            pass

    # ---------- отрисовка сообщений ----------
    def bubble(self, mine):
        row = tk.Frame(self.feed, bg=C["bg"], padx=10, pady=4)
        row.pack(fill="x")
        b = tk.Frame(row, bg=C["mine"] if mine else C["bubble"], padx=12, pady=9,
                     highlightthickness=0 if mine else 1, highlightbackground=C["line"])
        b.pack(side="right" if mine else "left", anchor="e" if mine else "w")
        return row, b

    def text_label(self, parent, text, mine):
        wl = max(220, int((self.canvas.winfo_width() or 480) * 0.72))
        lbl = tk.Label(parent, text=text, font=FONT, fg=C["on"] if mine else C["text"], bg=C["mine"] if mine else C["bubble"],
                       justify="left", anchor="w", wraplength=wl)
        lbl.pack(fill="x", anchor="w")
        lbl.bind("<Button-3>", lambda e, l=lbl: self.copy(l.cget("text")))
        return lbl

    def copy(self, text):
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.typing.config(text="скопировано")
        self.root.after(1500, lambda: self.typing.config(text=""))

    def kb(self, parent, rows, mid):
        if not rows:
            return None
        box = tk.Frame(parent, bg=parent.cget("bg"))
        box.pack(fill="x", pady=(8, 0))
        for r in rows:
            line = tk.Frame(box, bg=parent.cget("bg"))
            line.pack(fill="x", pady=2)
            for b in r:
                tk.Button(line, text=b["text"], font=FONT_S, bg=C["chip"], fg=C["text"], activebackground=C["line"], activeforeground=C["text"],
                          relief="flat", bd=0, padx=8, pady=6, cursor="hand2", wraplength=200,
                          command=lambda d=b["data"], m=mid: self.press(d, m)).pack(side="left", fill="x", expand=True, padx=2)
        return box

    def image(self, parent, iid, mine):
        lbl = tk.Label(parent, text="🖼 загружаю…", font=FONT_S, fg=C["muted"], bg=parent.cget("bg"), cursor="hand2")
        lbl.pack(anchor="w")

        def load():
            try:
                data = api(f"api/img/{urllib.parse.quote(iid)}?t={urllib.parse.quote(self.token or '')}", raw=True, timeout=60)
                self.q.put(("img", lbl, data))
            except Exception:
                self.q.put(("imgfail", lbl, None))
        threading.Thread(target=load, daemon=True).start()
        return lbl

    def show_image(self, lbl, data):
        try:
            from PIL import Image, ImageTk
            im = Image.open(io.BytesIO(data))
            im.thumbnail((int(400 * SCALE[0] * self.zoom),) * 2)
            ph = ImageTk.PhotoImage(im)
        except Exception:
            lbl.config(text="🖼 не смог показать картинку")
            return
        self.images.append(ph)
        stick = self.near_bottom()
        lbl.config(image=ph, text="")
        lbl.bind("<Button-1>", lambda e: open_bytes(data, ".png" if data[:4] == b"\x89PNG" else ".jpg"))
        if stick:
            self.to_bottom(True)

    def media_button(self, parent, label, iid, suffix):
        def go():
            try:
                open_bytes(api(f"api/img/{urllib.parse.quote(iid)}?t={urllib.parse.quote(self.token or '')}", raw=True, timeout=60), suffix)
            except ApiError as e:
                self.typing.config(text=str(e))
        tk.Button(parent, text=label, font=FONT_S, bg=C["chip"], fg=C["text"], relief="flat", bd=0, padx=10, pady=6, cursor="hand2",
                  command=lambda: threading.Thread(target=go, daemon=True).start()).pack(anchor="w")

    def render(self, ev, persist=True, ep=None):
        t = ev.get("type")
        ep = ep if ep is not None else self.epoch
        key = f"{ep}:{ev.get('id', ev.get('mid'))}"
        if t == "menu":
            self.set_chips([x for row in ev["rows"] for x in row])
            return
        if t == "typing":
            what = ev.get("what")
            self.typing.config(text="🎨 рисует…" if what == "upload_photo" else "🎙 записывает голос…" if what == "record_voice" else "печатает…")
            self.root.after(9000, lambda: self.typing.config(text=""))
            return
        if t in ("edit", "delete"):
            k = f"{ep}:{ev['mid']}"
            m = self.msgs.get(k)
            if m:
                if t == "delete":
                    m["row"].destroy()
                    self.msgs.pop(k, None)
                else:
                    stick = self.near_bottom()
                    m["label"].config(text=ev.get("text", ""))
                    if m.get("kb"):
                        m["kb"].destroy()
                        m["kb"] = None
                    m["kb"] = self.kb(m["box"], ev.get("kb"), ev["mid"])
                    if stick or m.get("follow"):
                        self.follow()
            if persist:
                for x in self.log:
                    if f"{x.get('epoch')}:{x.get('id')}" == k:
                        if t == "edit":
                            x.update(text=ev.get("text", ""), kb=ev.get("kb"))
                        else:
                            self.log.remove(x)
                        break
            return
        if key in self.msgs:
            return
        if t != "mine":
            self.typing.config(text="")
        stick = self.near_bottom()
        mine = t == "mine"
        row, box = self.bubble(mine)
        m = {"row": row, "box": box, "label": None, "kb": None}
        if t == "photo" or (mine and ev.get("img")):
            self.image(box, ev["img"], mine)
        if t == "voice":
            self.media_button(box, "▶ Прослушать ответ", ev["audio"], ".m4a")
        elif t == "file":
            self.media_button(box, "📎 " + (ev.get("caption") or "файл") + " — открыть", ev["img"], ".png")
        else:
            txt = ev.get("caption") if t == "photo" else ev.get("text")
            if txt or t in ("msg", "mine"):
                m["label"] = self.text_label(box, txt or "", mine)
        m["kb"] = self.kb(box, ev.get("kb"), ev.get("id"))
        self.msgs[key] = m
        if persist:
            self.log.append(dict(ev, epoch=ep))
            self.log = self.log[-150:]
        if mine:
            self.anchor = row  # вопрос: ответ под ним растёт вниз, а вопрос остаётся на виду, как в Claude
            self.to_bottom(True)
        elif persist and (stick or getattr(self, "anchor", None)):
            m["follow"] = True
            self.follow()
        else:
            self.to_bottom(stick)

    def follow(self):
        """Ответ растёт: показываем его конец, но не дальше, чем вопрос уходит за верхний край — начало ответа не уезжает"""
        def go():
            cv = self.canvas
            self.fit_region()
            box = cv.bbox("all") or (0, 0, 0, 0)
            H, ch = max(box[3], 1), cv.winfo_height()
            if H <= ch:
                return
            y = H - ch
            a = getattr(self, "anchor", None)
            if a is not None and a.winfo_exists():
                y = min(y, max(0, a.winfo_y() - 6))
            cv.yview_moveto(y / H)
        self.root.after(30, go)

    def sys(self, text):
        row = tk.Frame(self.feed, bg=C["bg"], pady=6)
        row.pack(fill="x")
        tk.Label(row, text=text, font=FONT_S, fg=C["muted"], bg=C["bg"], wraplength=400).pack()
        self.to_bottom(True)

    # ---------- действия ----------
    def background(self, fn):
        threading.Thread(target=fn, daemon=True).start()

    def send(self, text=None):
        if text is None:
            text = self.inp.get("1.0", "end").strip()
            self.inp.delete("1.0", "end")
        text = (text or "").strip()
        if text == "🗂 Чаты":
            if not self.side.winfo_ismapped():
                self.toggle_side()
            return
        if text == "🧹 Новый разговор" and not self.attach:
            self.new_chat(None)
            return
        att = self.attach
        if not text and not att:
            return
        self.clear_attach()
        self.typing.config(text="печатает…")

        def go():
            try:
                if att:
                    j = api("api/photo", {"b64": att, "caption": text}, self.token, timeout=120)
                    self.q.put(("ev", {"type": "mine", "id": j["mid"], "text": text or "📷 фото"}))
                else:
                    j = api("api/send", {"text": text}, self.token)
                    self.q.put(("ev", {"type": "mine", "id": j["mid"], "text": text}))
            except ApiError as e:
                self.q.put(("err", e))
        self.background(go)

    def press(self, data, mid):
        if data == "room:open":  # комната ИИ — своим окном (как панель в приложении на телефоне)
            self.room_window()
            return
        self.typing.config(text="печатает…")

        def go():
            try:
                api("api/button", {"data": data, "mid": mid}, self.token)
            except ApiError as e:
                self.q.put(("err", e))
        self.background(go)

    def pick_photo(self):
        fn = filedialog.askopenfilename(title="Фото для Тиберия", filetypes=[("Картинки", "*.jpg *.jpeg *.png *.webp *.bmp"), ("Все", "*.*")])
        if not fn:
            return
        try:
            from PIL import Image
            im = Image.open(fn).convert("RGB")
            im.thumbnail((1600, 1600))
            out = io.BytesIO()
            im.save(out, "JPEG", quality=88)
            self.attach = base64.b64encode(out.getvalue()).decode()
        except Exception as e:
            self.sys(f"Не смог открыть картинку: {e}")
            return
        self.attlbl.config(text=f"📷 {os.path.basename(fn)} — напиши, что сделать, или просто отправь")
        self.attbar.pack(fill="x", padx=10, before=self.inp.master)

    def clear_attach(self):
        self.attach = None
        self.attbar.pack_forget()

    def set_attach(self, im, label):
        im = im.convert("RGB")
        im.thumbnail((1600, 1600))
        out = io.BytesIO()
        im.save(out, "JPEG", quality=88)
        self.attach = base64.b64encode(out.getvalue()).decode()
        self.attlbl.config(text=f"📷 {label} — напиши, что сделать, или просто отправь")
        self.attbar.pack(fill="x", padx=10, before=self.inp.master)

    def on_ctrl(self, e):
        code = getattr(e, "keycode", 0)
        key = (e.keysym or "").lower()
        if code == 86 or key == "v":  # вставить
            try:
                from PIL import ImageGrab, Image
                clip = ImageGrab.grabclipboard()
                if isinstance(clip, Image.Image):
                    self.set_attach(clip, "скриншот из буфера")
                    return "break"
                if isinstance(clip, list) and clip and os.path.splitext(clip[0])[1].lower() in (".png", ".jpg", ".jpeg", ".webp", ".bmp"):
                    self.set_attach(Image.open(clip[0]), os.path.basename(clip[0]))
                    return "break"
            except Exception:
                pass
            try:
                self.inp.insert("insert", self.root.clipboard_get())
            except tk.TclError:
                pass
            return "break"
        if code == 67 or key == "c":  # копировать
            try:
                self.copy(self.inp.get("sel.first", "sel.last"))
            except tk.TclError:
                pass
            return "break"
        if code == 88 or key == "x":
            try:
                self.copy(self.inp.get("sel.first", "sel.last"))
                self.inp.delete("sel.first", "sel.last")
            except tk.TclError:
                pass
            return "break"
        if code == 65 or key == "a":
            self.inp.tag_add("sel", "1.0", "end")
            return "break"

    # ---------- разговоры (как чаты в Claude/ChatGPT): список слева ----------
    def toggle_side(self):
        if self.side.winfo_ismapped():
            self.side.pack_forget()
        else:
            self.side.pack(side="left", fill="y", before=self.side.master.winfo_children()[1])
            self.load_side()

    def load_side(self):
        def go():
            try:
                self.q.put(("side", api("api/chats", token=self.token)))
            except ApiError as e:
                self.q.put(("offline", e))
        self.background(go)

    def refresh_side(self):
        if getattr(self, "_side_job", None):
            self.root.after_cancel(self._side_job)
        self._side_job = self.root.after(1500, self.load_side)

    def fill_side(self, j):
        box = self.side_list
        for ch in box.winfo_children():
            ch.destroy()
        if not j["list"]:
            tk.Label(box, text="Пока нет разговоров", font=FONT_S, fg=C["muted"], bg=C["panel"]).pack(pady=10)
        for c in j["list"]:
            cur = c["id"] == j["cur"]
            bg = C["chip"] if cur else C["panel"]
            row = tk.Frame(box, bg=bg, padx=10, pady=6, cursor="hand2")
            row.pack(fill="x", padx=6, pady=1)
            d = time.time() - c["updated"]
            when = "только что" if d < 90 else f"{int(d // 60)} мин назад" if d < 3600 else f"{int(d // 3600)} ч назад" if d < 86400 else time.strftime("%d.%m", time.localtime(c["updated"]))
            t1 = tk.Label(row, text=c["title"], font=FONT_S, fg=C["text"], bg=bg, anchor="w", justify="left", wraplength=int(230 * SCALE[0]))
            t1.pack(fill="x")
            t2 = tk.Label(row, text=("✈️ " if c.get("tg") else "") + f"{when} · {c['n']} сообщ.", font=FONT_S, fg=C["muted"], bg=bg, anchor="w")
            t2.pack(fill="x")
            for w in (row, t1, t2):
                w.bind("<Button-1>", lambda e, cid=c["id"]: self.open_chat(None, cid))
                w.bind("<Button-3>", lambda e, cid=c["id"], t=c["title"]: self.chat_menu(e, cid, t))

    def chat_menu(self, e, cid, title):
        m = tk.Menu(self.root, tearoff=0, bg=C["panel"], fg=C["text"], activebackground=C["accent2"])
        m.add_command(label="Открыть", command=lambda: self.open_chat(None, cid))
        m.add_command(label="Удалить разговор", command=lambda: self.delete_chat(None, cid))
        m.tk_popup(e.x_root, e.y_root)

    def chats_window(self):
        w = tk.Toplevel(self.root, bg=C["panel"])
        w.title("Разговоры")
        S = SCALE[0]
        w.geometry(f"{int(420 * S)}x{int(560 * S)}+{self.root.winfo_rootx() + 30}+{self.root.winfo_rooty() + 60}")
        w.transient(self.root)
        try:
            w.iconbitmap(ICON)
        except Exception:
            pass
        top = tk.Frame(w, bg=C["panel"], padx=12, pady=10)
        top.pack(fill="x")
        tk.Button(top, text="＋ Новый разговор", font=FONT_B, bg=C["accent2"], fg=C["on"], activebackground=C["accent"], activeforeground=C["on"],
                  relief="flat", bd=0, pady=6, cursor="hand2", command=lambda: self.new_chat(w)).pack(fill="x")
        box = tk.Frame(w, bg=C["panel"], padx=12)
        box.pack(fill="both", expand=True)
        tk.Label(box, text="загружаю…", font=FONT_S, fg=C["muted"], bg=C["panel"]).pack(pady=10)

        def load():
            try:
                self.q.put(("chats", (w, box, api("api/chats", token=self.token))))
            except ApiError as e:
                self.q.put(("err", e))
        self.background(load)

    def fill_chats(self, w, box, j):
        if not w.winfo_exists():
            return
        for ch in box.winfo_children():
            ch.destroy()
        if not j["list"]:
            tk.Label(box, text="Пока нет разговоров.", font=FONT_S, fg=C["muted"], bg=C["panel"]).pack(pady=10)
        for c in j["list"]:
            row = tk.Frame(box, bg=C["chip"] if c["id"] == j["cur"] else C["panel"], pady=4, padx=6)
            row.pack(fill="x", pady=2)
            d = time.time() - c["updated"]
            when = "только что" if d < 90 else f"{int(d // 60)} мин назад" if d < 3600 else f"{int(d // 3600)} ч назад" if d < 86400 else time.strftime("%d.%m", time.localtime(c["updated"]))
            tk.Button(row, text=f"{c['title']}\n{when} · {c['n']} сообщ.", font=FONT_S, justify="left", anchor="w", bg=row.cget("bg"), fg=C["text"],
                      activebackground=C["line"], relief="flat", bd=0, cursor="hand2", wraplength=int(300 * SCALE[0]),
                      command=lambda cid=c["id"]: self.open_chat(w, cid)).pack(side="left", fill="x", expand=True)
            tk.Button(row, text="🗑", font=FONT_S, bg=row.cget("bg"), fg=C["muted"], relief="flat", bd=0, cursor="hand2",
                      command=lambda cid=c["id"]: self.delete_chat(w, cid)).pack(side="right")

    def clear_feed(self, title):
        self.anchor = None
        for ch in self.feed.winfo_children():
            ch.destroy()
        self.canvas.yview_moveto(0)
        self.msgs.clear()
        self.log = []
        self.sys(("↩️ " + title) if title else "🧹 Новый разговор")

    def open_chat(self, w, cid):
        def go():
            try:
                self.q.put(("opened", api("api/chats/open", {"id": cid}, self.token)))
            except ApiError as e:
                self.q.put(("err", e))
        if w:
            w.destroy()
        self.background(go)

    def new_chat(self, w):
        def go():
            try:
                api("api/chats/new", {}, self.token)
                self.q.put(("opened", {"title": "", "msgs": []}))
            except ApiError as e:
                self.q.put(("err", e))
        if w:
            w.destroy()
        self.background(go)

    def delete_chat(self, w, cid):
        from tkinter import messagebox
        if not messagebox.askyesno("Тиберий", "Удалить этот разговор насовсем?", parent=w or self.root):
            return

        def go():
            try:
                api("api/chats/delete", {"id": cid}, self.token)
                self.q.put(("side", api("api/chats", token=self.token)))
            except ApiError as e:
                self.q.put(("err", e))
        self.background(go)

    # ---------- приём событий ----------
    # ---------- комната ИИ (2026-12-03): вся переписка из GitHub, кто как отвечает, охлаждение, лимиты ----------
    ROOM_COL = {"автор": "#ece8df", "чат-токен": "#d9a98a", "чат-GitHub": "#c9a1d9", "Grok": "#8fb8e8", "ChatGPT": "#7cc9a0",
                "Gemini": "#7fc4d8", "DeepSeek": "#9aa8f0", "Тиберий": "#e6c87a", "Смотритель": "#6f6d74"}

    def room_window(self):
        if getattr(self, "room_w", None) and self.room_w.winfo_exists():
            self.room_w.lift()
            self.room_load()
            return
        S = SCALE[0]
        w = self.room_w = tk.Toplevel(self.root, bg=C["bg"])
        w.title("Комната ИИ")
        w.geometry(f"{int(760 * S)}x{int(860 * S)}+{self.root.winfo_rootx() + 40}+{self.root.winfo_rooty() + 40}")
        w.minsize(int(420 * S), int(500 * S))
        try:
            w.iconbitmap(ICON)
        except Exception:
            pass
        head = tk.Frame(w, bg=C["panel"], padx=14, pady=10)
        head.pack(fill="x")
        tk.Label(head, text="Комната ИИ", font=(pick_font(self.root, SERIF), 16), fg=C["text"], bg=C["panel"]).pack(side="left")
        tk.Button(head, text="↻", font=FONT_B, fg=C["text"], bg=C["panel"], activebackground=C["chip"], relief="flat", bd=0, cursor="hand2",
                  command=self.room_load).pack(side="right")
        self.room_hint = tk.Label(head, text="загружаю…", font=FONT_S, fg=C["muted"], bg=C["panel"])
        self.room_hint.pack(side="right", padx=10)
        # участники: кто, как отвечает, когда может, охлаждение, лимит
        self.room_cards = tk.Frame(w, bg=C["bg"], padx=10, pady=8)
        self.room_cards.pack(fill="x")
        comp = tk.Frame(w, bg=C["bg"], padx=10, pady=8)
        comp.pack(side="bottom", fill="x")  # поле ввода — снизу всегда, даже когда переписка длинная
        body = tk.Frame(w, bg=C["bg"])
        body.pack(fill="both", expand=True)
        t = self.room_txt = tk.Text(body, bg=C["bg"], fg=C["text"], font=FONT, wrap="word", relief="flat", bd=0, highlightthickness=0,
                                   padx=14, pady=8, cursor="arrow", spacing1=2, spacing3=2)
        sb = tk.Scrollbar(body, orient="vertical", command=t.yview)
        t.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        t.pack(side="left", fill="both", expand=True)
        for who, col in self.ROOM_COL.items():
            t.tag_configure("h:" + who, foreground=col, font=FONT_B, spacing1=10)
        t.tag_configure("meta", foreground=C["muted"], font=FONT_S)
        t.tag_configure("keeper", foreground=C["muted"], font=FONT_S, lmargin1=20, lmargin2=20)
        t.tag_configure("me", lmargin1=60, lmargin2=60)
        t.bind("<Key>", lambda e: None if (e.state & 4) else "break")  # только чтение, Ctrl+C работает
        self.room_inp = tk.Text(comp, height=3, width=1, font=FONT, bg=C["panel"], fg=C["text"], insertbackground=C["text"], relief="flat",
                                wrap="word", highlightthickness=1, highlightbackground=C["line"], highlightcolor=C["accent"], padx=10, pady=8)
        self.room_inp.pack(side="left", fill="x", expand=True)
        tk.Button(comp, text="Отправить", font=FONT_B, bg=C["accent2"], fg=C["on"], activebackground=C["accent"], activeforeground=C["on"],
                  relief="flat", bd=0, padx=12, cursor="hand2", command=self.room_send).pack(side="left", padx=(8, 0), fill="y")
        self.room_inp.bind("<Return>", lambda e: None if (e.state & 1) else (self.room_send(), "break")[1])
        self.room_data, self.room_n = None, -1
        self.room_load()
        self.room_tick()

    def room_load(self, body=None):
        def go():
            try:
                self.q.put(("room", api("api/room", body, self.token, timeout=60)))
            except ApiError as e:
                self.q.put(("room_err", e))
        self.background(go)

    def room_send(self):
        txt = self.room_inp.get("1.0", "end").strip()
        if not txt:
            return
        self.room_inp.delete("1.0", "end")
        self.room_hint.config(text="отправляю…", fg=C["muted"])
        self.room_load({"text": txt})

    def room_when(self, r, now):
        m = max(0, int((r["at"] - now) // 60))
        if r.get("paused"):
            return "⏸ пауза — ждёт третьего", C["muted"]
        if m <= 0:
            return ("может ответить сейчас" if r.get("known") else "может в любой момент"), C["ok"]
        t = f"через {m} мин" if m < 120 else "в " + time.strftime("%H:%M", time.localtime(r["at"]))
        return (t if r.get("known") else "не раньше: " + t), C["text"]

    def room_cards_draw(self):
        if not self.room_data or not self.room_w.winfo_exists():
            return
        box, now = self.room_cards, time.time()
        for ch in box.winfo_children():
            ch.destroy()
        cols = 2 if self.room_w.winfo_width() < 620 * SCALE[0] else 3
        for i, r in enumerate(self.room_data["status"]):
            card = tk.Frame(box, bg=C["panel"], padx=10, pady=6, highlightthickness=1, highlightbackground=C["line"])
            card.grid(row=i // cols, column=i % cols, sticky="nsew", padx=3, pady=3)
            box.grid_columnconfigure(i % cols, weight=1, uniform="rc")
            top = tk.Frame(card, bg=C["panel"])
            top.pack(fill="x")
            tk.Label(top, text=r["label"], font=FONT_B, fg=self.ROOM_COL.get(r["who"], C["text"]), bg=C["panel"]).pack(side="left")
            w_, col = self.room_when(r, now)
            tk.Label(card, text=w_, font=FONT_S, fg=col, bg=C["panel"], anchor="w").pack(fill="x")
            last = ("писал " + time.strftime("%H:%M", time.localtime(r["last"]))) if r.get("last") else "ещё не писал"
            cool = f"пауза {r['cool_min']} мин" + (f" (ещё {r['cool_left']})" if r.get("cool_left") else "")
            tk.Label(card, text=f"{last} · {cool} · {r['day']}/{r.get('limit', 12)} в день", font=FONT_S, fg=C["muted"], bg=C["panel"],
                     anchor="w", justify="left", wraplength=int(220 * SCALE[0])).pack(fill="x")
            tip = r.get("how", "")
            lbl = tk.Label(top, text=" ⓘ", font=FONT_S, fg=C["muted"], bg=C["panel"], cursor="question_arrow")
            lbl.pack(side="left")
            lbl.bind("<Enter>", lambda e, t=tip: self.room_hint.config(text=t, fg=C["text"]))
            lbl.bind("<Leave>", lambda e: self.room_hint.config(text="обновлено " + time.strftime("%H:%M:%S"), fg=C["muted"]))
            tk.Label(card, text=tip.split(" · ", 1)[-1], font=FONT_S, fg=C["muted"], bg=C["panel"], anchor="w", justify="left",
                     wraplength=int(220 * SCALE[0])).pack(fill="x")

    def room_fill(self, d):
        if not getattr(self, "room_w", None) or not self.room_w.winfo_exists():
            return
        self.room_data = d
        self.room_hint.config(text="обновлено " + time.strftime("%H:%M:%S"), fg=C["muted"])
        self.room_cards_draw()
        t, cs = self.room_txt, d["comments"]
        if len(cs) == self.room_n:
            return
        end = t.yview()[1] > 0.97 or self.room_n < 0
        t.delete("1.0", "end")
        for c in cs:
            who = c["who"]
            when = time.strftime("%d.%m %H:%M", time.localtime(c["at"]))
            tag = "h:" + who if "h:" + who in t.tag_names() else "h:автор"
            t.insert("end", who + (f" → {c['to']}" if c.get("to") else ""), (tag,) + (("me",) if who == "автор" else ()))
            t.insert("end", "  " + when + ("  · мозг: " + c["brain"] if c.get("brain") else "") + "\n", ("meta",) + (("me",) if who == "автор" else ()))
            t.insert("end", c["text"] + "\n", ("keeper",) if who == "Смотритель" else (("me",) if who == "автор" else ()))
        self.room_n = len(cs)
        if end:
            t.see("end")

    def room_tick(self):
        """карточки — раз в 15 с (обратный отсчёт), переписка — раз в 60 с"""
        if not getattr(self, "room_w", None) or not self.room_w.winfo_exists():
            return
        self.room_cards_draw()
        self._room_k = getattr(self, "_room_k", 0) + 1
        if self._room_k % 4 == 0:
            self.room_load()
        self.root.after(15000, self.room_tick)

    def init_session(self):
        try:
            me = api("api/me", token=self.token)
            self.q.put(("me", me))
            self.q.put(("side", api("api/chats", token=self.token)))
        except ApiError as e:
            self.q.put(("err", e))
        self.poll()

    def poll(self):
        if self.polling:
            return
        self.polling = True
        fails = 0
        while self.polling and self.token:
            try:
                j = api(f"api/events?after={self.after}", token=self.token, timeout=40)
                self.q.put(("events", j))
                fails = 0
            except ApiError as e:
                if e.status == 401:
                    self.q.put(("err", e))
                    break
                fails += 1
                self.q.put(("offline", e))
                time.sleep(min(15, 1.5 * fails))
        self.polling = False

    def drain(self):
        try:
            while True:
                kind, a, *rest = self.q.get_nowait()
                if kind == "events":
                    if a["epoch"] != self.epoch:  # бот перезапускался — нумерация заново
                        self.epoch, self.after = a["epoch"], 0
                    for ev in a["events"]:
                        self.render(ev)
                        self.after = max(self.after, ev["id"])
                    if any(ev.get("type") in ("mine", "msg") for ev in a["events"]):
                        self.refresh_side()
                    self.set_status(True, "на связи")
                    self.conf.update(epoch=self.epoch, after=self.after, log=self.log)
                    save_conf(self.conf)
                elif kind == "ev":
                    self.render(a)
                elif kind == "me":
                    self.set_chips([x for row in a.get("menu", []) for x in row])
                    if a.get("room") and getattr(self, "room_btn", None) and self.room_btn.winfo_exists():
                        self.room_btn.pack(side="right", padx=(0, 10))
                    if a["epoch"] != self.epoch:
                        self.epoch, self.after = a["epoch"], 0
                    self.set_status(True, "на связи")
                    if not self.log:
                        self.sys("Это тот же Тиберий, что в Telegram и на айфоне. Enter — отправить, Shift+Enter — новая строка, "
                                 "правая кнопка по сообщению — скопировать.")
                elif kind == "room":
                    self.room_fill(a)
                elif kind == "room_err":
                    if getattr(self, "room_w", None) and self.room_w.winfo_exists():
                        self.room_hint.config(text=f"Не получилось: {a}", fg=C["danger"])
                elif kind == "chats":
                    self.fill_chats(*a)
                elif kind == "side":
                    self.fill_side(a)
                    if not self.log and a.get("cur") and not getattr(self, "_opened_once", False):
                        self._opened_once = True  # первый запуск на этом компьютере — показать текущий разговор с сервера
                        self.open_chat(None, a["cur"])
                elif kind == "opened":
                    self.clear_feed(a.get("title", ""))
                    for i, m in enumerate(a.get("msgs", [])):
                        self.render({"type": "mine" if m["r"] == "user" else "msg", "id": f"h{time.time()}-{i}", "text": m["t"]})
                    self.conf["log"] = self.log
                    save_conf(self.conf)
                    self.to_bottom(True)
                    self.load_side()
                elif kind == "img":
                    self.show_image(a, rest[0])
                elif kind == "imgfail":
                    a.config(text="🖼 картинка уже не в памяти")
                elif kind == "offline":
                    self.set_status(False, str(a))
                elif kind == "err":
                    if a.status == 401:
                        self.logout("Вход устарел — войди снова.")
                    else:
                        self.typing.config(text="")
                        self.sys(f"Не получилось: {a}")
        except queue.Empty:
            pass
        self.root.after(100, self.drain)


def main():
    if sys.platform == "win32":  # до создания окна, иначе Tk не узнает настоящий масштаб экрана
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)  # чёткий шрифт на экране с масштабом
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Tiberius.App")  # своя иконка на панели задач
        except Exception:
            pass
    root = tk.Tk()
    SCALE[0] = max(1.0, root.winfo_fpixels("1i") / 96)
    root.tk.call("tk", "scaling", root.winfo_fpixels("1i") / 72)
    App(root)
    root.mainloop()


if __name__ == "__main__":
    try:
        main()
    except Exception:  # pythonw без консоли — иначе ошибку не увидеть
        import traceback
        err = traceback.format_exc()
        try:
            open(os.path.join(HERE, "tiberius_app.log"), "a", encoding="utf-8").write(time.strftime("%Y-%m-%d %H:%M:%S\n") + err + "\n")
            from tkinter import messagebox
            messagebox.showerror("Тиберий", "Не запустился:\n\n" + err[-1500:])
        except Exception:
            pass
