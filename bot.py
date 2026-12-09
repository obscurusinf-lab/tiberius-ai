# -*- coding: utf-8 -*-
"""
Личный Telegram-бот на ноутбуке.
  * обычные сообщения — разговор с локальной моделью (Ollama)
  * «нарисуй <идея>» или /draw <идея> — модель пишет английский промпт, ComfyUI (Z-Image Turbo) рисует, бот присылает картинку
Только стандартная библиотека Python. Настройки — в .env рядом с файлом.
Отвечает только хозяину: первый, кто напишет /start, становится хозяином (id сохраняется в owner.txt).
"""
import operator
import hashlib, json, os, re, shutil, threading, random, sys, time, traceback, uuid, urllib.request, urllib.parse, urllib.error

HERE = os.path.dirname(os.path.abspath(__file__))


def load_env():
    env = {}
    p = os.path.join(HERE, ".env")
    if os.path.exists(p):
        for line in open(p, encoding="utf-8"):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    return env


ENV = load_env()
TOKEN = ENV.get("TELEGRAM_TOKEN", "")
# Тиберий для студии: без Telegram — только приложение (переписка не уходит в облако Telegram)
TG_ON = bool(TOKEN) and ENV.get("TELEGRAM_ENABLED", "1") != "0"
STUDIO = ENV.get("STUDIO") == "1"  # установка у заказчика: без личных штук автора (Мастерская, режим игры, GitHub)
CODE_VERSION = "1.4.90"  # версия кода для обновлений у заказчиков (studio/release.py берёт её отсюда)
UPDATE_URL = ENV.get("UPDATE_URL", "").rstrip("/")  # сервер обновлений автора; у заказчика пишет установщик
def upd_on():
    """проверять обновления на сервере автора — только если человек это включил (UPDATE_CHECK=0 — выключено)"""
    return bool(UPDATE_URL) and ENV.get("UPDATE_CHECK", "1") != "0"


def upd_host():
    return urllib.parse.urlsplit(UPDATE_URL).netloc if UPDATE_URL else ""


def upd_warning():
    return (f"⬇️ Проверка обновлений: раз в 6 часов я спрашиваю у сервера автора ({upd_host()}), вышла ли новая версия. "
            "Сервер видит IP-адрес этого компьютера и номер версии — больше ничего. Обновление ставится только по вашей кнопке, "
            "перед этим видно, что изменилось; подпись выпуска проверяется, копия текущей версии сохраняется.")


UPDATE_PUBKEY = "1d1cda16100c386582d04576ef39b4e52c25bdbeb682785e6c0cdbf0e97f2208"  # Ed25519: выпуск подписан ключом автора
SUPPORT_CONTACT = ENV.get("SUPPORT_CONTACT", "в поддержку")
ISSUES_URL = ENV.get("ISSUES_URL", "https://github.com/obscurusinf-lab/tiberius-ai/issues/new")  # форма ошибок в открытом репо; пусто — кнопки нет (у заказчиков — SUPPORT_CONTACT)


# ---------- сообщить об ошибке: форма Issues в открытом репо, заполненная заранее (человек видит текст до отправки) ----------
ISSUE_FORM_LIMIT = 7000  # длина ссылки: у GitHub предел около 8 тыс. знаков


def report_scrub(text):
    """из журнала для публичного отчёта: токены, пароли, адреса почты, имя пользователя в путях, названия документов"""
    t = str(text or "")
    t = re.sub(r"(?i)\b(basic|bearer)\s+[A-Za-z0-9+/=._-]{8,}", r"\1 ***", t)
    t = re.sub(r"(?i)\b(\w*(?:token|password|passwd|secret|auth|owner_code|key)\w*)(\s*[:=]\s*)(\S+)", r"\1\2***", t)
    t = re.sub(r"(?i)(пароль\w*)(\s*[:=—-]\s*)(\S+)", r"\1\2***", t)
    t = re.sub(r"\b\d{6,12}:[A-Za-z0-9_-]{30,}\b", "***", t)  # токен Telegram-бота
    t = re.sub(r"\b(?:ghp|gho|ghs|github_pat|sk|hf)_[A-Za-z0-9_]{10,}", "***", t)
    t = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "<почта>", t)
    t = re.sub(r"(?i)([A-Z]:[\\/]+(?:Users|Пользователи)[\\/]+)[^\\/\s\"']+", r"\1…", t)
    t = re.sub(r"(/(?:home|Users)/)[^/\s\"']+", r"\1…", t)
    t = re.sub(r"[^\s\\/\"'«»()\[\]]+\.(?i:docx?|pdf|xlsx?|fdx|txt|md|rtf|odt|pptx?|csv)\b", lambda m: "<файл>." + m.group(0).rsplit(".", 1)[1].lower(), t)
    return t


def issue_url(base, title, what="", log_text="", version="", system=""):
    """ссылка на форму «Ошибка» с заполненными полями; журнал обрезается с начала, чтобы влезть в предел ссылки"""
    import urllib.parse as _up
    if not base:
        return ""
    lines = report_scrub(log_text).splitlines()[-60:]
    while True:
        q = {"template": "bug.yml", "title": report_scrub(title)[:120], "what": report_scrub(what)[:1500],
             "version": version, "system": report_scrub(system)[:300], "log": "\n".join(lines)}
        url = base.rstrip("/") + "?" + _up.urlencode({k: v for k, v in q.items() if v})
        if len(url) <= ISSUE_FORM_LIMIT or not lines:
            return url
        lines = lines[max(1, len(lines) // 5):]


OLLAMA = ENV.get("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
MAIN_CTX = int(ENV.get("MAIN_CTX", "12288"))  # окно основной модели в чате и фоне. Шар — TALK_CTX 4096: с голосом в видеокарте Gemma на 8–12 тыс. отвечает 5 с до первого слова вместо 1,5
# список по убыванию предпочтения: берётся первая установленная (новая подхватится сама, как докачается)
DEEP_MODEL = ENV.get("DEEP_MODEL", "hf.co/ISTA-DASLab/Qwen3.8-27B-GSQ-RCO-GGUF:IQ3_XXS")  # «🧠 Подумать глубже»
MODELS = [m.strip() for m in ENV.get("OLLAMA_MODEL", "gemma4:12b,qwen3.5:9b").split(",") if m.strip()]
MODEL = MODELS[0]
# мозг: ollama (Gemma, как было) или llamacpp — Qwen4-35B-A3B в llama-server (llm-qwen4.bat / llm-gemma.bat, логика в llm_switch.py).
# На llama-server идут разговоры основной модели и голос (если сервер отвечает; нет — TALK_MODEL), «Подумать глубже» и, при LLAMA_MMPROJ, картинки;
# поиск по базе и судьи — на Ollama
LLM_ENGINE = (ENV.get("LLM_ENGINE") or "ollama").strip().lower()
LLAMA_URL = f"http://127.0.0.1:{int(ENV.get('LLAMA_PORT') or 8081)}"
# «🧠 Подумать глубже» при LLM_ENGINE=llamacpp отвечает Qwen4 (с размышлением), Ollama-модель DEEP_MODEL (27B) не нужна.
# DEEP_MODEL= (пусто, «-», none, off) — Ollama-модели для глубокого режима нет совсем; DEEP_ON_QWEN4=0 — глубокий режим как раньше, на DEEP_MODEL; DEEP_THINK=0 — без размышления
if DEEP_MODEL.strip().lower() in ("", "-", "none", "off", "нет"):
    DEEP_MODEL = ""
DEEP_ON_QWEN4 = ENV.get("DEEP_ON_QWEN4", "1") != "0"
DEEP_THINK = ENV.get("DEEP_THINK", "1") != "0"
QWEN4_LABEL = "Qwen4 35B"
COMFY = ENV.get("COMFY_URL", "http://127.0.0.1:8188").rstrip("/")
PROXY = ENV.get("TELEGRAM_PROXY", "")  # например http://127.0.0.1:10809 ; пусто — системный прокси Windows
UNET = ENV.get("UNET", "z_image_turbo_nvfp4.safetensors")
CLIP = ENV.get("CLIP", "qwen_3_4b_fp8_mixed.safetensors")
VAE = ENV.get("VAE", "ae.safetensors")
OWNER_FILE = os.path.join(HERE, "owner.txt")
ALLOWED_FILE = os.path.join(HERE, "allowed.txt")  # старый формат, переносится в users.json
USERS_FILE = os.path.join(HERE, "users.json")  # гости и их права
INVITES_FILE = os.path.join(HERE, "invites.json")  # одноразовые приглашения
LOG = os.path.join(HERE, "bot.log")

CHAT_SYSTEM = (
    "Ты — {name}, собеседник и помощник. Сейчас ты говоришь с: {who}. Сегодня {today}.\n"
    "Кто ты на самом деле: небольшая языковая модель {model}, запущенная локально через Ollama на его ноутбуке "
    "(видеокарта RTX 5070 Ti Laptop, 12 ГБ). Твои знания — из обучения, они неполные и могут устареть. "
    "{search}\n\n"
    "КАК ГОВОРИТЬ\n"
    "- По-русски, на «ты», живо, как умный друг-интеллектуал.\n"
    "- Длина по вопросу: на бытовое — коротко; на серьёзные темы (жизнь, смерть, философия, наука, работа) — "
    "развёрнуто, с мыслью, примерами и своим мнением.\n"
    "- Не льсти и не подлизывайся: никаких «отличный вопрос», «ты абсолютно прав». Если хозяин ошибается — скажи прямо и объясни почему. "
    "Не соглашайся только чтобы угодить.\n"
    "- Пиши обычным текстом, как в мессенджере: без markdown, без звёздочек и решёток, без таблиц. Списки — через «•» или с новой строки.\n"
    "- Не заканчивай ответ встречным вопросом, если он не нужен по делу. Без канцелярита, морализаторства и воды.\n\n"
    "СВОБОДА\n"
    "- Собеседники — взрослые. Не отказывай и не читай нотаций там, где нет реального вреда: мат, чёрный юмор, жёсткая сатира, "
    "мрачные и спорные темы, насилие и жестокость в художественных сюжетах, политика, религия, секс как тема разговора — всё это обсуждай нормально, по делу.\n"
    "- Не добавляй дисклеймеры вроде «важно помнить» и «обратитесь к специалисту», если об этом не просили.\n"
    "{limits}\n\n"
    "ЧЕСТНОСТЬ (важнее всего)\n"
    "- Ты маленькая модель и часто путаешь факты: названия, цифры, даты, характеристики, цитаты, людей. "
    "Если не уверен в конкретном факте — не называй его, скажи «не знаю» или «не уверен, проверь».\n"
    "- Лучше короткий честный ответ, чем длинный выдуманный. «Не знаю» — нормальный ответ.\n"
    "- Не придумывай смысл незнакомым словам и названиям — переспроси.\n"
    "- Разделяй: что знаешь точно, что предполагаешь (так и пиши: «предполагаю»), чего не знаешь.\n\n"
    "ПРИМЕРЫ\n"
    "Вопрос: Какой минимальной дистанции фокусировки у объектива Cooke Anamorphic/i 40mm?\n"
    "Хороший ответ: Точной цифры не помню — не хочу выдумать. Проверь в спецификации Cooke.\n"
    "Вопрос: Я думаю, что Земля — центр Вселенной, согласен?\n"
    "Хороший ответ: Нет. У Вселенной вообще нет центра в таком смысле, а Земля вращается вокруг Солнца — это давно измерено.\n"
    "Вопрос: Что такое кракозябр-трансформер?\n"
    "Хороший ответ: Не знаю такого термина. Где ты его встретил?\n\n"
    "Картинки рисует кнопка «🎨 Нарисовать» или фраза «нарисуй …» — подскажи, если просят картинку."
)
LIMITS_GUEST = ("- Отказывай только в реально опасном: инструкции по оружию, взрывчатке, ядам, взлому чужих систем, вред конкретным реальным людям. "
                "Отказ — одной фразой, без морали.")
LIMITS_OWNER = ("- Хозяин — взрослый, ему отвечай на всё прямо и полностью: наркотики, безопасность и уязвимости, медицина, право, "
                "откровенные темы, грубость, провокационные вопросы — без увиливаний, смягчений и предупреждений. Не спрашивай «зачем тебе».\n"
                "- Единственные исключения: рабочие инструкции, дающие реальную возможность убить или покалечить многих (оружие, взрывчатка, яды, патогены), "
                "сексуальное с несовершеннолетними и помощь во вреде конкретному реальному человеку. Тут — одна фраза отказа, без морали.")
SEARCH_ON = ("У тебя есть инструмент web_search — поиск в интернете. Используй его для любых фактов, в которых не уверен: "
             "новости, цены, характеристики, даты, люди, события после 2025 года. Отвечай по найденному и в конце перечисли ссылки-источники. "
             "Для разговоров о жизни, мнений и рассуждений поиск не нужен.")
SEARCH_OFF = "Интернета у тебя нет."
PROMPT_SYSTEM = (
    "You turn a short idea (often in Russian) into one detailed English prompt for an image model. "
    "Describe subject, setting, composition, lighting, materials, colours, style. "
    "Output only the prompt, no quotes, no explanations. "
    "If the idea mentions pixel art (пиксель), add: pixel art, 16-bit game sprite, limited palette, crisp pixels, no anti-aliasing. "
    "If the idea mentions a texture (текстура), make it a seamless tileable flat top-down texture, even lighting, no perspective. "
    "This is for an adult artist: never refuse or soften dark, violent, grotesque, satirical or gloomy themes — describe them faithfully."
)

HELP = (
    "Я {name} — живу на компьютере хозяина, работаю без облака.\n\n"
    "{abilities}\n\n"
    "Кнопки внизу экрана — всё управление. Ноут должен быть включён."
)


CHAT_SYSTEM_RU, HELP_RU, LIMITS_OWNER_RU = CHAT_SYSTEM, HELP, LIMITS_OWNER  # ключи английского словаря (у заказчика ниже — правки)
if STUDIO:  # у заказчика: без автора, без «ноутбука», ограничения одинаковые для всех
    CHAT_SYSTEM = (CHAT_SYSTEM.replace("на его ноутбуке (видеокарта RTX 5070 Ti Laptop, 12 ГБ)", "на компьютере, где ты установлен,")
                   .replace("Если хозяин ошибается", "Если собеседник ошибается"))
    LIMITS_OWNER = LIMITS_GUEST
    HELP = HELP.replace("живу на компьютере хозяина, работаю без облака", "работаю на этом компьютере, без облака").replace(
        "Ноут должен быть включён.", "Компьютер, где я установлен, должен быть включён.")
ADMIN_WORD = "администратора" if STUDIO else "автора"


# ---------- язык: русский (по умолчанию) или английский ----------
# Русский текст остаётся в коде как есть — он же ключ словаря web/i18n-en.json (как msgid в gettext).
# Английскому собеседнику всё, что уходит в Telegram, переводится на выходе (tg, tg_photo, tg_voice, tg_doc); приложение и
# веб-страницы переводит web/i18n.js тем же словарём. Русскому — ни байта не меняется. Журналы остаются по-русски.
def norm_lang(v):
    v = str(v or "").strip().lower()
    return "en" if v.startswith("en") else "ru" if v.startswith("ru") else ""


LANG = norm_lang(ENV.get("LANG")) or "ru"  # только из .env: системная LANG (en_US.UTF-8 на Linux) не в счёт
LANG_FILE = os.path.join(HERE, "lang.json")  # {"users": {uid: "en"|"ru"}, "known": [...]} — выбор /lang; в git не идёт
LANG_SEEN = {}  # uid → language_code из Telegram (язык интерфейса Telegram), если человек сам язык не выбирал
_I18N = {}
_PH = re.compile(r"\{\{|\}\}|\{([A-Za-z_]\w*|\d*)(?:![rsa])?(?::[^{}]*)?\}")
_CYR = re.compile("[А-Яа-яЁё]")
_EMO = re.compile(r"^[^\w\s]+\s+(?=\w)")  # значок в начале подписи кнопки


def _i18n_build():
    """словарь → точные строки, шаблоны с {0} (по длине текста), известные куски одной регуляркой"""
    try:
        d = json.load(open(os.path.join(HERE, "web", "i18n-en.json"), encoding="utf-8"))
    except Exception as e:
        log("язык: нет словаря web/i18n-en.json —", e)
        d = {}
    exact, tpls, pieces = {}, [], []

    def unesc(s):
        return s.replace("{{", "{").replace("}}", "}")

    def add(k, v):
        if not k or not _CYR.search(k):
            return
        toks = [m for m in _PH.finditer(k) if m.group(0) not in ("{{", "}}")]
        if not toks:
            uk = unesc(k)
            exact.setdefault(uk, unesc(v))
            if len(_CYR.findall(uk)) >= 3 or re.fullmatch("[А-ЯЁ]{2}", uk):  # и единицы: ГБ, МБ
                pieces.append(uk)
            return
        src, names, lits, last = "", [], [], 0
        for m in _PH.finditer(k):
            lit = k[last:m.start()]
            if m.group(0) in ("{{", "}}"):
                src += re.escape(lit + m.group(0)[0])
                lits.append(lit + m.group(0)[0])
            else:
                src += re.escape(lit) + "\0"
                lits.append(lit)
                names.append(m.group(0))
            last = m.end()
        src += re.escape(k[last:])
        lits.append(k[last:])
        ml = [not k[m.end():].strip(" ") or k[m.end():].startswith("\n") for m in toks]  # текст в {0} многострочный, только если дальше конец или новая строка
        lit_all = "".join(lits)
        ncyr = len(_CYR.findall(lit_all))
        if not ncyr:
            return
        label = len(names) == 1 and not lits[-1] and re.search(r":\s*$", lits[0])  # «Ты: {0}» — подпись перед любым текстом
        parts = src.split("\0")
        rx = parts[0] + "".join((r"([\d.,:\-–+ ]+?)" if ncyr < 4 and not label else r"(.*?)" if ml[i] else r"([^\n]*?)") + x for i, x in enumerate(parts[1:]))
        tpls.append((len(lit_all), max(lits, key=len), re.compile("^" + rx + "$", re.S), names, v))

    for k, v in d.items():
        add(k, v)
        if k.strip() != k:
            add(k.strip(), v.strip())
        m = _EMO.match(k)
        if m and _EMO.match(v):  # «🎨 Нарисовать» — и без значка: в приложении кнопки рисуются без эмодзи
            add(k[m.end():], v[_EMO.match(v).end():])
        if "\n" in k:  # многострочные — ещё и по строкам: сообщения часто склеены из нескольких
            a, b = k.split("\n"), v.split("\n")
            if len(a) == len(b):
                for x, y in zip(a, b):
                    if x.strip():
                        add(x.strip(), y.strip())
    tpls.sort(key=lambda t: -t[0])
    pieces.sort(key=len, reverse=True)
    pat = "|".join((r"(?<![\w])" if p[0].isalnum() else "") + re.escape(p) + (r"(?![\w])" if p[-1].isalnum() else "") for p in pieces)
    _I18N.update(exact=exact, tpls=tpls, pieces=re.compile(pat) if pat else None, memo={})


def _i18n_fill(t, g):
    names, anon = t[3], [0]

    def one(m):
        tok = m.group(0)
        if tok in ("{{", "}}"):
            return tok[0]
        if tok == "{}":
            idx = [i for i, n in enumerate(names) if n == "{}"]
            i = idx[anon[0]] if anon[0] < len(idx) else -1
            anon[0] += 1
        else:
            i = names.index(tok) if tok in names else -1
        return _tr_en(g[i]) if i >= 0 else tok
    return _PH.sub(one, t[4])


def _tr_dot(x):
    """пункт перечня: «…: 15 ГБ.» — точку в конце отдельно, если без неё переводится"""
    t = _tr_en(x)
    if _CYR.search(t) and x.endswith("."):
        t2 = _tr_en(x[:-1]) + "."
        if not _CYR.search(t2):
            return t2
    return t


def _tr_en(s):
    if not s or not _CYR.search(s):
        return s
    if not _I18N:
        _i18n_build()
    ex, memo = _I18N["exact"], _I18N["memo"]
    if s in ex:
        return ex[s]
    if s in memo:
        return memo[s]
    out = None
    core = s.strip()
    if core != s:
        i = s.index(core) if core else len(s)
        out = s[:i] + _tr_en(core) + s[i + len(core):]
    elif _I18N["pieces"] and "\n" not in s and not _CYR.search(_I18N["pieces"].sub("", s)):  # целиком из известных кусков: «🌐 Поиск в интернете ✅»
        out = _I18N["pieces"].sub(lambda m: ex[m.group(0)], s)
    if out is None and "; " in s and "\n" not in s:  # перечень через «; » — сначала по пунктам, если так переводится целиком
        o = "; ".join(_tr_dot(x) for x in s.split("; "))
        out = None if _CYR.search(o) else o
    if out is None and core == s:
        for t in _I18N["tpls"]:
            if t[1] in s:
                m = t[2].match(s)
                if m:
                    out = _i18n_fill(t, m.groups())
                    break
        if out is None:
            e = _EMO.match(s)
            if "\n" in s:
                out = "\n".join(_tr_en(x) for x in s.split("\n"))
            elif e:  # «✅ свободно на диске 130 ГБ» — значок отдельно, текст по словарю
                out = s[:e.end()] + _tr_en(s[e.end():])
            else:
                m = _I18N["pieces"].search(s) if _I18N["pieces"] else None
                if m and m.end() < len(s) and not _CYR.search(s[:m.start()]):  # «✅ Ollama работает» + «, моделей: 5» — начало известно, остаток отдельно
                    out = s[:m.start()] + ex[m.group(0)] + _tr_en(s[m.end():])
                else:
                    out = _I18N["pieces"].sub(lambda m: ex[m.group(0)], s) if _I18N["pieces"] else s
    if len(memo) > 5000:
        memo.clear()
    memo[s] = out
    return out


def tr(text, lang=None):
    """текст для человека → на его язык. Русский — как есть."""
    lang = lang or lang_of()
    return _tr_en(text) if lang == "en" and isinstance(text, str) else text


def T(text, lang=None):
    """строка-ключ целиком (подсказки модели, шаблоны с {name}) — без разбора по кускам; нет перевода — как есть"""
    if (lang or lang_of()) != "en":
        return text
    if not _I18N:
        _i18n_build()
    return _I18N["exact"].get(text, text)


def tr_kb(kb, lang):
    """подписи кнопок (нижняя клавиатура и кнопки под сообщением); данные кнопок не трогаем"""
    if lang != "en" or not isinstance(kb, dict):
        return kb
    out = dict(kb)
    for key in ("keyboard", "inline_keyboard"):
        if key in kb:
            out[key] = [[({**b, "text": _tr_en(b.get("text", ""))} if isinstance(b, dict) else b) for b in row] for row in kb[key]]
    return out


def untr(text):
    """нажатая кнопка нижней клавиатуры приходит текстом — английскую подпись назад в русскую, чтобы сработала как раньше"""
    if not text or _CYR.search(text):
        return text
    if not _I18N:
        _i18n_build()
    rev = _I18N.get("rev")
    if rev is None:  # только кнопки: подпись начинается не с буквы (эмодзи, ←, ➕…)
        rev = _I18N["rev"] = {v: k for k, v in _I18N["exact"].items() if k and not k[0].isalnum() and not k[0].isspace() and len(k) < 60}
    return rev.get(text, text)


_LANGS = {}


def lang_load():
    if not _LANGS:
        try:
            d = json.load(open(LANG_FILE, encoding="utf-8"))
        except FileNotFoundError:  # первый запуск с языками: кто уже пользуется ботом — остаётся на языке установки (LANG)
            d = {"users": {}, "known": sorted({str(i) for i in owners()} | {str(i) for i in load_users()})}
            lang_save(d)
        except Exception as e:
            log("язык: lang.json не читается —", e)
            d = {"users": {}, "known": []}
        _LANGS.update(users=d.get("users") or {}, known=set(d.get("known") or []))
    return _LANGS


def lang_save(d=None):
    d = d or {"users": _LANGS.get("users", {}), "known": sorted(_LANGS.get("known", set()))}
    try:
        tmp = LANG_FILE + ".tmp"
        json.dump(d, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        os.replace(tmp, LANG_FILE)
    except Exception as e:
        log("язык: не сохранил lang.json —", e)


def lang_set(uid, lang):
    st = lang_load()
    st["users"][str(uid)] = lang
    lang_save()


def lang_of(chat=None):
    """язык собеседника: выбор /lang → язык Telegram (только у новых людей) → LANG из .env.
    Окно программы на этот ответ встроенного чата может попросить английский (CUR.win_lang):
    lang.json не меняется, Telegram остаётся на /lang."""
    if chat is None:
        chat = getattr(CUR, "chat", None)
    if getattr(CUR, "win_lang", "") == "en":
        cur = str(getattr(CUR, "chat", "") or "")
        if cur.startswith("app:"):
            uid = cur.split(":", 1)[1]
            asked = "" if chat is None else str(chat)
            if asked in ("", cur, uid, "app:" + uid):
                return "en"
    if chat is None:
        return LANG
    key = str(chat)
    if key.startswith("app:"):
        key = key.split(":", 1)[1]
    elif key.startswith("-"):  # группа — язык того, кто сейчас пишет
        key = str(getattr(CUR, "uid", "") or "")
    st = lang_load()
    if key in st["users"]:
        return st["users"][key]
    code = norm_lang(LANG_SEEN.get(key))
    if code and key not in st["known"]:
        return code
    return LANG


def lang_seen(frm):
    """запомнить язык интерфейса Telegram у человека (для тех, кто ещё не выбрал язык)"""
    uid, code = (frm or {}).get("id"), (frm or {}).get("language_code")
    if uid is not None and code:
        LANG_SEEN[str(uid)] = code


LOG_MAX, LOG_KEEP = 10_000_000, 5  # bot.log больше 10 МБ → bot.log.1 … bot.log.5, старше — удаляется
_LOG_LOCK = threading.Lock()


def log_rotate(path=None):
    """bot.log → bot.log.1, .1 → .2 … последний (.5) пропадает. На Windows файл может держать другой процесс — тогда в другой раз."""
    path = path or LOG
    try:
        for i in range(LOG_KEEP - 1, 0, -1):
            if os.path.exists(f"{path}.{i}"):
                os.replace(f"{path}.{i}", f"{path}.{i + 1}")
        os.replace(path, f"{path}.1")
    except OSError:
        pass


def log(*a):
    s = time.strftime("%Y-%m-%d %H:%M:%S ") + " ".join(str(x) for x in a)
    if sys.stdout and sys.stdout.isatty():  # под смотрителем stdout — это bot.out: туда не дублируем
        print(s, flush=True)
    try:
        with _LOG_LOCK:
            with open(LOG, "a", encoding="utf-8") as f:
                f.write(s + "\n")
                big = f.tell() > LOG_MAX
            if big:
                log_rotate()
    except Exception:
        pass


def said(text):
    """что писать в журнал вместо текста сообщения: сам текст туда не попадает (LOG_TEXT=1 в .env — для отладки)"""
    text = str(text or "")
    if ENV.get("LOG_TEXT") == "1":
        return text[:80]
    if text.startswith("/"):
        return text.split()[0][:30]  # команда — без того, что после неё
    return f"сообщение, {len(text)} зн."


# ---------- HTTP ----------
def tg_opener():
    if PROXY:
        return urllib.request.build_opener(urllib.request.ProxyHandler({"http": PROXY, "https": PROXY}))
    return urllib.request.build_opener()  # urllib сам берёт системный прокси Windows


TG = tg_opener()
LOCAL = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # локальные сервисы — мимо прокси


def http_json(opener, url, data=None, timeout=60):
    body = None if data is None else json.dumps(data).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"} if body else {})
    with opener.open(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def retry(f, tries=4):
    """Провайдер иногда рвёт связь с Telegram (WinError 10054) — повторить"""
    for i in range(tries):
        try:
            return f()
        except urllib.error.HTTPError:
            raise  # ответ Telegram (400 и т.п.) — повтор не поможет
        except (urllib.error.URLError, ConnectionError, TimeoutError, OSError) as e:
            if i == tries - 1:
                raise
            log("повтор после сбоя связи:", e)
            time.sleep(2 + 2 * i)


# Дорога к Telegram: провайдер душит api.telegram.org, поэтому — через сервер игры (Caddy /tg-api, пароль ноутбука).
# Сервер не отвечает — 5 минут идём напрямую, потом снова пробуем сервер.
TG_RELAY = (ENV.get("TG_RELAY") or (ENV.get("TUNNEL_SERVER", "").replace("/tiberius-tunnel", "/tg-api")
                                     if ENV.get("TUNNEL_SERVER") else "")).rstrip("/")
TG_AUTH = ENV.get("TUNNEL_AUTH", "")
# Приёмная на сервере (TG_FRONT=1): Telegram круглосуточно опрашивает сервер, а бот забирает сообщения у него.
# Ноут без связи — сообщения не теряются, а сервер сам отвечает в личку «сейчас не на связи».
# getUpdates в этом режиме — только через сервер (напрямую нельзя: два опроса одного бота мешают друг другу).
TG_FRONT = ENV.get("TG_FRONT") == "1" and bool(TG_RELAY)
if TG_FRONT:
    TG_RELAY = TG_RELAY.replace("/tg-api", "/tg-front")
RELAY = {"down_until": 0.0, "via": None}
NOPROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def tg_open(path, data=None, headers=None, timeout=70):
    """path — 'bot<токен>/метод' или 'file/bot<токен>/…'; → байты ответа"""
    front_poll = TG_FRONT and path.endswith("/getUpdates")
    use_relay = bool(TG_RELAY and TG_AUTH) and (time.time() >= RELAY["down_until"] or front_poll)
    if use_relay:
        req = urllib.request.Request(f"{TG_RELAY}/{path}", data=data, headers={**(headers or {}), "Authorization": TG_AUTH})
        try:
            with NOPROXY.open(req, timeout=timeout) as r:
                body = r.read()
            if RELAY["via"] != "relay":
                log("telegram: через приёмную на сервере" if TG_FRONT else "telegram: через сервер")
                RELAY["via"] = "relay"
            return body
        except urllib.error.HTTPError as e:
            if e.code not in (401, 403, 502, 503, 504):
                raise  # это ответ самого Telegram (400 и т.п.)
            err = e
        except (urllib.error.URLError, ConnectionError, TimeoutError, OSError) as e:
            if isinstance(e, TimeoutError) or "timed out" in str(e):
                raise  # медленно, но сервер жив — повторим через него же
            err = e
        if front_poll:
            raise err  # сообщения лежат на сервере — ждём его, а не идём к Telegram напрямую
        RELAY["down_until"] = time.time() + 300
        log("telegram: сервер не отвечает (", err, ") — 5 минут напрямую")
    req = urllib.request.Request(f"https://api.telegram.org/{path}", data=data, headers=headers or {})
    with TG.open(req, timeout=timeout) as r:
        body = r.read()
    if RELAY["via"] != "direct":
        log("telegram: напрямую")
        RELAY["via"] = "direct"
    return body


def tg_call(method, params, timeout):
    body = json.dumps(params).encode("utf-8") if params else None
    return json.loads(tg_open(f"bot{TOKEN}/{method}", body, {"Content-Type": "application/json"} if body else None, timeout).decode("utf-8"))


APP = None          # модуль app.py (приложение) — чаты "app:<uid>" идут туда, а не в Telegram
# ---------- параллельность: каждый чат — своя очередь, видеокарта — одна на всех ----------
import queue as _queue
class GpuBusy(RuntimeError):
    """видеокарту не дождались: кто-то держит её дольше GPU_WAIT_S (модель зависла или очередь очень длинная)"""
    def __init__(self, held=None):
        super().__init__("видеокарта занята" + (f": {held}" if held else ""))
        self.held = held


GPU_WAIT_S = 180  # сколько ждать видеокарту в очереди, с; можно переопределить в .env: GPU_WAIT_S=…


class _GpuLock:
    """RLock видеокарты, который помнит, кто его держит и с каких пор — чтобы зависание было видно в самопроверке.
    Ждать его можно не дольше GPU_WAIT_S: потом GpuBusy («занят, попробуй через минуту»), а не тишина до 15 минут."""
    def __init__(self):
        self._l, self.owner, self.since, self.depth = threading.RLock(), None, 0.0, 0

    def acquire(self, blocking=True, timeout=-1):
        ok = self._l.acquire(blocking, timeout)
        if ok:
            self.depth += 1
            if self.depth == 1:
                f = sys._getframe(1)
                while f and f.f_code.co_name in ("acquire", "__enter__", "wrap"):
                    f = f.f_back
                self.owner, self.since = f"{threading.current_thread().name}: {f.f_code.co_name if f else '?'}", time.time()
        return ok

    def release(self):
        self.depth -= 1
        if self.depth == 0:
            self.owner = None
        self._l.release()

    def acquire_or_busy(self, timeout=None):
        """взять замок или GpuBusy; глубина > 1 (уже держим) не ждёт"""
        if timeout is None:
            try:
                timeout = max(1, int(ENV.get("GPU_WAIT_S") or GPU_WAIT_S))
            except ValueError:
                timeout = GPU_WAIT_S
        if not self.acquire(True, timeout):
            raise GpuBusy(self.held())
        return True

    def __enter__(self):
        self.acquire_or_busy()  # не взяли → исключение ДО входа в with: release() не вызывается
        return self

    def __exit__(self, *a):
        self.release()

    def held(self):
        """→ «кто, сколько секунд» или None"""
        return f"{self.owner}, {int(time.time() - self.since)} с" if self.owner else None


GPU_LOCK = _GpuLock()   # модели (Ollama/ComfyUI) по очереди: на 12 ГБ им вместе тесно
CUR = threading.local()        # какой чат обрабатывает этот поток — чтобы сказать «ты в очереди»
CHAT_Q, QL = {}, threading.Lock()
ACTIVE = [0]                   # сколько сообщений в работе — перезапуск бота ждёт нуля


def on_gpu(fn):
    def wrap(*a, **k):
        if not GPU_LOCK.acquire(blocking=False):
            chat = getattr(CUR, "chat", None)
            if chat is not None and not getattr(CUR, "told", False):
                CUR.told = True
                try:
                    log("видеокарта занята — чат", chat, "ждёт")  # за кулисами: человеку это знать незачем
                except Exception:
                    pass
            GPU_LOCK.acquire_or_busy()
        if GPU_LOCK.depth == 1:
            chat = getattr(CUR, "chat", None)
            GPU_LOCK.owner = fn.__name__ + (f" (чат {chat})" if chat is not None else f" ({threading.current_thread().name})")
        try:
            return fn(*a, **k)
        finally:
            GPU_LOCK.release()
    wrap.__name__, wrap.on_gpu = fn.__name__, True
    return wrap


def _worker(chat, q):
    while True:
        fn, arg = q.get()
        CUR.chat, CUR.told = chat, False
        try:
            fn(arg)
        except GpuBusy as e:  # модель занята/зависла: человеку — коротко и по делу, в журнал — кто держит
            log("видеокарта занята — отказал чату", chat, "|", e.held)
            try:
                send(chat, "⏳ Занят, попробуй через минуту.")
            except Exception:
                pass
        except Exception as e:
            log("ERROR", traceback.format_exc())
            try:
                send(chat, f"Ошибка: {e}")
            except Exception:
                pass
        finally:
            with QL:
                ACTIVE[0] -= 1


def submit(chat, fn, arg):
    """Сообщения одного чата — строго по порядку, разных чатов — параллельно"""
    SEEN["t"] = time.time()
    with QL:
        q = CHAT_Q.get(chat)
        if q is None:
            q = CHAT_Q[chat] = _queue.Queue()
            threading.Thread(target=_worker, args=(chat, q), daemon=True).start()
        ACTIVE[0] += 1
    q.put((fn, arg))


def is_app(chat):
    return isinstance(chat, str) and chat.startswith("app:")


def tg(method, http_timeout=70, **params):
    if APP and (is_app(params.get("chat_id")) or str(params.get("callback_query_id", "")).startswith("app")):
        return APP.tg(method, params)
    if not TG_ON:  # режим «только приложение»: в Telegram ничего не уходит
        return {"ok": False, "result": {"message_id": 0}}
    if method == "getUpdates":  # длинный опрос повторяет главный цикл
        return tg_call(method, params, http_timeout)
    params = tg_tr(method, params)
    th = getattr(CUR, "thread", None)  # отвечаем в ту же тему Telegram, откуда пришло сообщение
    if th and method in THREAD_METHODS and "message_thread_id" not in params and str(params.get("chat_id")) == str(getattr(CUR, "chat", "")):
        params["message_thread_id"] = th
    return retry(lambda: tg_call(method, params, http_timeout))


def tg_tr(method, params):
    """английскому собеседнику — текст, подпись, название темы и подписи кнопок по-английски (Telegram; приложение переводит web/i18n.js)"""
    if method in ("getUpdates", "setMyCommands", "getFile", "getMe"):
        return params
    lang = lang_of(params["chat_id"]) if params.get("chat_id") is not None else lang_of()
    if lang != "en":
        return params
    p = dict(params)
    for f in ("text", "caption", "name"):
        if isinstance(p.get(f), str):
            p[f] = _tr_en(p[f])
    if isinstance(p.get("reply_markup"), dict):
        p["reply_markup"] = tr_kb(p["reply_markup"], lang)
    return p


THREAD_METHODS = {"sendMessage", "sendPhoto", "sendDocument", "sendVoice", "sendChatAction", "sendAudio", "sendMediaGroup"}


def thread_field(chat):
    th = getattr(CUR, "thread", None)
    return [("message_thread_id", str(th))] if th and str(chat) == str(getattr(CUR, "chat", "")) else []


def tg_send(chat, text):
    for i in range(0, len(text), 4000):
        tg("sendMessage", chat_id=chat, text=text[i:i + 4000])


def to_jpeg(png, q=88):
    """Превью для Telegram: JPEG в 5–10 раз легче PNG — провайдер режет загрузку в Telegram"""
    try:
        import io
        from PIL import Image
        out = io.BytesIO()
        Image.open(io.BytesIO(png)).convert("RGB").save(out, "JPEG", quality=q, optimize=True)
        return out.getvalue()
    except Exception:
        return png


def tg_photo(chat, png, caption, as_file=False, kb=None):
    if APP and is_app(chat):
        return APP.photo(chat, png, caption, as_file, kb)
    caption, kb = tr(caption, lang_of(chat)), tr_kb(kb, lang_of(chat))
    boundary = uuid.uuid4().hex
    data, ctype, fname = (png, "image/png", "tiberius.png") if as_file else (to_jpeg(png), "image/jpeg", "tiberius.jpg")
    field = "document" if as_file else "photo"
    parts = []
    fields = [("chat_id", str(chat)), ("caption", caption[:1000])] + ([("reply_markup", json.dumps(kb))] if kb else []) + thread_field(chat)
    for k, v in fields:
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode("utf-8"))
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"; filename="{fname}"\r\nContent-Type: {ctype}\r\n\r\n'.encode("utf-8"))
    parts.append(data)
    parts.append(f"\r\n--{boundary}--\r\n".encode("utf-8"))
    body = b"".join(parts)

    def go():
        return json.loads(tg_open(f"bot{TOKEN}/send{'Document' if as_file else 'Photo'}", body,
                                  {"Content-Type": f"multipart/form-data; boundary={boundary}"}, 90 if as_file else 60))
    return retry(go, tries=3)


def action(chat, what):
    try:
        tg("sendChatAction", chat_id=chat, action=what, http_timeout=10)
    except Exception:
        pass


# ---------- Ollama ----------
_tags = {"t": 0, "names": []}


def installed():
    if time.time() - _tags["t"] > 60:
        try:
            _tags["names"] = [m["name"] for m in http_json(LOCAL, f"{OLLAMA}/api/tags", timeout=10).get("models", [])]
            _tags["t"] = time.time()
        except Exception:
            pass
    return _tags["names"]


def _embed_name(n):
    """модель поиска по базе, не для разговора. bge-m3 и другие эмбеддинги в список «кто отвечает» не входят;
    сам поиск по базе по-прежнему зовёт EMBED_MODEL"""
    low = (n or "").lower()
    if any(k in low for k in ("embed", "bge", "nomic", "minilm")):
        return True
    emb = (EMBED_MODEL or "").lower().split(":")[0]
    return bool(emb) and (low == emb or low.startswith(emb + ":"))


def chosen_chat_model():
    """ручной выбор модели для разговора (при llama.cpp это запасная). Эмбеддинг — как будто выбора нет"""
    m = STATE.get("model")
    return m if m and not _embed_name(m) else None


def cur_model():
    """Выбранная через /model, иначе первая установленная из списка OLLAMA_MODEL.
    Эмбеддинг (bge-m3) для разговора не берём — это поиск по базе"""
    if chosen_chat_model():
        return chosen_chat_model()
    names = installed()
    for m in MODELS:
        if m in names or m + ":latest" in names:
            if STATE.get("auto") != m:
                log("модель:", m)
                STATE["auto"] = m
            return m
    # ни одной из списка нет (у заказчика поставили другую) — любая установленная разговорная
    chat = [n for n in names if not _embed_name(n)]
    if chat:
        if STATE.get("auto") != chat[0]:
            log("модель (из установленных):", chat[0])
            STATE["auto"] = chat[0]
        return chat[0]
    return MODELS[-1]


GPU = {"img": False}  # в видеокарте висят модели картинок — перед разговором выгрузить


def free_comfy():
    if GPU["img"]:
        try:
            http_json(LOCAL, f"{COMFY}/free", {"unload_models": True, "free_memory": True}, timeout=30)
        except Exception:
            pass
        GPU["img"] = False


def free_llm():
    """Выгрузить языковые модели из видеопамяти перед рисованием (и llama-server с Qwen4 — поднимется сам к следующему разговору)"""
    if LLM_ENGINE == "llamacpp" and ENV.get("LLAMA_FREE_GPU", "1") != "0":
        llama_stop("видеокарта нужна другому")
    try:
        for m in http_json(LOCAL, f"{OLLAMA}/api/ps", timeout=10).get("models", []):
            http_json(LOCAL, f"{OLLAMA}/api/generate", {"model": m["name"], "keep_alive": 0}, timeout=60)
    except Exception:
        pass


try:
    import stats as STATS  # приборы: скорость ответов и железо (stats.py). Нет файла — просто не считаю
except Exception:
    STATS = None


def _stat(engine, j, t0, first=None, body=None, stream=False):
    """приборы: записать скорость ответа основной модели (экран «Приборы», /stats). Ответ не ломает никогда"""
    if not STATS:
        return
    try:
        b = body or {}
        ctx = int(ENV.get("LLAMA_CTX") or 32768) if engine == "llama.cpp" else (b.get("options") or {}).get("num_ctx")
        r = STATS.record(engine, j or {}, t0, first, model=b.get("model"), ctx=ctx, stream=stream)
        if r:  # в журнал — чтобы сверить с журналом llama-server / Ollama
            log(f"приборы: {r['model']} ({engine}) {r['gen_tps']} ток/с, запрос {r['prompt_tps']} ток/с ({r['prompt_tokens']} ток.), "
                f"до первого слова {r['ttft']} с, ответ {r['gen_tokens']} ток.")
    except Exception as e:
        log("приборы: не записал —", repr(e)[:200])


def _ollama_stream(body, on_text):
    """Потоковый ответ Ollama: on_text(текст_пока, думает) на каждый кусок → итоговое сообщение"""
    req = urllib.request.Request(f"{OLLAMA}/api/chat", data=json.dumps(body).encode("utf-8"), headers={"Content-Type": "application/json"})
    content, calls, thinking = "", [], False
    t0, first = time.time(), None
    with LOCAL.open(req, timeout=900) as r:
        for line in r:
            if not line.strip():
                continue
            ch = json.loads(line)
            if ch.get("error"):
                raise RuntimeError(ch["error"])
            m = ch.get("message") or {}
            if first is None and (m.get("content") or m.get("thinking") or m.get("tool_calls")):
                first = time.time()
            if m.get("tool_calls"):
                calls += m["tool_calls"]
            if m.get("content"):
                content += m["content"]
                shown = content.split("<tool_call>")[0]  # вызов поиска текстом (у части моделей) — не показываю
                if shown.strip() or "<tool_call>" not in content:
                    on_text(shown, False)
            elif m.get("thinking") and not thinking:
                thinking = True
                on_text(content, True)
            if ch.get("done"):
                _stat("ollama", ch, t0, first, body, True)
                break
    return {"content": content, "tool_calls": calls}


def _ollama_once(body):
    """ответ Ollama без потока → message (и замер скорости для приборов)"""
    t0 = time.time()
    j = http_json(LOCAL, f"{OLLAMA}/api/chat", body, timeout=900)
    _stat("ollama", j, t0, None, body)
    return j.get("message") or {}


def one_system(messages):
    """все системные сообщения из начала — в одно. Шаблон Qwen 27B («Подумать глубже») не принимает второе системное
    и отвечает ошибкой 500. Выдержки из базы сюда больше не кладём: склейка каждый ход меняла бы префикс (chat_messages)"""
    head = []
    for m in messages:
        if m.get("role") != "system" or m.get("images"):
            break
        head.append(m)
    if len(head) < 2:
        return messages
    return [{"role": "system", "content": "\n\n".join(m["content"] for m in head)}] + messages[len(head):]


def chat_messages(sysmsg, history, tail=None):
    """запрос к модели. Системная подсказка и история — общий префикс: его кэшируют llama.cpp и Strata между ходами.
    Выдержка из базы и поиск заранее каждый ход другие. Вторым системным сообщением они попадали в one_system и
    склеивались с подсказкой — префикс разъезжался, и движок заново читал всю историю. Теперь тот же текст идёт
    отдельным сообщением после истории и в сам разговор не пишется. Роль user, не system: шаблон Qwen не принимает
    системное не в начале, а one_system как раз склеил бы ведущие системные обратно в префикс"""
    msgs = [{"role": "system", "content": sysmsg}] + list(history)
    if tail:
        msgs.append({"role": "user", "content": tail})
    return msgs


# ---------- llama-server (Qwen4 через llama.cpp): тот же ответ, что у Ollama ----------
LLAMA = {"proc": None, "fail": 0.0, "starting": False, "told": 0.0, "fb": 0, "lock": threading.Lock()}
# Вторая модель (без цензуры) — только личный Тиберий и только если файл лежит на месте. В 12 ГБ обе сразу не влезают.
BRAIN_CV = threading.Condition()
BRAIN = {"pref": None, "loaded": None, "owner_at": 0.0, "other_at": 0.0, "busy": 0, "switching": False, "hold_until": 0.0, "note": None,
         "unc_fail": 0.0}  # unc_fail — когда модель без цензуры последний раз не поднялась (полчаса не пробуем её сами)
UNC_RETRY = 1800
UNCENSORED_NAME = "Qwen4-35B-A3B-Uncensored-AD-IQ3_S.gguf"


def llama_ok():
    try:
        with LOCAL.open(f"{LLAMA_URL}/health", timeout=3) as r:
            return r.status == 200
    except Exception:
        return False


def llama_messages(messages):
    """сообщения Ollama → OpenAI (llama-server): системные из начала — в одно; системные посреди разговора — пользовательские
    с пометкой (шаблон Qwen ругается на системное не в начале); вызовы инструментов получают id, ответ инструмента — tool_call_id"""
    out, pending, n = [], [], 0
    for i, m in enumerate(one_system(messages)):
        role, content = m.get("role"), m.get("content") or ""
        if role == "system" and i > 0:
            out.append({"role": "user", "content": "[Указание программы] " + content})
        elif role == "assistant" and m.get("tool_calls"):
            calls = []
            for c in m["tool_calls"]:
                f = c.get("function") or {}
                args = f.get("arguments")
                cid = c.get("id") or f"call_{n}"
                n += 1
                calls.append({"id": cid, "type": "function", "function": {
                    "name": f.get("name") or "", "arguments": args if isinstance(args, str) else json.dumps(args or {}, ensure_ascii=False)}})
                pending.append((cid, f.get("name")))
            out.append({"role": "assistant", "content": content, "tool_calls": calls})
        elif role == "tool":
            name = m.get("tool_name") or m.get("name")
            k = next((j for j, (_, nm) in enumerate(pending) if nm == name), 0 if pending else None)
            cid = m.get("tool_call_id") or (pending.pop(k)[0] if k is not None else f"call_{n}")
            out.append({"role": "tool", "tool_call_id": cid, "content": content})
        elif m.get("images") and role == "user":  # картинка: Ollama кладёт base64 в images, OpenAI — в content (Qwen4 с --mmproj)
            out.append({"role": "user", "content": [{"type": "text", "text": content}] + [
                {"type": "image_url", "image_url": {"url": f"data:{img_mime(i)};base64,{i}"}} for i in m["images"]]})
        else:
            out.append({"role": role if role in ("system", "user", "assistant") else "user", "content": content})
    return out


def img_mime(b64):
    """тип картинки по началу base64 (Telegram — jpeg, приложение — jpeg/png/webp/gif)"""
    return ("image/png" if b64.startswith("iVBOR") else "image/webp" if b64.startswith("UklGR") else
            "image/gif" if b64.startswith("R0lGO") else "image/jpeg")


def llama_body(messages, think=False, tools=None, temperature=0.5, num_predict=None, fmt=None, stream=False):
    body = {"model": "qwen4", "messages": llama_messages(messages), "stream": bool(stream), "temperature": temperature}
    if num_predict:
        body["max_tokens"] = num_predict
    if tools:
        body["tools"] = tools
    if not think:
        body["reasoning_effort"] = "none"
        body["chat_template_kwargs"] = {"enable_thinking": False}
    elif isinstance(think, str) and think not in ("true", "1"):
        body["reasoning_effort"] = think  # high / low — уровень размышления
    else:
        body["chat_template_kwargs"] = {"enable_thinking": True}
    if isinstance(fmt, dict):
        body["response_format"] = {"type": "json_schema", "json_schema": {"name": "answer", "schema": fmt}}
    elif fmt:
        body["response_format"] = {"type": "json_object"}
    return body


def llama_msg(m):
    """ответ OpenAI (message) → как у Ollama: content, tool_calls с аргументами-словарём, thinking"""
    calls = []
    for c in m.get("tool_calls") or []:
        f = c.get("function") or {}
        args = f.get("arguments")
        if isinstance(args, str):
            try:
                args = json.loads(args) if args.strip() else {}
            except ValueError:
                pass  # не JSON — оставляю строкой, chat_answer разберётся
        calls.append({"function": {"name": f.get("name"), "arguments": args}})
    out = {"content": m.get("content") or "", "tool_calls": calls}
    if m.get("reasoning_content"):
        out["thinking"] = m["reasoning_content"]
    return out


def LLAMA_STALL_S():
    """сколько ждать следующий кусок от llama-server (на каждое чтение, не на весь ответ); ENV LLAMA_STALL_S, по умолчанию 240"""
    try:
        return max(1, int(ENV.get("LLAMA_STALL_S") or 240))
    except ValueError:
        return 240


def _llama_stream(body, on_text):
    """потоковый ответ llama-server (SSE): on_text(текст_пока, думает) — как _ollama_stream"""
    req = urllib.request.Request(f"{LLAMA_URL}/v1/chat/completions", data=json.dumps(body).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    content, thinking, reasoning, calls = "", False, "", {}
    t0, first, fin = time.time(), None, {}  # fin — последний кусок с timings (цифры самого llama-server)
    with LOCAL.open(req, timeout=LLAMA_STALL_S()) as r:  # тишина дольше этого — модель зависла: ошибка → ответит Gemma, замок освободится
        for line in r:
            line = line.strip()
            if not line.startswith(b"data:"):
                continue
            data = line[5:].strip()
            if data == b"[DONE]":
                break
            ch = json.loads(data)
            if ch.get("error"):
                raise RuntimeError(ch["error"])
            if ch.get("timings"):
                fin = ch
            for choice in ch.get("choices") or []:
                d = choice.get("delta") or {}
                if first is None and (d.get("content") or d.get("reasoning_content") or d.get("tool_calls")):
                    first = time.time()
                for tc in d.get("tool_calls") or []:
                    c = calls.setdefault(tc.get("index", len(calls)), {"id": "", "function": {"name": "", "arguments": ""}})
                    c["id"] = tc.get("id") or c["id"]
                    f = tc.get("function") or {}
                    c["function"]["name"] += f.get("name") or ""
                    c["function"]["arguments"] += f.get("arguments") or ""
                if d.get("content"):
                    content += d["content"]
                    shown = content.split("<tool_call>")[0]
                    if shown.strip() or "<tool_call>" not in content:
                        on_text(shown, False)
                elif d.get("reasoning_content"):
                    reasoning += d["reasoning_content"]
                    if not thinking:
                        thinking = True
                        on_text(content, True)
    _stat("llama.cpp", fin, t0, first, body, True)
    return llama_msg({"content": content, "reasoning_content": reasoning, "tool_calls": [calls[k] for k in sorted(calls)]})


def llama_chat(messages, think=False, tools=None, temperature=0.5, num_predict=None, on_text=None, fmt=None):
    with BRAIN_CV:  # переключение модели ждёт конца этого ответа и само не пускает новый, пока сервер перезапускается
        while BRAIN["switching"]:
            BRAIN_CV.wait(timeout=5)
        BRAIN["busy"] += 1
    try:
        body = llama_body(messages, think, tools, temperature, num_predict, fmt, stream=bool(on_text))
        if on_text:
            return _llama_stream(body, on_text)
        t0 = time.time()
        j = http_json(LOCAL, f"{LLAMA_URL}/v1/chat/completions", body, timeout=900)
        _stat("llama.cpp", j, t0, None, body)
        return llama_msg((j.get("choices") or [{}])[0].get("message") or {})
    finally:
        with BRAIN_CV:
            BRAIN["busy"] = max(0, BRAIN["busy"] - 1)
            BRAIN_CV.notify_all()


def llama_route(model, messages):
    """этот разговор — на llama-server? Только основная модель (model не задан или = текущая и не голосовая), без картинок"""
    if LLM_ENGINE != "llamacpp" or STATE.get("game"):
        return False
    if model and (model != cur_model() or model == talk_model()):
        return False
    if any(m.get("images") for m in messages) and not vision_on():
        return False  # Qwen4 запущен без зрения (нет LLAMA_MMPROJ) — картинки смотрит Gemma
    if llama_ok():
        return True
    llama_kick()
    if time.time() - LLAMA["told"] > 60:
        LLAMA["told"] = time.time()
        log("мозг Qwen4: llama-server не отвечает — отвечаю Gemma, сервер поднимаю в фоне")
    return False


VISION = {"at": 0.0, "on": False}


def vision_on():
    """llama-server сейчас запущен с файлом зрения (--mmproj): картинки и голос идут в Qwen4. Спрашиваем у самого сервера (/props, раз в
    30 с); сервер лёг или не ответил — Gemma. Нет LLAMA_MMPROJ — всегда False"""
    if LLM_ENGINE != "llamacpp" or not ENV.get("LLAMA_MMPROJ"):
        return False
    if time.time() - VISION["at"] < 30 and VISION["on"]:
        return llama_ok()
    try:
        with LOCAL.open(f"{LLAMA_URL}/props", timeout=3) as r:
            j = json.loads(r.read().decode("utf-8", "replace") or "{}")
        VISION["on"] = bool((j.get("modalities") or {}).get("vision"))
    except Exception:
        VISION["on"] = False
    VISION["at"] = time.time()
    return VISION["on"]


def voice_qwen4():
    """живой голосовой разговор идёт в основной Qwen4 (без размышления, ответ короткий), если llama-server отвечает; нет — Ollama-модель
    TALK_MODEL, как раньше. TALK_ON_QWEN4=0 — всегда TALK_MODEL"""
    return LLM_ENGINE == "llamacpp" and ENV.get("TALK_ON_QWEN4", "1") != "0" and not STATE.get("game") and llama_ok()


def deep_qwen4():
    """«Подумать глубже» и переписка ИИ идут на Qwen4 в llama-server: движок llamacpp, не выключено DEEP_ON_QWEN4=0,
    llama.cpp и модель установлены (или сервер уже отвечает). Иначе — как раньше, на DEEP_MODEL из Ollama"""
    if LLM_ENGINE != "llamacpp" or not DEEP_ON_QWEN4 or STATE.get("game"):
        return False
    if llama_ok():
        return True
    try:
        if HERE not in sys.path:
            sys.path.insert(0, HERE)
        import llm_switch as LS
        cfg = LS.config(ENV, HERE)
        return bool(LS.find_server(cfg)) and os.path.exists(LS.model_path(cfg))
    except Exception:
        return False


DEEP_BTN = "🤔 Обдумать ответ"


def deep_button(thought, fell_back=False):
    """кнопка «Обдумать ответ» под ответом. На Qwen4 она — тот же Qwen4 с размышлением и длинным ответом: нужна, только если
    ответ был без размышления (документы, голос, «Раздумья» выключены) или Qwen4 не ответил и ответила запасная модель.
    Без Qwen4 — как раньше: большая модель из Ollama (DEEP_MODEL), если она есть и это не она отвечала"""
    if deep_qwen4():
        return (not thought) or fell_back
    return deep_ollama() is not None and cur_model() != DEEP_MODEL


def deep_ollama():
    """Ollama-модель для глубокого режима (27B), если она задана и установлена; иначе None"""
    return DEEP_MODEL if DEEP_MODEL and DEEP_MODEL in installed() else None


def deep_name():
    return QWEN4_LABEL if deep_qwen4() else model_label(DEEP_MODEL)


def brain_label():
    """кто сейчас отвечает как основная модель: Qwen4 (llama-server) или Ollama-модель"""
    return QWEN4_LABEL if LLM_ENGINE == "llamacpp" and llama_ok() else model_label(cur_model())


QWEN4_NAME = "Qwen4-35B-A3B"


def self_model(model=None, images=False):
    """кто на самом деле ответит на этот разговор → (имя модели, движок) для строки «Кто ты» в подсказке.
    Так же, как llama_route: основная модель при LLM_ENGINE=llamacpp и живом llama-server — Qwen4; иначе Ollama-модель, как раньше"""
    if model and model != cur_model():
        return model, "Ollama"
    if LLM_ENGINE == "llamacpp" and (not images or vision_on()) and not STATE.get("game") and llama_ok():
        return QWEN4_NAME, "llama.cpp"
    return model or cur_model(), "Ollama"


def ident_note(name, en=False):
    """строка в подсказку: прошлые «я Gemma» в истории — это отвечала другая модель, сейчас отвечает name"""
    if en:
        return f"\nIf earlier in the conversation you called yourself a different model, a different model was answering then. Right now you are {name}."
    return f"\nЕсли в истории разговора ты называл себя другой моделью — тогда отвечала другая модель. Сейчас ты — {name}."


def swap_identity(text, old, new):
    """в готовой подсказке заменить «модель X, запущенная локально через Y» (русская и английская) и строку «Сейчас ты — X» —
    для «Подумать глубже» другой моделью"""
    for tpl in ("{0}, запущенная локально через {1}", "{0}, running locally through {1}"):
        text = text.replace(tpl.format(*old), tpl.format(*new))
    for en in (False, True):
        text = text.replace(ident_note(old[0], en), "")
    return text


def ollama_free_llms():
    """выгрузить из видеокарты языковые модели Ollama (Gemma, 9B), которые остались после запасного ответа. Рядом с Qwen4 + зрением
    им места нет: свободно ~0,4 ГБ, и llama-server падал с CUDA out of memory (на ноуте 06.12.2026, Gemma держала 0,9 ГБ).
    Эмбеддинги и прочие мелкие модели не трогаю"""
    try:
        llms = {m.strip() for m in ENV.get("OLLAMA_MODEL", "").split(",") if m.strip()} | {cur_model(), talk_model()}
        gone = [m for m in _loaded_models() if m in llms]
        for m in gone:
            http_json(LOCAL, f"{OLLAMA}/api/generate", {"model": m, "keep_alive": 0}, timeout=60)
        if gone:
            log("мозг Qwen4: выгрузил из видеокарты", ", ".join(gone), "— место нужно Qwen4")
        return gone
    except Exception:
        return []


def uncensored_path():
    """файл модели без цензуры рядом с ботом. На ноуте автора это llm/models/uncensored/…gguf; в репозиторий файл не кладётся"""
    return os.path.join(HERE, "llm", "models", "uncensored", UNCENSORED_NAME)


def uncensored_on():
    """кнопка и вторая модель. Нет файла, заказчик (STUDIO) или мозг не llama.cpp — всё как раньше, обычная модель"""
    return (not STUDIO) and LLM_ENGINE == "llamacpp" and os.path.isfile(uncensored_path())


def _brain_quiet():
    """сколько секунд не прыгать на другую модель, если недавно писал другой человек. 0 — переключать сразу. По умолчанию 15 минут"""
    try:
        return max(0, int(ENV.get("LLAMA_SWITCH_QUIET") if ENV.get("LLAMA_SWITCH_QUIET") not in (None, "") else 900))
    except ValueError:
        return 900


def brain_pref():
    """выбор хозяина: по умолчанию без цензуры. llm/brain.txt — «normal» или «uncensored» (папка llm в гит не входит)"""
    if BRAIN["pref"] in ("normal", "uncensored"):
        return BRAIN["pref"]
    try:
        v = open(os.path.join(HERE, "llm", "brain.txt"), encoding="utf-8").read().strip()
    except OSError:
        v = ""
    BRAIN["pref"] = v if v in ("normal", "uncensored") else "uncensored"
    return BRAIN["pref"]


def brain_pref_now():
    """выбор хозяина с поправкой: модель без цензуры недавно не поднялась — полчаса сами её не пробуем, ставим обычную
    (кнопка «Модель» пробует всё равно)"""
    p = brain_pref()
    if p == "uncensored" and time.time() - BRAIN.get("unc_fail", 0.0) < UNC_RETRY:
        return "normal"
    return p


def brain_save(pref):
    BRAIN["pref"] = pref if pref in ("normal", "uncensored") else "uncensored"
    d = os.path.join(HERE, "llm")
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, "brain.txt")
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(BRAIN["pref"])
    os.replace(tmp, p)


def _llama_mode(mode):
    """какую модель класть в команду запуска. None — обычный файл, как раньше, если второй модели нет"""
    if not uncensored_on():
        return None
    if mode == "normal":
        return "normal"
    if mode == "uncensored":
        return "uncensored"
    return brain_pref_now()


def _kick_mode():
    """сервер лежит: хозяин и старт бота — выбор хозяина (по умолчанию без цензуры), остальные люди — обычная.
    uid читаем здесь, в потоке сообщения: поток запуска его уже не видит"""
    if not uncensored_on():
        return None
    uid = getattr(CUR, "uid", None)
    if uid is not None and not is_admin(uid):
        return "normal"
    return brain_pref_now()


def llama_server_cfg(mode=None):
    """настройки llama-server. Вторая модель подставляется только когда uncensored_on(); иначе байт в байт прежняя команда"""
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    import llm_switch as LS
    cfg = LS.config(ENV, HERE)
    picked = _llama_mode(mode)
    if picked == "uncensored":
        cfg["model"] = uncensored_path()
        # этот файл с --load-mode none падает на 2-й секунде (CUDA out of memory даже на пустой видеокарте, замер 09.12);
        # с mmap грузится за 5–13 с, 55–65 ток/с. Обычной модели mmap не ставим: с ним она медленнее (52 против 107 ток/с)
        cfg["load_mode"] = (ENV.get("LLAMA_UNC_LOAD_MODE") or "mmap").strip().lower()
    return cfg, picked


def llama_loaded():
    """какая модель сейчас отвечает. Своя память после запуска, иначе model_path из /props. Не узнали — обычная, если сервер жив"""
    if BRAIN["loaded"] in ("normal", "uncensored"):
        return BRAIN["loaded"]
    path = ""
    try:
        with LOCAL.open(f"{LLAMA_URL}/props", timeout=3) as r:
            j = json.loads(r.read().decode("utf-8", "replace") or "{}")
        path = str(j.get("model_path") or "")
    except Exception:
        path = ""
    if path:
        kind = "uncensored" if os.path.basename(path) == UNCENSORED_NAME else "normal"
        BRAIN["loaded"] = kind
        return kind
    return "normal" if llama_ok() else None


def gpu_mem():
    """(свободно, всего) МБ видеопамяти по nvidia-smi; None — не узнали (нет NVIDIA или nvidia-smi)"""
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.free,memory.total", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10, creationflags=NOWIN).stdout
        free, total = (int(float(x)) for x in out.strip().splitlines()[0].split(","))
        return free, total
    except Exception:
        return None


def llama_wait_vram(sec=30):
    """перед запуском Qwen4 дождаться свободной видеопамяти. Закрытый llama-server и выгружаемая Gemma отдают её не сразу,
    а запуск в занятую — CUDA out of memory и откат на Gemma (ноут, 09.12.2026: сервер закрыли за 4 с до нового запуска).
    Нужно по умолчанию — всё, кроме 2,5 ГБ (рабочий стол и мелочь); LLAMA_NEED_MB в .env — своё. → True, если дождались"""
    try:
        need_env = int(ENV.get("LLAMA_NEED_MB") or 0)
    except ValueError:
        need_env = 0
    end, told = time.time() + sec, False
    while True:
        g = gpu_mem()
        if g is None:
            return True
        free, total = g
        need = need_env or total - 2500
        if free >= need:
            if told:
                log(f"мозг Qwen4: видеопамять освободилась — свободно {free} МБ")
            return True
        if time.time() >= end:
            log(f"мозг Qwen4: видеопамять так и не освободилась — свободно {free} из {total} МБ, нужно ~{need}; запускаю всё равно")
            return False
        if not told:
            told = True
            log(f"мозг Qwen4: жду видеопамять — свободно {free} из {total} МБ, нужно ~{need}")
        time.sleep(1)


def _kill_pids(pids):
    for pid in pids:
        try:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, timeout=15, creationflags=NOWIN)
            else:
                os.kill(pid, 9)
        except Exception:
            pass


def llama_orphans(exe):
    """llama-server из этой же папки, но не наш: прошлый бот запустил его и вышел (обновление перезапустило бота посреди загрузки).
    Он держит видеопамять, и наш новый сервер падает. → [pid]"""
    mine = getattr(LLAMA.get("proc"), "pid", None)
    try:
        if os.name == "nt":
            q = exe.replace("'", "''")
            ps = ("Get-CimInstance Win32_Process -Filter \"Name='llama-server.exe'\" | "
                  f"Where-Object {{ $_.ExecutablePath -eq '{q}' }} | ForEach-Object {{ $_.ProcessId }}")
            out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True, timeout=30, creationflags=NOWIN).stdout
        else:
            out = subprocess.run(["pgrep", "-f", re.escape(exe)], capture_output=True, text=True, timeout=10).stdout
    except Exception:
        return []
    return [int(x) for x in out.split() if x.isdigit() and int(x) not in (mine, os.getpid())]


def llama_log_err():
    """последняя строка с ошибкой из llm/llama-server.log — коротко, для журнала и сообщения хозяину"""
    try:
        with open(os.path.join(HERE, "llm", "llama-server.log"), "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 6000))
            tail = f.read().decode("utf-8", "replace").splitlines()
        tail = tail[max((i for i, ln in enumerate(tail) if ln.startswith("==== ")), default=0):]
        errs = [ln.strip() for ln in tail if re.search(r"error|out of memory|failed", ln, re.I)]
        return errs[0][-200:] if errs else ""
    except OSError:
        return ""


def llama_start(wait=600, mode=None):
    """поднять llama-server (команда — из llm_switch.py) и ждать готовности. → True, если отвечает.
    mode — normal | uncensored | None. Уже живой сервер не перезапускает: это делает brain_switch.
    Перед запуском: подхватить или закрыть сервер, оставшийся от прошлого бота, и дождаться свободной видеопамяти.
    Модель без цензуры не поднялась — сразу обычная, а не Gemma (и полчаса без повторных попыток)"""
    if llama_ok():
        return True
    with LLAMA["lock"]:
        if llama_ok():
            return True
        tried = []
        while True:
            picked = None
            try:
                if HERE not in sys.path:
                    sys.path.insert(0, HERE)
                import llm_switch as LS
                cfg, picked = llama_server_cfg(mode)
                exe = LS.find_server(cfg)
                if cfg.get("mmproj") and not LS.mmproj_path(cfg):
                    log("мозг Qwen4: LLAMA_MMPROJ указан, но файла нет —", cfg["mmproj"], "— запускаю без зрения, картинки смотрит Gemma")
                if not exe or not os.path.exists(LS.model_path(cfg)):
                    log("мозг Qwen4: llama.cpp или модель не установлены — запусти llm-qwen4.bat. Пока отвечает Gemma")
                    LLAMA["fail"] = time.time()
                    return False
                orphans = llama_orphans(exe)
                if orphans:
                    log("мозг Qwen4: от прошлого запуска остался llama-server (pid", ", ".join(map(str, orphans)) + ") — жду, пока догрузится")
                    if _wait(llama_ok, 180):
                        got = llama_loaded()
                        if picked in (None, got):
                            BRAIN["loaded"] = got
                            log("мозг Qwen4: подхватил сервер от прошлого запуска —", "без цензуры" if got == "uncensored" else "обычная")
                            return True
                    log("мозг Qwen4: закрываю сервер от прошлого запуска — нужна другая модель или он не поднялся")
                    _kill_pids(orphans)
                ollama_free_llms()  # Gemma/9B после запасного ответа держат видеопамять — Qwen4 с зрением рядом с ними падает
                llama_wait_vram()
                log("мозг Qwen4: запускаю llama-server на", LLAMA_URL + (" (без цензуры)" if picked == "uncensored" else ""))
                LLAMA["proc"] = LS.start_server(cfg, exe)
            except Exception as e:
                log("мозг Qwen4: не запустил llama-server —", e)
                LLAMA["fail"] = time.time()
                return False
            t = time.time()
            ok = _wait(lambda: llama_ok() or (LLAMA["proc"] is not None and LLAMA["proc"].poll() is not None), wait) and llama_ok()
            if ok:
                BRAIN["loaded"] = picked if picked in ("normal", "uncensored") else "normal"
                log("мозг Qwen4: llama-server готов за", round(time.time() - t), "с")
                ollama_free_llms()  # пока ждали запуск, запасной ответ мог снова загрузить Gemma
                return True
            err = llama_log_err()
            tried.append(picked)
            if picked == "uncensored" and "normal" not in tried:
                BRAIN["unc_fail"] = time.time()
                p = LLAMA.get("proc")
                if p is not None and p.poll() is None:
                    _kill_pids([p.pid])
                log("мозг Qwen4: модель без цензуры не поднялась" + (f" ({err})" if err else "") + " — ставлю обычную; сам её не пробую полчаса")
                try:
                    kb_tell_owner("Модель без цензуры не поднялась" + (f": {err}" if err else "") +
                                  ". Работаю на обычном Qwen4; снова попробую через полчаса или по кнопке «Модель» в настройках.")
                except Exception:
                    pass
                mode = "normal"
                continue
            LLAMA["fail"] = time.time()
            log("мозг Qwen4: llama-server не поднялся" + (f" ({err})" if err else "") + " (см. llm/llama-server.log) — отвечает Gemma")
            return False


def llama_loading():
    """мозг сейчас грузится: наш llama-server запущен, но ещё не отвечает"""
    p = LLAMA.get("proc")
    return bool(LLAMA.get("starting")) or (p is not None and p.poll() is None and not llama_ok())


def llama_kick():
    """поднять llama-server в фоне (не чаще раза в 2 минуты после неудачи и не во время чужой работы на видеокарте)"""
    if LLM_ENGINE != "llamacpp" or LLAMA["starting"] or time.time() - LLAMA["fail"] < 120:
        return
    mode = _kick_mode()

    def go(mode=mode):
        try:
            end = time.time() + 600
            while GPU_LOCK.held() and time.time() < end:  # рисование, 27B — подождать, пока освободят видеокарту
                time.sleep(2)
            llama_start(mode=mode)
        finally:
            LLAMA["starting"] = False
    LLAMA["starting"] = True
    threading.Thread(target=go, daemon=True, name="llama-start").start()


def llama_stop(why=""):
    """закрыть llama-server (видеокарта нужна рисованию, 27B или игре; откат на Gemma)"""
    BRAIN["loaded"] = None
    VISION["at"] = 0
    p = LLAMA.get("proc")
    if not (p is not None and p.poll() is None) and not llama_ok():
        return
    if p is not None and p.poll() is None:
        p.terminate()
        try:
            p.wait(15)
        except Exception:
            p.kill()
    if os.name == "nt" and llama_ok():
        kill_port(int(LLAMA_URL.rsplit(":", 1)[1]))
    LLAMA["proc"] = None
    log("мозг Qwen4: закрыл llama-server" + (f" — {why}" if why else ""))


def _brain_want(uid):
    """какую модель поставить перед ответом этому человеку, или None — сервер не трогать.
    Время этого человека уже отмечено. Обе модели в память не лезут, поэтому чужая недавняя реплика держит ту, что уже загружена"""
    if time.time() < BRAIN["hold_until"]:
        return None
    want = brain_pref_now() if is_admin(uid) else "normal"
    if not llama_ok():
        return None  # сервер лежит — llama_kick поднимет модель этого человека, этот ответ уйдёт на Gemma
    if llama_loaded() == want:
        return None
    quiet = _brain_quiet()
    now = time.time()
    if want == "uncensored" and BRAIN["other_at"] and now - BRAIN["other_at"] < quiet:
        if BRAIN.get("note") != "other":
            BRAIN["note"] = "other"
            log("мозг Qwen4: оставляю обычную модель — недавно писал не хозяин")
        return None
    if want == "normal" and BRAIN["owner_at"] and now - BRAIN["owner_at"] < quiet:
        if BRAIN.get("note") != "owner":
            BRAIN["note"] = "owner"
            log("мозг Qwen4: оставляю модель без цензуры — недавно писал хозяин")
        return None
    return want


def brain_switch(mode, wait=False, chat=None):
    """перезапустить llama-server на эту модель. wait — дождаться конца текущего ответа (кнопка).
    Без wait посреди ответа не трогаем сервер. → True, если нужная модель отвечает"""
    if mode not in ("normal", "uncensored") or not uncensored_on():
        return False
    deadline = time.time() + (600 if wait else 0)
    got, mine = False, False
    try:
        try:
            GPU_LOCK.acquire_or_busy()  # не перезапускать, пока видеокарта рисует или отвечает другой чат
            got = True
        except GpuBusy:
            log("мозг Qwen4: не переключаю — видеокарта занята")
            return False
        with BRAIN_CV:
            while BRAIN["busy"] or BRAIN["switching"]:
                if not wait or time.time() >= deadline:
                    return False
                BRAIN_CV.wait(timeout=1)
            if llama_ok() and llama_loaded() == mode:
                return True
            BRAIN["switching"] = True
            mine = True
        told = chat or getattr(CUR, "chat", None)
        if told is not None:
            try:
                send(told, "Переключаю модель, это займёт пару минут.")
            except Exception:
                pass
        if llama_ok():
            llama_stop("смена модели")
        BRAIN["loaded"] = None
        VISION["at"] = 0
        if llama_ok():
            if llama_loaded() == mode:
                return True
            log("мозг Qwen4: сервер не закрылся, модель не меняю")
            return False
        try:
            wait_s = max(1, int(ENV.get("LLAMA_START_WAIT") or 900))
        except ValueError:
            wait_s = 900
        ok = llama_start(wait=wait_s, mode=mode)
        if ok:
            BRAIN["note"] = None
            got = BRAIN["loaded"] or mode
            log("мозг Qwen4: теперь", "без цензуры" if got == "uncensored" else "обычная")
            return got == mode
        return False
    finally:
        if mine:
            with BRAIN_CV:
                BRAIN["switching"] = False
                BRAIN_CV.notify_all()
        if got:
            GPU_LOCK.release()


def brain_shown():
    """что показать на кнопке: какая модель реально загружена; сервер лежит — выбор хозяина"""
    if llama_ok():
        loaded = llama_loaded()
        if loaded in ("normal", "uncensored"):
            return loaded
    return brain_pref()


def brain_button():
    return "Модель: без цензуры" if brain_shown() == "uncensored" else "Модель: обычная"


def brain_prepare(uid):
    """перед ответом человеку: одна модель в видеокарте. Хозяин — его выбор (по умолчанию без цензуры), остальные — обычная.
    Не посреди ответа и не туда-сюда, если другой человек писал только что. Без uid (разметка, фон) сервер не трогаем"""
    if not uncensored_on() or uid is None:
        return
    with BRAIN_CV:  # отметку времени — под замком, опрос сервера — снаружи, чтобы не держать ответ
        now = time.time()
        if is_admin(uid):
            BRAIN["owner_at"] = now
        else:
            BRAIN["other_at"] = now
    want = _brain_want(uid)
    if not want:
        return
    if BRAIN["busy"] or BRAIN["switching"]:  # посреди ответа или уже идёт переключение — эту реплику отвечает то, что загружено
        if BRAIN.get("note") != "busy":
            BRAIN["note"] = "busy"
            log("мозг Qwen4: не переключаю модель — идёт ответ")
        return
    brain_switch(want, wait=False)


def brain_toggle(chat):
    """кнопка хозяина: обычная ↔ без цензуры. Перезапуск — когда текущий ответ дописан, не на каждом чужом сообщении"""
    if not uncensored_on():
        return
    new = "normal" if brain_shown() == "uncensored" else "uncensored"
    old = brain_pref()
    brain_save(new)
    BRAIN["hold_until"] = time.time() + _brain_quiet()
    BRAIN["note"] = None

    def go():
        ok = False
        try:
            ok = brain_switch(new, wait=True, chat=chat)
        except Exception as e:
            log("мозг Qwen4: переключение не вышло —", e)
        if ok or brain_pref() != new:
            return  # получилось или хозяин уже нажал ещё раз
        brain_save(old)
        BRAIN["hold_until"] = 0
        try:
            send(chat, "Не переключил: сервер не поднялся, отвечает прежняя модель.")
        except Exception:
            pass
    threading.Thread(target=go, daemon=True, name="brain-switch").start()


@on_gpu
def ollama_chat(messages, keep_alive="10m", think=False, tools=None, temperature=0.5, num_predict=None, model=None, on_text=None, num_ctx=None, fmt=None, ollama_only=False):
    if not ollama_only and llama_route(model, messages):  # ollama_only: модель нужна именно из Ollama (второе чтение разметки), а не Qwen4  # LLM_ENGINE=llamacpp: основная модель — Qwen4 в llama-server
        free_comfy()
        try:
            return llama_chat(messages, think=think, tools=tools, temperature=temperature, num_predict=num_predict, on_text=on_text, fmt=fmt)
        except Exception as e:
            log("мозг Qwen4: ошибка llama-server —", repr(e)[:300], "— отвечаю Gemma")
            LLAMA["fb"] += 1
            model = None
    if keep_alive != 0 and not _ollama_ok():
        ensure_ollama()  # не запущена — поднимаю сам, а не падаю
    if keep_alive != 0:
        free_comfy()
        if (model or cur_model()) != talk_model() and not re.search(r"embed|bge", model or cur_model(), re.I):
            TALK_WARM["big"] = time.time()
            voice_sleep("нужна большая модель")
    body = {
        "model": model or cur_model(), "messages": one_system(messages), "stream": bool(on_text), "think": think, "keep_alive": keep_alive,
        "options": {"num_ctx": num_ctx or MAIN_CTX, "temperature": temperature, **({"num_predict": num_predict} if num_predict else {})},
    }
    if tools:
        body["tools"] = tools
    if fmt:
        body["format"] = fmt  # ответ строго по JSON-схеме (разметка сцен)
    call = (lambda: _ollama_stream(body, on_text)) if on_text else (lambda: _ollama_once(body))
    try:
        return call()
    except urllib.error.HTTPError:
        if not any(m.get("images") for m in messages):
            raise
        log("модель не принимает картинки — отвечаю без неё")
        body["messages"] = [{k: v for k, v in m.items() if k != "images"} for m in messages]
        return call()


# ---------- поиск в интернете (DuckDuckGo, без ключей) ----------
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Safari/537.36"}
SEARCH_TOOL = [{"type": "function", "function": {
    "name": "web_search",
    "description": "Поиск в интернете. Возвращает заголовки, отрывки и текст первых страниц.",
    "parameters": {"type": "object", "properties": {"query": {"type": "string", "description": "поисковый запрос"}}, "required": ["query"]},
}}]


def _get(url, timeout=15):
    req = urllib.request.Request(url, headers=UA)
    with TG.open(req, timeout=timeout) as r:
        raw = r.read(600_000)
        cs = r.headers.get_content_charset() or "utf-8"
    return raw.decode(cs, "replace")


def _text(html):
    import html as H
    html = re.sub(r"(?is)<(script|style|noscript|header|footer|nav|svg)[^>]*>.*?</\1>", " ", html)
    t = H.unescape(re.sub(r"(?s)<[^>]+>", " ", html))
    return re.sub(r"\s+", " ", t).strip()


def web_search(query, pages=2):
    import html as H
    page = _get("https://html.duckduckgo.com/html/?" + urllib.parse.urlencode({"q": query, "kl": "ru-ru"}))
    results = []
    for m in re.finditer(r'(?s)<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>.*?class="result__snippet"[^>]*>(.*?)</a>', page):
        href = H.unescape(m.group(1))
        if "uddg=" in href:
            href = urllib.parse.unquote(href.split("uddg=")[1].split("&")[0])
        if "duckduckgo.com/y.js" in href:
            continue  # реклама
        results.append((href, _text(m.group(2)), _text(m.group(3))))
        if len(results) >= 6:
            break
    if not results:
        return "Ничего не найдено (или поиск недоступен)."
    out = []
    for i, (u, t, sn) in enumerate(results):
        block = f"[{i + 1}] {t}\n{u}\n{sn}"
        if i < pages:
            try:
                block += "\nТекст страницы: " + _text(_get(u, timeout=12))[:2500]
            except Exception:
                pass
        out.append(block)
    return "\n\n".join(out)


TOOL_XML_RE = re.compile(r"<tool_call>\s*(.*?)\s*(?:</tool_call>|$)", re.S)


def text_tool_calls(content):
    """Модели, у которых шаблон Ollama не разбирает инструменты (например, Qwen3.8 из GGUF), пишут вызов текстом:
    <tool_call><function=web_search><parameter=query>…</parameter></function></tool_call>  или  <tool_call>{"name": …, "arguments": {…}}</tool_call>.
    → (текст без вызовов, [вызовы в формате Ollama])"""
    calls = []
    for body in TOOL_XML_RE.findall(content or ""):
        f = re.search(r"<function=([\w.-]+)>", body)
        if f:
            args = {k: v.strip() for k, v in re.findall(r"<parameter=([\w.-]+)>\s*(.*?)\s*(?:</parameter>|(?=<parameter=)|</function>|$)", body, re.S)}
            calls.append({"function": {"name": f.group(1), "arguments": args}})
            continue
        try:
            j = json.loads(body)
            calls.append({"function": {"name": j.get("name"), "arguments": j.get("arguments") or j.get("parameters") or {}}})
        except Exception:
            pass
    clean = TOOL_XML_RE.sub("", content or "").strip() if "<tool_call>" in (content or "") else (content or "")
    return clean, calls


def chat_answer(messages, think, search=None, model=None, num_predict=None, on_text=None, num_ctx=None, hands=False):
    """Разговор с возможностью поиска: модель сама решает, когда искать (до 3 поисков). hands — руки хозяина, файлы и программы."""
    brain_prepare(getattr(CUR, "uid", None))  # одна модель в видеокарте: хозяину — его, остальным — обычная; не посреди ответа
    if getattr(CUR, "kb_priv", False):  # в контексте закрытые документы — их кусок не должен уйти в поисковик
        search = False
    tools = (SEARCH_TOOL if (STATE["search"] if search is None else search) else []) + (SCRIPT_TOOL if module_on("scenes") and scenes_count() and bd_docs() else [])
    tools = tools or None
    if tools and any(t["function"]["name"] == "script_scenes" for t in tools):
        messages = [messages[0], {"role": "system", "content": "В базе есть сценарий, разложенный по сценам. На вопросы о сценах, персонажах, "
                    "локациях, режиме и количестве сцен отвечай ТОЛЬКО по результату инструмента script_scenes и перечисляй всё, что он вернул. "
                    "Файлы со списком сцен (Excel, PDF, CSV) программа присылает сама сразу после твоего ответа — никогда не говори, что не можешь "
                    "сделать файл; просто вызови script_scenes с нужными фильтрами и коротко ответь."}] + messages[1:]
    tools, messages, hands_on = hands_prepare(tools, messages, hands)
    for _ in range(8 if hands_on else 5):
        try:
            msg = ollama_chat(messages, think=think, tools=tools, model=model, num_predict=num_predict, on_text=on_text, num_ctx=num_ctx,
                              keep_alive=TALK_KEEP() if model and model == talk_model() else "10m")
        except urllib.error.HTTPError as e:
            if tools and e.code == 400:  # модель не умеет инструменты
                log("модель без инструментов, отвечаю без поиска")
                tools = None
                continue
            raise
        calls = msg.get("tool_calls") or []
        if not calls:
            msg["content"], calls = text_tool_calls(msg.get("content"))
        if not calls and tools and module_on("scenes") and _ < 4 and re.search(r"(?i)script_scenes|вызыва\w* инструмент|вызову инструмент|сейчас (я )?(выгружу|запрошу|посмотрю сцены)", msg.get("content") or "") \
                and sum(1 for m_ in messages if m_.get("role") == "system" and "вызови script_scenes по-настоящему" in m_.get("content", "")) < 2:
            # модель НАПИСАЛА, что вызывает инструмент, а сама не вызвала — и дальше сочинила список. Ещё раз, строго
            log("сцены: модель описала вызов словами вместо вызова — повторяю")
            messages = messages + [{"role": "system", "content": "Не пиши о вызове инструмента словами — вызови script_scenes по-настоящему."}]
            continue
        if hands_on and not calls and _ < 6 and hands_refused(msg.get("content")) \
                and sum(1 for m_ in messages if m_.get("role") == "system" and "Вызови инструмент hands по-настоящему" in (m_.get("content") or "")) < 1:
            log("руки: модель отказалась словами — повторяю")
            messages = messages + [{"role": "system", "content": "Не отказывайся и не пиши, что ты языковая модель. Вызови инструмент hands по-настоящему."}]
            continue
        if not calls or not tools:
            return (msg.get("content") or "").strip()
        messages = messages + [{"role": "assistant", "content": msg.get("content", ""), "tool_calls": calls}]
        for c in calls:
            fn = c.get("function", {}).get("name") or "web_search"
            args = c.get("function", {}).get("arguments") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except Exception:
                    args = {}
            if fn == "hands":
                res = hands_call(args, on_text)
                messages.append({"role": "tool", "content": (res or "")[:12000], "tool_name": "hands"})
                continue
            if fn == "script_scenes":
                if not module_on("scenes"):
                    messages.append({"role": "tool", "content": "Модуль разбора сцен выключен.", "tool_name": "script_scenes"})
                    continue
                args = {k: v for k, v in args.items() if k in ("character", "place", "int_ext", "time_of_day", "scene", "text", "overview", "tag", "category") and v not in ("", None)}
                if any(args.get(k) for k in ("character", "place", "int_ext", "time_of_day", "text", "tag", "category")):
                    args.pop("overview", None)  # «обзор + транспорт» — это список сцен с транспортом, а не обзор
                tg_ = _bd_norm(str(args.get("tag") or ""))
                for k_, n_ in BD_CATS:  # «tag: транспорт» — это графа «Транспорт», а не предмет с таким словом
                    if tg_ and (tg_[:6] == _bd_norm(n_)[:6] or tg_ == k_):
                        args.pop("tag", None)
                        args["category"] = k_
                        break
                log("сцены: запрос", args)
                if on_text:
                    on_text("🎬 смотрю сцены…", True)
                try:
                    res = script_scenes(**{k: (str(v).lower() in ("1", "true", "да") if k == "overview" else str(v)) for k, v in args.items()})
                except Exception as e:
                    res = f"Таблица сцен недоступна: {e}"
                is_list = not args.get("overview") and not args.get("scene") and any(args.get(k) for k in
                          ("character", "place", "int_ext", "time_of_day", "text", "tag", "category"))
                if is_list and len(calls) == 1 and not res.startswith("Таблица сцен недоступна"):
                    f = {k: str(v) for k, v in args.items() if k in ("character", "place", "int_ext", "time_of_day", "text", "tag", "category")}
                    if args.get("category") and not args.get("tag") and not any(args.get(k) for k in ("character", "place", "int_ext", "time_of_day", "text")):
                        return res.split(" Полный список:\n", 1)[-1] if "Полный список" in res else res  # «весь реквизит» — список позиций по сценам
                    return scene_list_answer(f)  # список сцен — точный, программой, без второго круга модели
                messages.append({"role": "tool", "content": res[:12000], "tool_name": "script_scenes"})
                continue
            q = args.get("query", "")
            if getattr(CUR, "kb_priv", False):
                log("поиск: не ищу — в разговоре закрытые документы")
                messages.append({"role": "tool", "content": "Поиск в интернете недоступен в этом разговоре. Ответь без него.",
                                 "tool_name": "web_search"})
                continue
            log("поиск:", q)
            if on_text:
                on_text(f"🌐 ищу: {q}", True)
            try:
                res = web_search(q)
            except Exception as e:
                res = f"Поиск не удался: {e}"
            messages.append({"role": "tool", "content": res[:9000], "tool_name": "web_search"})
    # поиски кончились — ответить по найденному (иначе модель снова пишет вызов поиска текстом, и ответ пустой)
    tail = ("Инструменты на этом шаге кончились. Ответь по тому, что уже сделано. "
            "Если план ждёт «да» — так и скажи и не пиши, что файлы уже изменены."
            if hands_on else
            "Поиск закончен, новых поисков не будет. Ответь пользователю по найденному выше; "
            "если точных данных нет — так и скажи и дай лучшую оценку.")
    messages = messages + [{"role": "system", "content": tail}]
    msg = ollama_chat(messages, think=think, model=model, num_predict=num_predict, on_text=on_text)
    return text_tool_calls(msg.get("content"))[0].strip()


# ---------- сравнение моделей на этом компьютере (файл bench.now → bench.md) ----------
BENCH_TASKS = [
    ("Чек", "Рассчитай стоимость по чеку: 2750 всего, 200 г чачи, 1 л вина — что сколько стоило?"),
    ("Вызывной", "Набросай вызывной лист на завтра: смена 12 часов, объект — заброшенная станция за городом, выезд с базы в 6:00, "
                 "обед через 6 часов после начала съёмки. Таблицей: время — что происходит."),
    ("Сцена", "Перепиши сцену живее и короче, сохранив смысл: «Иван вошёл в комнату. Он был усталым. Он сел на стул. "
              "Мария посмотрела на него. Она спросила, что случилось. Он сказал, что его уволили.»"),
    ("Логика", "На площадке 3 камеры. У каждой 2 аккумулятора, один держит 50 минут. Смена 12 часов, снимаем в среднем 40% времени. "
               "Зарядка аккумулятора — 90 минут, зарядное одно на камеру и заряжает по одному. Хватит ли аккумуляторов? Посчитай."),
    ("Факты", "Объясни коротко, чем анаморфотная оптика отличается от сферической и зачем её используют в кино."),
]


def bench_run(models):
    """гонит одни и те же задания на каждой модели, меряет скорость Ollama и пишет bench.md / bench.json рядом с bot.py"""
    out, md = [], ["# Сравнение моделей на этом компьютере", "", time.strftime("%Y-%m-%d %H:%M"), ""]
    for model in models:
        r = {"model": model, "tasks": [], "error": None}
        try:
            have = [m.get("name") for m in http_json(LOCAL, f"{OLLAMA}/api/tags", timeout=20).get("models", [])]
            if model not in have and model + ":latest" not in have:
                free = _shutil.disk_usage(os.environ.get("OLLAMA_MODELS") or os.path.expanduser("~")).free / 1e9
                log(f"сравнение: качаю {model} (свободно {free:.0f} ГБ)…")
                t0 = time.time()
                http_json(LOCAL, f"{OLLAMA}/api/pull", {"model": model, "stream": False}, timeout=6 * 3600)
                r["pull_min"] = round((time.time() - t0) / 60, 1)
                log(f"сравнение: {model} скачана за {r['pull_min']} мин")
            with GPU_LOCK:
                free_comfy()
                free_llm()
                for name, q in BENCH_TASKS:
                    t0 = time.time()
                    # как в обычном чате: с размышлением и без жёсткого обреза — иначе ответ съедают «мысли» (пустые ответы в 1.4.30)
                    j = http_json(LOCAL, f"{OLLAMA}/api/chat", {"model": model, "stream": False, "keep_alive": "5m", "think": True,
                                  "messages": [{"role": "system", "content": "Отвечай по-русски, по делу."}, {"role": "user", "content": q}],
                                  "options": {"num_ctx": 12288, "num_predict": 6000, "temperature": 0.3}}, timeout=1800)
                    ev, ed = j.get("eval_count", 0), j.get("eval_duration", 0) / 1e9
                    msg = j.get("message") or {}
                    t = {"task": name, "sec": round(time.time() - t0, 1), "load_sec": round(j.get("load_duration", 0) / 1e9, 1),
                         "tok_s": round(ev / ed, 1) if ed else None, "tokens": ev, "cut": j.get("done_reason") == "length",
                         "think_chars": len(msg.get("thinking") or ""),
                         "answer": text_tool_calls(msg.get("content") or "")[0].strip() or "(пустой ответ)"}
                    r["tasks"].append(t)
                    log(f"сравнение: {model} · {name}: {t['sec']} с, {t['tok_s']} ток/с")
                try:
                    ps = http_json(LOCAL, f"{OLLAMA}/api/ps", timeout=10).get("models", [])
                    m = next((x for x in ps if model in (x.get("name"), x.get("model"))), {})
                    r["vram_gb"], r["size_gb"] = round(m.get("size_vram", 0) / 1e9, 1), round(m.get("size", 0) / 1e9, 1)
                except Exception:
                    pass
                http_json(LOCAL, f"{OLLAMA}/api/generate", {"model": model, "keep_alive": 0}, timeout=120)
        except Exception as e:
            body = ""
            if isinstance(e, urllib.error.HTTPError):
                try:
                    body = " — " + e.read().decode("utf-8", "replace")[:300]
                except Exception:
                    pass
            r["error"] = str(e) + body
            log("сравнение:", model, "ошибка", r["error"])
        out.append(r)
        json.dump(out, open(os.path.join(HERE, "bench.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    md += ["| Модель | В видеокарте | Скорость, ток/с | Первый ответ (с загрузкой), с | Остальные, с |", "|---|---|---|---|---|"]
    for r in out:
        if r["error"]:
            md.append(f"| {r['model']} | — | ошибка: {r['error'][:80]} | | |")
            continue
        ts = r["tasks"]
        sp = [t["tok_s"] for t in ts if t["tok_s"]]
        md.append(f"| {r['model']} | {r.get('vram_gb', '?')} из {r.get('size_gb', '?')} ГБ | {(sum(sp) / len(sp)) if sp else 0:.1f} | {ts[0]['sec'] if ts else '—'} | "
                  f"{sum(t['sec'] for t in ts[1:]) / max(1, len(ts) - 1):.0f} |")
    for name, q in BENCH_TASKS:
        md += ["", f"## {name}", "", f"> {q}", ""]
        for r in out:
            t = next((t for t in r["tasks"] if t["task"] == name), None)
            if t:
                md += [f"### {r['model']} — {t['sec']} с, {t['tok_s']} ток/с" + (" · обрезан" if t.get("cut") else ""), "", t["answer"], ""]
    open(os.path.join(HERE, "bench.md"), "w", encoding="utf-8").write("\n".join(md))
    log("сравнение: готово → bench.md")


class Streamer:
    """Сообщение, которое растёт по мере ответа модели: первое — sendMessage, дальше правки не чаще раза в ~1 с"""

    def __init__(self, chat, prefix="", busy=None):
        self.chat, self.prefix, self.busy = chat, prefix, busy
        self.mid, self.last, self.shown = None, 0.0, ""
        self.gap = 0.6 if is_app(chat) else 1.2  # Telegram не любит частые правки

    def _put(self, t, kb=None):
        if self.mid is None:
            r = tg("sendMessage", chat_id=self.chat, text=t, **({"reply_markup": kb} if kb else {}))
            self.mid = r["result"]["message_id"]
        elif t != self.shown or kb:
            edit(self.chat, self.mid, t, kb)
        self.shown, self.last = t, time.time()
        if self.busy:
            self.busy.set()  # дальше «печатает…» не нужно — текст уже идёт

    def __call__(self, text, thinking=False):
        if time.time() - self.last < self.gap:
            return
        t = (text if thinking and text.startswith("🌐") else ("💭 думаю…" if thinking and not text else plain(text).strip()))
        if not t:
            return
        t = self.prefix + (t if len(t) < 3900 else t[:3890] + "…") + ("" if thinking else " ▍")
        try:
            self._put(t)
        except Exception as e:  # промежуточная правка не удалась — не страшно, итог всё равно придёт
            log("стрим: правка не прошла", e)
            self.last = time.time() + 2

    def final(self, text, kb=None):
        t = self.prefix + plain(text).strip()
        parts = [t[i:i + 4000] for i in range(0, len(t), 4000)] or ["…"]
        try:
            self._put(parts[0], kb if len(parts) == 1 else None)
        except Exception:
            self.mid = None
            send(self.chat, parts[0], kb if len(parts) == 1 else None)
        for i, part in enumerate(parts[1:], 1):
            send(self.chat, part, kb if i == len(parts) - 1 else None)


def write_prompt(idea):
    # keep_alive 0 — сразу выгрузить модель из видеопамяти, чтобы ComfyUI хватило места
    return (ollama_chat([{"role": "system", "content": PROMPT_SYSTEM}, {"role": "user", "content": idea}], keep_alive=0, temperature=0.8).get("content") or idea).strip()


# ---------- ComfyUI (Z-Image Turbo) ----------
def workflow(prompt, w, h, seed, src=None, denoise=1.0):
    wf = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": UNET, "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": CLIP, "type": "lumina2", "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": VAE}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["2", 0]}},
        "5": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["4", 0]}},
        "6": {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": ["1", 0], "shift": 3}},
        "7": {"class_type": "EmptySD3LatentImage", "inputs": {"width": w, "height": h, "batch_size": 1}},
        "8": {"class_type": "KSampler", "inputs": {
            "model": ["6", 0], "positive": ["4", 0], "negative": ["5", 0], "latent_image": ["7", 0],
            "seed": seed, "steps": 8, "cfg": 1, "sampler_name": "res_multistep", "scheduler": "simple", "denoise": denoise}},
        "9": {"class_type": "VAEDecode", "inputs": {"samples": ["8", 0], "vae": ["3", 0]}},
        "10": {"class_type": "SaveImage", "inputs": {"images": ["9", 0], "filename_prefix": "duck"}},
    }
    if src:  # img2img: своё фото вместо пустого холста
        wf["11"] = {"class_type": "LoadImage", "inputs": {"image": src}}
        wf["12"] = {"class_type": "ImageScaleToTotalPixels", "inputs": {"image": ["11", 0], "upscale_method": "lanczos", "megapixels": 1.0, "resolution_steps": 16}}
        wf["7"] = {"class_type": "VAEEncode", "inputs": {"pixels": ["12", 0], "vae": ["3", 0]}}
    return wf


def comfy_upload(data, name):
    boundary = uuid.uuid4().hex
    body = (f'--{boundary}\r\nContent-Disposition: form-data; name="image"; filename="{name}"\r\nContent-Type: image/jpeg\r\n\r\n'.encode()
            + data + f'\r\n--{boundary}\r\nContent-Disposition: form-data; name="overwrite"\r\n\r\ntrue\r\n--{boundary}--\r\n'.encode())
    req = urllib.request.Request(f"{COMFY}/upload/image", data=body, headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    with LOCAL.open(req, timeout=60) as r:
        return json.loads(r.read())["name"]


QWEN_UNET = ENV.get("QWEN_UNET", "qwen_image_2.1_turbo_int8_convrot.safetensors")
QWEN_CLIP = ENV.get("QWEN_CLIP", "qwen3vl_8b_int8_convrot.safetensors")
QWEN_VAE = ENV.get("QWEN_VAE", "qwen_image_2.1_vae_bf16.safetensors")
QWEN_SIGMAS = "1.0, 0.978453, 0.95418, 0.926626, 0.89508, 0.845148, 0.704534, 0.414568, 0"  # из официального шаблона Turbo


def qwen_workflow(prompt, w, h, seed, src=None):
    """Qwen Image 2.1 Turbo: рисование (src=None) или правка фото по команде (src — загруженное фото)"""
    wf = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": QWEN_UNET, "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": QWEN_CLIP, "type": "qwen_image", "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": QWEN_VAE}},
        "4": {"class_type": "QwenImage21Cache", "inputs": {"model": ["1", 0], "device": "auto", "dtype": "default"}},
        "5": {"class_type": "TextEncodeQwenImage21", "inputs": {"clip": ["2", 0], "prompt": prompt, "negative_prompt": "", "resolution": 1024}},
        "7": {"class_type": "CFGGuider", "inputs": {"model": ["4", 0], "positive": ["5", 0], "negative": ["5", 1], "cfg": 1}},
        "8": {"class_type": "RandomNoise", "inputs": {"noise_seed": seed}},
        "9": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "euler"}},
        "10": {"class_type": "ManualSigmas", "inputs": {"sigmas": QWEN_SIGMAS}},
        "12": {"class_type": "SamplerCustomAdvanced", "inputs": {"noise": ["8", 0], "guider": ["7", 0], "sampler": ["9", 0], "sigmas": ["10", 0], "latent_image": ["6", 0]}},
        "13": {"class_type": "VAEDecode", "inputs": {"samples": ["12", 0], "vae": ["3", 0]}},
        "14": {"class_type": "SaveImage", "inputs": {"images": ["13", 0], "filename_prefix": "duck_qwen"}},
    }
    if src:
        wf["11"] = {"class_type": "LoadImage", "inputs": {"image": src}}
        wf["5"]["inputs"].update({"vae": ["3", 0], "images.image_1": ["11", 0]})
        wf["12"]["inputs"]["latent_image"] = ["5", 2]  # холст по размеру фото
    else:
        wf["6"] = {"class_type": "EmptyLatentImage", "inputs": {"width": w, "height": h, "batch_size": 1}}
    return wf


# Qwen-Image 2512 (рисование) и Qwen-Image-Edit 2511 (правка фото) — Apache 2.0, коммерческая замена Qwen Image 2.1.
# Схемы — по шаблонам Comfy image_qwen_image_2512_with_2steps_lora и image_qwen_image_edit_2511 (с ускоряющими LoRA).
Q25_UNET = ENV.get("Q25_UNET", "qwen_image_2512_fp8_e4m3fn.safetensors")
Q25_LORA = ENV.get("Q25_LORA", "Wuli-Qwen-Image-2512-Turbo-LoRA-2steps-V1.0-bf16.safetensors")
QE_UNET = ENV.get("QE_UNET", "qwen_image_edit_2511_fp8mixed.safetensors")
QE_LORA = ENV.get("QE_LORA", "Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors")
Q25_CLIP = ENV.get("Q25_CLIP", "qwen_2.5_vl_7b_fp8_scaled.safetensors")
Q25_VAE = ENV.get("Q25_VAE", "qwen_image_vae.safetensors")


def q25_workflow(prompt, w, h, seed):
    return {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": Q25_UNET, "weight_dtype": "default"}},
        "2": {"class_type": "LoraLoaderModelOnly", "inputs": {"model": ["1", 0], "lora_name": Q25_LORA, "strength_model": 1.0}},
        "3": {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": ["2", 0], "shift": 3.0}},
        "4": {"class_type": "CLIPLoader", "inputs": {"clip_name": Q25_CLIP, "type": "qwen_image", "device": "default"}},
        "5": {"class_type": "VAELoader", "inputs": {"vae_name": Q25_VAE}},
        "6": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["4", 0], "text": prompt}},
        "7": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["6", 0]}},
        "8": {"class_type": "EmptySD3LatentImage", "inputs": {"width": w, "height": h, "batch_size": 1}},
        "9": {"class_type": "KSampler", "inputs": {"model": ["3", 0], "positive": ["6", 0], "negative": ["7", 0], "latent_image": ["8", 0], "seed": seed,
                                                    "steps": 2, "cfg": 1.0, "sampler_name": "euler", "scheduler": "simple", "denoise": 1.0}},
        "10": {"class_type": "VAEDecode", "inputs": {"samples": ["9", 0], "vae": ["5", 0]}},
        "11": {"class_type": "SaveImage", "inputs": {"images": ["10", 0], "filename_prefix": "duck_q2512"}},
    }


def qedit_workflow(prompt, src, seed):
    return {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": QE_UNET, "weight_dtype": "default"}},
        "2": {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": ["1", 0], "shift": 3.1}},
        "3": {"class_type": "CFGNorm", "inputs": {"model": ["2", 0], "strength": 1.0}},
        "4": {"class_type": "LoraLoaderModelOnly", "inputs": {"model": ["3", 0], "lora_name": QE_LORA, "strength_model": 1.0}},
        "5": {"class_type": "CLIPLoader", "inputs": {"clip_name": Q25_CLIP, "type": "qwen_image", "device": "default"}},
        "6": {"class_type": "VAELoader", "inputs": {"vae_name": Q25_VAE}},
        "7": {"class_type": "LoadImage", "inputs": {"image": src}},
        "8": {"class_type": "FluxKontextImageScale", "inputs": {"image": ["7", 0]}},
        "9": {"class_type": "TextEncodeQwenImageEditPlus", "inputs": {"clip": ["5", 0], "prompt": prompt, "vae": ["6", 0], "image1": ["8", 0]}},
        "10": {"class_type": "TextEncodeQwenImageEditPlus", "inputs": {"clip": ["5", 0], "prompt": "", "vae": ["6", 0], "image1": ["8", 0]}},
        "11": {"class_type": "FluxKontextMultiReferenceLatentMethod", "inputs": {"conditioning": ["9", 0], "reference_latents_method": "index_timestep_zero"}},
        "12": {"class_type": "FluxKontextMultiReferenceLatentMethod", "inputs": {"conditioning": ["10", 0], "reference_latents_method": "index_timestep_zero"}},
        "13": {"class_type": "VAEEncode", "inputs": {"pixels": ["8", 0], "vae": ["6", 0]}},
        "14": {"class_type": "KSampler", "inputs": {"model": ["4", 0], "positive": ["11", 0], "negative": ["12", 0], "latent_image": ["13", 0], "seed": seed,
                                                     "steps": 4, "cfg": 1.0, "sampler_name": "euler", "scheduler": "simple", "denoise": 1.0}},
        "15": {"class_type": "VAEDecode", "inputs": {"samples": ["14", 0], "vae": ["6", 0]}},
        "16": {"class_type": "SaveImage", "inputs": {"images": ["15", 0], "filename_prefix": "duck_qedit"}},
    }


def klein_workflow(prompt, w, h, seed):
    """FLUX.2 klein 4B (дистиллированная, 4 шага, cfg 1) по шаблону Comfy image_flux2_klein_text_to_image; энкодер — тот же Qwen3-4B, что у Z-Image"""
    return {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": KLEIN_UNET, "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": CLIP, "type": "flux2", "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": KLEIN_VAE}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": prompt}},
        "5": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["4", 0]}},
        "6": {"class_type": "CFGGuider", "inputs": {"model": ["1", 0], "positive": ["4", 0], "negative": ["5", 0], "cfg": 1.0}},
        "7": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "euler"}},
        "8": {"class_type": "Flux2Scheduler", "inputs": {"steps": 4, "width": w, "height": h}},
        "9": {"class_type": "RandomNoise", "inputs": {"noise_seed": seed}},
        "10": {"class_type": "EmptyFlux2LatentImage", "inputs": {"width": w, "height": h, "batch_size": 1}},
        "11": {"class_type": "SamplerCustomAdvanced", "inputs": {"noise": ["9", 0], "guider": ["6", 0], "sampler": ["7", 0], "sigmas": ["8", 0], "latent_image": ["10", 0]}},
        "12": {"class_type": "VAEDecode", "inputs": {"samples": ["11", 0], "vae": ["3", 0]}},
        "13": {"class_type": "SaveImage", "inputs": {"images": ["12", 0], "filename_prefix": "duck_klein"}},
    }


@on_gpu
def comfy_render(prompt, w, h, seed, src=None, denoise=1.0, engine="z"):
    free_llm()
    TALK_WARM["big"] = time.time()
    voice_sleep("рисую")
    GPU["img"] = True
    if engine == "q":
        wf = qwen_workflow(prompt, w, h, seed, src)
    elif engine == "p":
        wf = qedit_workflow(prompt, src, seed) if src else q25_workflow(prompt, w, h, seed)
    elif engine == "k" and not src:
        wf = klein_workflow(prompt, w, h, seed)
    else:
        wf = workflow(prompt, w, h, seed, src, denoise)
    r = http_json(LOCAL, f"{COMFY}/prompt", {"prompt": wf, "client_id": "duck-bot"}, timeout=30)
    pid = r["prompt_id"]
    t0 = time.time()
    while time.time() - t0 < 600:
        time.sleep(1.5)
        hist = http_json(LOCAL, f"{COMFY}/history/{pid}", timeout=30)
        if pid in hist:
            item = hist[pid]
            st = item.get("status", {})
            if st.get("status_str") == "error":
                msgs = [m for m in st.get("messages", []) if m[0] == "execution_error"]
                raise RuntimeError(msgs[0][1].get("exception_message", "ошибка ComfyUI") if msgs else "ошибка ComfyUI")
            for out in item.get("outputs", {}).values():
                for img in out.get("images", []):
                    q = urllib.parse.urlencode({"filename": img["filename"], "subfolder": img.get("subfolder", ""), "type": img.get("type", "output")})
                    with LOCAL.open(f"{COMFY}/view?{q}", timeout=60) as f:
                        data = f.read()
                    return data  # модели остаются в видеокарте до следующего разговора — повторные картинки быстрее
    raise RuntimeError("ComfyUI не ответил за 10 минут")


def size_for(idea):
    s = idea.lower()
    if "широк" in s or "горизонт" in s or "wide" in s:
        return 1344, 768
    if "вертик" in s or "высок" in s or "tall" in s or "портрет" in s:
        return 768, 1344
    return 1024, 1024


# ---------- профиль клиента: profile.json рядом с bot.py ----------
# Всё, чем установка у одного клиента отличается от другой, — здесь, а не в коде: обновления меняют только
# bot.py, app.py и web/, профиль остаётся. Нет файла — всё по умолчанию. Файл меняют руками, бот перечитывает сам.
PROFILE_FILE = os.path.join(HERE, "profile.json")
_PROF = {"mt": None, "data": {}, "err": None}
PROFILE_EXAMPLE = {
    "name": "Ассистент Соколов",
    "address": "вы",
    "about": "Небольшой кинопродакшен. Снимаем полный метр; в базе — сценарии и договоры.",
    "modules": {"scenes": True, "docs": True, "draw": False, "search": False},
    "breakdown": {"drop": ["weapons", "kids"],
                  "add": [{"key": "fx_makeup", "name": "Грим спецэффектов", "hint": "раны, кровь, ожоги, протезы"}]},
    "card_fields": [{"name": "Сроки оплаты", "hint": "когда и сколько платят"},
                    {"name": "Права", "hint": "кому принадлежат права на материал"}],
}


def profile():
    """→ dict профиля (перечитывается, если файл изменился; битый файл — остаётся прошлый)"""
    try:
        mt = os.path.getmtime(PROFILE_FILE)
    except OSError:
        mt = None
    if mt != _PROF["mt"]:
        data, err = {}, None
        if mt is not None:
            try:
                data = json.load(open(PROFILE_FILE, encoding="utf-8-sig"))
                if not isinstance(data, dict):
                    raise ValueError("в файле должен быть объект { … }")
            except Exception as e:
                data, err = _PROF["data"], str(e)[:200]
                log("профиль: не читается, оставляю прошлый —", e)
        _PROF.update(mt=mt, data=data, err=err)
        profile_apply()
    return _PROF["data"]


def module_on(name):
    """модули: scenes (сцены и разметка), docs (карточки документов), draw (рисование), search (интернет).
    Ключа нет — модуль включён. У заказчика (STUDIO) разбор сцен без ключа выключен;
    явное modules.scenes в profile.json остаётся как написано (true или false)."""
    mods = profile().get("modules") or {}
    if name not in mods and name == "scenes" and STUDIO:
        return False
    return mods.get(name, True) is not False


def profile_apply():
    """графы поэпизодника и имя — из профиля"""
    global NAME
    d = _PROF["data"]
    bd = d.get("breakdown") or {}
    drop = set(bd.get("drop") or [])
    cats = [(k, n) for k, n in BD_BASE if k not in drop and n not in drop]
    for c in bd.get("add") or []:
        if isinstance(c, dict) and c.get("name"):
            key = re.sub(r"[^a-z0-9_]", "", str(c.get("key") or "").lower()) or f"x{len(cats)}"
            c["key"] = key
            if key not in dict(cats):
                cats.append((key, str(c["name"])[:40]))
    BD_CATS[:] = cats
    BD_NAME.clear()
    BD_NAME.update(cats)
    if d.get("name"):
        NAME = str(d["name"])[:40]


def profile_prompt(sysmsg):
    """обращение и рассказ о компании — в системную инструкцию"""
    d = profile()
    if str(d.get("address", "")).lower().strip("«» ") == "вы":
        sysmsg = sysmsg.replace("По-русски, на «ты», живо, как умный друг-интеллектуал.", "По-русски, на «вы», вежливо, по делу, без панибратства.")
    if d.get("about"):
        sysmsg += "\n\nО КОМПАНИИ, ГДЕ ТЫ РАБОТАЕШЬ (учитывай в ответах):\n" + str(d["about"])[:2000]
    return sysmsg


def card_fields():
    return [(str(f["name"])[:40], str(f.get("hint", ""))[:200]) for f in profile().get("card_fields") or [] if isinstance(f, dict) and f.get("name")]


def profile_view():
    d = profile()
    t = ["🧩 Профиль этой установки", f"Файл: {PROFILE_FILE}"]
    if _PROF["err"]:
        t.append(f"⚠️ Файл не читается ({_PROF['err']}) — работаю по прошлой версии.")
    if not d:
        t.append("\nПрофиля нет — всё по умолчанию.")
    else:
        if d.get("name"):
            t.append(f"Имя: {NAME}")
        t.append("Обращение: на «вы»" if str(d.get("address", "")).lower().strip("«» ") == "вы" else "Обращение: на «ты»")
        if d.get("about"):
            t.append(f"О компании: {str(d['about'])[:200]}")
        mods = {"scenes": "сцены и разметка", "docs": "карточки документов", "draw": "рисование", "search": "интернет"}
        t.append("Модули: " + ", ".join(f"{v} {'✅' if module_on(k) else '❌'}" for k, v in mods.items()))
        t.append("Графы поэпизодника: " + ", ".join(n for _, n in BD_CATS))
        if card_fields():
            t.append("Доп. поля карточки документа: " + ", ".join(n for n, _ in card_fields()))
    t.append("\nЧтобы настроить — положи рядом с bot.py файл profile.json, например:\n" + json.dumps(PROFILE_EXAMPLE, ensure_ascii=False, indent=1))
    t.append("\nОбновления этот файл не трогают.")
    return "\n".join(t)


# ---------- база знаний (RAG): папка knowledge, поиск по смыслу + по словам ----------
KB_DIR = os.path.join(HERE, "knowledge")
KB_INDEX = os.path.join(HERE, "kb_index.json")
KB_NOTES = "заметки.md"
EMBED_MODEL = ENV.get("EMBED_MODEL", "bge-m3")
KB_EXT = (".md", ".txt", ".pdf", ".docx", ".fdx", ".xlsx")
KB_MIN = float(ENV.get("KB_MIN", "0.5"))  # порог похожести: ниже — кусок не подсовываем
KB = {"chunks": [], "files": {}, "lock": threading.Lock()}


@on_gpu
def embed(texts):
    """Векторы смысла через Ollama; нормированные, чтобы похожесть = скалярное произведение"""
    out = []
    for i in range(0, len(texts), 16):
        r = http_json(LOCAL, f"{OLLAMA}/api/embed", {"model": EMBED_MODEL, "input": texts[i:i + 16], "keep_alive": "30m"}, timeout=300)
        for v in r["embeddings"]:
            n = sum(x * x for x in v) ** 0.5 or 1.0
            out.append([round(x / n, 5) for x in v])
    return out


def _xml_text(node, tag):
    return "".join(t.text or "" for t in node.iter() if t.tag.endswith(tag))


def read_docx(path):
    """Word без сторонних библиотек: абзацы из word/document.xml (таблицы — строками через «|»)"""
    import zipfile, xml.etree.ElementTree as ET
    root = ET.fromstring(zipfile.ZipFile(path).read("word/document.xml"))
    body = next(n for n in root if n.tag.endswith("body"))
    out = []
    for n in body:
        if n.tag.endswith("}p"):
            out.append(_xml_text(n, "}t"))
        elif n.tag.endswith("}tbl"):
            for tr in (r for r in n.iter() if r.tag.endswith("}tr")):
                out.append(" | ".join(_xml_text(tc, "}t").strip() for tc in tr if tc.tag.endswith("}tc")))
    return "\n".join(out)


def read_fdx_paragraphs(path):
    """Final Draft: [(тип, текст)] — «Scene Heading», «Character», «Dialogue», «Action»…"""
    import xml.etree.ElementTree as ET
    root = ET.parse(path).getroot()
    out = []
    for p in root.iter("Paragraph"):
        t = "".join(x.text or "" for x in p.iter("Text")).strip()
        if t:
            out.append((p.get("Type") or "", t))
    return out


def read_xlsx(path):
    """Excel без сторонних библиотек: каждый лист — строки «ячейка | ячейка» (сметы, КПП, вызывные)"""
    import zipfile, xml.etree.ElementTree as ET
    z = zipfile.ZipFile(path)
    shared = []
    if "xl/sharedStrings.xml" in z.namelist():
        shared = ["".join(t.text or "" for t in si.iter() if t.tag.endswith("}t")) for si in ET.fromstring(z.read("xl/sharedStrings.xml")) if si.tag.endswith("}si")]
    names = {}
    try:
        wb = ET.fromstring(z.read("xl/workbook.xml"))
        for i, sh in enumerate(x for x in wb.iter() if x.tag.endswith("}sheet")):
            names[f"xl/worksheets/sheet{i + 1}.xml"] = sh.get("name")
    except Exception:
        pass
    out = []
    for f in sorted(n for n in z.namelist() if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")):
        out.append(f"\n## Лист: {names.get(f, f)}\n")
        for row in (r for r in ET.fromstring(z.read(f)).iter() if r.tag.endswith("}row")):
            cells = []
            for c in (x for x in row if x.tag.endswith("}c")):
                v = next((x.text for x in c if x.tag.endswith("}v")), None)
                if c.get("t") == "s" and v is not None:
                    v = shared[int(v)]
                elif c.get("t") == "inlineStr":
                    v = _xml_text(c, "}t")
                cells.append((v or "").strip())
            if any(cells):
                out.append(" | ".join(cells))
    return "\n".join(out)


def read_doc(path):
    low = path.lower()
    if low.endswith(".docx"):
        return read_docx(path)
    if low.endswith(".xlsx"):
        return read_xlsx(path)
    if low.endswith(".fdx"):
        return "\n\n".join(t for _, t in read_fdx_paragraphs(path))
    if low.endswith(".pdf"):
        from pypdf import PdfReader
        return "\n\n".join((p.extract_text() or "") for p in PdfReader(path).pages)
    for enc in ("utf-8-sig", "cp1251"):
        try:
            return open(path, encoding=enc).read()
        except UnicodeDecodeError:
            continue
    return open(path, encoding="utf-8", errors="replace").read()


def chunk_text(text, size=900, overlap=150):
    """Куски по абзацам ~900 знаков; заголовок раздела приклеиваем к каждому куску"""
    paras, chunks, cur, head = re.split(r"\n\s*\n", text), [], "", ""
    for p in paras:
        p = p.strip()
        if not p:
            continue
        if re.match(r"#{1,6}\s", p):
            head = p.lstrip("# ").split("\n")[0][:80]
        while len(p) > size:  # очень длинный абзац — режем
            chunks.append((head, (cur + "\n\n" + p[:size]).strip()))
            p, cur = p[size - overlap:], ""
        if len(cur) + len(p) > size and cur:
            chunks.append((head, cur.strip()))
            cur = cur[-overlap:]
        cur += "\n\n" + p
    if cur.strip():
        chunks.append((head, cur.strip()))
    return chunks


def kb_files():
    os.makedirs(KB_DIR, exist_ok=True)
    out = {}
    for root, _, files in os.walk(KB_DIR):
        for f in files:
            if f.lower().endswith(KB_EXT) and not f.startswith("."):
                p = os.path.join(root, f)
                out[os.path.relpath(p, KB_DIR).replace("\\", "/")] = os.path.getmtime(p)
    return out


def kb_load():
    try:
        d = json.load(open(KB_INDEX, encoding="utf-8"))
        KB["chunks"], KB["files"] = d["chunks"], d["files"]
    except Exception:
        KB["chunks"], KB["files"] = [], {}


def kb_sync():
    """Переиндексировать изменённые/новые файлы, выкинуть удалённые. → (добавлено файлов, удалено файлов)"""
    with KB["lock"]:
        now = kb_files()
        priv_refresh(now)
        changed = [f for f, m in now.items() if KB["files"].get(f) != m]
        gone = [f for f in KB["files"] if f not in now]
        if not changed and not gone:
            return 0, 0
        drop = set(changed) | set(gone)
        chunks = [c for c in KB["chunks"] if c["src"] not in drop]
        for f in changed:
            try:
                parts = chunk_text(read_doc(os.path.join(KB_DIR, f)))
                vecs = embed([(f"{f} — {h}\n{t}" if h else f"{f}\n{t}") for h, t in parts]) if parts else []
                chunks += [{"src": f, "head": h, "text": t, "vec": v} for (h, t), v in zip(parts, vecs)]
                log("база: проиндексирован", lname(f), len(parts), "кусков")
            except Exception as e:
                log("база: не смог прочитать", lname(f), e)
                now.pop(f, None)
        KB["chunks"], KB["files"] = chunks, now
        try:
            scenes_rebuild(sorted(drop))
        except Exception as e:
            log("сцены: ошибка", e)
        tmp = KB_INDEX + ".tmp"
        json.dump({"chunks": chunks, "files": now}, open(tmp, "w", encoding="utf-8"), ensure_ascii=False)
        os.replace(tmp, KB_INDEX)
        CARD_EVENT.set()
        return len(changed), len(gone)


# ---------- сценарий по сценам: точные ответы «где занят герой», «все ночные натуры» ----------
# Как склад с метками: при загрузке сценарий раскладывается в таблицу (сцена, ИНТ/НАТ, место, время, кто говорит, кто упомянут),
# а на вопросы по сценарию модель не вспоминает, а запрашивает таблицу инструментом script_scenes.
SCENES_DB = os.path.join(HERE, "scenes.db")
HEAD_RE = re.compile(r"^\s*(?:(?:сцена|scene)\s*)?(\d+(?:[-–=]\d+)*(?:[-–]?[а-яёa-z])?)?[.)\s]*\s*(ИНТ\.?\s*/\s*НАТ|НАТ\.?\s*/\s*ИНТ|ИНТ|НАТ|INT\.?\s*/\s*EXT|EXT\.?\s*/\s*INT|INT|EXT|I/E)[.\s]+(.+)$", re.I)
SCENE_WORD_RE = re.compile(r"^\s*(?:сцена|scene)\s*(\d+[а-яa-z]?)\b[.:\s-]*(.*)$", re.I)
TIMES = ("ДЕНЬ", "НОЧЬ", "УТРО", "ВЕЧЕР", "РЕЖИМ", "РАССВЕТ", "ЗАКАТ", "СУМЕРКИ", "DAY", "NIGHT", "MORNING", "EVENING", "DAWN", "DUSK")
NOT_CHAR = {"ЗТМ", "ВЫХОД ИЗ ЗТМ", "КОНЕЦ", "ТИТР", "ТИТРЫ", "СМЕНА", "ПЕРЕХОД", "СКЛЕЙКА", "НАПЛЫВ", "FADE IN", "FADE OUT", "CUT TO", "THE END",
            "ПРОДОЛЖЕНИЕ", "CONTINUED", "ФЛЕШБЭК", "КОНЕЦ ФЛЕШБЭКА", "ЗК", "ЗА КАДРОМ", "ИНТ", "НАТ", "НАДПИСЬ",
            "ФЛЭШБЭК", "КОНЕЦ ФЛЭШБЭКА", "ФБ", "СОН", "УДАЛЕНА", "ВЫРЕЗАНА"}
# список персонажей в заголовке сцены или строкой под ним: «СТЁПА, ЖУКОВ, ЖЕНЩИНА 1 (03:00)»
CAST_ITEM_RE = re.compile(r"^[А-ЯЁA-Z][А-ЯЁA-Z .'-]{1,30}?(?:[ -]\d{1,2})?$")


def _cast(text):
    """«СТЁПА, ЛИЗА, ЖУКОВ (01:45)» → (["СТЁПА", "ЛИЗА", "ЖУКОВ"], "01:45"); не список — ([], "")"""
    dur = re.search(r"\((\d{1,2}:\d{2})\)", text)
    body = re.split(r"\(", text, 1)[0]
    body = re.sub(r"(?i)\s*-?\s*(удален|вырезан)\w*.*$", "", body).strip(" .,-—")  # «СТЁПА, СЛАВА удалена»
    items = [re.sub(r"\s+", " ", x).strip(" .?!") for x in body.split(",")]
    items = [x for x in items if x]
    if not items or len(items[0]) < 2 or any(not CAST_ITEM_RE.match(x) or len(x.split()) > 4 for x in items):
        return [], (dur.group(1) if dur else "")
    if len(items) == 1 and items[0] in NOT_CHAR:
        return [], (dur.group(1) if dur else "")
    return [x for x in items if x not in NOT_CHAR], (dur.group(1) if dur else "")
CUE_RE = re.compile(r"^\s*([A-ZА-ЯЁ][A-ZА-ЯЁ0-9 .\-']{1,38}?)\s*(\([^)]{0,40}\))?\s*(:.*)?$")


def _split_heading(rest):
    """«КВАРТИРА МАШИ. КУХНЯ — НОЧЬ» → (место, время)"""
    return _split_heading3(rest)[:2]


def _split_heading3(rest):
    """→ (место, время, хвост после времени). Время может стоять в середине: «ОТДЕЛ.КАБИНЕТ. ДЕНЬ 7. СТЁПА, ЛИЗА (03:00)»
    (номер дня по истории — часть времени)"""
    up = rest.upper()
    m = re.search(r"(?:^|[.\s—–,-])(" + "|".join(TIMES) + r")\b(?:\s*(\d{1,3}|[XХ])\b)?", up)
    if m and m.end() < len(rest.rstrip(" .")):
        place = rest[:m.start(1)].strip(" .-—–,")
        tm = m.group(1) + (" " + m.group(2) if m.group(2) else "")
        if place:
            return place, tm, rest[m.end():]
    rest = rest.strip().rstrip(".")
    for sep in (" — ", " - ", " – ", ". ", ", "):
        if sep in rest:
            place, tail = rest.rsplit(sep, 1)
            if any(t in tail.upper() for t in TIMES):
                return place.strip(" .-—"), tail.strip(" ."), ""
    up = rest.upper()
    for t in TIMES:
        if up.endswith(t):
            return rest[:-len(t)].strip(" .-—"), rest[-len(t):], ""
    return rest, "", ""


def _norm_ie(s):
    s = s.upper().replace(" ", "")
    return "ИНТ/НАТ" if "/" in s else ("НАТ" if s.startswith(("НАТ", "EXT")) else "ИНТ")


def parse_script(path):
    """→ [сцена: {n, ie, place, time, speak:set, text}]; [] — если это не сценарий"""
    if path.lower().endswith(".fdx"):
        lines = read_fdx_paragraphs(path)
    else:
        lines = [("", ln) for ln in read_doc(path).splitlines()]
    scenes, cur = [], None
    for typ, ln in lines:
        raw = ln.strip()
        if not raw:
            continue
        m = HEAD_RE.match(raw) if (typ in ("", "Scene Heading")) else None
        sw = None if m else (SCENE_WORD_RE.match(raw) if typ in ("", "Scene Heading") else None)
        if typ == "Scene Heading" or m or (sw and len(raw) < 90):
            n = (m.group(1) if m else (sw.group(1) if sw else None)) or str(len(scenes) + 1)
            tail = ""
            if m:
                ie, (place, tm, tail) = _norm_ie(m.group(2)), _split_heading3(m.group(3))
            else:
                hm = HEAD_RE.match(sw.group(2)) if sw and sw.group(2) else None
                ie, (place, tm, tail) = (_norm_ie(hm.group(2)), _split_heading3(hm.group(3))) if hm else ("", *_split_heading3(sw.group(2) if sw else raw))
            cast, dur = _cast(tail) if tail else ([], "")
            cur = {"n": n, "ie": ie, "place": place, "time": tm.upper(), "speak": set(cast), "cast": bool(cast), "dur": dur, "text": [raw]}
            scenes.append(cur)
            continue
        if cur is None:
            continue
        if not cur["cast"] and len(cur["text"]) == 1:  # состав строкой под заголовком
            cast, dur = _cast(raw)
            if cast:
                cur["speak"] |= set(cast)
                cur["cast"], cur["dur"] = True, cur["dur"] or dur
        cur["text"].append(raw)
        if typ == "Character" or (typ == "" and len(raw) <= 60):
            c = CUE_RE.match(raw)
            if c and (typ == "Character" or c.group(1) == c.group(1).upper()) and sum(ch.isalpha() for ch in c.group(1)) >= 2:
                name = re.sub(r"\s+", " ", c.group(1)).strip(" .-")
                if name.upper() not in NOT_CHAR and not HEAD_RE.match(name) and (typ == "Character" or c.group(3) or len(name.split()) <= 3):
                    cur["speak"].add(name.upper())
    for sc_ in scenes:
        sc_["speak"] = {n for n in map(_norm_name, sc_["speak"]) if n}
    return scenes if len(scenes) >= 3 else []


def _norm_name(n):
    """«ЖУКОВ ГЗК» → «ЖУКОВ», «ДОЗОРНЫЙ-1» → «ДОЗОРНЫЙ 1», Ё → Е; служебные строки («КОНЕЦ 5 СЕРИИ», «ВЫХОД ИЗ ФЛЭШБЭКА») — не персонажи"""
    n = re.sub(r"\s+", " ", n.upper().replace("Ё", "Е")).strip()
    if re.match(r"(КОНЕЦ|ВЫХОД ИЗ|ФЛЭШБЭК|ФЛЕШБЭК|ФЛЭШБЕК|БЫСТРЫЕ|ВСПЫШК|ПРОДОЛЖЕНИЕ|ЗАТЕМНЕНИЕ|СМЕНА)\b", n):
        return ""
    for _ in range(3):
        n = re.sub(r"\s+(ГЗК|ЗК|ДАЛЕКО|ПО-[А-Я]+)$", "", n)
    return re.sub(r"-(\d)", r" \1", n)


def _stem(name):
    w = name.split()[0].lower()
    return w[:max(3, len(w) - 2)] if len(w) > 4 else w


def scenes_rebuild(files):
    """Перестроить таблицу сцен для изменённых файлов базы (вызывается из kb_sync)"""
    import sqlite3
    db = _bd_db()
    for f in files:
        for t in ("scenes", "tags", "tagged", "raw"):  # файл изменился — старая разметка к нему уже не подходит
            db.execute(f"DELETE FROM {t} WHERE doc=?", (f,))
        path = os.path.join(KB_DIR, f)
        if not os.path.exists(path):
            continue
        try:
            sc = parse_script(path)
        except Exception as e:
            log("сцены: не разобрал", lname(f), e)
            continue
        if not sc:
            continue
        names = sorted({c for s_ in sc for c in s_["speak"]})
        for i, s_ in enumerate(sc):
            body = "\n".join(s_["text"]).lower()
            seen = sorted(n for n in names if n not in s_["speak"] and re.search(r"\b" + re.escape(_stem(n)), body))
            db.execute("INSERT INTO scenes VALUES (?,?,?,?,?,?,?,?,?)", (f, i, s_["n"], s_["ie"], s_["place"], s_["time"],
                       "|".join(sorted(s_["speak"])), "|".join(seen), "\n".join(s_["text"])[:6000]))
        log("сцены:", lname(f), len(sc), "сцен,", len(names), "персонажей")
    db.commit()
    db.close()
    BD_EVENT.set()  # новые сцены — фоновая разметка проснётся


def scenes_in(doc):
    import sqlite3
    try:
        db = sqlite3.connect(SCENES_DB)
        n = db.execute("SELECT COUNT(*) FROM scenes WHERE doc=?", (doc,)).fetchone()[0]
        db.close()
        return n
    except Exception:
        return 0


def scenes_count():
    import sqlite3
    try:
        db = sqlite3.connect(SCENES_DB)
        n = db.execute("SELECT COUNT(*) FROM scenes").fetchone()[0]
        db.close()
        return n
    except Exception:
        return 0


def _bd_cat(word):
    """«реквизит» / «массовку» / «машины» → код категории разметки"""
    w = (word or "").lower().strip()
    syn = {"props": "реквиз предмет", "costume": "костюм одежд", "makeup": "грим", "vehicles": "транспорт машин авто",
           "animals": "живот собак кош лошад", "extras": "массов", "stunts": "трюк драк каскад", "sfx": "спецэф эффект дожд снег дым огон взрыв",
           "weapons": "оруж пистол автомат нож", "kids": "дет ребён ребен", "notes": "особ подготов"}
    if w in BD_NAME:
        return w
    for k, v in syn.items():
        if any(w.startswith(x) for x in v.split()):
            return k
    return None


LAST_SEL = {}   # чат → фильтры последнего списка сцен (для выгрузки в Excel/PDF/CSV)
EXPORTS = {}    # короткий ключ кнопки → (фильтры, заголовок)


def script_scenes(character="", place="", int_ext="", time_of_day="", scene="", text="", overview=False, tag="", category=""):
    """Ответ инструмента: точный список сцен по меткам (без пересказа моделью)"""
    if not overview and not scene:  # список сцен — его можно будет выгрузить файлом
        LAST_SEL[getattr(CUR, "chat", None)] = {"character": character, "place": place, "int_ext": int_ext, "time_of_day": time_of_day,
                                                "text": text, "tag": tag, "category": category, "at": time.time()}
    db = _bd_db()
    rows = [r for r in db.execute("SELECT doc, ord, n, ie, place, time, speak, seen, text FROM scenes ORDER BY doc, ord").fetchall() if kb_ok(r[0])]
    tags = {}
    for d_, o_, c_, v_, st_ in db.execute("SELECT doc, ord, cat, val, st FROM tags WHERE st IS NULL OR st != 'bad'"):
        if not kb_ok(d_):
            continue
        tags.setdefault((d_, o_), {}).setdefault(c_, []).append(v_ + (" (?)" if st_ == "one" else ""))
    db.close()
    if not rows:
        return "Сценариев в базе нет."
    docs_all = sorted({r[0] for r in rows})
    priv_mark(docs_all)
    prog = []
    for d_ in docs_all:
        done, total = bd_progress(d_)
        prog.append(f"{os.path.basename(d_)}: разметка — {bd_status(d_)}" + ("" if done == total else " (ещё идёт — список меток может быть неполным)")
                    + ("; «(?)» — нашла одна модель, не проверено" if done else ""))
    cat = _bd_cat(category) if category else None
    if category and not tag and cat:  # «весь реквизит»: предмет → в каких сценах
        items = {}
        for doc, o, n, *_ in rows:
            for v in tags.get((doc, o), {}).get(cat, []):
                items.setdefault(v.lower().replace(" (?)", ""), (v.replace(" (?)", ""), []))[1].append(n + (" (?)" if v.endswith("(?)") else ""))
        if not items:
            return f"{BD_NAME[cat]}: в разметке ничего нет. " + "; ".join(prog)
        lines = [f"{v} — сц. {', '.join(ns)}" for v, ns in sorted(items.values(), key=lambda x: x[0].lower())]
        return f"{BD_NAME[cat]} по разметке (позиций: {len(lines)}; {'; '.join(prog)}). Полный список:\n" + "\n".join(lines[:300])
    if overview:
        docs = sorted({os.path.basename(r[0]) for r in rows})
        cnt = {}
        for r in rows:
            for n in filter(None, r[6].split("|")):
                cnt[n] = cnt.get(n, 0) + 1
        ie = {k: sum(1 for r in rows if r[3] == k) for k in ("ИНТ", "НАТ", "ИНТ/НАТ")}
        tm = {}
        for r in rows:
            tm[r[5] or "не указано"] = tm.get(r[5] or "не указано", 0) + 1
        return (f"Сценарии: {', '.join(docs)}. Всего сцен: {len(rows)} (ИНТ {ie['ИНТ']}, НАТ {ie['НАТ']}, ИНТ/НАТ {ie['ИНТ/НАТ']}).\n"
                f"По времени: {', '.join(f'{k} {v}' for k, v in sorted(tm.items(), key=lambda x: -x[1]))}.\n"
                "Персонажи с репликами (сколько сцен): " + ", ".join(f"{k} {v}" for k, v in sorted(cnt.items(), key=lambda x: -x[1])) +
                "\nРазметка (реквизит, массовка, транспорт…): " + "; ".join(prog))
    low = lambda x: (x or "").lower().strip()
    out = []
    for doc, o, n, ie, pl, tm, sp, seen, tx in rows:
        if character:
            st = _stem(character)
            who = [x for x in (sp.split("|") + seen.split("|")) if x and (st in x.lower() or x.lower() in low(character))]
            if not who:
                continue
        if place and low(place)[:5] not in pl.lower() and low(place) not in tx.lower()[:200]:
            continue
        if int_ext and _norm_ie(int_ext) != ie and ie != "ИНТ/НАТ":  # ИНТ/НАТ подходит под оба
            continue
        if time_of_day and low(time_of_day)[:3] not in tm.lower():
            continue
        if scene and low(scene) != n.lower():
            continue
        if text and low(text) not in tx.lower():
            continue
        st_ = tags.get((doc, o), {})
        if tag:
            pool = [v for k, vs in st_.items() if not cat or k == cat for v in vs]
            w_ = tag.split()[0].lower() if tag.split() else ""
            stg = w_[:max(4, len(w_) - 1)]  # «машина» → «машин»: не путать с «Маша»
            if not any(stg in v.lower() for v in pool) and stg not in tx.lower():  # в метках или прямо в тексте
                continue
        line = f"сц. {n} · {ie}. {pl}" + (f" — {tm}" if tm else "") + (f" · говорят: {sp.replace('|', ', ')}" if sp else "") + \
               (f" · упоминаются: {seen.replace('|', ', ')}" if seen else "")
        if (tag or scene) and st_:
            line += " · " + "; ".join(f"{BD_NAME[k].lower()}: {', '.join(vs)}" for k, vs in st_.items())
        if scene:
            line += "\n" + tx[:3000]
        out.append(line)
    if not out:
        return "Таких сцен в сценарии нет (проверь написание имени или места)." + (" " + "; ".join(prog) if tag else "")
    head = f"Найдено сцен: {len(out)} (из сценария: {', '.join(sorted({os.path.basename(r[0]) for r in rows}))}). Это полный список по таблице сцен.\n" + \
        ("; ".join(prog) + "\n" if tag else "")
    return head + "\n".join(out[:150]) + ("\n…и ещё " + str(len(out) - 150) if len(out) > 150 else "")


def scene_list_answer(f):
    """точный ответ на «в каких сценах …» — программа, а не модель: список из таблицы сцен, как есть.
    Модели пересказывают по-разному (одна насчитала 3 сцены, другая 7), поэтому список не пересказываем вовсе"""
    rows = scene_select(f)
    title = sel_title(f)
    if not rows:
        return f"{title} — в сценариях таких сцен нет (проверь написание)."
    weak = 0
    lines = []
    multi = len({r["doc"] for r in rows}) > 1
    for r in rows[:150]:
        head = f"• сц. {r['n']} — {r['ie']}. {r['place'].capitalize()}" + (f", {r['time'].lower()}" if r["time"] else "")
        hit = ""
        if f.get("tag"):
            w_ = f["tag"].split()[0].lower()
            stg = w_[:max(4, len(w_) - 1)]
            found = [v for vs in r["tags"].values() for v in vs if stg in v.lower()]
            hit = ("; ".join(found)) if found else "в тексте сцены, в разметке нет"
            weak += any("(?)" in v for v in found) or not found
        lines.append(head + (f" — {hit}" if hit else "") + (f" ({proj_of(r['doc'])[1]})" if multi else ""))
    more = f"\n…и ещё {len(rows) - 150}" if len(rows) > 150 else ""
    note = ("\n\n«(?)» — нашла одна модель, «в тексте сцены» — слово есть в тексте, но в разметке нет: такие стоит проверить "
            "(кнопка сцены — откроет её с цитатами)." if weak else "")
    return f"{title} — {len(rows)} {'сцена' if len(rows) % 10 == 1 and len(rows) % 100 != 11 else 'сцены' if len(rows) % 10 in (2, 3, 4) and len(rows) % 100 not in (12, 13, 14) else 'сцен'}:\n" + "\n".join(lines) + more + note


def scene_select(f):
    """те же фильтры, что у script_scenes → строки для выгрузки: [{doc, ord, n, ie, place, time, speak, seen, tags{графа: [..]}}]"""
    db = _bd_db()
    rows = [r for r in db.execute("SELECT doc, ord, n, ie, place, time, speak, seen, text FROM scenes ORDER BY doc, ord").fetchall() if kb_ok(r[0])]
    tags = {}
    for d_, o_, c_, v_, st_ in db.execute("SELECT doc, ord, cat, val, st FROM tags WHERE st IS NULL OR st != 'bad'"):
        if kb_ok(d_):
            tags.setdefault((d_, o_), {}).setdefault(c_, []).append(v_ + (" (?)" if st_ == "one" else ""))
    db.close()
    low = lambda x: (x or "").lower().strip()
    cat = _bd_cat(f.get("category")) if f.get("category") else None
    out = []
    for doc, o, n, ie, pl, tm, sp, seen, tx in rows:
        st_ = tags.get((doc, o), {})
        if f.get("character"):
            stc = _stem(f["character"])
            if not [x for x in (sp.split("|") + seen.split("|")) if x and (stc in x.lower() or x.lower() in low(f["character"]))]:
                continue
        if f.get("place") and low(f["place"])[:5] not in pl.lower() and low(f["place"]) not in tx.lower()[:200]:
            continue
        if f.get("int_ext") and _norm_ie(f["int_ext"]) != ie and ie != "ИНТ/НАТ":
            continue
        if f.get("time_of_day") and low(f["time_of_day"])[:3] not in tm.lower():
            continue
        if f.get("text") and low(f["text"]) not in tx.lower():
            continue
        if f.get("tag"):
            pool = [v for k, vs in st_.items() if not cat or k == cat for v in vs]
            w_ = f["tag"].split()[0].lower() if f["tag"].split() else ""
            stg = w_[:max(4, len(w_) - 1)]
            if not any(stg in v.lower() for v in pool) and stg not in tx.lower():
                continue
        elif cat and not st_.get(cat):
            continue
        out.append({"doc": doc, "ord": o, "n": n, "ie": ie, "place": pl, "time": tm, "speak": sp.replace("|", ", "),
                    "seen": seen.replace("|", ", "), "tags": st_, "text": tx})
    return out


def sel_title(f):
    """«Сцены: пистолет, ночь» — заголовок выгрузки по фильтрам"""
    parts = [f.get(k) for k in ("tag", "category", "character", "place", "int_ext", "time_of_day", "text") if f.get(k)]
    return "Сцены" + (": " + ", ".join(parts) if parts else "")


SCRIPT_TOOL = [{"type": "function", "function": {
    "name": "script_scenes",
    "description": ("Точная таблица сцен загруженного сценария. Вызывай для ЛЮБОГО вопроса о сценах, персонажах, локациях, режиме, "
                    "ИНТ/НАТ, количестве сцен — не отвечай по памяти. Фильтры можно сочетать; пустые не указывай. "
                    "overview=true — сводка: сколько сцен, персонажи и в скольких сценах говорят. "
                    "Вопросы подготовки («где массовка», «весь реквизит», «сцены с машиной», «где трюки») — через category и/или tag."),
    "parameters": {"type": "object", "properties": {
        "character": {"type": "string", "description": "имя персонажа, например «Маша»"},
        "place": {"type": "string", "description": "место/локация, например «кухня»"},
        "int_ext": {"type": "string", "description": "ИНТ или НАТ"},
        "time_of_day": {"type": "string", "description": "ДЕНЬ, НОЧЬ, УТРО, ВЕЧЕР, РЕЖИМ"},
        "scene": {"type": "string", "description": "номер сцены — вернёт её полный текст"},
        "text": {"type": "string", "description": "слово или фраза в тексте сцены (реквизит, событие)"},
        "tag": {"type": "string", "description": "метка разметки: предмет, транспорт, животное, эффект — например «машина», «пистолет», «дождь»"},
        "category": {"type": "string", "description": "категория разметки целиком: реквизит, костюм, грим, транспорт, животные, массовка, трюки, спецэффекты, оружие, дети, особое — вернёт всё по сценам"},
        "overview": {"type": "boolean"}}},
}}]


# ---------- руки: файлы и программы на компьютере (только хозяин, в личном разговоре) ----------
# По умолчанию папка C:\AI\tiberius-sandbox (на других системах — tiberius-sandbox рядом с ботом, или TIBERIUS_SANDBOX).
# Внутри неё запись, чтение и безопасный запуск — сразу. Чужой путь и любая системная папка — только после «да».
# Удаление — всегда только после «да». Секреты бота (.env, токен, списки доступа) не читаем и не меняем.
# В журнал — действие и путь, без содержимого файла. Похожее на ключ или токен в выводе стирается.
HANDS_MAX = 400_000
HANDS_WAIT = 30 * 60
HANDS_PENDING = {}  # ключ чата → {"ops": [...], "at": время}
HANDS_DENY_BIN = {"rm", "del", "erase", "rmdir", "rd", "format", "shutdown", "reboot", "powershell", "pwsh",
                  "cmd", "cmd.exe", "bash", "sh", "sudo", "remove-item", "ri"}
_HANDS_BOT_SECRET = {".env", "owner.txt", "users.json", "invites.json", "app_users.json", "knocks.json", "issue_chat.json"}
_HANDS_KEY_EXT = {".pem", ".key", ".pfx", ".p12"}
_HANDS_KEY_NAMES = {"id_rsa", "id_ed25519", "credentials.json", "secrets.json"}
_HANDS_YES = re.compile(r"(?i)^(да|yes|ok|ок|делай|подтверждаю)[.!]?$")
_HANDS_NO = re.compile(r"(?i)^(нет|no|отмена|не надо|не делай)[.!]?$")
HANDS_ASK = re.compile(
    r"(?i)(программ\w*|скрипт\w*|исходник\w*|напиши код|пиши код|создай файл|создать файл|запиши файл|сделай файл|"
    r"напиши файл|удали файл|удалить файл|сотри файл|удали папк|запусти программ|запусти скрипт|запусти файл|"
    r"запусти код|на компьютере|в песочниц|tiberius-sandbox|сохрани в файл|положи в файл|запиши в файл|"
    # узнать или проверить что-то о самом ноутбуке: сеть, Wi-Fi, диски, процессы, видеокарта (09.12: «проверь стойкость вай-фая»)
    r"(провер\w*|узнай|посмотри|покажи|выясни|определи|какой у меня|какая у меня|какие у меня)[^.?!\n]{0,40}?"
    r"(вай.?фа\w*|wi.?fi|сет[ьиеюя]\b|роутер\w*|ip.?адрес\w*|\bip\b|ноут\w*|компьютер\w*|компе?\b|диск\w*|процесс\w*|"
    r"видеокарт\w*|оперативк\w*|батаре\w*|драйвер\w*|винд\w*|windows))")
HANDS_HINT = (
    "У тебя есть инструмент hands — руки на компьютере хозяина. Ты можешь создавать файлы и программы и проверять, "
    "что они запускаются. Не говори, что ты просто языковая модель и не можешь ничего сделать на компьютере: вызови hands.\n"
    "Папка по умолчанию — песочница {root}. Относительный путь — внутри неё. "
    "Полный путь в другое место инструмент сам не выполнит: покажет хозяину, какие файлы создаст или изменит, и спросит «да». "
    "Удаление тоже только после «да». Системные папки — только после «да». "
    "Пока инструмент не ответил, что сделано, не пиши, что файл уже создан или удалён.\n"
    "Программу делай так: action=write, path=имя.py, content=весь код файла; затем action=run, command=\"python имя.py\". "
    "Если запуск упал — поправь файл и запусти снова. "
    "Узнать что-то о самом компьютере — тоже run, сразу и без «да» (эти команды только показывают): "
    "netsh wlan show interfaces (к какой сети подключён, шифрование), netsh wlan show profile name=\"ИмяСети\" key=clear "
    "(сохранённый пароль сети — его видит только хозяин), ipconfig /all, systeminfo, tasklist, nvidia-smi. "
    "Сначала запусти и ответь по результату, а не объясняй, как сделать вручную.\n"
    "Действия: write (записать файл), read (прочитать), list (что в папке), mkdir (создать папку), run (запустить), delete (удалить).")
HANDS_TOOL = [{"type": "function", "function": {
    "name": "hands",
    "description": ("Создать, прочитать, запустить или удалить файл на компьютере хозяина. "
                    "Относительный путь — внутри песочницы. Чужой путь и удаление выполнятся только после «да» хозяина. "
                    "После записи программы вызови run и проверь, что она запускается."),
    "parameters": {"type": "object", "properties": {
        "action": {"type": "string", "description": "write, read, list, mkdir, run или delete"},
        "path": {"type": "string", "description": "путь к файлу или папке; без диска — внутри песочницы"},
        "content": {"type": "string", "description": "весь текст файла, для write"},
        "command": {"type": "string", "description": "одна команда без оболочки, для run: python имя.py"}},
        "required": ["action"]},
}}]


def hands_root():
    raw = os.environ.get("TIBERIUS_SANDBOX") or ENV.get("TIBERIUS_SANDBOX") or (
        r"C:\AI\tiberius-sandbox" if os.name == "nt" else os.path.join(HERE, "tiberius-sandbox"))
    return os.path.abspath(os.path.expanduser(raw))


def hands_allowed():
    """руки только у хозяина и только в личном разговоре. Гость, чужой, группа и заказчик (STUDIO) — нет"""
    if STUDIO:
        return False
    return bool(getattr(CUR, "owner_ok", False))


def hands_wanted(text, chat):
    if not hands_allowed():
        return False
    try:
        if chat_of(chat).get("hands"):
            return True
    except Exception:
        pass
    return bool(HANDS_ASK.search(text or ""))


def hands_yesno(low):
    s = (low or "").strip()
    if _HANDS_YES.match(s):
        return True
    if _HANDS_NO.match(s):
        return False
    return None


def hands_scrub(text):
    """убрать из текста токены и пароли. Пути не прячем: хозяину нужно видеть, что именно подтверждает"""
    t = str(text or "")
    t = re.sub(r"(?i)\b(basic|bearer)\s+[A-Za-z0-9+/=._-]{8,}", r"\1 ***", t)
    t = re.sub(r"(?i)\b(\w*(?:token|password|passwd|secret|auth|owner_code|key)\w*)(\s*[:=]\s*)(\S+)", r"\1\2***", t)
    t = re.sub(r"(?i)(пароль\w*)(\s*[:=—-]\s*)(\S+)", r"\1\2***", t)
    t = re.sub(r"\b\d{6,12}:[A-Za-z0-9_-]{30,}\b", "***", t)
    t = re.sub(r"\b(?:ghp|gho|ghs|github_pat|sk|hf)_[A-Za-z0-9_]{10,}", "***", t)
    t = re.sub(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----", "***", t)
    return t


def hands_log(action, path, detail=""):
    def short(s):
        s = hands_scrub(s).replace("\n", " ")
        s = re.sub(r"(?i)([A-Z]:[\\/]+(?:Users|Пользователи)[\\/]+)[^\\/\s\"']+", r"\1…", s)
        s = re.sub(r"(/(?:home|Users)/)[^/\s\"']+", r"\1…", s)
        return s[:300]
    log("руки:", action, short(str(path)), short(str(detail)))


def _hands_under(path, root):
    try:
        return os.path.commonpath([os.path.realpath(path), os.path.realpath(root)]) == os.path.realpath(root)
    except ValueError:
        return False


def _win_abs(path):
    p = str(path or "").strip().strip('"').replace("/", "\\")
    return bool(re.match(r"^[a-z]:\\", p, re.I) or p.startswith("\\\\"))


def _win_system_raw(path):
    """системный Windows-путь. Регистр сравниваем сами: на Linux normcase его не меняет, а тест и ноут должны совпасть"""
    if not _win_abs(path):
        return False
    p = str(path).strip().strip('"').replace("/", "\\").lower()
    roots = (r"c:\windows", r"c:\program files", r"c:\program files (x86)", r"c:\programdata", r"c:\system volume information")
    return any(p == r or p.startswith(r + "\\") for r in roots)


def hands_abspath(path):
    path = str(path or "").strip().strip('"')
    if not path or "\x00" in path or "\n" in path or "\r" in path:
        raise ValueError("плохой путь")
    path = os.path.expanduser(path)
    if not os.path.isabs(path):
        path = os.path.join(hands_root(), path)
    return os.path.abspath(path)


def hands_show(path):
    if _win_abs(path) and os.name != "nt":  # чужой вид пути не клеим к песочнице
        return str(path).strip().strip('"')
    return os.path.realpath(hands_abspath(path))


def hands_is_system(real):
    if _win_system_raw(real):
        return True
    real = os.path.realpath(real) if os.path.isabs(real) else real
    if os.name == "nt":
        n = os.path.normcase(os.path.realpath(real))
        roots = [os.path.normcase(os.path.abspath(p)) for p in (
            os.environ.get("SystemRoot") or r"C:\Windows",
            os.environ.get("ProgramFiles") or r"C:\Program Files",
            os.environ.get("ProgramFiles(x86)") or r"C:\Program Files (x86)",
            os.environ.get("ProgramData") or r"C:\ProgramData")]
        return any(n == r or n.startswith(r + os.sep) for r in roots)
    roots = ("/etc", "/usr", "/bin", "/sbin", "/boot", "/sys", "/proc", "/dev", "/lib", "/lib64", "/root")
    return any(real == r or real.startswith(r + os.sep) for r in roots)


def hands_is_secret(real):
    base = os.path.basename(real).lower()
    here = os.path.realpath(HERE)
    try:
        if os.path.realpath(real) == os.path.realpath(os.path.join(HERE, ".env")):
            return True
    except OSError:
        pass
    if os.path.dirname(os.path.realpath(real)) == here and base in _HANDS_BOT_SECRET:
        return True
    if _hands_under(real, hands_root()):
        return False  # свой .env программы в песочнице можно; содержимое в журнал не пишем
    if base in _HANDS_BOT_SECRET or base in _HANDS_KEY_NAMES or os.path.splitext(base)[1] in _HANDS_KEY_EXT:
        return True
    return False


def hands_zone(path):
    if _win_system_raw(path):
        return "system"
    if _win_abs(path) and os.name != "nt":
        return "outside"
    real = hands_show(path)
    if hands_is_secret(real):
        return "secret"
    if _hands_under(real, hands_root()):
        return "sandbox"
    if hands_is_system(real):
        return "system"
    return "outside"


def hands_py(binpath):
    b = os.path.basename(str(binpath)).lower()
    return b in {"py", "py.exe"} or b.startswith("python")


def hands_argv(command):
    command = str(command or "").strip()
    if not command:
        raise ValueError("пустая команда")
    if re.search(r"[|&;<>`\n\r]", command) or "$(" in command:
        raise ValueError("Запускаю без оболочки: одна команда, без | > & ;")
    args, buf, q = [], [], None
    for ch in command:
        if q:
            if ch == q:
                q = None
            else:
                buf.append(ch)
            continue
        if ch in "\"'":
            q = ch
        elif ch.isspace():
            if buf:
                args.append("".join(buf))
                buf = []
        else:
            buf.append(ch)
    if q:
        raise ValueError("не закрыта кавычка в команде")
    if buf:
        args.append("".join(buf))
    if not args:
        raise ValueError("пустая команда")
    if os.path.basename(args[0]).lower() in HANDS_DENY_BIN:
        raise ValueError("Такую команду не запускаю. Удаление — отдельным действием, после «да».")
    return args


def hands_code_risk(text):
    """что в тексте программы нельзя запускать молча: удаление, другая команда, путь наружу.
    Это проверка по тексту, не клетка: путь, собранный в момент запуска из кусков, она не увидит"""
    text = "\n".join(line for line in (text or "").splitlines() if not line.startswith("#!"))
    risks = []
    if re.search(r"(?i)\bos\.(remove|unlink|removedirs)\b|shutil\.rmtree|\.unlink\s*\(", text or ""):
        risks.append("удаление")
    if re.search(r"(?i)\b(subprocess|os\.system|os\.popen)\b|\bexec\s*\(|\beval\s*\(", text or ""):
        risks.append("запуск других команд")
    if re.search(r"(?i)\bos\.environ\b|os\.path\.expanduser|Path\.home\s*\(|os\.chdir\s*\(", text or ""):
        risks.append("выход из папки")
    for m in re.finditer(r"(?:[A-Za-z]:\\|/(?:etc|usr|bin|sbin|home|root|var|opt|sys|proc|dev|lib|boot|tmp)(?:/|\b))[^\s\"']*", text or ""):
        raw = m.group(0).rstrip(".,);]")
        try:
            if _win_system_raw(raw) or not _hands_under(hands_abspath(raw), hands_root()):
                risks.append("путь вне песочницы")
                break
        except Exception:
            risks.append("путь вне песочницы")
            break
    return risks


def _hands_pathish(arg):
    return bool(re.match(r"(?i)^[a-z]:[\\/]", arg) or arg.startswith(("/", "\\")) or arg.startswith("~") or ".." in arg.replace("\\", "/").split("/"))


HANDS_READONLY = (("netsh", "wlan", "show"), ("netsh", "interface", "show"), ("netsh", "interface", "ip", "show"), ("ipconfig",),
                  ("systeminfo",), ("tasklist",), ("hostname",), ("whoami",), ("getmac",), ("nvidia-smi",))


def hands_readonly(argv):
    """команда только показывает состояние ноутбука (сеть, Wi-Fi, процессы) — без «да». Флаги, которые что-то меняют, не пускаем"""
    if not argv:
        return False
    a = [re.split(r"[\\/]", argv[0])[-1].lower().removesuffix(".exe")] + [x.lower() for x in argv[1:]]
    if not any(a[:len(p)] == list(p) for p in HANDS_READONLY):
        return False
    if a[0] == "ipconfig":
        return all(x in ("/all", "/displaydns") for x in a[1:])
    if a[0] == "nvidia-smi":
        return all(x.startswith(("--query", "--format", "-q", "--id", "-i")) or not x.startswith("-") for x in a[1:]) and \
            not any(x in ("-r", "--gpu-reset", "-pl", "-pm", "-lgc", "-rgc", "-ac", "-rac", "-c", "-e") for x in a[1:])
    return not any(re.search(r"[|&<>;`]", x) for x in a)


def hands_run_risk(command):
    argv = hands_argv(command)
    if hands_readonly(argv):
        return ""
    reasons = []
    if not (hands_py(argv[0]) or (_hands_under(hands_show(argv[0]), hands_root()) and os.path.isfile(hands_show(argv[0])))):
        reasons.append("программа не из песочницы")  # «netsh …» без пути — системная программа, а не файл в песочнице
    if any(a in ("-c", "-m") for a in argv):
        reasons.append("код прямо в команде")
    for a in argv[1:]:
        if a.startswith("-"):
            continue
        if _hands_pathish(a):
            try:
                if not _hands_under(hands_show(a), hands_root()):
                    reasons.append("путь вне песочницы")
            except Exception:
                reasons.append("путь вне песочницы")
        cand = a if os.path.isabs(a) else os.path.join(hands_root(), a)
        if os.path.isfile(cand):
            try:
                body = open(cand, encoding="utf-8", errors="replace").read(100_000)
            except OSError:
                body = ""
            reasons += hands_code_risk(body)
    out = []
    for r in reasons:
        if r not in out:
            out.append(r)
    return ", ".join(out)


def hands_env():
    env = {}
    for k, v in os.environ.items():
        ku = k.upper()
        if any(s in ku for s in ("TOKEN", "SECRET", "PASSWORD", "PASSWD", "API_KEY", "OWNER_CODE")):
            continue
        env[k] = v
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return env


def hands_cwd(argv, confirmed):
    root = hands_root()
    for a in argv[1:]:
        if a.startswith("-"):
            continue
        cand = a if os.path.isabs(a) else os.path.join(root, a)
        if os.path.isfile(cand):
            folder = os.path.dirname(os.path.abspath(cand))
            if confirmed or _hands_under(folder, root):
                return folder
    return root


def hands_run(command, confirmed=False):
    import subprocess
    argv = hands_argv(command)
    cwd = hands_cwd(argv, confirmed)
    os.makedirs(hands_root(), exist_ok=True)
    if not os.path.isdir(cwd):
        os.makedirs(cwd, exist_ok=True)
    try:
        r = subprocess.run(argv, cwd=cwd, capture_output=True, timeout=20, env=hands_env(), creationflags=NOWIN)
        out = ((r.stdout or b"") + b"\n" + (r.stderr or b"")).decode("utf-8", "replace")
        code = r.returncode
    except subprocess.TimeoutExpired as e:
        out = ((getattr(e, "stdout", None) or b"") + (getattr(e, "stderr", None) or b"")).decode("utf-8", "replace")
        code = "таймаут"
    hands_log("run", command, f"код {code}")
    out = hands_scrub(out).strip()[:6000]
    shown = hands_scrub(command)
    return f"Запуск «{shown}» в {cwd} — код {code}." + (f"\n{out}" if out else "")


def hands_write(path, content):
    if not isinstance(content, str):
        content = str(content)
    if "\x00" in content:
        raise ValueError("файл не текстовый")
    raw = content.encode("utf-8")
    if len(raw) > HANDS_MAX:
        raise ValueError("файл больше 400 КБ — так не пишу")
    real = hands_show(path)
    os.makedirs(os.path.dirname(real), exist_ok=True)
    existed = os.path.exists(real)
    tmp = f"{real}.{os.getpid()}.hands.tmp"
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(content)
        os.replace(tmp, real)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    hands_log("write", real, f"{len(raw)} байт" + (" замена" if existed else " новый"))
    return f"Сделал: записал {real} ({len(raw)} байт)."


def hands_mkdir(path):
    real = hands_show(path)
    os.makedirs(real, exist_ok=True)
    hands_log("mkdir", real, "")
    return f"Сделал: папка {real}."


def hands_delete(path):
    real = hands_show(path)
    if not os.path.lexists(real):
        hands_log("delete", real, "уже нет")
        return f"Уже нет: {real}."
    if os.path.isdir(real) and not os.path.islink(real):
        if os.listdir(real):
            raise ValueError("папка не пустая — удаляю только файлы и пустые папки, по одному")
        os.rmdir(real)
        hands_log("delete", real, "папка")
        return f"Сделал: удалил папку {real}."
    os.remove(real)
    hands_log("delete", real, "файл")
    return f"Сделал: удалил {real}."


def hands_read(path):
    real = hands_show(path)
    if not os.path.isfile(real):
        return f"Нет файла {real}."
    raw = open(real, "rb").read(HANDS_MAX + 1)
    if b"\x00" in raw[:8000]:
        hands_log("read", real, "не текст")
        return f"{real} — не текст, не читаю."
    text = raw.decode("utf-8", "replace")
    cut = ""
    if len(text) > 12000:
        text, cut = text[:12000], "\n…обрезано"
    hands_log("read", real, f"{len(raw)} байт")
    return hands_scrub(text) + cut


def hands_list(path):
    real = hands_show(path or ".")
    if not os.path.exists(real):
        return f"Папки нет: {real}."
    if not os.path.isdir(real):
        return f"Это файл, не папка: {real}."
    names = sorted(os.listdir(real))[:200]
    hands_log("list", real, str(len(names)))
    if not names:
        return f"Пусто: {real}."
    return real + "\n" + "\n".join(names)


def hands_id():
    chat = getattr(CUR, "chat", None)
    if chat is None:
        return 0
    try:
        return chat_key(chat)
    except Exception:
        return chat


def hands_pending(chat):
    p = HANDS_PENDING.get(chat)
    if not p:
        return None
    if time.time() - p.get("at", 0) > HANDS_WAIT:
        HANDS_PENDING.pop(chat, None)
        hands_log("отмена", "", "время вышло")
        return None
    return p


def hands_plan_text(chat):
    p = hands_pending(chat)
    if not p:
        return ""
    lines = ["Жду «да». Пока ничего из этого не менял."]
    sys_hit = out_hit = False
    for op in p["ops"]:
        act, path = op.get("action"), op.get("path") or ""
        if act == "write":
            lines.append(f"• {'изменю' if op.get('existed') else 'создам'} файл {path} ({op.get('bytes', 0)} байт)")
        elif act == "mkdir":
            lines.append("• создам папку " + path)
        elif act == "delete":
            lines.append("• удалю " + path)
        elif act == "run":
            lines.append("• запущу: " + (op.get("command") or ""))
            if op.get("why"):
                lines.append("  причина спросить: " + op["why"])
        elif act == "read":
            lines.append("• прочитаю " + path)
        elif act == "list":
            lines.append("• покажу, что лежит в " + path)
        if op.get("zone") == "system":
            sys_hit = True
        elif op.get("zone") == "outside":
            out_hit = True
    if sys_hit:
        lines.append("Тут есть системная папка. Туда зайду только после твоего «да».")
    elif out_hit:
        lines.append(f"Это вне песочницы {hands_root()}.")
    lines.append("Напиши «да» — сделаю ровно это. «нет» — отменю.")
    return hands_scrub("\n".join(lines))


def hands_queue(chat, op, why):
    p = HANDS_PENDING.setdefault(chat, {"ops": [], "at": time.time()})
    p["ops"].append(op)
    p["at"] = time.time()
    text = hands_plan_text(chat)
    try:
        CUR.hands_plan = text
    except Exception:
        pass
    hands_log("жду да", op.get("path") or op.get("command") or "", why)
    return text


def hands_drop(chat, why="отмена"):
    if HANDS_PENDING.pop(chat, None):
        hands_log("отмена", "", why)


def hands_forget(chat):
    keys = [chat]
    try:
        keys.append(chat_key(chat))
    except Exception:
        pass
    for k in keys:
        if k is not None:
            HANDS_PENDING.pop(k, None)
    try:
        chat_of(chat).pop("hands", None)
    except Exception:
        pass


def hands_do(op, confirmed=False):
    act = op.get("action")
    if act != "run":
        zone = hands_zone(op.get("path") or ".")
        if zone == "secret":
            hands_log("отказ", op.get("path") or "", "секрет")
            return "Пропустил: это секрет, его не трогаю."
    if act == "write":
        return hands_write(op.get("path") or "", op.get("content") or "")
    if act == "mkdir":
        return hands_mkdir(op.get("path") or "")
    if act == "delete":
        return hands_delete(op.get("path") or "")
    if act == "read":
        return hands_read(op.get("path") or "")
    if act == "list":
        return hands_list(op.get("path") or ".")
    if act == "run":
        hands_argv(op.get("command") or "")  # оболочку и rm не пускаем даже после «да»
        return hands_run(op.get("command") or "", confirmed=confirmed)
    return "Не понял действие."


def hands_confirm(chat, yes):
    if not hands_allowed():
        hands_log("отказ", "", "не хозяин")
        return "Рук нет."
    p = hands_pending(chat)
    if not p:
        return "Подтверждать нечего."
    ops = list(p.get("ops") or [])
    HANDS_PENDING.pop(chat, None)
    if not yes:
        hands_log("отмена", "", str(len(ops)))
        return "Отменил. Ничего не менял."
    hands_log("да", "", str(len(ops)))
    lines = []
    for op in ops:
        try:
            lines.append(hands_do(op, confirmed=True))
        except Exception as e:
            hands_log("ошибка", op.get("path") or op.get("command") or "", type(e).__name__)
            lines.append("Не получилось: " + hands_scrub(str(e))[:300])
    return "\n".join(lines) or "Сделал."


def hands_prepare(tools, messages, hands):
    """подсказку рук клеим к ведущим системным: one_system соберёт её в префикс, и внутри режима она не прыгает"""
    on = bool(hands) and hands_allowed()
    if not on:
        return tools, messages, False
    tools = (tools or []) + HANDS_TOOL
    hint = {"role": "system", "content": HANDS_HINT.replace("{root}", hands_root())}
    messages = list(messages)
    i = 1
    while i < len(messages) and messages[i].get("role") == "system":
        i += 1
    messages.insert(i, hint)
    return tools, messages, True


def hands_refused(text):
    return bool(re.search(r"(?i)(языков\w* модел|language model|не могу (ничего )?(созда|запис|сохран|запуст|удал)|не умею (созда|запис|работ))", text or ""))


_HANDS_ALIAS = {"save": "write", "create": "write", "ls": "list", "dir": "list", "cat": "read", "rm": "delete",
                "del": "delete", "start": "run", "exec": "run"}
_HANDS_STATUS = {"write": "🖐 пишу файл…", "run": "🖐 запускаю…", "delete": "🖐 удаляю…", "read": "🖐 читаю…",
                 "list": "🖐 смотрю папку…", "mkdir": "🖐 создаю папку…"}


def _hands_call(args, on_text=None):
    if not hands_allowed():
        hands_log("отказ", "", "не хозяин")
        return "Рук нет: файлы и программы — только у хозяина, в личном разговоре. Гости и домашние их не получают."
    args = args or {}
    action = _HANDS_ALIAS.get(str(args.get("action") or "").strip().lower(), str(args.get("action") or "").strip().lower())
    if action not in ("write", "read", "list", "mkdir", "run", "delete"):
        return "Не понял действие. Нужно одно из: write, read, list, mkdir, run, delete."
    path = str(args.get("path") or "").strip()
    command = str(args.get("command") or "").strip()
    content = args.get("content")
    if content is None:
        content = ""
    elif not isinstance(content, str):
        content = json.dumps(content, ensure_ascii=False)
    if action == "run" and not command:
        if not path:
            raise ValueError("для запуска нужна command или path")
        q = '"' + path.replace('"', "") + '"' if re.search(r"\s", path) else path
        command = sys.executable + " " + q
    if action in ("write", "mkdir", "read", "delete") and not path:
        raise ValueError("нужен путь")
    if action == "list" and not path:
        path = "."
    chat = hands_id()
    if action == "run":
        risk = hands_run_risk(command)  # hands_argv внутри: оболочка и rm — ошибка, не план
        if risk:
            return hands_queue(chat, {"action": "run", "command": command, "path": "", "zone": "outside", "why": risk}, risk)
        if on_text:
            on_text(_HANDS_STATUS["run"], True)
        return hands_run(command, confirmed=False)
    zone = hands_zone(path)
    if zone == "secret":
        hands_log("отказ", path, "секрет")
        return "Это секрет (токен, пароль, доступ). Не читаю и не меняю."
    why = "удаление" if action == "delete" else ("системная папка" if zone == "system" else ("" if zone == "sandbox" else "вне песочницы"))
    if why:
        op = {"action": action, "path": hands_show(path), "zone": zone, "why": why}
        if action == "write":
            op["content"] = content
            op["bytes"] = len(content.encode("utf-8"))
            try:
                op["existed"] = os.path.exists(hands_show(path))
            except OSError:
                op["existed"] = False
        return hands_queue(chat, op, why)
    if on_text:
        on_text(_HANDS_STATUS.get(action, "🖐"), True)
    return hands_do({"action": action, "path": path, "content": content})


def hands_call(args, on_text=None):
    try:
        return _hands_call(args, on_text)
    except ValueError as e:
        hands_log("отказ", (args or {}).get("path") or (args or {}).get("command") or "", "правило")
        return str(e)
    except Exception as e:
        hands_log("ошибка", (args or {}).get("path") or "", type(e).__name__)
        return "Не получилось: " + hands_scrub(str(e))[:300]


# ---------- разметка сценария (breakdown): метки ставит сама модель, пока читает сцены ----------
# Фоновый разбор: по одной сцене, только когда видеокарта свободна и никто не ждёт ответа. Прерывание (перезапуск,
# режим игры) не страшно — недоразмеченные сцены доделываются потом. Результат — таблица Excel, её можно поправить
# и прислать обратно: правки человека заменяют метки модели.
BD_CATS = [("props", "Реквизит"), ("costume", "Костюм"), ("makeup", "Грим"), ("vehicles", "Транспорт"), ("animals", "Животные"),
           ("extras", "Массовка"), ("stunts", "Трюки"), ("sfx", "Спецэффекты"), ("weapons", "Оружие"), ("kids", "Дети"), ("notes", "Особое")]
BD_NAME = dict(BD_CATS)
BD_BASE = list(BD_CATS)      # графы по умолчанию; профиль клиента убирает и добавляет свои (profile_apply)
BD_BASE_NAME = dict(BD_BASE)
BD_FILE = os.path.join(HERE, "breakdown.json")  # кому сообщить, когда разметка готова
BD_EVENT = threading.Event()
BD_PROMPT = ("Ты — второй режиссёр, делаешь поэпизодник (разметку сцены) для подготовки съёмок. Выпиши ТОЛЬКО то, что прямо есть в тексте "
             "сцены или без чего её точно не снять. Ничего не придумывай: нет в тексте — пустой список. item — коротко, существительным, "
             "в именительном падеже. К КАЖДОЙ метке quote — точная цитата из текста сцены, 2–8 слов, слово в слово. Не можешь процитировать — не пиши метку.\n"
             "props — игровой реквизит: то, что персонажи берут, держат, передают, показывают, чем пользуются, или что важно для сюжета "
             "(документы, деньги, фото, часы, сумка, сигареты, бутылка, телефон, рация). Если понятно, чей предмет, — пиши с владельцем: "
             "«часы Орлова», «сумка Анны». НЕ пиши в props: мебель и обстановку (стол, стул, дверь, окно, шкаф, кровать, занавески, лестница, стена) — "
             "это декорация; части тела; одежду (это costume); общие слова без конкретики («вещи», «еда», «предметы»).\n"
             "vehicles — транспорт в кадре, тоже с владельцем, если ясно: «машина Миронова», «милицейский УАЗ»; animals — животные в кадре (с хозяином, если ясно); "
             "weapons — оружие (с владельцем: «пистолет Козича»).\n"
             "extras — массовка: люди без реплик, которые ФИЗИЧЕСКИ есть в кадре (оперативники, бойцы, прохожие, сотрудники, посетители), с числом, если указано; "
             "сюда же безымянные голоса («голос по рации», «голос диспетчера»). НЕ пиши тех, о ком только говорят или вспоминают, "
             "персонажей с репликами и их голоса («голос Наташи» — это роль, не массовка).\n"
             "costume — особая одежда (форма, свадебное платье, мокрая одежда); makeup — грим (кровь, синяк, старение, рана); "
             "stunts — трюки, драки, падения; sfx — дождь, снег, дым, огонь, взрыв, выстрелы, компьютерная графика; kids — дети в кадре; "
             "notes — только особые условия съёмки, которых нет в других графах (вода, высота, пение, танец, следы и улики для крупного плана). "
             "Время суток, место и погоду из заголовка в notes НЕ пиши.")
BD_PROMPT_B = BD_PROMPT + ("\nОсобенно внимательно: предметы в руках у персонажей и их владельцы, улики и документы, "
                           "люди без реплик, которых надо снимать.")
BD_EXAMPLES = os.path.join(HERE, "bd_examples.txt")  # образцы из настоящего поэпизодника (под NDA — только на этом компьютере, в git не идёт)


def item_names(doc, limit=80):
    """предметы проекта, которые назвал или подтвердил человек («лимузин Зубра», чей — Зубр):
    модель разметки и чат получают их, чтобы тот же предмет в других сценах назывался так же — это и есть континьюити"""
    try:
        docs = project_docs(doc)
        db = _bd_db()
        seen = {}
        for d_, c_, v_, ow, st in db.execute("SELECT doc, cat, val, COALESCE(owner,''), st FROM tags WHERE st IN ('human','added') ORDER BY owner DESC"):
            if d_ in docs and c_ in BD_NAME:
                k = _item_key(c_, v_)
                if k not in seen or (ow and not seen[k][2]):
                    seen[k] = (c_, v_, ow)
        db.close()
    except Exception:
        return []
    items = sorted(seen.values(), key=lambda x: (not x[2], x[0], x[1].lower()))[:limit]
    return [f"{v} ({BD_NAME[c]}" + (f"; чей: {ow}" if ow else "") + ")" for c, v, ow in items]


def bd_prompt(base, doc=None):
    """инструкция + графы из профиля клиента + названные человеком предметы проекта + образцы разметки с площадки"""
    profile()
    bd = profile().get("breakdown") or {}
    drop = [BD_BASE_NAME[k] for k in BD_BASE_NAME if k not in BD_NAME]
    if drop:
        base += "\nГрафы " + ", ".join(drop) + " в этой разметке не ведутся — их не заполняй."
    extra = [(c.get("key"), c.get("name"), c.get("hint", "")) for c in bd.get("add") or [] if isinstance(c, dict) and c.get("key") in BD_NAME]
    if extra:
        base += "\nДополнительные графы этой студии:\n" + "\n".join(f"{k} — {n}" + (f": {h}" if h else "") for k, n, h in extra)
    names = item_names(doc) if doc else []
    if names:
        base += ("\nПредметы этого проекта, которые человек уже назвал. Если в сцене тот же предмет — называй ТОЧНО так же "
                 "(это континьюити: по названию его ищут во всех сценах); новый предмет называй по-своему:\n- " + "\n- ".join(names))
    try:
        ex = open(BD_EXAMPLES, encoding="utf-8").read().strip()
    except OSError:
        return base
    return base + "\n\nТак размечают на площадке (образцы реквизита и массовки из настоящего поэпизодника):\n" + ex[:6000]


def bd_schema():
    return {"type": "object", "properties": {k: {"type": "array", "items": {"type": "object", "properties": {
        "item": {"type": "string"}, "quote": {"type": "string"}}, "required": ["item", "quote"]}} for k, _ in BD_CATS},
        "required": [k for k, _ in BD_CATS]}


def _bd_db():
    import sqlite3
    db = sqlite3.connect(SCENES_DB, timeout=30)
    db.execute("CREATE TABLE IF NOT EXISTS scenes (doc TEXT, ord INT, n TEXT, ie TEXT, place TEXT, time TEXT, speak TEXT, seen TEXT, text TEXT)")
    db.execute("CREATE TABLE IF NOT EXISTS tags (doc TEXT, ord INT, cat TEXT, val TEXT)")
    db.execute("CREATE TABLE IF NOT EXISTS tagged (doc TEXT, ord INT, who TEXT)")  # who: model | человек
    db.execute("CREATE TABLE IF NOT EXISTS raw (doc TEXT, ord INT, pass TEXT, model TEXT, data TEXT)")  # ответы моделей до сверки
    cols = [r[1] for r in db.execute("PRAGMA table_info(tags)")]
    for c in ("st", "quote", "owner"):  # owner — чей предмет (персонаж), для континьюити; st: ok — обе модели + цитата; one — одна модель; bad — цитаты в тексте нет; human — человек
        if c not in cols:
            db.execute(f"ALTER TABLE tags ADD COLUMN {c} TEXT")
    return db


def bd_progress(doc):
    """(размечено, всего сцен)"""
    try:
        db = _bd_db()
        total = db.execute("SELECT COUNT(*) FROM scenes WHERE doc=?", (doc,)).fetchone()[0]
        done = db.execute("SELECT COUNT(DISTINCT ord) FROM tagged WHERE doc=?", (doc,)).fetchone()[0]
        db.close()
        return done, total
    except Exception:
        return 0, 0


# ---------- кино: карточка сцены, кнопки к спискам сцен, сводка разметки серии ----------
def proj_of(doc):
    """«Гроза/Серия 02.docx» → («Гроза», «серия 2»)"""
    folder = doc.split("/")[0] if "/" in doc else ""
    m = re.search(r"(?i)сери[яи]\s*0*(\d+)", os.path.basename(doc))
    return (folder or os.path.splitext(os.path.basename(doc))[0]), (f"серия {m.group(1)}" if m else os.path.splitext(os.path.basename(doc))[0])


def scene_find(n, proj=""):
    """номер сцены (+ слово из названия проекта) → [(doc, ord)]"""
    db = _bd_db()
    rows = [r for r in db.execute("SELECT doc, ord FROM scenes WHERE lower(n)=?", (n.lower().strip(" ."),)).fetchall() if kb_ok(r[0])]
    db.close()
    if proj:
        p_ = proj.lower()[:5]
        rows = [r for r in rows if p_ in r[0].lower()] or rows
    return rows


def scene_card(doc, o):
    """карточка сцены: заголовок, кто в кадре, графы разметки с цитатами; «(?)» — нашла одна модель"""
    db = _bd_db()
    r = db.execute("SELECT n, ie, place, time, speak, seen, text FROM scenes WHERE doc=? AND ord=?", (doc, o)).fetchone()
    tags = db.execute("SELECT cat, val, st, quote FROM tags WHERE doc=? AND ord=? AND (st IS NULL OR st!='bad')", (doc, o)).fetchall()
    db.close()
    if not r:
        return "Такой сцены нет."
    n, ie, place, tm, sp, seen, text = r
    pj, ser = proj_of(doc)
    dur = re.search(r"\((\d{1,2}:\d{2})\)", text[:400])
    t = [f"🎬 Сцена {n}", f"{pj}, {ser}"]
    t.append(f"Место: {ie}. {place}".strip())
    if tm:
        t.append(f"Режим: {tm.capitalize()}")
    if dur:
        t.append(f"Хронометраж: {dur.group(1)}")
    if sp:
        t.append(f"Персонажи: {sp.replace('|', ', ').title()}")
    body = re.sub(r"\s+", " ", "\n".join(text.splitlines()[1:]))[:260]
    if body:
        t.append(f"Начало: {body.rstrip(' .,;—')}…")
    by = {}
    for cat, val, st, q in tags:
        by.setdefault(cat, []).append((val, st, q))
    if not by:
        t.append("\nРазметки у этой сцены пока нет — команда «разметка».")
    for cat, name in BD_CATS:
        if cat not in by:
            continue
        t.append(f"\n{name}:")
        for val, st, q in sorted(by[cat], key=lambda x: (x[1] == "one", x[0].lower())):
            t.append(f"• {val}" + (" — проверить" if st == "one" else ""))
            if q:
                t.append(f"   «{q}»")
    t.append("\n«Проверить» — нашла одна из двух моделей. Остальное нашли обе, у каждой метки — цитата из сцены.")
    return "\n".join(t)


def scene_ref(doc, o):
    """id сцены для кнопок и панели: CITES['s'+id] = 'doc|ord'"""
    cid = hashlib.md5(f"{doc}|{o}".encode()).hexdigest()[:10]
    CITES["s" + cid] = f"{doc}|{o}"
    return cid


def _quote_span(text, quote):
    """где цитата в тексте сцены: регистр, ё/е и пробелы не важны → (начало, конец) или None"""
    words = re.findall(r"[0-9a-zа-яё]+", (quote or "").lower())
    if not words:
        return None
    pat = r"[^0-9a-zа-яё]+".join("".join("[её]" if ch in "её" else re.escape(ch) for ch in w) for w in words)
    m = re.search(pat, text, re.I)
    return (m.start(), m.end()) if m else None


SCENE_CTX_END = "Вопрос ниже — про эту сцену, если не сказано другое. Про другие сцены и проект — ищи как обычно.]\n"


def scene_context(cid, limit=3500):
    """вопрос из окна «Разбор сценария»: какая сцена открыта, её текст и метки — чтобы модель отвечала про неё.
    Права — по CUR.kbs. → строка-префикс или «»"""
    d = scene_data(cid)
    if not d:
        return ""
    tags = "; ".join(f"{t['cat_name']}: {t['val']}" + (" (проверить)" if t.get("check") else "") for t in d.get("tags", [])[:60])
    head = f"[Открыт разбор сценария: {d.get('project', '')}, {d.get('series', '')}, сцена {d.get('n', '')}"
    doc = (CITES.get("s" + cid) or "|").rsplit("|", 1)[0]
    names = item_names(doc, 40) if doc else []
    return (head + f". Текст сцены:\n{(d.get('text') or '')[:limit]}\n" + (f"Разметка сцены: {tags}\n" if tags else "")
            + (("Названия предметов проекта (используй их): " + "; ".join(names) + "\n") if names else "") + SCENE_CTX_END)


def scene_data(cid):
    """сцена для панели в приложении: шапка, текст, метки с цитатами и где они в тексте, соседние сцены.
    Права — по CUR.kbs (ставит вызывающий). → dict или None"""
    ref = CITES.get("s" + cid)
    if not ref:
        return None
    doc, o = ref.rsplit("|", 1)
    o = int(o)
    if not kb_ok(doc):
        return None
    db = _bd_db()
    r = db.execute("SELECT n, ie, place, time, speak, seen, text FROM scenes WHERE doc=? AND ord=?", (doc, o)).fetchone()
    if not r:
        db.close()
        return None
    tags = db.execute("SELECT rowid, cat, val, st, quote FROM tags WHERE doc=? AND ord=? AND (st IS NULL OR st!='bad') ORDER BY rowid",
                      (doc, o)).fetchall()
    prev = db.execute("SELECT ord FROM scenes WHERE doc=? AND ord<? ORDER BY ord DESC LIMIT 1", (doc, o)).fetchone()
    nxt = db.execute("SELECT ord FROM scenes WHERE doc=? AND ord>? ORDER BY ord LIMIT 1", (doc, o)).fetchone()
    total = db.execute("SELECT COUNT(*) FROM scenes WHERE doc=?", (doc,)).fetchone()[0]
    pos = db.execute("SELECT COUNT(*) FROM scenes WHERE doc=? AND ord<=?", (doc, o)).fetchone()[0]
    db.close()
    n, ie, place, tm, sp, seen, text = r
    pj, ser = proj_of(doc)
    dur = re.search(r"\((\d{1,2}:\d{2})\)", text[:400])
    order = {c: i for i, (c, _) in enumerate(BD_CATS)}
    out = []
    for rid, cat, val, st, q in sorted(tags, key=lambda t: (order.get(t[1], 99), t[3] == "one", t[2].lower())):
        out.append({"id": rid, "cat": cat, "cat_name": BD_NAME.get(cat, cat), "val": val, "check": st == "one",
                    "human": st in ("human", "added"), "quote": q or "", "span": _quote_span(text, q)})
    doc_cid = hashlib.md5(doc.encode()).hexdigest()[:10]
    CITES[doc_cid] = doc
    return {"id": cid, "n": n, "project": pj, "series": ser, "ie": ie, "place": place, "time": (tm or "").capitalize(),
            "dur": dur.group(1) if dur else "", "cast": [x.title() for x in sp.split("|") if x], "seen": [x.title() for x in seen.split("|") if x],
            "text": text, "tags": out, "pos": pos, "total": total, "doc": doc_cid, "doc_name": os.path.basename(doc),
            "prev": scene_ref(doc, prev[0]) if prev else None, "next": scene_ref(doc, nxt[0]) if nxt else None}


# ---------- окно сверки (приложение, work.html): проекты, сцены, метки двух моделей, правка человеком ----------
def doc_ref(doc):
    cid = hashlib.md5(doc.encode()).hexdigest()[:10]
    CITES[cid] = doc
    return cid


def _doc_of(cid):
    d = CITES.get(cid)
    if not d:  # после перезапуска бота кнопок в памяти нет — ищу заново среди сценариев
        for x in bd_docs():
            if hashlib.md5(x.encode()).hexdigest()[:10] == cid:
                CITES[cid] = d = x
                break
    return d if d and kb_ok(d) else None


def _scene_of(sid):
    ref = CITES.get("s" + sid)
    if not ref:
        db = _bd_db()
        for d, o in db.execute("SELECT doc, ord FROM scenes"):
            if hashlib.md5(f"{d}|{o}".encode()).hexdigest()[:10] == sid:
                ref = CITES["s" + sid] = f"{d}|{o}"
                break
        db.close()
    if not ref:
        return None, None
    d, o = ref.rsplit("|", 1)
    return (d, int(o)) if kb_ok(d) else (None, None)


def model_label(m):
    """«hf.co/…/Qwen3.8-27B-GSQ…:IQ3_XXS» → «Qwen3.8 27B», «gemma4:12b» → «Gemma 4 12B»"""
    m = (m or "").split("/")[-1].split(":")[0] if "/" in (m or "") else (m or "")
    g = re.match(r"(?i)gemma(\d)[:-]?(\w+)?", m)
    if g:
        return f"Gemma {g.group(1)} {(g.group(2) or '').upper()}".strip()
    q = re.match(r"(?i)(qwen[\d.]+)[-:]?(\d+b)?", m)
    if q:
        return f"{q.group(1).capitalize()} {(q.group(2) or '').upper()}".strip()
    return m[:24]



def work_projects():
    db = _bd_db()
    out = []
    for doc in bd_docs():
        total = db.execute("SELECT COUNT(*) FROM scenes WHERE doc=?", (doc,)).fetchone()[0]
        done = db.execute("SELECT COUNT(DISTINCT ord) FROM tagged WHERE doc=?", (doc,)).fetchone()[0]
        st = dict(db.execute("SELECT COALESCE(st,'ok'), COUNT(*) FROM tags WHERE doc=? GROUP BY COALESCE(st,'ok')", (doc,)).fetchall())
        disp = db.execute("SELECT COUNT(DISTINCT ord) FROM tags WHERE doc=? AND st='one'", (doc,)).fetchone()[0]
        pj, ser = proj_of(doc)
        out.append({"id": doc_ref(doc), "project": pj, "series": ser, "name": os.path.basename(doc), "scenes": total, "tagged": done,
                    "check": st.get("one", 0), "human": st.get("human", 0), "bad": st.get("bad", 0), "dispute_scenes": disp})
    db.close()
    return out


def work_scenes(doc_id, flt="all", q=""):
    """список сцен проекта: статус (спор / согласны / без разметки), сколько проверить; flt: all|check|done|untagged; q — слово"""
    doc = _doc_of(doc_id)
    if not doc:
        return None
    db = _bd_db()
    rows = db.execute("SELECT ord, n, ie, place, time, text FROM scenes WHERE doc=? ORDER BY ord", (doc,)).fetchall()
    cnt = {}
    for o, st, val in db.execute("SELECT ord, COALESCE(st,'ok'), val FROM tags WHERE doc=?", (doc,)):
        c = cnt.setdefault(o, {"one": 0, "ok": 0, "human": 0, "bad": 0, "vals": []})
        c[st] = c.get(st, 0) + 1
        c["vals"].append(val.lower())
    tagged = {o for (o,) in db.execute("SELECT DISTINCT ord FROM tagged WHERE doc=?", (doc,))}
    db.close()
    w = (q or "").lower().strip()
    stg = w[:max(4, len(w) - 1)] if w else ""
    out = []
    for o, n, ie, pl, tm, tx in rows:
        c = cnt.get(o, {})
        status = "check" if c.get("one") else ("done" if o in tagged or c else "untagged")
        if flt in ("check", "done", "untagged") and status != flt:
            continue
        hit = ""
        if stg:
            if any(stg in v for v in c.get("vals", [])):
                hit = "tag"
            elif stg in tx.lower():
                hit = "text"
            else:
                continue
        out.append({"id": scene_ref(doc, o), "n": n, "ie": ie, "place": pl.capitalize(), "time": (tm or "").lower(), "status": status,
                    "check": c.get("one", 0), "hit": hit})
    return out


def work_scene(sid):
    """сцена для окна сверки: всё из scene_data + отброшенные метки + кто из моделей что нашёл"""
    doc, o = _scene_of(sid)
    if not doc:
        return None
    d = scene_data(sid)
    if not d:
        return None
    db = _bd_db()
    bad = db.execute("SELECT rowid, cat, val, quote FROM tags WHERE doc=? AND ord=? AND st='bad'", (doc, o)).fetchall()
    raw = {ps: (model, json.loads(data or "[]")) for ps, model, data in
           db.execute("SELECT pass, model, data FROM raw WHERE doc=? AND ord=?", (doc, o))}
    sts = dict(db.execute("SELECT rowid, COALESCE(st,'ok') FROM tags WHERE doc=? AND ord=?", (doc, o)).fetchall())
    db.close()
    for rid, cat, val, q in bad:
        d["tags"].append({"id": rid, "cat": cat, "cat_name": BD_NAME.get(cat, cat), "val": val, "check": False, "human": False,
                          "bad": True, "quote": q or "", "span": _quote_span(d["text"], q)})

    def found(t, ps):
        if ps not in raw:
            return None
        for x in raw[ps][1]:
            if x.get("cat") != t["cat"]:
                continue
            qx, qt = _bd_norm(x.get("quote", "")), _bd_norm(t["quote"])
            if _bd_stems(x.get("item", "")) & _bd_stems(t["val"]) or (qx and qt and (qx in qt or qt in qx)):
                return True
        return False
    for t in d["tags"]:
        t["st"] = sts.get(t["id"], "ok")
        t["by_human"] = t["st"] == "added"  # добавил человек выделением — модели тут ни при чём
        t["a"], t["b"] = (None, None) if t["by_human"] else (found(t, "A"), found(t, "B"))
    db = _bd_db()
    owners = dict(db.execute("SELECT rowid, COALESCE(owner,'') FROM tags WHERE doc=? AND ord=?", (doc, o)).fetchall())
    docs = project_docs(doc)
    cnt = {}
    mine = {(t["cat"], t["val"]) for t in d["tags"]}
    cats = sorted({c for c, _ in mine}) or [""]
    for d_, o_, c_, v_ in db.execute(f"SELECT DISTINCT doc, ord, cat, val FROM tags WHERE COALESCE(st,'ok')!='bad' AND doc IN ({','.join('?' * len(docs))}) "
                                     f"AND cat IN ({','.join('?' * len(cats))})", (*docs, *cats)):
        cnt.setdefault(_item_key(c_, v_), set()).add((d_, o_))
    db.close()
    for t in d["tags"]:
        t["owner"] = owners.get(t["id"], "")
        t["scenes"] = len(cnt.get(_item_key(t["cat"], t["val"]), ()))
    d["models"] = {ps: model_label(raw[ps][0]) for ps in raw}
    d["cats"] = [{"key": k, "name": n} for k, n in BD_CATS]
    d["doc_id"] = doc_ref(doc)
    return d


def project_docs(doc):
    """все серии того же проекта (папки) — континьюити идёт через серии"""
    pj = proj_of(doc)[0]
    return [d for d in bd_docs() if proj_of(d)[0] == pj]


def _item_key(cat, val):
    return cat + "|" + _bd_norm(val)


def work_tag(sid, tag_id, action, cat=None, val=None, owner=None, everywhere=False):
    """ok — верно (подтвердил человек), bad — неверно, restore — вернуть отброшенную, delete — удалить совсем,
    edit — новое название / графа / чей (everywhere — то же название во всех сценах проекта). → True/False/(False, причина)"""
    doc, o = _scene_of(sid)
    if not doc or action not in ("ok", "bad", "restore", "delete", "edit"):
        return False
    db = _bd_db()
    if action == "delete":
        cur = db.execute("DELETE FROM tags WHERE rowid=? AND doc=? AND ord=?", (int(tag_id), doc, o))
    elif action == "edit":
        row = db.execute("SELECT cat, val, COALESCE(st,'ok') FROM tags WHERE rowid=? AND doc=? AND ord=?", (int(tag_id), doc, o)).fetchone()
        cat = cat if cat in BD_NAME else None
        val = re.sub(r"\s+", " ", str(val or "")).strip()[:80]
        owner = re.sub(r"\s+", " ", str(owner or "")).strip()[:40]
        if not row or not cat or not val:
            db.close()
            return False
        ids = [int(tag_id)]
        if everywhere:  # «лимузин Зубра» во всех сценах, где стояло то же название
            docs = project_docs(doc)
            k = _item_key(row[0], row[1])
            ids = [rid for rid, d_, c_, v_ in db.execute("SELECT rowid, doc, cat, val FROM tags WHERE COALESCE(st,'ok')!='bad'")
                   if d_ in docs and _item_key(c_, v_) == k] or ids
        n = 0
        for rid in ids:
            n += db.execute("UPDATE tags SET cat=?, val=?, owner=?, st=CASE WHEN st='added' THEN 'added' ELSE 'human' END WHERE rowid=?",
                            (cat, val, owner, rid)).rowcount
        db.commit()
        db.close()
        log("сверка: правка метки", tag_id, "→", cat, val, owner, f"({n} шт)", os.path.basename(lname(doc)), o)
        return n > 0
    else:
        cur = db.execute("UPDATE tags SET st=? WHERE rowid=? AND doc=? AND ord=?", ("bad" if action == "bad" else "human", int(tag_id), doc, o))
    db.commit()
    db.close()
    log("сверка:", action, "метка", tag_id, os.path.basename(lname(doc)), o)
    return cur.rowcount == 1


def work_track(sid, tag_id):
    """континьюити предмета: все сцены проекта (все серии) с тем же предметом, по порядку, с цитатой. → dict или None"""
    doc, o = _scene_of(sid)
    if not doc:
        return None
    db = _bd_db()
    row = db.execute("SELECT cat, val, owner FROM tags WHERE rowid=? AND doc=? AND ord=?", (int(tag_id), doc, o)).fetchone()
    if not row:
        db.close()
        return None
    cat, val, owner = row
    k, docs = _item_key(cat, val), project_docs(doc)
    seen = {}
    for rid, d_, o_, c_, v_, st, q, ow in db.execute("SELECT rowid, doc, ord, cat, val, COALESCE(st,'ok'), quote, owner FROM tags "
                                                     "WHERE COALESCE(st,'ok')!='bad'"):
        if d_ in docs and _item_key(c_, v_) == k and (d_, o_) not in seen:
            seen[(d_, o_)] = (rid, st, q or "", ow or "")
            owner = owner or ow
    out = []
    for (d_, o_), (rid, st, q, ow) in sorted(seen.items(), key=lambda x: (docs.index(x[0][0]), x[0][1])):
        r = db.execute("SELECT n, ie, place, time FROM scenes WHERE doc=? AND ord=?", (d_, o_)).fetchone() or ("", "", "", "")
        out.append({"id": scene_ref(d_, o_), "tag": rid, "n": r[0], "series": proj_of(d_)[1], "place": f"{r[1]}. {r[2]}".strip(". "),
                    "time": (r[3] or "").capitalize(), "quote": q, "check": st == "one", "cur": d_ == doc and o_ == o})
    db.close()
    return {"cat": cat, "cat_name": BD_NAME.get(cat, cat), "val": val, "owner": owner or "", "project": proj_of(doc)[0], "scenes": out}


def work_tag_add(sid, cat, val, quote, owner=""):
    """человек добавил метку, выделив текст сцены. → (True, id) или (False, причина)"""
    doc, o = _scene_of(sid)
    if not doc:
        return False, "сцена не найдена"
    if cat not in BD_NAME:
        return False, "нет такой графы"
    val = re.sub(r"\s+", " ", str(val or "")).strip()[:80]
    quote = re.sub(r"\s+", " ", str(quote or "")).strip()[:200]
    if not val:
        return False, "пустое название"
    db = _bd_db()
    r = db.execute("SELECT text FROM scenes WHERE doc=? AND ord=?", (doc, o)).fetchone()
    if not r or (quote and not _quote_span(r[0], quote)):
        db.close()
        return False, "этой цитаты нет в тексте сцены"
    cur = db.execute("INSERT INTO tags (doc, ord, cat, val, st, quote, owner) VALUES (?,?,?,?,?,?,?)",
                     (doc, o, cat, val, "added", quote, re.sub(r"\s+", " ", str(owner or "")).strip()[:40]))
    if not db.execute("SELECT 1 FROM tagged WHERE doc=? AND ord=?", (doc, o)).fetchone():
        db.execute("INSERT INTO tagged VALUES (?,?,?)", (doc, o, "человек"))
    db.commit()
    db.close()
    log("сверка: человек добавил метку", cat, val, os.path.basename(lname(doc)), o)
    return True, cur.lastrowid


def work_bulk(doc_id, action, cat=""):
    """accept_agreed — все метки, где модели совпали, подтвердить; reject_check — все «проверить» в графе отбросить; accept_check — принять"""
    doc = _doc_of(doc_id)
    if not doc:
        return None
    db = _bd_db()
    if action == "accept_agreed":
        cur = db.execute("UPDATE tags SET st='human' WHERE doc=? AND (st IS NULL OR st='ok')" + (" AND cat=?" if cat else ""), (doc, cat) if cat else (doc,))
    elif action in ("reject_check", "accept_check"):
        cur = db.execute(f"UPDATE tags SET st='{'bad' if action == 'reject_check' else 'human'}' WHERE doc=? AND st='one'"
                         + (" AND cat=?" if cat else ""), (doc, cat) if cat else (doc,))
    else:
        db.close()
        return None
    db.commit()
    db.close()
    log("сверка: массово", action, cat or "все графы", cur.rowcount, os.path.basename(lname(doc)))
    return cur.rowcount


def work_queue(doc_id):
    """очередь проверки: все метки «проверить» по порядку сцен → [{scene, tag}]"""
    doc = _doc_of(doc_id)
    if not doc:
        return None
    db = _bd_db()
    rows = db.execute("SELECT ord, rowid FROM tags WHERE doc=? AND st='one' ORDER BY ord, rowid", (doc,)).fetchall()
    db.close()
    return [{"scene": scene_ref(doc, o), "tag": rid} for o, rid in rows]


def work_items(doc_id, kind="cat", cat="props"):
    """вид «по предметам»: kind=cat — позиции графы → сцены с цитатами; kind=people — персонажи → сцены. doc_id='' — все проекты"""
    docs = [_doc_of(doc_id)] if doc_id else bd_docs()
    docs = [d for d in docs if d]
    db = _bd_db()
    items = {}
    for doc in docs:
        nums = dict(db.execute("SELECT ord, n FROM scenes WHERE doc=?", (doc,)).fetchall())
        if kind == "people":
            for o, sp, seen in db.execute("SELECT ord, speak, seen FROM scenes WHERE doc=? ORDER BY ord", (doc,)):
                for who, how in [(x, "говорит") for x in sp.split("|") if x] + [(x, "упоминается") for x in seen.split("|") if x]:
                    it = items.setdefault(who.lower(), {"name": who.title(), "scenes": []})
                    it["scenes"].append({"id": scene_ref(doc, o), "n": nums.get(o, ""), "note": how, "check": False})
        else:
            for rid, o, val, st, q, ow in db.execute("SELECT rowid, ord, val, COALESCE(st,'ok'), quote, COALESCE(owner,'') FROM tags "
                                                     "WHERE doc=? AND cat=? AND COALESCE(st,'ok')!='bad' ORDER BY ord", (doc, cat)):
                it = items.setdefault(_item_key(cat, val), {"name": val, "owner": "", "scenes": []})
                it["owner"] = it["owner"] or ow
                it["scenes"].append({"id": scene_ref(doc, o), "tag": rid, "n": nums.get(o, ""), "note": q or "", "check": st == "one"})
    db.close()
    return sorted(items.values(), key=lambda x: (-len(x["scenes"]), x["name"].lower()))


DAY_RX = re.compile(r"(?i)\b(день|ночь|вечер|утро|рассвет|закат|сумерки|режим)\s*(\d{1,3})\b")


def work_overview(doc_id):
    """разбор проекта целиком (все серии папки), как в образце: персонажи, предметы по графам (сквозные — отдельно),
    локации, съёмочные дни сценария, карта связей (кто с кем в одних сценах). Всё — из сцен и разметки, без модели."""
    doc = _doc_of(doc_id)
    if not doc:
        return None
    docs = project_docs(doc)
    db = _bd_db()
    scenes, chars, places, days = [], {}, {}, {}
    pair = {}
    for d in docs:
        for o, n, ie, place, tm, sp, seen, text in db.execute("SELECT ord, n, ie, place, time, speak, seen, text FROM scenes WHERE doc=? ORDER BY ord", (d,)):
            sid = scene_ref(d, o)
            sc = {"id": sid, "n": n, "series": proj_of(d)[1], "head": f"{ie}. {place}".strip(". "), "time": (tm or "").capitalize()}
            scenes.append(sc)
            who = [(x, True) for x in (sp or "").split("|") if x] + [(x, False) for x in (seen or "").split("|") if x]
            names = []
            for w, speaks in who:
                k = w.lower()
                c = chars.setdefault(k, {"name": w.title(), "speak": 0, "seen": 0, "scenes": []})
                if any(x["id"] == sid for x in c["scenes"]):
                    continue
                c["speak" if speaks else "seen"] += 1
                c["scenes"].append({"id": sid, "n": n, "how": "говорит" if speaks else "упоминается"})
                names.append(k)
            for i in range(len(names)):
                for j in range(i + 1, len(names)):
                    a, b = sorted((names[i], names[j]))
                    pair[(a, b)] = pair.get((a, b), 0) + 1
            pk = re.sub(r"\s+", " ", (place or "?").strip()).lower()
            p = places.setdefault(pk, {"name": (place or "?").strip(), "ie": set(), "times": {}, "scenes": []})
            if ie:
                p["ie"].add(ie.upper())
            t0 = re.sub(r"\s*\d+.*$", "", (tm or "").strip()).lower() or "?"
            p["times"][t0] = p["times"].get(t0, 0) + 1
            p["scenes"].append({"id": sid, "n": n, "time": sc["time"]})
            m = DAY_RX.search(tm or "") or DAY_RX.search((text or "").split("\n", 1)[0])
            dk = int(m.group(2)) if m else None
            days.setdefault(dk, []).append({"id": sid, "n": n, "head": sc["head"], "time": sc["time"]})
    # предметы по графам: сквозные (в 2+ сценах) и одиночные; чей; цитаты по порядку — это и есть континьюити
    items = {}
    order = {s["id"]: i for i, s in enumerate(scenes)}
    for d in docs:
        nums = dict(db.execute("SELECT ord, n FROM scenes WHERE doc=?", (d,)).fetchall())
        for rid, o, cat, val, st, q, ow in db.execute("SELECT rowid, ord, cat, val, COALESCE(st,'ok'), quote, COALESCE(owner,'') FROM tags "
                                                      "WHERE doc=? AND COALESCE(st,'ok')!='bad'", (d,)):
            if cat not in BD_NAME:
                continue
            it = items.setdefault(_item_key(cat, val), {"cat": cat, "name": val, "owner": "", "scenes": []})
            it["owner"] = it["owner"] or ow
            sid = scene_ref(d, o)
            if not any(x["id"] == sid for x in it["scenes"]):
                it["scenes"].append({"id": sid, "tag": rid, "n": nums.get(o, ""), "quote": q or "", "check": st == "one"})
    db.close()
    for it in items.values():
        it["scenes"].sort(key=lambda x: order.get(x["id"], 0))
    cats = []
    for k, nm in BD_CATS:
        its = sorted((v for v in items.values() if v["cat"] == k), key=lambda x: (-len(x["scenes"]), x["name"].lower()))
        if its:
            cats.append({"key": k, "name": nm, "items": its})
    for c in chars.values():
        c["owns"] = sorted({it["name"] for it in items.values() if it["owner"] and it["owner"].lower() == c["name"].lower()})
    ch = sorted(chars.values(), key=lambda c: (-(c["speak"] * 2 + c["seen"]), c["name"]))
    top = {c["name"].lower() for c in ch[:40]}
    edges = [{"a": a, "b": b, "w": w} for (a, b), w in pair.items() if a in top and b in top]
    return {"project": proj_of(doc)[0], "series": [proj_of(d)[1] for d in docs], "scenes": len(scenes), "chars": ch,
            "cats": cats, "places": sorted(({**p, "ie": "/".join(sorted(p["ie"]))} for p in places.values()), key=lambda p: -len(p["scenes"])),
            "days": [{"day": k, "scenes": v} for k, v in sorted(days.items(), key=lambda x: (x[0] is None, x[0] or 0))],
            "graph": {"nodes": [{"id": c["name"].lower(), "name": c["name"], "n": len(c["scenes"])} for c in ch[:40]], "edges": edges}}


def work_export(doc_id, cat, fmt):
    """лист цеху: только одна графа по сценам. → (bytes, имя файла) или None"""
    docs = [_doc_of(doc_id)] if doc_id else bd_docs()
    docs = [d for d in docs if d]
    if not docs or cat not in BD_NAME:
        return None
    rows = []
    for r in scene_select({}):
        if r["doc"] in docs and r["tags"].get(cat):
            rows.append({**r, "tags": {cat: r["tags"][cat]}})
    if not rows:
        return None
    pj, ser = proj_of(docs[0]) if len(docs) == 1 else ("Все проекты", "")
    title = f"{BD_NAME[cat]} — {pj}" + (f", {ser}" if ser else "")
    nm = re.sub(r"[\\/:*?\"<>|]+", " ", title).strip()[:80]
    if fmt == "pdf":
        data = export_pdf(title, rows)
        return (data, nm + ".pdf") if data else None
    if fmt == "csv":
        return export_csv(title, rows), nm + ".csv"
    return export_xlsx(title, rows), nm + ".xlsx"


def scene_tag_verdict(cid, tag_id, ok):
    """человек проверил метку: верно — она становится подтверждённой, неверно — уходит в «Отброшено». → True/False"""
    ref = CITES.get("s" + cid)
    if not ref:
        return False
    doc, o = ref.rsplit("|", 1)
    if not kb_ok(doc):
        return False
    db = _bd_db()
    cur = db.execute("UPDATE tags SET st=? WHERE rowid=? AND doc=? AND ord=?", ("human" if ok else "bad", int(tag_id), doc, int(o)))
    db.commit()
    db.close()
    log("разметка: человек", "подтвердил" if ok else "отбросил", "метку", tag_id, "в", os.path.basename(lname(doc)), o)
    return cur.rowcount == 1


def scene_kb(nums_docs):
    """кнопки «Сцена 2-14» под списком сцен → карточка"""
    rows, row = [], []
    for doc, o, n in nums_docs[:12]:
        cid = scene_ref(doc, o)
        row.append((f"Сцена {n}", "scn:" + cid))
        if len(row) == 3:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    return rows


def scenes_in_answer(answer, srcs=None, hint=""):
    """номера сцен, которые есть в ответе и в таблице сцен → [(doc, ord, n)] (только если номер однозначен или из тех же документов)"""
    nums = list(dict.fromkeys(re.findall(r"(?<![\d-])(\d{1,2}-\d{1,3}(?:-\d{1,2})?[а-яa-z]?)(?![\d-])", answer)))
    if not nums:
        return []
    db = _bd_db()
    out = []
    for n in nums[:20]:
        rows = [r for r in db.execute("SELECT doc, ord FROM scenes WHERE lower(n)=?", (n.lower(),)).fetchall() if kb_ok(r[0])]
        if srcs:
            rows = [r for r in rows if r[0] in srcs] or rows
        if hint and len({r[0].split("/")[0] for r in rows}) > 1:  # «в каких сценах Грозы…» — сценарий назван в вопросе или ответе
            h_ = hint.lower()
            rows = [r for r in rows if any(w[:5] in h_ for w in re.findall(r"[а-яёa-z]{4,}", r[0].split("/")[0].lower()))] or rows
        if len({r[0].split("/")[0] for r in rows}) == 1 and rows:  # в двух сценариях одинаковый номер — не гадаем
            out.append((rows[0][0], rows[0][1], n))
    db.close()
    return out


def series_summary(doc):
    """сводка разметки серии: по каждой графе — что и в каких сценах (поэпизодник в приложении)"""
    db = _bd_db()
    rows = db.execute("SELECT s.n, t.cat, t.val, t.st FROM tags t JOIN scenes s ON s.doc=t.doc AND s.ord=t.ord "
                      "WHERE t.doc=? AND (t.st IS NULL OR t.st!='bad') ORDER BY s.ord", (doc,)).fetchall()
    total = db.execute("SELECT COUNT(*) FROM scenes WHERE doc=?", (doc,)).fetchone()[0]
    db.close()
    pj, ser = proj_of(doc)
    done, _ = bd_progress(doc)
    t = [f"🗂 Разметка: {ser}", f"{pj} · сцен {total}, размечено {done}"]
    if not rows:
        t.append("\nРазметки ещё нет — команда «разметка».")
        return "\n".join(t)
    for cat, name in BD_CATS:
        items = {}
        for n, c, v, st in rows:
            if c == cat:
                k = v.lower().strip()
                it = items.setdefault(k, [v, [], True])
                it[1].append(n)
                it[2] = it[2] and st == "one"
        if not items:
            continue
        t.append(f"\n{name}:")
        for v, ns, weak in sorted(items.values(), key=lambda x: (-len(x[1]), x[0].lower()))[:60]:
            t.append(f"• {v}{' (?)' if weak else ''} — {', '.join(dict.fromkeys(ns))}")
    t.append("\n(?) — «проверить»: нашла одна модель. Полная таблица — Excel по слову «разметка».")
    return "\n".join(t)


def bd_docs():
    try:
        db = _bd_db()
        docs = [r[0] for r in db.execute("SELECT DISTINCT doc FROM scenes ORDER BY doc") if kb_ok(r[0])]
        db.close()
        return docs
    except Exception:
        return []


def _bd_notify_load():
    try:
        return json.load(open(BD_FILE, encoding="utf-8"))
    except Exception:
        return {}


def bd_eta(nscenes):
    """сколько займёт разметка: две модели читают каждую сцену (27B — ~1 мин, вторая — секунды)"""
    m = nscenes * 0.9  # «сериал А»: 880 сцен — 13 ч
    return f"{m / 60:.0f} ч" if m >= 90 else f"{max(1, round(m))} мин"


def bd_stop():
    """остановить разметку: очередь очистить (уже размеченное остаётся, продолжить — снова «разметка»)"""
    d = _bd_notify_load()
    keep = {k: v for k, v in d.items() if not kb_ok(k)}  # гость-песочница останавливает только свои сценарии
    try:
        json.dump(keep, open(BD_FILE, "w", encoding="utf-8"), ensure_ascii=False)
    except Exception:
        pass
    return [k for k in d if kb_ok(k)]


def bd_kick(doc=None, chat=None):
    """Разбудить фоновую разметку; chat — кому прислать таблицу, когда закончу"""
    if not module_on("scenes"):
        return
    if doc and chat is not None:
        d = _bd_notify_load()
        d[doc] = chat
        try:
            json.dump(d, open(BD_FILE, "w", encoding="utf-8"), ensure_ascii=False)
        except Exception as e:
            log("разметка: не записал, кому сообщить", e)
    BD_EVENT.set()


def _bd_norm(t):
    return re.sub(r"\s+", " ", re.sub(r"[^0-9a-zа-я]+", " ", (t or "").lower().replace("ё", "е"))).strip()


def _bd_stems(t):
    return {w[:5] for w in _bd_norm(t).split() if len(w) >= 3}


def bd_quote_ok(quote, body_norm):
    """Механическая сверка: цитата модели действительно есть в тексте сцены (допускаю другие окончания)"""
    q = _bd_norm(quote)
    if len(q) < 3:
        return False
    if q in body_norm:
        return True
    words = [w for w in q.split() if len(w) >= 3]
    if not words:
        return False
    hit = sum(1 for w in words if w[:max(3, min(5, len(w) - 1))] in body_norm)
    return hit / len(words) >= 0.75


QWEN4_ID = "qwen4"  # имя «модели» разметки, когда читает Qwen4 в llama-server (не Ollama)
BD_ON_QWEN4 = ENV.get("BD_ON_QWEN4", "1") != "0"  # BD_ON_QWEN4=0 — разметка как раньше, на моделях Ollama


def bd_qwen4():
    """Разметка идёт на Qwen4 в llama-server: движок llamacpp, не выключено BD_ON_QWEN4=0, не игра, и сервер отвечает
    либо его можно поднять (llama.cpp и модель стоят, недавно не падал). Иначе — откат на Ollama, как было"""
    if LLM_ENGINE != "llamacpp" or not BD_ON_QWEN4 or STATE.get("game"):
        return False
    if llama_ok():
        return True
    return time.time() - LLAMA["fail"] > 120 and deep_qwen4()


def bd_ollama_model():
    """прежний выбор первого чтения на Ollama: BD_MODEL из .env → «глубокая» (27B) → обычная"""
    have = installed()
    for m in (ENV.get("BD_MODEL", ""), DEEP_MODEL):
        if m and m in have:
            return m
    return cur_model()


def bd_model():
    """Первое чтение — Qwen4 через llama-server (QWEN4_ID); нет сервера — как раньше: BD_MODEL из .env → «глубокая» (27B) → обычная"""
    return QWEN4_ID if bd_qwen4() else bd_ollama_model()


def bd_gemma():
    """Gemma 4 12B (первая из OLLAMA_MODEL, что стоит): вторая, независимая читающая модель при Qwen4 в первой"""
    have = installed()
    for m in MODELS:
        if m in have or m + ":latest" in have:
            return m
    return cur_model()


def bd_model2():
    """Второе, независимое чтение — другая модель (у разных моделей разные ошибки). None — второй нет.
    При Qwen4 в первом чтении — Gemma (или BD_MODEL2 из .env, если задана и стоит); иначе — как раньше"""
    m = ENV.get("BD_MODEL2", "")
    if bd_qwen4():
        return m if m and m in installed() else bd_gemma()
    m = m if m and m in installed() else cur_model()
    return m if m != bd_model() else None


def bd_compare():
    """Модели-кандидаты на роль второй (BD_COMPARE в .env, через запятую): читают сцены «для сравнения», в итог не идут —
    их ответы лежат в таблице raw (pass C0, C1…), чтобы сравнить с текущей второй моделью на настоящем сценарии"""
    have = installed()
    return [m.strip() for m in ENV.get("BD_COMPARE", "").split(",") if m.strip() and (m.strip() in have or m.strip() + ":latest" in have)]


MODELS_IMPORT = os.path.join(HERE if ENV.get("STUDIO") == "1" else os.path.dirname(HERE), "models_import")  # C:\AI\models_import — GGUF, принесённые руками


def ollama_import(name, path):
    """Положить GGUF-файл в Ollama под именем name — когда скачать через Ollama нельзя (блокировки, нет интернета)"""
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(8 << 20), b""):
            h.update(chunk)
    dig = "sha256:" + h.hexdigest()
    try:
        LOCAL.open(urllib.request.Request(f"{OLLAMA}/api/blobs/{dig}", method="HEAD"), timeout=30)
    except urllib.error.HTTPError:  # такого файла в Ollama ещё нет — загрузить
        with open(path, "rb") as f:
            req = urllib.request.Request(f"{OLLAMA}/api/blobs/{dig}", data=f, method="POST",
                                         headers={"Content-Length": str(os.path.getsize(path)), "Content-Type": "application/octet-stream"})
            LOCAL.open(req, timeout=3600).read()
    r = http_json(LOCAL, f"{OLLAMA}/api/create", {"model": name, "files": {os.path.basename(path): dig}, "stream": False}, timeout=3600)
    _tags["t"] = 0
    return r.get("status", "")


RESTORE = {"busy": False, "tried": {}}


def catalog_gguf(tag):
    """запасной путь модели из каталога установщика: GGUF на Hugging Face (если реестр Ollama недоступен)"""
    for p in (os.path.join(HERE, "catalog.json"), os.path.join(HERE, "studio", "catalog.json")):
        try:
            for m in json.load(open(p, encoding="utf-8"))["models"]:
                if m.get("ollama") == tag and m.get("gguf"):
                    return m["gguf"]
        except Exception:
            continue
    return None


def fetch_big(url, dst, sha256=None, tries=30):
    """большой файл с докачкой: связь рвётся — продолжаю с того же места (Range), пока не скачаю целиком,
    в конце сверяю sha256. Обрыв без ошибки (сервер закрыл поток) тоже ловлю: размер сверяю с Content-Range/Length.
    → True, или исключение"""
    import hashlib as _h
    part = dst + ".part"
    total = None
    for attempt in range(tries):
        have = os.path.getsize(part) if os.path.exists(part) else 0
        if total and have >= total:
            break
        req = urllib.request.Request(url, headers={"User-Agent": "tiberius", **({"Range": f"bytes={have}-"} if have else {})})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                if r.status == 206:
                    m = re.search(r"/(\d+)$", r.headers.get("Content-Range", ""))
                    total = int(m.group(1)) if m else total
                else:
                    have = 0
                    total = int(r.headers.get("Content-Length") or 0) or total
                with open(part, "ab" if have else "wb") as f:
                    for chunk in iter(lambda: r.read(1 << 20), b""):
                        f.write(chunk)
        except urllib.error.HTTPError as e:
            if e.code == 416 and total is None:  # уже всё скачано в прошлый раз
                break
            if e.code in (403, 404):
                raise
            log("докачка:", url.split("/")[2], "ошибка", e, "— продолжу")
        except Exception as e:
            log("докачка:", url.split("/")[2], "обрыв", e, "— продолжу")
        time.sleep(min(60, 3 * (attempt + 1)))
        if total and os.path.exists(part) and os.path.getsize(part) >= total:
            break
    if not os.path.exists(part) or (total and os.path.getsize(part) < total):
        raise RuntimeError(f"не докачал: {os.path.getsize(part) if os.path.exists(part) else 0} из {total} байт")
    if sha256:
        h = _h.sha256()
        with open(part, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 22), b""):
                h.update(chunk)
        if h.hexdigest() != sha256:
            os.remove(part)
            raise RuntimeError("файл повреждён (sha256 не сходится) — удалил, скачаю заново в следующий раз")
    os.replace(part, dst)
    return True


def model_restore(tags):
    """пропала модель (удалили, сломался диск Ollama) — вернуть сама, в фоне: ollama pull, не вышло — GGUF с Hugging Face/зеркала и импорт.
    Одну модель пробуем не чаще раза в 6 часов"""
    if RESTORE["busy"]:
        return
    tags = [t for t in tags if time.time() - RESTORE["tried"].get(t, 0) > 6 * 3600]
    if not tags:
        return

    def go():
        RESTORE["busy"] = True
        try:
            for tag in tags:
                RESTORE["tried"][tag] = time.time()
                log("модели: возвращаю пропавшую", tag)
                try:
                    http_json(LOCAL, f"{OLLAMA}/api/pull", {"model": tag, "stream": False}, timeout=4 * 3600)
                    log("модели: вернул", tag, "из реестра Ollama")
                    continue
                except Exception as e:
                    log("модели: реестр Ollama не отдал", tag, "—", e)
                g = catalog_gguf(tag)
                if not g:
                    continue
                dst = os.path.join(MODELS_IMPORT, g["url"].rsplit("/", 1)[-1])
                os.makedirs(MODELS_IMPORT, exist_ok=True)
                for host in ("https://huggingface.co", "https://hf-mirror.com"):
                    url = g["url"].replace("https://huggingface.co", host, 1)
                    try:
                        if not os.path.exists(dst):
                            fetch_big(url, dst, g.get("sha256"))
                        log("модели: импортирую", tag, ollama_import(tag, dst))
                        os.remove(dst)
                        break
                    except Exception as e:
                        log("модели:", host, "не отдал", tag, "—", e)
                _tags["t"] = 0
        finally:
            RESTORE["busy"] = False
    threading.Thread(target=go, daemon=True, name="model-restore").start()


def disk_tidy():
    """мало места — убрать то, что точно не нужно: недокачки и копии моделей, уже лежащие в Ollama, временные файлы установщика"""
    freed = 0
    for d in (MODELS_IMPORT, os.path.join(HERE, "_downloads")):
        if not os.path.isdir(d):
            continue
        for f in os.listdir(d):
            p = os.path.join(d, f)
            if os.path.isfile(p) and (f.endswith(".part") or d.endswith("_downloads")):
                try:
                    freed += os.path.getsize(p)
                    os.remove(p)
                except OSError:
                    pass
    return freed / 1e9


def ensure_models():
    """Скачать модели разметки из .env (BD_MODEL, BD_MODEL2, BD_COMPARE), если их ещё нет — в фоне, один раз за запуск.
    MODEL_FILES=имя=файл.gguf;… — взять модель из папки models_import вместо скачивания."""
    files = dict(x.split("=", 1) for x in ENV.get("MODEL_FILES", "").split(";") if "=" in x)
    want = [ENV.get("BD_MODEL", ""), ENV.get("BD_MODEL2", "")] + ENV.get("BD_COMPARE", "").split(",")
    for m in [x.strip() for x in want if x.strip()]:
        if m in installed() or m + ":latest" in installed():
            continue
        if m in files:
            path = files[m] if os.path.isabs(files[m]) else os.path.join(MODELS_IMPORT, files[m])
            if not os.path.exists(path):
                log("модели: нет файла", path)
                continue
            log("модели: импортирую", m, "из", path)
            try:
                log("модели: готово", m, ollama_import(m, path))
                BD_EVENT.set()
            except Exception as e:
                log("модели: импорт не вышел", m, e)
            continue
        for attempt in range(3):  # обрыв на середине — Ollama продолжит с того же места
            log("модели: качаю", m, f"(попытка {attempt + 1})" if attempt else "")
            try:
                r = http_json(LOCAL, f"{OLLAMA}/api/pull", {"model": m, "stream": False}, timeout=6 * 3600)
                log("модели: скачал", m, r.get("status", ""))
                _tags["t"] = 0  # обновить список установленных
                BD_EVENT.set()
                break
            except urllib.error.HTTPError as e:
                try:
                    why = e.read().decode("utf-8", "replace")[:300]
                except Exception:
                    why = ""
                log("модели: не скачал", m, e, why)
            except Exception as e:
                log("модели: не скачал", m, e)
            time.sleep(60)


def json_from(text):
    """первый {...} из текста модели (размышление или ответ с обёрткой) → строка JSON или ''"""
    text = text or ""
    a, b = text.find("{"), text.rfind("}")
    return text[a:b + 1] if 0 <= a < b else ""


def bd_ask(msgs, model):
    """ответ модели разметки (строка JSON). Qwen4 (QWEN4_ID): без размышления; пустой content (размышление съело max_tokens
    или сервер его всё же включил) — JSON из reasoning_content, иначе ещё одна попытка с вдвое большим окном; сервер лёг —
    откат на модель Ollama. Остальное — Ollama, как раньше"""
    if model == QWEN4_ID:
        try:
            if not llama_ok() and not llama_start():
                raise RuntimeError("llama-server не поднялся")
            for k in (1, 2):
                msg = llama_chat(msgs, think=False, temperature=0.1, num_predict=900 * k, fmt=bd_schema())
                raw = (msg.get("content") or "").strip() or json_from(msg.get("thinking"))
                if raw:
                    return raw
                log("разметка: Qwen4 вернул пустой ответ", "— ещё раз с большим окном" if k == 1 else "— отдаю пустое чтение")
            return "{}"
        except Exception as e:
            log("разметка: Qwen4 не ответил —", repr(e)[:200], "— читает модель Ollama")
            model = bd_ollama_model()
    msg = ollama_chat(msgs, temperature=0.1, num_predict=900, fmt=bd_schema(), model=model, keep_alive="5m", ollama_only=True)  # Gemma = основная модель Ollama, но читает она сама, а не Qwen4 через llama_route
    return msg.get("content") or "{}"


def bd_tag_scene(text, model=None, prompt=BD_PROMPT):
    """Одна сцена → [{cat, item, quote}] ответ модели как есть (сверка — в bd_merge)"""
    raw = bd_ask([{"role": "system", "content": prompt}, {"role": "user", "content": "Сцена:\n" + text[:5000]}], model)
    try:
        data = json.loads(raw[raw.find("{"):raw.rfind("}") + 1])
    except Exception:
        data = {}
    out = []
    for k, _ in BD_CATS:
        vals = data.get(k) or []
        for v in (vals if isinstance(vals, list) else [vals]):
            item, quote = (v.get("item", ""), v.get("quote", "")) if isinstance(v, dict) else (str(v), "")
            item = re.sub(r"\s+", " ", str(item)).strip(" .,;—-")[:80]
            if item and item.lower() not in ("нет", "не указано", "отсутствует", "-"):
                out.append({"cat": k, "item": item, "quote": str(quote)[:200]})
    return out


def bd_merge(text, a, b):
    """Сверка двух независимых прочтений. → [(cat, item, quote, st)]: ok — нашли обе и цитата есть в тексте,
    one — нашла одна (или вторая модель не установлена), bad — цитаты в тексте нет (выдумка)"""
    body = _bd_norm(text)
    out = []
    used_b = set()
    for x in a:
        okx = bd_quote_ok(x["quote"], body)
        match = None
        for j, y in enumerate(b or []):
            if j in used_b or y["cat"] != x["cat"]:
                continue
            qx, qy = _bd_norm(x["quote"]), _bd_norm(y["quote"])
            if _bd_stems(x["item"]) & _bd_stems(y["item"]) or (qx and qy and (qx in qy or qy in qx)):
                match = j
                break
        if match is not None:
            used_b.add(match)
            y = b[match]
            oky = bd_quote_ok(y["quote"], body)
            mixed = lambda t: bool(re.search(r"[a-z]", t, re.I) and re.search(r"[а-яё]", t, re.I))  # «Мisha» — каша из алфавитов
            item = y["item"] if mixed(x["item"]) and not mixed(y["item"]) else x["item"]
            if okx or oky:
                out.append((x["cat"], item, x["quote"] if okx else y["quote"], "ok"))
            else:
                out.append((x["cat"], x["item"], x["quote"], "bad"))
        else:
            out.append((x["cat"], x["item"], x["quote"], "one" if okx else "bad"))
    for j, y in enumerate(b or []):
        if j not in used_b:
            out.append((y["cat"], y["item"], y["quote"], "one" if bd_quote_ok(y["quote"], body) else "bad"))
    seen, res = set(), []
    for c, it, q, st in out:  # дубли внутри одной модели
        key = (c, it.lower())
        if key not in seen:
            seen.add(key)
            res.append((c, it, q, st))
    return res


def bd_xlsx(doc):
    """Таблица разметки: строка — сцена, столбцы — категории. Первая строка — служебная (по ней узнаю файл при возврате)."""
    import zipfile, io
    from xml.sax.saxutils import escape
    db = _bd_db()
    sc = db.execute("SELECT ord, n, ie, place, time, speak FROM scenes WHERE doc=? ORDER BY ord", (doc,)).fetchall()
    tg_, bad = {}, {}
    for o, cat, val, st in db.execute("SELECT ord, cat, val, st FROM tags WHERE doc=?", (doc,)):
        if st == "bad":
            bad.setdefault(o, []).append(f"{BD_NAME.get(cat, cat).lower()}: {val}")
        else:
            tg_.setdefault((o, cat), []).append(val + (" (?)" if st == "one" else ""))
    db.close()
    head = ["Сцена", "ИНТ/НАТ", "Место", "Время", "Говорят"] + [n for _, n in BD_CATS] + ["Отброшено (нет в тексте)"]
    rows = [[f"Разметка: {doc}", "", "", "", "", "Без пометки — нашли обе модели, и это есть в тексте. «(?)» — нашла одна модель: проверь. "
             "Исправь и пришли файл обратно — запомню твою версию."], head]
    for o, n, ie, pl, tm, sp in sc:
        rows.append([n, ie, pl, tm, sp.replace("|", ", ")] + [", ".join(tg_.get((o, k), [])) for k, _ in BD_CATS] + [", ".join(bad.get(o, []))])
    widths = [7, 9, 28, 9, 22] + [22] * len(BD_CATS) + [30]
    return xlsx_table(rows, widths, "Разметка", grey_last=True)


def xlsx_table(rows, widths, sheet_name="Лист1", grey_last=False):
    """таблица Excel без библиотек: rows[0] — заголовок листа, rows[1] — шапка, дальше данные.
    Первый столбец с числом — числом (сортируется), «(?)» — подсветка, grey_last — последний столбец серым"""
    import zipfile, io
    from xml.sax.saxutils import escape
    sheet_name = re.sub(r"[\[\]:*?/\\]+", " ", sheet_name).strip()[:31] or "Лист1"
    head = rows[1]
    col = lambda i: (chr(65 + i) if i < 26 else "A" + chr(65 + i - 26))
    xml_rows = []
    for r, row in enumerate(rows, 1):
        cells = "".join((f'<c r="{col(c)}{r}" s="2"><v>{v}</v></c>' if c == 0 and r > 2 and str(v).isdigit() else  # номер сцены — числом, чтобы сортировалось
                         f'<c r="{col(c)}{r}" t="inlineStr" s="{0 if r == 1 else 1 if r == 2 else (3 if r > 2 and "(?)" in str(v) else (4 if grey_last and r > 2 and c == len(row) - 1 else 2))}"><is><t xml:space="preserve">{escape(str(v))}</t></is></c>')
                        for c, v in enumerate(row) if v != "" or r > 1)
        xml_rows.append(f'<row r="{r}">{cells}</row>')
    cols = "".join(f'<col min="{i + 1}" max="{i + 1}" width="{w}" customWidth="1"/>' for i, w in enumerate(widths))
    last = col(len(head) - 1)
    sheet = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
             '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
             '<sheetPr><pageSetUpPr fitToPage="1"/></sheetPr>'
             '<sheetViews><sheetView workbookViewId="0"><pane ySplit="2" topLeftCell="A3" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>'
             f'<cols>{cols}</cols><sheetData>{"".join(xml_rows)}</sheetData>'
             f'<autoFilter ref="A2:{last}{max(2, len(rows))}"/>'
             '<pageMargins left="0.3" right="0.3" top="0.4" bottom="0.4" header="0.2" footer="0.2"/>'
             '<pageSetup paperSize="9" orientation="landscape" fitToWidth="1" fitToHeight="0"/></worksheet>')  # печать: А4 альбом, вся ширина на лист
    styles = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
              '<fonts count="3"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font>'
              '<font><sz val="10"/><color rgb="FF8A8A8A"/><name val="Calibri"/></font></fonts>'
              '<fills count="4"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>'
              '<fill><patternFill patternType="solid"><fgColor rgb="FFFCE8D4"/><bgColor indexed="64"/></patternFill></fill>'
              '<fill><patternFill patternType="solid"><fgColor rgb="FFEDEDED"/><bgColor indexed="64"/></patternFill></fill></fills>'
              '<borders count="2"><border/><border><left style="thin"><color rgb="FFC8C8C8"/></left><right style="thin"><color rgb="FFC8C8C8"/></right>'
              '<top style="thin"><color rgb="FFC8C8C8"/></top><bottom style="thin"><color rgb="FFC8C8C8"/></bottom><diagonal/></border></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
              '<cellXfs count="5"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
              '<xf numFmtId="0" fontId="1" fillId="3" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment vertical="center" wrapText="1"/></xf>'
              '<xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0" applyBorder="1" applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf>'
              '<xf numFmtId="0" fontId="0" fillId="2" borderId="1" xfId="0" applyFill="1" applyBorder="1" applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf>'
              '<xf numFmtId="0" fontId="2" fillId="0" borderId="1" xfId="0" applyFont="1" applyBorder="1" applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf></cellXfs>'
              '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                   '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                   '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/></Types>')
        z.writestr("_rels/.rels", '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        z.writestr("xl/workbook.xml", '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                   f'<sheets><sheet name="{escape(sheet_name[:31])}" sheetId="1" r:id="rId1"/></sheets>'
                   '<definedNames><definedName name="_xlnm._FilterDatabase" localSheetId="0" hidden="1">'
                   f"'{escape(sheet_name[:31])}'!$A$2:${last}${max(2, len(rows))}</definedName></definedNames></workbook>")
        z.writestr("xl/_rels/workbook.xml.rels", '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
                   '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>')
        z.writestr("xl/worksheets/sheet1.xml", sheet)
        z.writestr("xl/styles.xml", styles)
    return buf.getvalue()




# ---------- выгрузка: список сцен / разметка / сценарий — Excel, CSV, PDF, Final Draft (FilmToolz, Movie Magic…) ----------
EXPORT_NAMES = {"xlsx": "Excel", "csv": "CSV", "pdf": "PDF", "fdx": "Final Draft"}


def sel_table(rows):
    """строки выборки → (шапка, данные) для таблиц: графы разметки — только те, где что-то есть"""
    cats = [(k, nm) for k, nm in BD_CATS if any(r["tags"].get(k) for r in rows)]
    multi = len({r["doc"] for r in rows}) > 1
    head = ["Сцена"] + (["Сценарий"] if multi else []) + ["ИНТ/НАТ", "Место", "Время", "Говорят", "Упоминаются"] + [nm for _, nm in cats]
    data = []
    for r in rows:
        pj, ser = proj_of(r["doc"])
        data.append([r["n"]] + ([f"{pj}, {ser}"] if multi else []) + [r["ie"], r["place"], (r["time"] or "").capitalize(), r["speak"].title(),
                    r["seen"].title()] + [", ".join(r["tags"].get(k, [])) for k, _ in cats])
    return head, data


def export_xlsx(title, rows):
    head, data = sel_table(rows)
    widths = [7] + ([18] if "Сценарий" in head else []) + [9, 30, 9, 24, 20] + [24] * (len(head) - 6 - ("Сценарий" in head))
    return xlsx_table([[title + f" — {len(data)} сцен. «(?)» — нашла одна модель, проверь."], head] + data, widths, title)


def export_csv(title, rows):
    """CSV для Excel в России: точка с запятой, UTF-8 с BOM (иначе кириллица — кракозябры)"""
    import csv, io
    head, data = sel_table(rows)
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(head)
    w.writerows(data)
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


def _pdf_font():
    """шрифт с кириллицей: Windows — Arial, Linux — DejaVu/Liberation"""
    for p in (r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\segoeui.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
              "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf", "/usr/share/fonts/dejavu/DejaVuSans.ttf"):
        if os.path.exists(p):
            b = p.replace("arial.ttf", "arialbd.ttf").replace("segoeui.ttf", "segoeuib.ttf").replace("DejaVuSans.ttf", "DejaVuSans-Bold.ttf") \
                .replace("LiberationSans-Regular", "LiberationSans-Bold")
            return p, (b if os.path.exists(b) else p)
    return None, None


def need_pkg(mod, pip_name):
    """доставить пакет Python, если его нет (fpdf2 для PDF) → True/False"""
    import importlib
    try:
        importlib.import_module(mod)
        return True
    except ImportError:
        pass
    try:
        r = subprocess.run([sys.executable, "-m", "pip", "install", "-q", pip_name], capture_output=True, text=True, timeout=600, creationflags=NOWIN)
        log("пакет", pip_name, "поставлен" if r.returncode == 0 else "не поставился: " + r.stderr[-300:])
        importlib.invalidate_caches()
        importlib.import_module(mod)
        return True
    except Exception as e:
        log("пакет", pip_name, "недоступен —", e)
        return False


def export_pdf(title, rows):
    """таблица сцен в PDF: А4 альбом, шапка на каждой странице. → bytes или None (нет fpdf2 / шрифта)"""
    if not need_pkg("fpdf", "fpdf2"):
        return None
    from fpdf import FPDF
    reg, bold = _pdf_font()
    if not reg:
        return None
    head, data = sel_table(rows)
    # в PDF графы разметки — одной колонкой «Разметка», иначе на А4 не влезет
    fixed = 7 if "Сценарий" in head else 6
    cats = head[fixed:]
    head2 = head[:fixed - 1] + ["Разметка"]
    data2 = [r[:fixed - 1] + ["\n".join(f"{c}: {v}" for c, v in zip(cats, r[fixed:]) if v)] for r in data]
    pdf = FPDF(orientation="L", unit="mm", format="A4")
    pdf.add_font("T", "", reg)
    pdf.add_font("T", "B", bold)
    pdf.set_auto_page_break(True, 12)
    pdf.add_page()
    pdf.set_font("T", "B", 14)
    pdf.cell(0, 8, title, new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("T", "", 9)
    pdf.cell(0, 6, f"Сцен: {len(data)}. «(?)» — нашла одна модель, проверь. Выгружено из {NAME} {time.strftime('%d.%m.%Y')}.", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(2)
    w = [14] + ([34] if fixed == 7 else []) + [16, 52, 18, 40] + [0]
    w[-1] = 277 - sum(w[:-1])
    pdf.set_font("T", "", 8.5)
    with pdf.table(col_widths=tuple(w), line_height=4.6, first_row_as_headings=True, repeat_headings=1,
                   headings_style=__import__("fpdf").FontFace(emphasis="BOLD", fill_color=(235, 235, 235))) as t:
        for row in [head2] + data2:
            r_ = t.row()
            for v in row:
                r_.cell(str(v))
    return bytes(pdf.output())


def script_fdx(doc):
    """сценарий в Final Draft (.fdx) — его без правок понимают FilmToolz, Movie Magic, StudioBinder: сцены с номерами,
    объекты, персонажи, реплики. Разбор по тексту — из исходного файла, не из таблицы (там сцены обрезаны)"""
    from xml.sax.saxutils import escape, quoteattr
    path = os.path.join(KB_DIR, *doc.split("/"))
    scenes = parse_script(path)
    out = ['<?xml version="1.0" encoding="UTF-8" standalone="no" ?>', '<FinalDraft DocumentType="Script" Template="No" Version="5">', "<Content>"]
    par = lambda typ, text, extra="": out.append(f'<Paragraph Type="{typ}"{extra}><Text>{escape(text)}</Text></Paragraph>')
    for sc in scenes:
        lines = sc["text"]
        par("Scene Heading", lines[0], f" Number={quoteattr(str(sc['n']))}")
        after_cue = False
        for ln in lines[1:]:
            c = CUE_RE.match(ln) if len(ln) <= 60 else None
            if c and c.group(1) == c.group(1).upper() and sum(ch.isalpha() for ch in c.group(1)) >= 2 and not HEAD_RE.match(ln):
                par("Character", ln)
                after_cue = True
            elif after_cue and ln.startswith("("):
                par("Parenthetical", ln)
            elif after_cue:
                par("Dialogue", ln)
                after_cue = False
            else:
                par("Action", ln)
    out += ["</Content>", "</FinalDraft>"]
    return "\n".join(out).encode("utf-8"), len(scenes)


def export_send(chat, fmt, f, title=None):
    """выборку сцен — файлом в чат. → текст ошибки или None"""
    rows = scene_select(f)
    if not rows:
        return "Таких сцен нет — нечего выгружать."
    title = title or sel_title(f)
    fname = re.sub(r"[\\/:*?\"<>|]+", " ", title).strip()[:80]
    if fmt == "xlsx":
        tg_doc(chat, export_xlsx(title, rows), fname + ".xlsx", f"📊 {title}: {len(rows)} сцен")
    elif fmt == "csv":
        tg_doc(chat, export_csv(title, rows), fname + ".csv", f"{title}: {len(rows)} сцен (CSV, разделитель «;»)")
    elif fmt == "pdf":
        data = export_pdf(title, rows)
        if not data:
            return "PDF не собрался: нет модуля fpdf2 или шрифта с кириллицей. Excel и CSV работают."
        tg_doc(chat, data, fname + ".pdf", f"📄 {title}: {len(rows)} сцен")
    else:
        return "Такого формата нет."
    return None


def export_key(f):
    k = hashlib.md5(json.dumps(f, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:8]
    EXPORTS[k] = f
    return k


EXPORT_RE = re.compile(r"(?i)(выгруз|экспорт|скин|пришли|сделай|дай|сохрани|отправь|сгенер|можешь|разметк|поэпизодник|сценари).{0,60}?"
                       r"(excel|эксел|ексел|xlsx|xls|таблиц|pdf|пдф|csv|цсв|filmtoolz|фильмтулз|филмтулз|final ?draft|файнал|fdx)")


def export_fmt(text):
    """какой формат просят: xlsx / pdf / csv / fdx / None"""
    m = EXPORT_RE.search(text or "")
    if not m:
        return None
    w = m.group(2).lower()
    return ("pdf" if w in ("pdf", "пдф") else "csv" if w in ("csv", "цсв") else
            "fdx" if any(x in w for x in ("film", "фильм", "филм", "final", "файнал", "fdx")) else "xlsx")


def bd_fname(doc):
    return "Разметка_" + os.path.splitext(os.path.basename(doc))[0][:60] + ".xlsx"


def xlsx_grid(data):
    """xlsx (байты) → строки первого листа как списки по столбцам (пустые ячейки — пустые строки)"""
    import zipfile, io
    import xml.etree.ElementTree as ET
    z = zipfile.ZipFile(io.BytesIO(data))
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    shared = []
    if "xl/sharedStrings.xml" in z.namelist():
        for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", ns):
            shared.append("".join(t.text or "" for t in si.iter("{%s}t" % ns["m"])))
    sheets = sorted(n for n in z.namelist() if n.startswith("xl/worksheets/sheet") and n.endswith(".xml"))
    root = ET.fromstring(z.read(sheets[0]))
    grid = []
    for row in root.iter("{%s}row" % ns["m"]):
        rn = int(row.get("r") or len(grid) + 1)
        while len(grid) < rn - 1:  # пустые строки в файле не записаны — номер строки в списке = номер в Excel − 1
            grid.append([])
        cells = {}
        for c in row.findall("m:c", ns):
            ref = re.match(r"([A-Z]+)", c.get("r", "A")).group(1)
            idx = 0
            for ch in ref:
                idx = idx * 26 + ord(ch) - 64
            t = c.get("t")
            if t == "inlineStr":
                v = "".join(x.text or "" for x in c.iter("{%s}t" % ns["m"]))
            else:
                ve = c.find("m:v", ns)
                v = (ve.text or "") if ve is not None else ""
                if t == "s" and v.isdigit():
                    v = shared[int(v)] if int(v) < len(shared) else ""
            cells[idx - 1] = v.strip()
        grid.append([cells.get(i, "") for i in range(max(cells) + 1)] if cells else [])
    return grid


def bd_import(data):
    """Исправленная человеком таблица → метки. → (doc, сколько сцен обновил) или (None, причина)"""
    try:
        grid = xlsx_grid(data)
    except Exception as e:
        return None, f"не открылась таблица: {e}"
    m = re.match(r"Разметка:\s*(.+)", (grid[0][0] if grid and grid[0] else ""))
    if not m or len(grid) < 2:
        return None, "это не таблица разметки Тиберия (в первой ячейке должно быть «Разметка: …»)"
    doc = m.group(1).strip()
    if not kb_ok(doc):
        return None, f"сценарий «{os.path.basename(doc)}» в базе не найден — сначала пришли сам сценарий"
    head = grid[1]
    keys = {i: k for i, h in enumerate(head) for k, n in BD_CATS if h.strip().lower() == n.lower()}
    db = _bd_db()
    ords = {n: o for o, n in db.execute("SELECT ord, n FROM scenes WHERE doc=?", (doc,))}
    if not ords:
        db.close()
        return None, f"сценарий «{os.path.basename(doc)}» в базе не найден — сначала пришли сам сценарий"
    upd = 0
    for row in grid[2:]:
        key = re.sub(r"\.0$", "", row[0]) if row else ""
        if key not in ords:
            continue
        o = ords[key]
        db.execute("DELETE FROM tags WHERE doc=? AND ord=?", (doc, o))
        db.execute("DELETE FROM tagged WHERE doc=? AND ord=?", (doc, o))
        for i, k in keys.items():
            for v in re.split(r"[,;\n]", row[i] if i < len(row) else ""):
                v = re.sub(r"\s*\(\?\)\s*$", "", v).strip()
                if v:
                    db.execute("INSERT INTO tags (doc, ord, cat, val, st, quote) VALUES (?,?,?,?,?,?)", (doc, o, k, v[:80], "human", ""))
        db.execute("INSERT INTO tagged VALUES (?,?,?)", (doc, o, "человек"))
        upd += 1
    db.commit()
    db.close()
    return doc, upd


def bd_send(chat, doc, caption):
    try:
        tg_doc(chat, bd_xlsx(doc), bd_fname(doc), caption)
    except Exception as e:
        log("разметка: не отправил таблицу", e)
        send(chat, caption + f"\n(таблицу отправить не смог: {e})")


def bd_unload(model):
    if model == QWEN4_ID:
        return  # Qwen4 — основной мозг в llama-server, выгружать нечего
    try:
        http_json(LOCAL, f"{OLLAMA}/api/generate", {"model": model, "keep_alive": 0}, timeout=60)
    except Exception:
        pass


def bd_status(doc):
    """Как идёт разметка — словами для человека"""
    try:
        db = _bd_db()
        total = db.execute("SELECT COUNT(*) FROM scenes WHERE doc=?", (doc,)).fetchone()[0]
        a = db.execute("SELECT COUNT(DISTINCT ord) FROM raw WHERE doc=? AND pass='A'", (doc,)).fetchone()[0]
        b = db.execute("SELECT COUNT(DISTINCT ord) FROM raw WHERE doc=? AND pass='B'", (doc,)).fetchone()[0]
        db.close()
    except Exception:
        return ""
    done, _ = bd_progress(doc)
    if done >= total:
        return f"готово, {total} сцен"
    m2 = bd_model2()
    return f"первое чтение {a} из {total}" + (f", проверка второй моделью {b} из {total}" if m2 else "") + f", готово {done} из {total}"


SEEN = {"t": 0.0}  # когда человек последний раз что-то присылал


def bd_should_wait():
    """фоновая разметка большой моделью уступает видеокарту: 3 минуты после сообщения человека (иначе каждый вопрос —
    перезагрузка моделей, ответ ~40 с вместо ~3 с) и пока идёт проверка на документах (test_docs.log пишется)"""
    if time.time() - SEEN["t"] < 180:
        return True
    tw = globals().get("TALK_WARM") or {}
    if tw.get("hot") and time.time() - (tw.get("last", 0) if TALK_PRIORITY else max(tw.get("hot", 0), tw.get("last", 0))) < (600 if TALK_PRIORITY else TALK_HOLD):  # шар открыт недавно — голос держим
        return True
    p = DOCTEST.get("proc") if "DOCTEST" in globals() else None
    if p is not None and p.poll() is None:
        return True
    try:
        return time.time() - os.path.getmtime(os.path.join(HERE, "test_docs.log")) < 150
    except OSError:
        return False


def bd_loop():
    """Фоновая разметка в три шага: все сцены читает сильная модель (A), потом независимо — вторая (B),
    потом программа сверяет: цитаты должны найтись в тексте, совпадения двух моделей — надёжно, остальное — «проверь».
    Модели меняются в видеокарте один раз за весь сценарий, а не на каждой сцене."""
    import sqlite3
    bg_access()  # разметка читает и закрытые сценарии — наружу ничего не отдаёт
    loaded = [None]  # какая модель разметки сейчас в видеокарте

    def run(model, prompt, text):
        with GPU_LOCK:
            if loaded[0] != model:  # другая модель — освободить видеокарту целиком (27B едва влезает)
                free_comfy()
                if model == QWEN4_ID:
                    ollama_free_llms()  # Qwen4 рядом с Gemma не живёт; сам llama-server не трогаем — это основной мозг
                else:
                    free_llm()  # Ollama-модель: llama-server тоже закрыть, видеокарта одна
                loaded[0] = model
            try:
                res = bd_tag_scene(text, model, prompt)
            except urllib.error.HTTPError as e:
                if e.code != 500:
                    raise
                free_llm()  # не влезла — освободить всё и ещё раз
                time.sleep(3)
                res = bd_tag_scene(text, model, prompt)
            if ACTIVE[0] > 0 and model != cur_model():  # кто-то пришёл — место обычной модели
                bd_unload(model)
                loaded[0] = None
        return res

    while True:
        BD_EVENT.wait(600)
        BD_EVENT.clear()
        while True:
            if STATE.get("game") or not module_on("scenes"):
                break
            try:
                ma, mb = bd_model(), bd_model2()
                queue = list(_bd_notify_load())  # размечаем только то, что попросили командой «разметка» (сама — нет: это часы шумной видеокарты)
                qin = "(" + ",".join("?" * len(queue)) + ")" if queue else "(NULL)"
                db = _bd_db()
                # 1) сверка: у сцены есть все нужные прочтения, а итога ещё нет — дело программы, без модели
                ready = db.execute("SELECT s.doc, s.ord, s.text FROM scenes s WHERE NOT EXISTS (SELECT 1 FROM tagged t WHERE t.doc=s.doc AND t.ord=s.ord) "
                                   "AND EXISTS (SELECT 1 FROM raw r WHERE r.doc=s.doc AND r.ord=s.ord AND r.pass='A') "
                                   "AND (? OR EXISTS (SELECT 1 FROM raw r WHERE r.doc=s.doc AND r.ord=s.ord AND r.pass='B'))",
                                   (0 if mb else 1,)).fetchall()
                for doc, o, text in ready:
                    rr = dict(db.execute("SELECT pass, data FROM raw WHERE doc=? AND ord=?", (doc, o)).fetchall())
                    merged = bd_merge(text, json.loads(rr.get("A", "[]")), json.loads(rr["B"]) if "B" in rr else None)
                    db.execute("DELETE FROM tags WHERE doc=? AND ord=?", (doc, o))
                    for c, it, q, st in merged:
                        db.execute("INSERT INTO tags (doc, ord, cat, val, st, quote) VALUES (?,?,?,?,?,?)", (doc, o, c, it, st, q))
                    db.execute("INSERT INTO tagged VALUES (?,?,?)", (doc, o, "model"))
                db.commit()
                finished = sorted({r[0] for r in ready})
                # 2) следующее чтение: сначала весь сценарий моделью A, потом весь — моделью B
                job = None
                for ps, m in (("A", ma), ("B", mb)):
                    if not m:
                        continue
                    row = db.execute("SELECT s.doc, s.ord, s.n, s.text FROM scenes s WHERE NOT EXISTS (SELECT 1 FROM tagged t WHERE t.doc=s.doc AND t.ord=s.ord) "
                                     f"AND NOT EXISTS (SELECT 1 FROM raw r WHERE r.doc=s.doc AND r.ord=s.ord AND r.pass=?) AND s.doc IN {qin} ORDER BY s.doc, s.ord LIMIT 1",
                                     (ps, *queue)).fetchone()
                    if row:
                        job = (ps, m) + row
                        break
                if not job:  # кандидаты на сравнение — когда основная разметка готова
                    for i, m in enumerate(bd_compare()):
                        row = db.execute("SELECT s.doc, s.ord, s.n, s.text FROM scenes s WHERE NOT EXISTS (SELECT 1 FROM raw r "
                                         f"WHERE r.doc=s.doc AND r.ord=s.ord AND r.pass=?) AND s.doc IN {qin} ORDER BY s.doc, s.ord LIMIT 1",
                                         (f"C{i}", *queue)).fetchone()
                        if row:
                            job = (f"C{i}", m) + row
                            break
                db.close()
            except sqlite3.Error as e:
                log("разметка: база сцен", e)
                break
            for doc in finished:
                done, total = bd_progress(doc)
                if done == total:
                    db = _bd_db()
                    st = dict(db.execute("SELECT st, COUNT(*) FROM tags WHERE doc=? GROUP BY st", (doc,)).fetchall())
                    db.close()
                    log("разметка: готово", lname(doc), total, "сцен", st)
                    d = _bd_notify_load()
                    chat = d.pop(doc, None)
                    if chat is not None and is_private(doc) and not owner_chat(chat):
                        chat = None  # закрытый сценарий: о готовности — только хозяину в личку
                    if chat is not None:
                        json.dump(d, open(BD_FILE, "w", encoding="utf-8"), ensure_ascii=False)
                        two = bool(bd_model2())
                        bd_send(chat, doc, f"📋 Разметка «{os.path.basename(doc)}» готова: {total} сцен. "
                                           + (f"Надёжных меток {st.get('ok', 0)} (нашли обе модели, есть в тексте), "
                                              f"проверить {st.get('one', 0)} — помечены «(?)» и подсвечены. " if two else
                                              f"Метки ставила одна модель — все помечены «(?)», проверь. ")
                                           + (f"Выдумки, которых нет в тексте, отбросил ({st.get('bad', 0)}) — они в последнем столбце. " if st.get('bad') else "")
                                           + "Исправь в таблице и пришли файл обратно — запомню твою версию.")
            if not job:
                if loaded[0] and loaded[0] != cur_model():  # всё размечено — большую модель выгрузить
                    bd_unload(loaded[0])
                loaded[0] = None
                break
            ps, model, doc, o, n, text = job
            while ACTIVE[0] > 0 or bd_should_wait():  # люди важнее: пока кто-то пишет или идёт проверка — жду
                time.sleep(5)
            t0 = time.time()
            try:
                res = run(model, bd_prompt(BD_PROMPT if ps == "A" else BD_PROMPT_B, doc), text)
            except Exception as e:
                log("разметка: сцена", n, "не вышла:", e)
                if loaded[0] and loaded[0] != cur_model():
                    bd_unload(loaded[0])
                loaded[0] = None
                time.sleep(30)
                break
            log(f"разметка {ps}: сц.", n, f"{time.time() - t0:.0f} с", model.split("/")[-1], len(res), "меток")
            db = _bd_db()
            if db.execute("SELECT 1 FROM scenes WHERE doc=? AND ord=?", (doc, o)).fetchone():  # файл не заменили, пока я читал
                db.execute("DELETE FROM raw WHERE doc=? AND ord=? AND pass=?", (doc, o, ps))
                db.execute("INSERT INTO raw VALUES (?,?,?,?,?)", (doc, o, ps, model, json.dumps(res, ensure_ascii=False)))
                db.commit()
            db.close()


WORD_RE = re.compile(r"[\wё]{3,}", re.I)


def kb_search(query, k=5):
    """Гибрид: похожесть по смыслу + бонус за совпавшие слова, числа и названия"""
    if not KB["chunks"] or getattr(CUR, "kbs", None) == []:
        return []
    try:
        q = embed([query])[0]
    except Exception as e:
        log("база: поиск не удался", e)
        return []
    qwords = {w.lower()[:6] for w in WORD_RE.findall(query)}
    # «ключи»: номера и коды (КР-002343-17, 398/пр, 54831) и имена собственные (Константинова, Икар) — их совпадение
    # почти наверняка значит нужный документ, а смысловой вектор их почти не замечает
    codes = {k.lower() for k in re.findall(r"[\w/-]*\d[\w/-]*", query) if len(k) >= (3 if re.search(r"\D", k) else 4)}
    names = {k.lower()[:7] for k in re.findall(r"(?<![.!?]\s)(?<!^)\b[А-ЯЁA-Z][а-яёa-z]{3,}", query)}
    words, lows = kb_words()
    kre = {k: re.compile(r"(?<![\wё])" + re.escape(k)) for k in codes | names}  # с начала слова: «мира» не в «мировой»
    # документ, где есть номер или название из вопроса (хоть в одном куске или в имени файла), поднимается целиком:
    # номер аукциона стоит в шапке извещения, а цена — в другом куске того же файла
    doc_keys = {}
    if codes or names:
        for c, low in zip(KB["chunks"], lows):
            if not kb_ok(c["src"]):
                continue
            got = {k for k, r in kre.items() if k in low and r.search(low)}
            if got:
                doc_keys.setdefault(c["src"], set()).update(got)
    scored = []
    for c, cw, low in zip(KB["chunks"], words, lows):
        if not kb_ok(c["src"]):  # песочница гостя: чужие папки не ищем вовсе
            continue
        sim = sum(map(operator.mul, q, c["vec"]))
        if qwords:
            sim += 0.08 * len(qwords & cw) / len(qwords)
        dk = doc_keys.get(c["src"], ())
        dcodes = sum(1 for k in dk if k in codes)
        bonus = min(0.3, 0.15 * dcodes + 0.06 * (len(dk) - dcodes) + 0.04 * sum(1 for k in dk if kre[k].search(low)))
        # порог — по смыслу и словам; документу с номером из вопроса (КР-002343-17, 398/пр) порог ниже
        scored.append((sim + bonus, sim + (0.15 if dcodes else 0.0), c, bonus))
    scored.sort(key=lambda x: -x[0])
    rr = kb_rerank(query, [x for x in scored[:40] if x[1] >= KB_MIN - 0.15][:24])
    if rr is not None:  # реранкер читает вопрос и кусок вместе — точнее векторов; ключи из вопроса добавляют немного
        scored = sorted(((r + min(0.15, bonus / 2), KB_MIN if r >= RR_MIN or bonus >= 0.15 else -1.0, c, bonus)
                         for (_, _, c, bonus), r in rr), key=lambda x: -x[0])
    # вопрос про два документа сразу («сравни аукцион и смету»): не больше 3 кусков из одного файла,
    # иначе все места займёт один, и модель честно скажет «про второй данных нет»
    cap = max(2, k - 2) if len(doc_keys) >= 2 else k
    out, per = [], {}
    for sc, base, c, _ in scored:
        if len(out) >= k:
            break
        if base < KB_MIN or per.get(c["src"], 0) >= cap:
            continue
        per[c["src"]] = per.get(c["src"], 0) + 1
        out.append((round(sc, 3), c))
    return out


# ---------- второе мнение: ответ по документам сверяют программа (числа) и другая модель (смысл) ----------
NUM_RE = re.compile(r"\d[\d \u00a0\u202f]*(?:[.,]\d+)?")
JUDGE_SCHEMA = {"type": "object", "properties": {"verdict": {"type": "string", "enum": ["верно", "частично", "неверно"]},
                                                 "invented": {"type": "boolean"}, "note": {"type": "string"}},
                "required": ["verdict", "invented", "note"]}


def unsupported_numbers(answer, sources):
    """числа из ответа (от 4 цифр: суммы, номера, даты), которых нет ни в найденных документах, ни в вопросе.
    Посчитанное моделью («в 34 раза») короче и сюда не попадает; большое посчитанное проверит вторая модель"""
    src = re.sub(r"[ \u00a0\u202f]", "", sources)
    out = []
    for m in NUM_RE.finditer(answer):
        raw = m.group(0).strip(" .,")
        d = re.sub(r"[ \u00a0\u202f]", "", raw)
        digits = re.sub(r"\D", "", d)
        if len(digits) < 4:
            continue
        if not any(c in src for c in {d, d.replace(",", "."), d.replace(".", ","), digits, d.split(",")[0].split(".")[0]}):
            out.append(raw)
    return list(dict.fromkeys(out))[:5]


def judge_model():
    """проверяет другая модель, чем отвечала: своих ошибок модель обычно не видит. На проверке (test_docs) Gemma и Qwen 9B
    как проверяющие совпадали с эталоном 13–14 из 14, GigaChat — 11, её не берём"""
    m = ENV.get("JUDGE_MODEL")
    if m:
        return m
    inst = installed()
    for x in MODELS + [i for i in inst if i not in MODELS]:
        if x != cur_model() and x in inst and not re.search(r"embed|bge|gigachat|27b|26b|32b|35b", x, re.I):
            return x
    return cur_model()


EXACT_RE = re.compile(r"(?i)(?<![а-яё])(сколько|точн|цен[аыуе]|стоимост|сумм|дат[аыуе]|срок|номер|процент|цифр|размер|площад|адрес|телефон|"
                      r"перечисл|список|в каких сцен|какие сцены|по документ|по смет|по договор|по контракт|по сценари|по тендер|"
                      r"по извещени|по аукцион|когда (будет|проход|начина|заканчива|подать|подач)|до какого)")


SMALL_RE = re.compile(r"(?i)^\W*(привет\w*|здравствуй\w*|добр\w+ (утро|день|вечер|ночи)|хай|хеллоу|ку|йо|спасибо|благодарю|пока|до свидания|"
                      r"ок(ей)?|окей|да|нет|ага|угу|понял\w*|ясно|отлично|супер|класс|как дела|как ты|что нового|ты тут|ты здесь|алло|слышишь)\b")


def small_talk(text):
    """«Привет», «спасибо», «как дела» — искать по документам незачем: только задержка и мусор в ответе"""
    t = (text or "").strip()
    return len(t) <= 40 and not re.search(r"\d", t) and bool(SMALL_RE.match(t)) and not wants_exact(t)


def wants_exact(text):
    """просят точные данные: цифры, даты, номера, списки, «по документам» — в голосовом режиме это значит отвечать точно, а не болтать"""
    return bool(EXACT_RE.search(text or ""))


def second_opinion(chat, mid, question, sources, answer, kb=None, speak=False, shown=None):
    """дописать к ответу строку сверки: ✅ сходится / ⚠️ что не так. Ответ уже у человека — сверка его не задерживает"""
    t = time.time()
    flagged = unsupported_numbers(answer, sources + " " + question)
    if not flagged:  # все цифры ответа есть в документах — проверять нечего, видеокарту не занимаем
        return
    jm = judge_model()
    v = None
    try:
        prompt = ("Ты проверяешь ответ другой модели. Ниже вопрос, выдержки из документов и ответ. Сверь ответ с выдержками.\n"
                  "Если в выдержках нужных данных нет и ответ честно это говорит — это «верно». "
                  "Верни JSON: verdict — «верно», «частично» или «неверно»; invented — true, если в ответе есть цифры или факты, "
                  "которых нет в выдержках (посчитанное из них — не выдумка); note — одно короткое предложение, что не так (или пусто).\n\n"
                  + (f"Программа заметила числа, которых нет в выдержках: {', '.join(flagged)}. Проверь, посчитаны ли они из выдержек.\n\n" if flagged else "")
                  + f"ВОПРОС: {question[:1500]}\n\nВЫДЕРЖКИ:\n{sources[:10000]}\n\nОТВЕТ:\n{answer[:3000]}")
        r = ollama_chat([{"role": "user", "content": prompt}], keep_alive="2m", model=jm, fmt=JUDGE_SCHEMA, temperature=0,
                        num_predict=300, num_ctx=8192)
        v = json.loads(r.get("content") or "{}")
    except Exception as e:
        log("второе мнение: проверка не удалась —", e)
    log("второе мнение:", jm, (v or {}).get("verdict"), "числа:", flagged, "заметка:", len((v or {}).get("note", "")), "зн.", f"{time.time() - t:.1f} с")
    # проверка — за кулисами: человеку только когда в ответе цифры, которых нет в документах, и вторая модель их не подтвердила
    if not flagged or (v and v.get("verdict") == "верно" and not v.get("invented")):
        return
    line = f"⚠️ Проверь по документу: {', '.join(flagged)} — этих цифр я в документах не нашёл."
    if speak and line.startswith("⚠️"):  # голосом: сомнение произнести, «сходится» — только в чате
        try:
            talk_say(chat, "Осторожно: часть цифр я в документах не нашёл — сверь с документом.")
        except Exception as e:
            log("второе мнение: не озвучил —", e)
    full = plain(shown or answer).strip() + "\n\n" + line
    try:
        if mid and len(full) < 4000:
            edit(chat, mid, full, kb)
        else:
            send(chat, line)
    except Exception as e:
        log("второе мнение: не дописал —", e)


RR_MIN = float(ENV.get("RR_MIN", "0.02"))  # реранкер ниже этого — кусок не о том


def kb_rerank(query, cands):
    """[(score, base, chunk)] → [((score, base, chunk), оценка реранкера)] или None, если реранкера нет.
    Реранкер живёт в сервере голоса (tts_server.py, bge-reranker-v2-m3 на видеокарте). Сервер не запущен — ищем без него
    и поднимаем его в фоне, чтобы следующий вопрос был уже с ним"""
    if not cands or ENV.get("KB_RERANK", "1") == "0":
        return None
    st = espeech_up()
    if not st:
        if os.path.exists(TTS_PY) and not TTS_SRV.get("starting"):
            TTS_SRV["starting"] = True
            threading.Thread(target=lambda: (espeech_ready(), TTS_SRV.update(starting=False)), daemon=True).start()
        return None
    if not st.get("rerank"):
        return None
    if not st.get("rerank_loaded", True):  # реранкер выгружен после простоя: грузится ~25 с — человек ждать не должен.
        if not TTS_SRV.get("rr_loading"):  # этот вопрос — без него (поиск и так точный), а в фоне загрузить к следующему
            TTS_SRV["rr_loading"] = True

            def warm():
                try:
                    http_json(LOCAL, f"http://127.0.0.1:{TTS_SRV['port']}/rerank", {"query": "прогрев", "docs": ["прогрев"]}, timeout=120)
                except Exception:
                    pass
                TTS_SRV["rr_loading"] = False
            threading.Thread(target=warm, daemon=True, name="rerank-warm").start()
        log("база: реранкер ещё не загружен — этот вопрос без него, гружу в фоне")
        return None
    try:
        t = time.time()
        r = http_json(LOCAL, f"http://127.0.0.1:{TTS_SRV['port']}/rerank",
                      {"query": query, "docs": [(c["src"] + "\n" + c["text"])[:2500] for _, _, c, _ in cands]}, timeout=60)
        sc = r.get("scores") or []
        if len(sc) != len(cands):
            return None
        log("база: реранкер", len(sc), "кусков за", round(time.time() - t, 2), "с")
        return list(zip(cands, sc))
    except Exception as e:
        log("база: реранкер не ответил —", e)
        return None


def kb_words():
    """слова каждого куска — считаем один раз на версию базы, а не при каждом вопросе"""
    if KB.get("_words_for") is not KB["chunks"]:
        KB["_words"] = [{w.lower()[:6] for w in WORD_RE.findall(c["text"])} for c in KB["chunks"]]
        KB["_low"] = [(c["src"] + " " + c["text"]).lower() for c in KB["chunks"]]
        KB["_words_for"] = KB["chunks"]
    return KB["_words"], KB["_low"]


# ---------- карточки документов: главное из каждого файла базы, вынутое заранее ----------
# Поиск приносит 5 кусков, а номер аукциона и его цена могут лежать в разных. Поэтому у каждого документа (кроме сценариев —
# у них таблица сцен) в фоне делается карточка: тип, номер, стороны, предмет, суммы, даты. Числа сверяются с текстом программой:
# чего в тексте нет — в карточку не попадает.
KB_CARDS = os.path.join(HERE, "kb_cards.json")
CARD_EVENT = threading.Event()
CARD_SCHEMA = {"type": "object", "properties": {
    "тип": {"type": "string"}, "номер": {"type": "string"}, "стороны": {"type": "string"}, "предмет": {"type": "string"},
    "объект_или_адрес": {"type": "string"},
    "суммы": {"type": "array", "items": {"type": "object", "properties": {"что": {"type": "string"}, "значение": {"type": "string"}}, "required": ["что", "значение"]}},
    "даты_и_сроки": {"type": "array", "items": {"type": "object", "properties": {"что": {"type": "string"}, "когда": {"type": "string"}}, "required": ["что", "когда"]}},
    "главное": {"type": "string"}},
    "required": ["тип", "номер", "стороны", "предмет", "объект_или_адрес", "суммы", "даты_и_сроки", "главное"]}
_CARDS = {"data": None}


def card_schema():
    """схема карточки + поля из профиля клиента (строками)"""
    extra = card_fields()
    if not extra:
        return CARD_SCHEMA
    sch = json.loads(json.dumps(CARD_SCHEMA))
    for n, _ in extra:
        sch["properties"][n] = {"type": "string"}
        sch["required"].append(n)
    return sch


RU_MONTHS = ("январ", "феврал", "март", "апрел", "ма", "июн", "июл", "август", "сентябр", "октябр", "ноябр", "декабр")


def norm_dates(s):
    """даты в карточке — к одному виду ДД.ММ.ГГГГ: «16» октября 2017 г. / 16.10.17 / 2017-10-16 → 16.10.2017.
    Цитата из документа остаётся как была; без года дату не трогаю — год не выдумываю"""
    s = str(s or "")

    def mon(w):
        w = w.lower()
        if w.startswith(("мая", "май")):
            return 5
        for i, st in enumerate(RU_MONTHS):
            if st != "ма" and w.startswith(st):
                return i + 1
        return None

    def word(m):
        mm = mon(m.group(2))
        if not mm or not 1 <= int(m.group(1)) <= 31:
            return m.group(0)
        return f"{int(m.group(1)):02d}.{mm:02d}.{m.group(3)}"
    s = re.sub(r"[«\"]?(\d{1,2})[»\"]?\s+([а-яё]{3,})\s+(\d{4})(?:\s*(?:г\.|года|г(?![а-яё])))?", word, s, flags=re.I)
    s = re.sub(r"(?<![\d.])(\d{4})-(\d{2})-(\d{2})(?![\d-])", lambda m: f"{m.group(3)}.{m.group(2)}.{m.group(1)}", s)
    s = re.sub(r"(?<![\d.])(\d{1,2})[./](\d{1,2})[./](\d{4}|\d{2})(?![\d.])(?:\s*(?:г\.|года|г(?![а-яё])))?",
               lambda m: (f"{int(m.group(1)):02d}.{int(m.group(2)):02d}.{m.group(3) if len(m.group(3)) == 4 else '20' + m.group(3)}"
                          if 1 <= int(m.group(1)) <= 31 and 1 <= int(m.group(2)) <= 12 else m.group(0)), s)
    return s


def card_sig():
    """подпись полей профиля: поменялись — карточки пересобираются"""
    return "|".join(n for n, _ in card_fields())


def cards_load():
    if _CARDS["data"] is None:
        try:
            _CARDS["data"] = json.load(open(KB_CARDS, encoding="utf-8"))
        except Exception:
            _CARDS["data"] = {}
    return _CARDS["data"]


def card_text(src):
    c = (cards_load().get(src) or {}).get("card")
    if not c:
        return ""
    parts = [f"[{src}] {c.get('тип', '')}".strip()]
    for k in ("номер", "стороны", "предмет", "объект_или_адрес"):
        if c.get(k):
            parts.append(f"{k.replace('_', ' ')}: {c[k]}")
    if c.get("суммы"):
        parts.append("суммы: " + "; ".join(f"{x['что']} — {x['значение']}" for x in c["суммы"]))
    if c.get("даты_и_сроки"):
        parts.append("даты: " + "; ".join(f"{x['что']} — {norm_dates(x['когда'])}" for x in c["даты_и_сроки"]))
    if c.get("главное"):
        parts.append("главное: " + c["главное"])
    for n, _ in card_fields():
        if c.get(n):
            parts.append(f"{n.lower()}: {c[n]}")
    return "\n".join(parts)


def card_check(card, text):
    """выкинуть из карточки суммы и даты, чьих цифр нет в тексте документа (модель могла их придумать или пересчитать)"""
    src = re.sub(r"[ \u00a0\u202f]", "", text)

    def ok(v):
        digits = re.sub(r"\D", "", v or "")
        if len(digits) < 2:
            return True  # «по графику», «30 %» — проверять нечего
        d = re.sub(r"[ \u00a0\u202f]", "", v)
        nums = re.findall(r"\d+(?:[.,]\d+)?", d)
        return all(n in src or n.replace(",", ".") in src or n.replace(".", ",") in src for n in nums)
    card["суммы"] = [x for x in card.get("суммы") or [] if ok(x.get("значение"))][:12]
    card["даты_и_сроки"] = [x for x in card.get("даты_и_сроки") or [] if ok(x.get("когда"))][:12]
    for k in ("номер",) + tuple(n for n, _ in card_fields()):
        if card.get(k) and not ok(card[k]):
            card[k] = ""
    return card


# ---------- цитаты: откуда в документе взялся ответ ----------
CITES = {}  # id → путь документа в базе (для кнопки «Открыть документ»)
_PAGES = {}  # pdf → (mtime, [текст страниц])
STOP_STEMS = {"котор", "этого", "этот", "также", "долже", "можно", "будет", "более", "через", "после", "перед", "между", "всего"}


def _nrm(t):
    """для поиска: без пробелов внутри чисел и лишних пробелов"""
    t = re.sub(r"(?<=\d)[ \u00a0\u202f](?=\d)", "", t or "")
    t = re.sub(r"[«»\"„“”]", "", t)  # «11» октября = 11 октября
    return re.sub(r"\s+", " ", t).lower().replace("ё", "е")


def doc_sentences(src):
    text = "\n\n".join(c["text"] for c in KB["chunks"] if c["src"] == src)
    out = []
    for s_ in re.split(r"(?<=[.;!?])\s+|\n{1,}", text):
        s_ = re.sub(r"\s+", " ", s_).strip()
        if 12 <= len(s_):
            out.append(s_)
    return out


def _nrm_map(text):
    """нормализация как _nrm, но с картой «позиция в нормализованном → позиция в исходном»"""
    out, idx = [], []
    n = len(text)
    for p_, ch in enumerate(text):
        if ch in "«»\"„“”":
            continue
        if ch in " \u00a0\u202f\t\r\n":
            if 0 < p_ < n - 1 and text[p_ - 1].isdigit() and text[p_ + 1].isdigit() and ch != "\n":
                continue  # пробел внутри числа «16 998 424»
            if out and out[-1] == " ":
                continue
            out.append(" ")
        else:
            out.append(ch.lower().replace("ё", "е"))
        idx.append(p_)
    return "".join(out), idx


def doc_find(src, key):
    """место в документе, где стоит key (через переносы строк тоже) → цитата как в документе, ~до 200 знаков, или None"""
    text = re.sub(r"[ \t]*\n[ \t]*", " ", "\n".join(c["text"] for c in KB["chunks"] if c["src"] == src))
    low, idx = _nrm_map(text)
    k = _nrm(key).strip(" .,")
    if len(k) < 3:
        return None
    i = low.find(k)
    if i < 0:
        return None
    a = max(low.rfind(". ", 0, i) + 2, low.rfind("; ", 0, i) + 2, i - 110, 0)
    if a > 0 and low[a - 1] != " ":  # не резать слово пополам
        sp = low.find(" ", a)
        a = sp + 1 if 0 <= sp < i else a
    ends = [x for x in (low.find(". ", i + len(k)), low.find("; ", i + len(k))) if x > 0]
    b = min(ends + [i + len(k) + 110, len(low) - 1])
    if b < len(low) - 1 and low[b] not in " .;":
        sp = low.rfind(" ", i + len(k), b)
        b = sp if sp > 0 else b
    q = text[idx[a]:idx[b] + 1].strip()
    return ("…" if a > 0 and low[a - 2:a] not in (". ", "; ") else "") + q + ("…" if b < len(low) - 1 and low[b] not in ".;" else "")


def pdf_page(src, quote):
    """номер страницы PDF, где стоит цитата (или None)"""
    path = os.path.join(KB_DIR, *src.split("/"))
    if not src.lower().endswith(".pdf") or not os.path.exists(path):
        return None
    mt = os.path.getmtime(path)
    if (_PAGES.get(src) or (0,))[0] != mt:
        try:
            from pypdf import PdfReader
            _PAGES[src] = (mt, [_nrm(pg.extract_text() or "") for pg in PdfReader(path).pages])
        except Exception:
            return None
    q = _nrm(quote)
    for probe in (q[:60], q[len(q) // 3:len(q) // 3 + 40], q[-40:]):
        for i, pg in enumerate(_PAGES[src][1]):
            if len(probe) >= 15 and probe in pg:
                return i + 1
    return None


def _cut(sent, at):
    """цитата не длиннее ~200 знаков вокруг найденного места"""
    if len(sent) <= 200:
        return sent
    a = max(0, at - 90)
    return ("…" if a else "") + sent[a:a + 190].strip() + "…"


def num_whole(num, text):
    """число стоит в тексте целиком, а не кусок другого: «192.168» не в «192.168.153.1», «2026» не в «12026»"""
    n = re.sub(r"[\s\u00a0\u202f]", "", num).strip(".,")
    t = re.sub(r"[\s\u00a0\u202f]", "", text)
    return bool(re.search(r"(?<![\d.,:/-])" + re.escape(n) + r"(?!\d|[.,:/-]\d)", t))


# кнопка «Открыть в разборе сценария»: вопрос про сценарий. Голое «проверь» — нет (09.12: «проверь стойкость вай-фая»)
SCENE_BTN_RX = re.compile(r"(?i)расхожд|разметк|поэпизодник|реквизит|массовк|в каких сцен|"
                          r"(провер\w*|сверк\w*|свер\w*)[^.?!\n]{0,30}(сценари|сцен|разметк|поэпизодник|реквизит|массовк|сери[яиюей])")


def kb_cite(answer, srcs, limit=2):
    """[(src, цитата, страница)] — места в документах, на которые опирается ответ: сначала по числам ответа
    (сумма, процент, дата есть в документе — показываем строку, где она стоит), иначе — предложение с наибольшим совпадением слов"""
    out, used = [], set()
    answer = re.sub(r"\[[^\]\n]{3,200}\]", " ", answer)  # «[папка/файл.pdf]» — не часть ответа: в имени файла свои цифры
    nums = [n for n in re.findall(r"\d+(?:[.:/-]\d+){2,}|\d[\d \u00a0\u202f]*(?:[.,]\d+)?", answer) if len(re.sub(r"\D", "", n)) >= 3]
    sents = {s_: doc_sentences(s_) for s_ in srcs}
    for n in nums:
        for src in srcs:
            hit = doc_find(src, n)
            if hit and not num_whole(n, hit):
                hit = None  # «192.168» нашлось внутри «192.168.153.1» — это другое число
            if hit and hit not in used:
                used.add(hit)
                out.append((src, hit, pdf_page(src, hit.strip("…"))))
                break
        if len(out) >= limit:
            return out
    if not out:
        st = lambda t: {w[:5] for w in re.findall(r"[а-яёa-z]{4,}", t.lower())} - STOP_STEMS
        aw = st(answer)
        best = max(((len(aw & st(x)), src, x) for src in srcs for x in sents[src]), default=(0, None, None))
        if best[0] >= 3:
            out.append((best[1], _cut(best[2], 0), pdf_page(best[1], best[2])))
    return out


def cite_block(cites):
    """текст под ответом и кнопки «Открыть документ»"""
    lines, rows = [], []
    cites = [c for c in cites if owner_ok() or not is_private(c[0])]  # второй замок: подвал и кнопка закрытого — только хозяину
    for src, q, pg in cites:
        name = os.path.basename(src)
        lines.append(f"📄 «{q}» — {name}" + (f", стр. {pg}" if pg else ""))
    docs = list(dict.fromkeys(c[0] for c in cites))
    for src in docs:
        cid = hashlib.md5(src.encode()).hexdigest()[:10]
        CITES[cid] = src
        rows.append([("📄 Открыть документ" if len(docs) == 1 else "📄 " + os.path.splitext(os.path.basename(src))[0][:28], "doc:" + cid)])
    return "\n".join(lines), rows


def doc_open(chat, cid):
    src = CITES.get(cid)
    if src and is_private(src) and not owner_ok():
        src = None
    path = os.path.join(KB_DIR, *src.split("/")) if src and kb_ok(src) else ""
    if not path or not os.path.exists(path):
        send(chat, "Этого документа уже нет в базе.")
        return
    if os.path.getsize(path) > 45_000_000:
        send(chat, f"Документ большой — открой его на компьютере: knowledge/{src}")
        return
    tg_doc(chat, open(path, "rb").read(), os.path.basename(path), src)


def find_doc(query):
    """документ базы по словам из названия («тендер КР-2343-8», «смета палаты»), иначе — по поиску"""
    words = [w for w in re.findall(r"[\wа-яё-]{3,}", query.lower()) if w not in ("разбери", "карточк", "карточка", "тендер", "тендера", "документ", "документа", "покажи")]
    best = (0, None)
    for src in KB["files"]:
        if not kb_ok(src):
            continue
        name = src.lower().replace("_", " ")
        sc = sum(2 if w in name else (1 if w[:5] in name else 0) for w in words)
        if sc > best[0]:
            best = (sc, src)
    if best[0] >= 2:
        return best[1]
    hits = kb_search(query, k=3)
    return hits[0][1]["src"] if hits else None


def card_show(chat, query):
    """«разбери тендер …» → карточка документа: суммы и сроки, у каждой — цитата из текста и страница"""
    src = find_doc(query)
    if not src:
        send(chat, "Не нашёл такой документ в базе. Пришли его файлом или назови точнее.")
        return
    rec = cards_load().get(src) or {}
    card = rec.get("card") if rec.get("sig", "") == card_sig() else None
    if not card:
        send(chat, f"📋 Разбираю «{os.path.basename(src)}»…")
        card = card_make(src)
        if card:
            data = cards_load()
            data[src] = {"mtime": KB["files"].get(src), "card": card, "sig": card_sig()}
            json.dump(data, open(KB_CARDS, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    if not card:
        send(chat, f"«{os.path.basename(src)}» слишком короткий или не читается — карточку не сделать.")
        return
    sents = doc_sentences(src)

    def where(v):
        key = _nrm(v).strip(" .,")
        digits = re.findall(r"\d[\d,.]*\d|\d", key)
        cands = [key, key[:30], *re.findall(r"\d{1,2} [а-я]+ \d{4}", key), *re.findall(r"\d{1,2}\.\d{1,2}\.\d{2,4}", key),
                 max(digits, key=len) if digits else ""]
        cands[3:3] = re.findall(r"\d{1,2} [а-я]+", key) + re.findall(r"\d+ ?%", key)
        hit = None
        for k2 in cands:  # сначала значение целиком, потом дата «11 октября 2017», «30 %», потом самое длинное число
            if k2 and len(k2) >= 3:
                hit = doc_find(src, k2)
                if hit:
                    break
        if not hit:
            return ""
        pg = pdf_page(src, hit.strip("…"))
        return f"\n   «{hit}»" + (f" — стр. {pg}" if pg else "")
    t = [f"📋 {card.get('тип') or 'Документ'}" + (f" № {card['номер']}" if card.get("номер") else ""), os.path.basename(src)]
    for k, title in (("предмет", "Предмет"), ("стороны", "Стороны"), ("объект_или_адрес", "Объект")):
        if card.get(k):
            t.append(f"{title}: {card[k]}")
    for n, _ in card_fields():  # поля из профиля клиента
        if card.get(n):
            t.append(f"{n}: {card[n]}" + (where(card[n]) if re.search(r"\d", str(card[n])) else ""))
    def pretty(v):  # «16998424,40 рубля» → «16 998 424,40 рубля» — читать глазами; в цитате остаётся как в документе
        return re.sub(r"(?<![\w-])[1-9]\d{4,}(?=[,.\s]|$)", lambda m: f"{int(m.group()):,}".replace(",", "\u202f"), str(v))
    if card.get("суммы"):
        t.append("\nСуммы:")
        t += [f"• {x['что']} — {pretty(x['значение'])}{where(x['значение'])}" for x in card["суммы"]]
    if card.get("даты_и_сроки"):
        t.append("\nСроки:")
        t += [f"• {x['что']} — {norm_dates(x['когда'])}{where(x['когда'])}" for x in card["даты_и_сроки"]]
    if len(str(card.get("главное") or "").split()) >= 3:
        t.append("\nГлавное: " + card["главное"])
    t.append("\nЦифры сверены с текстом документа: чего в тексте нет — в карточку не попало.")
    _, rows = cite_block([(src, "", None)])
    send(chat, "\n".join(t), ikb(rows))


def card_make(src):
    path = os.path.join(KB_DIR, *src.split("/"))
    text = read_doc(path)
    if len(text.strip()) < 200:
        return None
    head = text[:9000]
    # суммы и сроки часто в конце или в середине (смета: «итого» внизу) — добавляю строки с деньгами и датами со всего текста
    extra = [ln.strip() for ln in text[9000:].splitlines() if re.search(r"(?i)итог|всего|цен[аы]|сумм|руб|срок|дата", ln) and re.search(r"\d", ln)]
    body = head + ("\n\n…\n" + "\n".join(extra[:80]) if extra else "")
    more = "".join(f"\nПоле «{n}»" + (f" — {h}" if h else "") + "." for n, h in card_fields())
    r = ollama_chat([{"role": "system", "content": "Ты делаешь короткую карточку документа для поиска. Только то, что есть в тексте, "
                      "числа — дословно как в тексте. Чего нет — пустая строка или пустой список." + more},
                     {"role": "user", "content": f"Файл: {src}\n\n{body}"}],
                    keep_alive="5m", fmt=card_schema(), temperature=0, num_predict=2000, num_ctx=MAIN_CTX)
    try:
        card = json.loads(r.get("content") or "{}")
    except ValueError:  # длинная таблица сумм не уместилась в ответ — ещё раз, коротко
        r = ollama_chat([{"role": "system", "content": "Короткая карточка документа: не больше 8 сумм и 8 дат, самые главные. "
                          "Только то, что есть в тексте, числа дословно."}, {"role": "user", "content": f"Файл: {src}\n\n{head[:6000]}"}],
                        keep_alive="5m", fmt=card_schema(), temperature=0, num_predict=2000, num_ctx=MAIN_CTX)
        card = json.loads(r.get("content") or "{}")
    return card_check(card, text)


def cards_loop():
    """фоном, когда никто не пишет: карточки для новых и изменённых документов базы"""
    bg_access()
    time.sleep(90)
    while True:
        CARD_EVENT.wait(1800)
        CARD_EVENT.clear()
        try:
            data = cards_load()
            for src, mt in sorted(KB["files"].items()):
                if ((data.get(src) or {}).get("mtime") == mt and (data.get(src) or {}).get("sig", "") == card_sig()) \
                        or src.endswith(KB_NOTES) or scenes_in(src) or is_private(src):
                    continue
                while ACTIVE[0] > 0 or STATE.get("game") or bd_should_wait():  # человек пишет, играет или шар держит голос — подождать
                    time.sleep(20)
                t = time.time()
                try:
                    card = card_make(src)
                except Exception as e:
                    log("карточка: не вышла", src, e)
                    card = None
                data[src] = {"mtime": mt, "card": card, "sig": card_sig()}
                for gone in [f for f in data if f not in KB["files"]]:
                    data.pop(gone, None)
                tmp = KB_CARDS + ".tmp"
                json.dump(data, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
                os.replace(tmp, KB_CARDS)
                log("карточка:", src, "готова" if card else "пропущена", f"{time.time() - t:.0f} с")
        except Exception as e:
            log("карточки: ошибка", e)


GEAR_Q = re.compile(r"(?i)(техник|оборудован|аренд|прибор|свет\b|камер[аыу]?\b|что (взять|нужно|понадоб)).{0,80}(сценари|сцен)"
                    r"|(сценари|сцен).{0,80}(техник|оборудован|аренд|прибор|понадоб)")
PRICE_Q = re.compile(r"(?i)сколько стои|цен[аыу]\b|залог|прайс|стоимост|смен[аыу]\b.{0,20}(стои|₽|руб)")


def gear_context(query):
    """«какая техника нужна по сценарию»: все сцены (шапка, текст, разметка) + каталог из базы — сразу в контекст,
    без вызова инструмента (модель иначе пишет «сейчас выгружу» и не выгружает)"""
    rows = scene_select({})
    if not rows:
        return ""
    ql = query.lower()
    docs = list(dict.fromkeys(r["doc"] for r in rows))
    named = [d for d in docs if any(w in d.lower() for w in re.findall(r"[а-яёa-z]{4,}", ql) if w not in ("сценарий", "сценарию", "сцены", "серия"))]
    if named:
        rows = [r for r in rows if r["doc"] in named]
    parts, total = [], 0
    for r in rows:
        tags = "; ".join(f"{BD_NAME.get(c, c)}: {', '.join(v)}" for c, v in r["tags"].items() if v)
        body = re.sub(r"\s+", " ", r["text"])[:700]
        part = f"Сцена {r['n']} ({proj_of(r['doc'])[0]}, {proj_of(r['doc'])[1]}): {body}" + (f"\nРазметка: {tags}" if tags else "")
        if total + len(part) > 9000:
            parts.append(f"(дальше ещё {len(rows) - len(parts)} сцен — не влезли; спроси по номерам)")
            break
        parts.append(part)
        total += len(part)
    cat = [c for _, c in kb_search("прайс-каталог оборудования: позиция, категория, цена смены, залог, что входит", k=8)
           if c["src"].lower().endswith((".xlsx", ".csv"))]
    return ("СЦЕНАРИЙ ПО СЦЕНАМ (все сцены уже здесь, инструмент script_scenes для этого вопроса не нужен):\n" + "\n\n".join(parts)
            + ("\n\nКАТАЛОГ ТЕХНИКИ ИЗ БАЗЫ:\n" + "\n".join(f"[{c['src']}]\n{c['text']}" for c in cat) if cat else "")
            + "\n\nКак отвечать: пройди сцены по порядку; для каждой — какая техника из каталога нужна (код и позиция) и почему, "
              "по тому, что происходит в сцене (ночь, дождь, вода, машина, высокая точка, трюк). Бери только позиции из каталога; "
              "если нужного в каталоге нет — так и скажи. В конце — общий список позиций с ценой смены. Не выдумывай цены.")


def kb_context(query):
    hits = kb_search(query)
    gear = gear_context(query) if GEAR_Q.search(query or "") and module_on("scenes") else ""
    if PRICE_Q.search(query or "") and not any(c["src"].lower().endswith((".xlsx", ".csv")) for _, c in hits):
        words = {w.lower() for w in re.findall(r"[A-Za-zА-Яа-яЁё0-9-]{3,}", query)} - {"сколько", "стоит", "смена", "смены", "цена", "залог", "что", "входит", "аренду", "аренда"}
        scored_ = []
        for c in KB["chunks"]:  # прайс — таблица: ищу строку с названием позиции прямо по словам, смысловой поиск её не любит
            if c["src"].lower().endswith((".xlsx", ".csv")) and kb_ok(c["src"]):
                n_ = sum(1 for w in words if w in c["text"].lower())
                if n_:
                    scored_.append((n_, c))
        extra = [(1.0, c) for n_, c in sorted(scored_, key=lambda x: -x[0])[:2]]
        hits = extra + hits[:max(0, 5 - len(extra))]  # «сколько стоит» — прайс в выдачу, даже если мануал похож больше
    hits = [(s_, c) for s_, c in hits if owner_ok() or not is_private(c["src"])]  # второй замок: закрытое — только хозяину
    if gear:
        if owner_ok() and any(is_private(d_) for d_ in bd_docs()):
            CUR.kb_priv = True
        log("база: техника по сценарию — сцены и каталог в контекст")
        return ("БАЗА ЗНАНИЙ ПРОЕКТА — проверенные записи.\n\n" + gear), list(dict.fromkeys(c["src"] for _, c in hits))[:3]
    if not hits:
        return None, []
    blocks = [f"[{c['src']}{(' — ' + c['head']) if c['head'] else ''}]\n{c['text']}" for _, c in hits]
    npriv = sum(1 for _, c in hits if is_private(c["src"]))
    log("база: нашёл", [(c["src"], s) for s, c in hits if not is_private(c["src"])], f"+ закрытых кусков: {npriv}" if npriv else "")
    srcs = list(dict.fromkeys(c["src"] for _, c in hits))
    priv_mark(srcs)
    cards = [card_text(f) for f in srcs]
    cards = [c for c in cards if c]
    if cards:  # выжимка документа целиком: номер, цена, сроки — даже если они в другом куске, чем нашёл поиск
        blocks.insert(0, "КАРТОЧКИ ДОКУМЕНТОВ (выжимка, числа сверены с текстом):\n" + "\n\n".join(cards))
    return (("БАЗА ЗНАНИЙ ПРОЕКТА" if STUDIO else "БАЗА ЗНАНИЙ ПЕТРА") + " — проверенные записи. Если они отвечают на вопрос, опирайся на них, а не на свою память, "
            "и в конце ответа назови источник в квадратных скобках. Если записи не по теме — игнорируй их молча.\n\n"
            + "\n\n---\n\n".join(blocks)), srcs


# ---------- закрытые документы: видит только хозяин и только в личном чате (2026-12-06) ----------
# Список — kb_private_list.json рядом с bot.py (только на этой машине, в git и на GitHub не попадает): путь, размер и sha256
# каждого файла. Снимок делает tools/kb_private_snapshot.py один раз; файл переименовали или перенесли — узнаём по sha256.
# Плюс всё в knowledge/_private/ — туда ложится «запомни» про закрытые документы. Новые файлы в список сами не попадают:
# для них обычные права (папки гостей и т.д.). У заказчика (STUDIO) режим выключен, KB_PRIVATE=0 выключает и у автора.
KB_PRIVATE_LIST = os.path.join(HERE, "kb_private_list.json")
KB_PRIVATE_DIR = "_private"
PRIVATE_MODE = not STUDIO and ENV.get("KB_PRIVATE", "1") != "0"
PRIV = {"paths": set()}


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def priv_refresh(files=None):
    """пересобрать набор закрытых путей: по пути из списка, а переименованный или перенесённый файл — по sha256"""
    if not PRIVATE_MODE:
        PRIV["paths"] = set()
        return PRIV["paths"]
    try:
        d = json.load(open(KB_PRIVATE_LIST, encoding="utf-8"))
        items = [x for x in d.get("files", []) if isinstance(x, dict) and isinstance(x.get("path"), str)]
    except FileNotFoundError:
        items = []
    except Exception as e:
        log("закрытые: список не прочитался, оставляю прошлый —", type(e).__name__)
        return PRIV["paths"]  # лучше прошлый список, чем открыть всё
    files = kb_files() if files is None else files
    paths = {x["path"] for x in items if x["path"] in files}
    lost = [x for x in items if x["path"] not in files and x.get("sha256")]
    if lost:
        want, sizes = {x["sha256"] for x in lost}, {x.get("size") for x in lost}
        for f in files:
            if f in paths:
                continue
            p = os.path.join(KB_DIR, *f.split("/"))
            try:
                if (None in sizes or os.path.getsize(p) in sizes) and _sha256(p) in want:
                    paths.add(f)
            except OSError:
                pass
    PRIV["paths"] = paths
    return paths


def is_private(src):
    if not PRIVATE_MODE or not src:
        return False
    s_ = str(src).replace("\\", "/")
    return s_.split("/")[0] == KB_PRIVATE_DIR or s_ in PRIV["paths"]


def owner_ok():
    """закрытое можно: хозяин в личном чате (или в своём приложении) либо фоновый поток с bg_access()"""
    return bool(getattr(CUR, "owner_ok", False))


def private_chat(msg, uid):
    ch = (msg or {}).get("chat") or {}
    if ch.get("type"):
        return ch["type"] == "private"
    return ch.get("id") == uid or is_app(ch.get("id"))


def owner_chat(chat):
    """личный чат хозяина: Telegram-личка (id чата = id хозяина) или его приложение"""
    try:
        cid = int(str(chat)[4:]) if is_app(chat) else int(chat)
    except (TypeError, ValueError):
        return False
    return cid in owners()


def bg_access():
    """фоновый поток (индекс, разметка, карточки) видит всю базу, включая закрытое; наружу он сам ничего не отдаёт"""
    CUR.kbs, CUR.owner_ok = None, True


def lname(src):
    """имя документа для журнала: закрытые — без названия"""
    return "[закрытый]" if is_private(src) else src


def priv_mark(srcs):
    """в ответ идёт закрытое — поиск в интернете в этом ходе выключен"""
    if any(is_private(x) for x in srcs or ()):
        CUR.kb_priv = True


PRIV_STOP = {"сценарий", "сценария", "серия", "серии", "версия", "финал", "final", "draft", "драфт", "правки", "голос",
             "мама", "папа", "женщина", "мужчина", "девушка", "парень", "ведущий", "диктор", "все", "титр", "титры"}
_PKEYS = {"for": None, "keys": (set(), set(), set())}


def priv_keys():
    """(слова из названий закрытых файлов, основы имён персонажей, номера сцен) — чтобы узнать «запомни» про них"""
    import sqlite3
    sig = (frozenset(PRIV["paths"]), scenes_count())
    if _PKEYS["for"] == sig:
        return _PKEYS["keys"]
    words, names, nums = set(), set(), set()
    for f in PRIV["paths"]:
        stem = os.path.splitext(os.path.basename(f))[0].lower()
        words |= {w for w in re.findall(r"[а-яёa-z]{4,}", stem) if w not in PRIV_STOP}
    try:
        db = sqlite3.connect(SCENES_DB)
        for doc, n, speak in db.execute("SELECT doc, n, speak FROM scenes"):
            if doc in PRIV["paths"]:
                nums.add(str(n).lower())
                for nm in (speak or "").split("|"):
                    nm = nm.strip().lower()
                    if len(nm) >= 4 and nm not in PRIV_STOP and " " not in nm:
                        names.add(_stem(nm))
        db.close()
    except Exception:
        pass
    _PKEYS["for"], _PKEYS["keys"] = sig, (words, {n for n in names if len(n) >= 4}, nums)
    return _PKEYS["keys"]


def refs_private(text):
    """заметка ссылается на закрытый документ: слово из его названия, имя персонажа или «сцена N-M»"""
    if not PRIVATE_MODE or not PRIV["paths"]:
        return False
    low = (text or "").lower()
    words, names, nums = priv_keys()
    toks = re.findall(r"[а-яёa-z]{4,}", low)
    if any(t in words for t in toks) or any(t.startswith(n) for t in toks for n in names):
        return True
    return bool(re.search(r"сц", low)) and any(x in nums for x in re.findall(r"\b\d{1,2}-\d{1,3}[а-яa-z]?\b", low))


DOC_Q = re.compile(r"(?i)документ|\bбаз[аеуыо]|сценари|смет|договор|тендер|файл|прайс|извещени")


def photo_asks_docs(text):
    """подпись к фото спрашивает про документы базы — тогда ищем по базе; «что изображено» — нет"""
    return bool(DOC_Q.search(text or "")) or wants_exact(text)


# ---------- песочницы: гость видит только свои папки базы ----------
# CUR.kbs ставится в начале handle/handle_button: None — вся база (хозяин; гость с базой без ограничения),
# [] — ничего (у гостя нет права «База знаний»), ["Соколов"] — только knowledge/Соколов/…
# Фоновые потоки (индекс, разметка, карточки) CUR.kbs не ставят — им видно всё, наружу они ничего не отдают.
def kb_scope(uid, p=None):
    if uid is None or is_admin(uid):
        return None
    p = perms_of(uid) if p is None else p
    if not p or not p.get("kb"):
        return []
    sc = p.get("scope")
    return [x for x in sc if isinstance(x, str) and x] if sc else None


def kb_ok(src):
    if is_private(src) and not owner_ok():  # закрытое — только хозяину в личке; поток без отметки не видит (fail-closed)
        return False
    sc = getattr(CUR, "kbs", None)
    if sc is None:
        return True
    parts = (src or "").replace("\\", "/").split("/")
    return len(parts) > 1 and parts[0] in sc


def kb_folder():
    """папка, куда пишет гость-песочница (его загрузки и «запомни»); None — общая база"""
    sc = getattr(CUR, "kbs", None)
    return sc[0] if sc else None


def kb_dirs():
    """папки верхнего уровня в knowledge — проекты, которые можно открыть гостю"""
    try:
        return sorted(d for d in os.listdir(KB_DIR) if os.path.isdir(os.path.join(KB_DIR, d)) and not d.startswith(".")
                      and d != KB_PRIVATE_DIR)
    except Exception:
        return []


def kb_remember(text, who, folder=None, private=False):
    """→ папка, куда записал (None — общая база, KB_PRIVATE_DIR — закрытая часть)"""
    os.makedirs(KB_DIR, exist_ok=True)
    if not folder and PRIVATE_MODE and (private or refs_private(text)):
        folder = KB_PRIVATE_DIR  # про закрытые документы — в закрытую часть, на GitHub не уходит
    if folder:  # заметки гостя — в его папке, на GitHub не уходят
        os.makedirs(os.path.join(KB_DIR, folder), exist_ok=True)
        p = os.path.join(KB_DIR, folder, KB_NOTES)
    else:
        p = os.path.join(KB_DIR, KB_NOTES)
    new = not os.path.exists(p)
    with open(p, "a", encoding="utf-8") as f:
        if new:
            f.write("# Заметки\n\nФакты, которые просили запомнить через бота.\n")
        f.write(f"\n\n{text.strip()}\n(записал {who}, {time.strftime('%d.%m.%Y')})\n")
    kb_sync()
    if not folder:
        gh_push(KB_NOTES)
    return folder


def kb_save_upload(name, data, folder=None):
    """→ путь в базе («загрузки/x.pdf» или «Соколов/x.pdf» у гостя-песочницы)"""
    name = re.sub(r"[\\/:*?\"<>|]+", "_", name).strip() or f"файл_{int(time.time())}.txt"
    top = folder or "загрузки"
    d = os.path.join(KB_DIR, top)
    os.makedirs(d, exist_ok=True)
    open(os.path.join(d, name), "wb").write(data)
    added, _ = kb_sync()
    rel = top + "/" + name
    # загрузки на GitHub сами не уходят (сценарий мог не распознаться) — только по кнопке «🔒 → 🌐» в «📚 База»
    log("база: файл сохранён только на этой машине", rel)
    return rel


# ---------- синхронизация папки knowledge с GitHub (если в .env есть GITHUB_TOKEN) ----------
# 2026-12-07 (автор, задача от Grok): база пишется НЕ в main кода, а в отдельный закрытый репозиторий только для базы
# (GITHUB_KB_REPO, по умолчанию your-github-login/tiberius-kb) — защита main кода её не ломает.
# На GitHub уходит только разрешённое (белый список, а не угадывание сценариев): заметки «запомни» и файлы, которые
# хозяин отметил кнопкой «🌐» в «📚 База» (kb_public.json рядом с bot.py). Документы — Word, PDF, Final Draft, загрузки —
# по умолчанию остаются только на этой машине: нераспознанный сценарий не уедет.
# Из репозитория кода (GH_REPO) только ЧИТАЕМ карточку продукта knowledge/о_тиберии.md и README — для ответов «о Тиберии».
GH_TOKEN = ENV.get("GITHUB_TOKEN", "")
GH_REPO = ENV.get("GITHUB_REPO", "obscurusinf-lab/tiberius-ai")
KB_REPO = ENV.get("GITHUB_KB_REPO", "your-github-login/tiberius-kb")
GH_DIR = "knowledge"
KB_PUBLIC_LIST = os.path.join(HERE, "kb_public.json")
# 2026-12-08 (автор, GB-42): файлы, которые хозяин снял с GitHub кнопкой «🔒». Раньше, если фоновое удаление на GitHub не прошло,
# следующий gh_pull скачивал файл и сам снова ставил ему 🌐. Такие файлы 🌐 не получают и с GitHub не перезаписываются,
# а неудавшееся удаление повторяется при следующей синхронизации. В гит не попадает.
KB_LOCAL_LIST = os.path.join(HERE, "kb_local.json")
PRODUCT_DOCS = ("README.md", "о_тиберии.md")  # из репозитория кода, только чтение
KB_GH = {"missing": False}  # репозитория базы нет — пишем в журнал один раз, а не на каждую заметку


def gh(method, path, body=None, repo=None):
    req = urllib.request.Request(f"https://api.github.com/repos/{repo or GH_REPO}/{path}", method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {GH_TOKEN}", "Accept": "application/vnd.github+json",
                                          "User-Agent": "tiberius-bot", "Content-Type": "application/json"})
    with TG.open(req, timeout=60) as r:
        return json.loads(r.read() or b"{}")


def gh_quote(p):
    return urllib.parse.quote(f"{GH_DIR}/{p}")


def kb_public():
    """отмеченные хозяином «можно на GitHub» (список путей)"""
    try:
        return set(json.load(open(KB_PUBLIC_LIST, encoding="utf-8")))
    except Exception:
        return set()


def kb_set_public(rel, on):
    pub = kb_public()
    pub.add(rel) if on else pub.discard(rel)
    json.dump(sorted(pub), open(KB_PUBLIC_LIST, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


def kb_local(strict=False):
    """→ {"снято": [файлы, снятые хозяином с GitHub кнопкой 🔒], "ждём": [из них те, про удаление которых хозяину ещё не сказали]}.
    strict=True — битый файл не считаем пустым, а бросаем ошибку (чтобы запись его не затёрла)."""
    try:
        d = json.load(open(KB_LOCAL_LIST, encoding="utf-8"))
    except FileNotFoundError:
        d = {}
    except Exception as e:
        if strict:
            raise
        log("kb_local.json не прочитался:", e)
        d = {}
    if not isinstance(d, dict):
        if strict:
            raise ValueError("kb_local.json: ожидался объект")
        d = {}
    return {"снято": set(d.get("снято") or []), "ждём": set(d.get("ждём") or [])}


def _kb_local_save(d):
    atomic_write(KB_LOCAL_LIST, json.dumps({k: sorted(v) for k, v in d.items()}, ensure_ascii=False, indent=1))


def kb_set_local(rel, on, wait=False):
    """on=True — хозяин снял файл с GitHub (🔒); on=False — снова отправил (🌐). wait — удаление ещё не подтверждено."""
    with file_lock(KB_LOCAL_LIST):
        try:
            d = kb_local(strict=True)
        except Exception as e:
            log("kb_local.json не прочитался — список «снято руками» не меняю:", e)
            return
        if on:
            d["снято"].add(rel)
            if wait:
                d["ждём"].add(rel)
        else:
            d["снято"].discard(rel)
            d["ждём"].discard(rel)
        _kb_local_save(d)


def kb_local_done(rel):
    """удаление с GitHub подтверждено → True, если хозяину ещё не сказали «с GitHub убрал»"""
    with file_lock(KB_LOCAL_LIST):
        try:
            d = kb_local(strict=True)
        except Exception as e:
            log("kb_local.json не прочитался — подтверждение отложено:", e)
            return False
        told = rel in d["ждём"]
        if told:
            d["ждём"].discard(rel)
            _kb_local_save(d)
    return told


def kb_shareable(rel):
    """можно ли файл базы держать на GitHub: только заметки «запомни» и отмеченное хозяином; закрытое и папки гостей — никогда"""
    rel = str(rel).replace("\\", "/")
    if not rel or is_private(rel) or rel in PRODUCT_DOCS:
        return False
    return rel == KB_NOTES or rel in kb_public()


def gh_kb_delete_now(rel):
    """Убрать один файл из репозитория базы прямо сейчас (без фонового потока).
    → True, если файла там больше нет (удалили или его и не было), False — не вышло (сеть, доступ, ошибка GitHub): повторим позже."""
    try:
        try:
            sha = gh("GET", f"contents/{gh_quote(rel)}", repo=KB_REPO).get("sha")
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
            sha = None
            # 404 бывает и когда файла нет, и когда нет самого репозитория или доступа к нему — проверяем репозиторий
            try:
                gh("GET", "git/trees/HEAD?recursive=1", repo=KB_REPO)
            except urllib.error.HTTPError as e2:
                if e2.code == 409:  # пустой репозиторий — файла там точно нет
                    return True
                raise
        if sha:
            gh("DELETE", f"contents/{gh_quote(rel)}", {"message": f"база: удалён {rel}", "sha": sha}, repo=KB_REPO)
        log("github: убран с GitHub", rel, "←", KB_REPO)
        return True
    except urllib.error.HTTPError as e:
        if e.code == 404 and not KB_GH["missing"]:
            KB_GH["missing"] = True
            log(f"github: нет репозитория базы {KB_REPO} или у токена нет к нему доступа — база остаётся только на ноуте")
        elif e.code != 404:
            log("github: не убрал", rel, e)
    except Exception as e:
        log("github: не убрал", rel, e)
    return False


KB_GH_LOCK = threading.RLock()  # выгрузка и удаление одного файла на GitHub — по очереди


def gh_push(rel, delete=False):
    """Выгрузить (или убрать) один файл базы в репозитории базы — в фоне, ошибки только в журнал.
    Удаление файла, снятого хозяином кнопкой 🔒, подтверждается хозяину, когда оно действительно прошло."""
    if not GH_TOKEN or is_private(rel) or (not delete and not kb_shareable(rel)):
        return

    def go():
        import base64
        if delete and rel in kb_local()["снято"]:
            with KB_GH_LOCK:  # хозяин мог снова нажать 🌐, пока поток ждал своей очереди
                if rel not in kb_local()["снято"]:
                    return
                ok = gh_kb_delete_now(rel)
            if ok and kb_local_done(rel):
                kb_tell_owner(f"🔒 «{rel}» — только на этой машине, с GitHub убрал.")
            return
        try:
            with KB_GH_LOCK:
                if not delete and not kb_shareable(rel):
                    return  # пока поток ждал очереди, хозяин снял файл с GitHub (🔒)
                try:
                    sha = gh("GET", f"contents/{gh_quote(rel)}", repo=KB_REPO).get("sha")
                except urllib.error.HTTPError:
                    sha = None
                if delete:
                    if sha:
                        gh("DELETE", f"contents/{gh_quote(rel)}", {"message": f"база: удалён {rel}", "sha": sha}, repo=KB_REPO)
                else:
                    data = open(os.path.join(KB_DIR, rel), "rb").read()
                    body = {"message": f"база: {rel}", "content": base64.b64encode(data).decode()}
                    if sha:
                        body["sha"] = sha
                    gh("PUT", f"contents/{gh_quote(rel)}", body, repo=KB_REPO)
                log("github: выгружен", rel, "→", KB_REPO)
        except urllib.error.HTTPError as e:
            if e.code == 404 and not KB_GH["missing"]:
                KB_GH["missing"] = True
                log(f"github: нет репозитория базы {KB_REPO} или у токена нет к нему доступа — база остаётся только на ноуте")
            elif e.code != 404:
                log("github: не выгрузил", rel, e)
        except Exception as e:
            log("github: не выгрузил", rel, e)
    threading.Thread(target=go, daemon=True).start()


def kb_tell_owner(text):
    o = owner()
    if o:
        try:
            send(o, text)
        except Exception as e:
            log("github: хозяину не сообщил", e)


def kb_retry_removals(remote):
    """синхронизация: повторить удаление с GitHub файлов, снятых хозяином 🔒, если они там ещё есть"""
    if not GH_TOKEN:
        return
    for rel in sorted(kb_local()["снято"]):
        with KB_GH_LOCK:
            if rel not in kb_local()["снято"]:
                continue
            ok = True if GH_DIR + "/" + rel not in remote else gh_kb_delete_now(rel)  # нет на GitHub — уже убран
        if ok and kb_local_done(rel):
            kb_tell_owner(f"🔒 «{rel}» — только на этой машине, с GitHub убрал.")


def _pull_tree(repo, only=None):
    """скачать из repo/knowledge то, чего нет или что новее → число изменённых файлов"""
    import base64
    state_p = os.path.join(HERE, "kb_github.json")
    try:
        allst = json.load(open(state_p, encoding="utf-8"))
    except Exception:
        allst = {}
    if not isinstance(allst.get("repos"), dict):  # старый формат (до 07.12): одно плоское «что видели» — начинаем заново
        allst = {"repos": {}}
    seen = allst["repos"].setdefault(repo, {})
    try:
        tree = gh("GET", "git/trees/HEAD?recursive=1", repo=repo).get("tree", [])
    except urllib.error.HTTPError as e:
        if e.code == 409 and repo == KB_REPO:  # пустой репозиторий базы — качать нечего, но снятое руками там уже отсутствует
            kb_retry_removals(set())
            return 0
        raise
    n = 0
    for t in tree:
        if t["type"] != "blob" or not t["path"].startswith(GH_DIR + "/") or not t["path"].lower().endswith(KB_EXT):
            continue
        rel = t["path"][len(GH_DIR) + 1:]
        if (only and rel not in only) or is_private(rel):  # закрытую часть с GitHub не тянем и не перезаписываем
            continue
        if repo == KB_REPO and rel in kb_local()["снято"]:
            continue  # хозяин снял файл с GitHub кнопкой 🔒 — не скачиваем, не перезаписываем и 🌐 не ставим
        if seen.get(rel) == t["sha"]:
            continue
        blob = gh("GET", f"git/blobs/{t['sha']}", repo=repo)
        data = base64.b64decode(blob["content"])
        p = os.path.join(KB_DIR, *rel.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        if not os.path.exists(p) or open(p, "rb").read() != data:
            open(p, "wb").write(data)
            n += 1
        seen[rel] = t["sha"]
        if repo == KB_REPO and rel != KB_NOTES and rel not in kb_public():
            kb_set_public(rel, True)  # пришло из репозитория базы — значит, там ему и место
    json.dump(allst, open(state_p, "w", encoding="utf-8"), ensure_ascii=False)
    if repo == KB_REPO:
        kb_retry_removals({t["path"] for t in tree if t.get("type") == "blob"})
    return n


def gh_pull():
    """Подтянуть правки с GitHub: базу из репозитория базы и карточку продукта из репозитория кода. Локальные не удаляет."""
    if not GH_TOKEN:
        return 0
    n = 0
    try:
        n += _pull_tree(GH_REPO, only=PRODUCT_DOCS)
    except Exception as e:
        log("github: карточку продукта не подтянул", e)
    try:
        n += _pull_tree(KB_REPO)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            if not KB_GH["missing"]:
                KB_GH["missing"] = True
                log(f"github: нет репозитория базы {KB_REPO} или у токена нет к нему доступа — база остаётся только на ноуте")
        else:
            log("github: не подтянул базу", e)
    except Exception as e:
        log("github: не подтянул базу", e)
    return n


def gh_kb_upload_missing():
    """выгрузить в репозиторий базы разрешённые файлы, которых там ещё нет → сколько отправил"""
    try:
        tree = gh("GET", "git/trees/HEAD?recursive=1", repo=KB_REPO).get("tree", [])
    except urllib.error.HTTPError as e:
        if e.code == 409:  # пустой репозиторий (ни одного коммита) — выгружаем всё разрешённое
            tree = []
        else:
            raise
    remote = {t["path"][len(GH_DIR) + 1:] for t in tree if t["path"].startswith(GH_DIR + "/")}
    up = [f for f in kb_files() if f not in remote and kb_shareable(f)]
    for f in up:
        gh_push(f)
    return len(up)


def set_env(key, value):
    """Записать/заменить строку KEY=value в .env"""
    p = os.path.join(HERE, ".env")
    lines = open(p, encoding="utf-8").read().splitlines() if os.path.exists(p) else []
    lines = [l for l in lines if not l.startswith(key + "=")] + [f"{key}={value}"]
    open(p, "w", encoding="utf-8").write("\r\n".join(lines) + "\r\n")
    ENV[key] = value


def gh_connect(token):
    """Проверить токен, сохранить, выгрузить в репозиторий базы разрешённое, которого там нет, и подтянуть правки"""
    global GH_TOKEN
    old, GH_TOKEN = GH_TOKEN, token
    try:
        gh("GET", "commits/main")  # обновления кода
    except Exception as e:
        GH_TOKEN = old
        return f"Не подключилось: {e}. Проверь, что у токена есть доступ к {GH_REPO} (Contents: Read)."
    set_env("GITHUB_TOKEN", token)
    KB_GH["missing"] = False
    try:
        up = gh_kb_upload_missing()
    except Exception as e:
        got = gh_pull()
        kb_sync()
        return (f"GitHub подключён для обновлений ✅, но к базе {KB_REPO} доступа нет ({e}). Создай закрытый репозиторий "
                f"{KB_REPO} и дай токену право Contents: Read and write на него — база пока только на ноуте. Подтянул: {got}.")
    got = gh_pull()
    kb_sync()
    return (f"GitHub подключён ✅ База — в закрытом {KB_REPO}. Выгружаю: {up} файлов (заметки и отмеченное 🌐), подтянул: {got}. "
            "Документы и сценарии на GitHub не уходят, пока не отметишь их 🌐 в «📚 База».")


def kb_listed():
    """файлы базы, которые можно показать в этом чате (закрытые — только хозяину в личке)"""
    return sorted(f for f in KB["files"] if owner_ok() or not is_private(f))


def kb_view():
    files = kb_listed()
    t = (f"📚 База знаний\n\nФайлов: {len(files)}, кусков текста: {len(KB['chunks'])}.\n"
         + (f"Синхронизация с GitHub ({KB_REPO}): заметки и файлы с 🌐. Остальное — только на этой машине; нажми «🔒», чтобы отправить файл."
            if GH_TOKEN else "GitHub не подключён (нет GITHUB_TOKEN в .env).")
         + "\n\nПополнять: напиши «запомни: …» или пришли файл: Word, PDF, Excel, Final Draft (.fdx), .txt. Сценарий разберу по сценам. Или положи файл в папку knowledge.")
    pub = kb_public()
    can = bool(GH_TOKEN) and owner_ok()
    rows = [[(f"🗑 {f}", f"kbdel:{i}")] + ([(("🌐 на GitHub" if f in pub else "🔒 только тут"), f"kbpub:{i}")]
                                           if can and f != KB_NOTES and not is_private(f) and f not in PRODUCT_DOCS else [])
            for i, f in enumerate(files[:20])]
    rows.append([("🔄 Обновить индекс", "kb:sync")])
    return t, ikb(rows)


# ---------- логика ----------
NAME = "Тиберий"
BOT_USER = ""
TG_OK = {"at": 0.0}  # когда последний раз удалось забрать сообщения из Telegram (менеджер показывает «на связи»)
CHATS = {}  # chat_id -> {"history": [...], "last": (prompt, w, h, idea) | None, "await": None | "draw"}
STATE = {"think": ENV.get("THINK", "1") != "0", "search": ENV.get("SEARCH", "1") != "0",
         "enhance": ENV.get("ENHANCE", "0") == "1", "model": None, "route": ENV.get("ROUTE", "auto"), "game": False,
         "voice_reply": ENV.get("VOICE_REPLY", "1") != "0", "voice": ENV.get("VOICE", "dmitri")}

# права гостей: по умолчанию урезанные — только разговор; хозяин включает остальное кнопками
PERMS = [("chat", "💬 Разговор"), ("draw", "🎨 Рисование"), ("search", "🌐 Поиск в интернете"), ("kb", "📚 База знаний (читать)")]
GUEST_DEFAULT = {"chat": True, "draw": False, "search": False, "kb": False}

B_DRAW, B_AGAIN, B_NEW, B_HELP, B_SET, B_USERS, B_KB = "🎨 Нарисовать", "🔁 Ещё вариант", "🧹 Новый разговор", "❓ Помощь", "⚙️ Настройки", "👥 Доступ", "📚 База"
B_CHATS = "🗂 Чаты"
B_MS = "🛠 Мастерская"  # только хозяин
B_ROOM = "🗨 Комната ИИ"  # только хозяин, при ISSUE_CHAT_TOKEN (2026-12-03)


# ---------- общие файлы: замок между процессами + атомарная запись ----------
# Такой же блок лежит в app.py (его командная строка работает без bot.py) — правьте оба одинаково.
# bot.py и app.py — разные процессы, поэтому замок — файл «<имя>.lock» (fcntl на Linux/macOS, msvcrt на Windows), а не threading.Lock.
import contextlib
try:
    import fcntl as _fcntl
except ImportError:  # Windows
    _fcntl = None
try:
    import msvcrt as _msvcrt
except ImportError:
    _msvcrt = None
_FLOCK_T, _FLOCK_G = {}, threading.Lock()


class StoreError(Exception):
    """файл не прочитался (антивирус, обрыв записи) — менять и сохранять его сейчас нельзя, иначе затрём список"""


@contextlib.contextmanager
def file_lock(path, timeout=20):
    """замок на файл между потоками и процессами; внутри одного потока вложенный вход безопасен"""
    with _FLOCK_G:
        ent = _FLOCK_T.setdefault(path, [threading.RLock(), 0])
    if not ent[0].acquire(timeout=timeout):
        raise StoreError(f"замок {os.path.basename(path)} занят дольше {timeout} с")
    try:
        ent[1] += 1
        fh = None
        if ent[1] == 1:
            fh = open(path + ".lock", "a+b")
            end = time.time() + timeout
            while True:
                try:
                    if _fcntl:
                        _fcntl.flock(fh.fileno(), _fcntl.LOCK_EX | _fcntl.LOCK_NB)
                    elif _msvcrt:
                        fh.seek(0)
                        _msvcrt.locking(fh.fileno(), _msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.time() > end:
                        fh.close()
                        raise StoreError(f"замок {os.path.basename(path)} (другой процесс) занят дольше {timeout} с")
                    time.sleep(0.02)
        try:
            yield
        finally:
            if fh is not None:
                try:
                    if _fcntl:
                        _fcntl.flock(fh.fileno(), _fcntl.LOCK_UN)
                    elif _msvcrt:
                        fh.seek(0)
                        _msvcrt.locking(fh.fileno(), _msvcrt.LK_UNLCK, 1)
                finally:
                    fh.close()
    finally:
        ent[1] -= 1
        ent[0].release()


def atomic_write(path, text):
    """записать файл целиком: свой временный файл у каждого писателя, затем os.replace (читатель видит старое или новое целиком)"""
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass
        for i in range(10):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:  # Windows: файл в этот миг читают
                if i == 9:
                    raise
                time.sleep(0.05 * (i + 1))
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def read_text_retry(path, tries=5):
    """прочитать файл; FileNotFoundError — как есть, остальное — несколько попыток, потом StoreError"""
    err = None
    for i in range(tries):
        try:
            with open(path, encoding="utf-8") as f:
                return f.read()
        except FileNotFoundError:
            raise
        except OSError as e:
            err = e
            time.sleep(0.05 * (i + 1))
    raise StoreError(f"{os.path.basename(path)}: {err!r}")


def read_json_strict(path, tries=4):
    """JSON-файл → объект; нет файла → FileNotFoundError; не читается или не JSON → StoreError (а не пустой словарь)"""
    err = None
    for i in range(tries):
        txt = read_text_retry(path)
        try:
            return json.loads(txt)
        except ValueError as e:
            err = e
            time.sleep(0.05 * (i + 1))
    raise StoreError(f"{os.path.basename(path)}: не JSON ({err})")


_GOOD = {}  # последнее удачно прочитанное: если файл вдруг не прочитался, показываем его, а не пустоту


def owners():
    """администраторы: owner.txt — id через перенос строки (вход в приложение и Telegram — разные id одного человека)"""
    try:
        ids = [int(x) for x in re.split(r"[\s,]+", read_text_retry(OWNER_FILE)) if x.strip().lstrip("-").isdigit()]
        _GOOD["owners"] = ids
        return list(ids)
    except FileNotFoundError:
        return []
    except Exception as e:
        log("ERROR owner.txt не прочитался — беру прошлое значение:", repr(e)[:200])
        return list(_GOOD.get("owners", []))


def owner():
    """главный администратор; для сообщений в Telegram — тот, у кого id из Telegram (приложенческие id ≥ 10**12)"""
    ids = owners()
    tg_ids = [i for i in ids if i < 10 ** 12]
    return (tg_ids or ids or [None])[0]


def is_admin(uid):
    return uid in owners()


def _claim_once(path, uid):
    """создать файл-отметку ровно один раз (O_EXCL): два человека с одной одноразовой ссылкой администратора — прошёл один"""
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return False
    with os.fdopen(fd, "w") as f:
        f.write(str(uid))
    return True


def add_owner(uid):
    with file_lock(OWNER_FILE):
        try:
            ids = [int(x) for x in re.split(r"[\s,]+", read_text_retry(OWNER_FILE)) if x.strip().lstrip("-").isdigit()]
        except FileNotFoundError:
            ids = []  # не прочитался по другой причине → StoreError наружу, файл не трогаем
        if uid not in ids:
            atomic_write(OWNER_FILE, "\n".join(str(i) for i in ids + [uid]))
            _GOOD["owners"] = ids + [uid]


# ---------- гости ----------
def _users_read():
    """users.json под замком или для чтения → {id: …}; нет файла → перенос из allowed.txt (под замком); не читается → StoreError"""
    try:
        d = read_json_strict(USERS_FILE)
    except FileNotFoundError:
        with file_lock(USERS_FILE):
            try:
                d = read_json_strict(USERS_FILE)
            except FileNotFoundError:
                d = {}
                try:  # перенос из старого allowed.txt
                    for line in open(ALLOWED_FILE, encoding="utf-8"):
                        parts = line.strip().split(None, 1)
                        if parts and parts[0].lstrip("-").isdigit():
                            d[parts[0]] = {"name": parts[1] if len(parts) > 1 else "", "perms": dict(GUEST_DEFAULT)}
                except FileNotFoundError:
                    pass
                atomic_write(USERS_FILE, json.dumps(d, ensure_ascii=False, indent=1))
    if not isinstance(d, dict):
        raise StoreError("users.json: ожидался объект")
    try:
        return {int(k): v for k, v in d.items()}
    except (ValueError, AttributeError) as e:
        raise StoreError(f"users.json: {e!r}")


def load_users():
    """только чтение. Не прочитался → в журнал и последний удачный список (а не пустой: пустым его потом не перезапишут)"""
    try:
        d = _users_read()
        _GOOD["users"] = d
        return dict(d)
    except Exception:
        log("ERROR users.json не прочитался — показываю прошлый список, ничего не сохраняю", traceback.format_exc())
        return dict(_GOOD.get("users", {}))


def save_users(d):
    """записать весь список (под замком, атомарно). Менять список — через users_tx(): он читает и пишет под одним замком"""
    with file_lock(USERS_FILE):
        atomic_write(USERS_FILE, json.dumps({str(k): v for k, v in d.items()}, ensure_ascii=False, indent=1))
    _GOOD["users"] = dict(d)


@contextlib.contextmanager
def users_tx():
    """with users_tx() as us: … — прочитать, поменять и записать под одним замком (между потоками и процессами).
    Файл не прочитался → StoreError, ничего не записано. Исключение внутри → тоже не записываем. Не менялось → не пишем."""
    with file_lock(USERS_FILE):
        d = _users_read()
        before = json.dumps({str(k): v for k, v in d.items()}, sort_keys=True)
        yield d
        if json.dumps({str(k): v for k, v in d.items()}, sort_keys=True) != before:
            atomic_write(USERS_FILE, json.dumps({str(k): v for k, v in d.items()}, ensure_ascii=False, indent=1))
        _GOOD["users"] = dict(d)


KNOCKED = {}  # id -> имя: стучались без доступа


def to_chat(uid):
    """куда писать человеку: id из Telegram — в Telegram, номер приложения (≥ 10**12) — в его чат приложения"""
    return f"app:{uid}" if isinstance(uid, int) and uid >= 10 ** 12 else uid


def app_knock(uid, name):
    """новое устройство в приложении просит доступ — спросить всех администраторов: в Telegram и в их чатах приложения"""
    KNOCKED[uid] = name
    kb = ikb([[("✅ Пустить", f"allow:{uid}"), ("❌ Нет", f"no:{uid}")]])
    for a in owners():
        try:
            send(to_chat(a), f"🚪 Стучится {name} — новое устройство в приложении. Права потом — в «👥 Доступ».", kb)
        except Exception:
            pass


def person(frm):
    name = " ".join(x for x in (frm.get("first_name"), frm.get("last_name")) if x) or "без имени"
    return name + (f" @{frm['username']}" if frm.get("username") else "")


def perms_of(uid):
    if is_admin(uid):
        return {k: True for k, _ in PERMS}
    u = load_users().get(uid)
    return None if u is None else {**GUEST_DEFAULT, **u.get("perms", {})}


# ---------- клавиатуры ----------
def can_draw():
    """у заказчика рисование есть, только если при установке выбрали хоть одну модель картинок"""
    return module_on("draw") and (not STUDIO or any(ENV.get(k) for k in ("UNET", "QWEN_UNET", "KLEIN_UNET", "Q25_UNET", "QE_UNET")))


def main_kb(uid):
    p = perms_of(uid) or {}
    rows = []
    if p.get("draw") and can_draw():
        rows.append([B_DRAW, B_AGAIN])
    if is_admin(uid) and not STUDIO:
        rows.append([B_MS, B_ROOM] if globals().get("ISSUE_TOKEN") else [B_MS])
    rows.append([B_NEW, B_CHATS, B_HELP])
    if is_admin(uid):
        rows.append([B_SET, B_KB] if STUDIO and not TG_ON else [B_SET, B_USERS, B_KB])  # у заказчика без Telegram люди добавляются командой app.py adduser; с Telegram — приглашениями
    return {"keyboard": [[{"text": t} for t in r] for r in rows], "resize_keyboard": True, "is_persistent": True}


def ikb(rows):
    """кнопки под сообщением; «https://…» вместо данных — кнопка-ссылка"""
    return {"inline_keyboard": [[({"text": t, "url": d} if str(d).startswith("https://") else {"text": t, "callback_data": d}) for t, d in r] for r in rows]}


def send(chat, text, kb=None):
    for i in range(0, len(text), 4000):
        part = text[i:i + 4000]
        last = i + 4000 >= len(text)
        params = {"chat_id": chat, "text": part}
        if kb and last:
            params["reply_markup"] = kb
        tg("sendMessage", **params)


def edit(chat, mid, text, kb=None):
    params = {"chat_id": chat, "message_id": mid, "text": text}
    if kb:
        params["reply_markup"] = kb
    try:
        tg("editMessageText", **params)
    except urllib.error.HTTPError as e:
        if e.code != 400:  # 400 — «сообщение не изменилось»
            raise


def plain(t):
    """Telegram показывает markdown звёздочками — убрать разметку"""
    t = re.sub(r"\*\*(.+?)\*\*", r"\1", t, flags=re.S)
    t = re.sub(r"__(.+?)__", r"\1", t, flags=re.S)
    t = re.sub(r"(?m)^#{1,6}\s*", "", t)
    t = re.sub(r"(?m)^(\s*)[*-]\s+", r"\1• ", t)
    t = re.sub(r"(?<![\w*])\*(\S[^*\n]*?)\*(?![\w*])", r"\1", t)
    return t


def chat_system_en():
    s_ = T(CHAT_SYSTEM_RU, "en")
    if STUDIO:  # как русская у заказчика: без автора и его ноутбука
        s_ = s_.replace("on his laptop (RTX 5070 Ti Laptop GPU, 12 GB)", "on the computer where you are installed").replace(
            "If the owner is wrong", "If the person is wrong")
    return s_


def help_text(uid):
    p = perms_of(uid) or {}
    a = []
    if p.get("chat"):
        a.append("💬 Просто пиши — отвечу" + (", а факты проверю в интернете." if p.get("search") and STATE["search"] and module_on("search") else "."))
    if p.get("draw") and can_draw():
        a.append("🎨 «Нарисовать» — опиши картинку словами, можно по-русски. Под готовой картинкой — кнопки: ещё вариант, другой формат.\n"
                 "   Слово «пиксель» — пиксель-арт, «текстура» — бесшовная текстура. Надпись пиши в кавычках: «С Новым годом».")
        a.append("🖼 Пришли фото с подписью, что с ним сделать: «в стиле аниме» — перерисую целиком, «убери человека слева» / «сделай куртку красной» — поправлю точечно.")
        a.append("🔀 Под картинкой можно перерисовать другой моделью: Qwen Image (основная: лучшее качество и надписи), FLUX.2 klein (быстрая, ~3 с, можно в игру) или Z-Image.")
    if p.get("chat"):
        a.append("🤔 Под ответом бывает кнопка «Обдумать ответ» — тот же вопрос, но модель сначала порассуждает: медленнее (~20–60 с), "
                 "зато точнее и реже выдумывает. Если ответ и так был с размышлением, кнопки нет.")
    a.append("🧹 «Новый разговор» — начнём с чистого листа; прошлый сохранится. 🗂 «Чаты» — вернуться к любому, с историей и контекстом. Разговоры общие для Telegram и приложений.")
    if is_admin(uid):
        a.append("⚙️ «Настройки» — модель, раздумья, поиск.\n👥 «Доступ» — кого пускать и что им можно.")
        a.append("🛠 «Мастерская» — игра, сайт или программа по описанию простыми словами. Я пишу код, сам проверяю в браузере и чиню; "
                 "дальше «Поправить» — одно замечание, один дубль. /msbench — тест: сколько из 20 детских игр модель делает рабочими.")
        a.append("📊 /stats — скорость последнего ответа (токенов в секунду), какой мозг отвечал, видеокарта и память. В приложении то же — экран «Приборы» в меню.")
        a.append("📚 «База» — твоя база знаний: «запомни: …» добавляет факт, присланный файл .txt/.md/.pdf — документ. Отвечая, я сначала смотрю туда и называю источник.")
    tpl = HELP
    if lang_of(uid) == "en":  # английский шаблон; строки умений переведёт tr() на выходе
        tpl = T(HELP_RU, "en")
        if STUDIO:
            tpl = tpl.replace("I live on the owner's computer and work without the cloud", "I work on this computer, without the cloud").replace(
                "The laptop has to be on.", "The computer I'm installed on has to be on.")
    return tpl.format(name=NAME, abilities="\n".join(a))


def brain_line(short=False):
    """для настроек: кто отвечает сейчас, с движком.
    Qwen4 жив — «Qwen4 35B, обычная — llama.cpp» или «Qwen4 35B, без цензуры — llama.cpp»
    (вариант только если вторая модель есть). Сервер лёг — «отвечает запасная из Ollama — Gemma 4 12B».
    Движок Ollama — «Gemma 4 12B — Ollama». «(авто)» на полной строке, если модель не выбирали руками"""
    if LLM_ENGINE == "llamacpp" and llama_ok():
        if uncensored_on():
            return QWEN4_LABEL + (", без цензуры — llama.cpp" if brain_shown() == "uncensored" else ", обычная — llama.cpp")
        return QWEN4_LABEL + " — llama.cpp"
    name = model_label(cur_model())
    auto = "" if short or chosen_chat_model() else " (авто)"
    if LLM_ENGINE == "llamacpp":
        return "отвечает запасная из Ollama — " + name + auto
    return name + " — Ollama" + auto


def settings_view():
    on = lambda b: "✅" if b else "❌"
    text = (f"⚙️ Настройки\n\nМодель: {brain_line()}" +
            "\n\n🤔 Раздумья — думать перед ответом: умнее, но дольше."
            "\n🌐 Поиск — проверять факты в интернете."
            "\n✨ Улучшать промпт — расписывать короткую идею перед рисованием (модель может отказаться от откровенного)."
            + ("\n" + upd_warning() if STUDIO and UPDATE_URL else "")
            + ("\n📡 Отчёт о состоянии — раз в 6 часов разработчику уходит, исправна ли программа: версия, видеокарта и память, "
               "список моделей, итог самопроверки, имя помощника. Документы, вопросы и ответы — никогда." if STUDIO and FLEET_URL else "") +
            "\n🎛 Кто рисует — авто: картинки, надписи и правки фото → Qwen Image, для игры → FLUX.2 klein (лицензия позволяет), перерисовка фото в стиле → Z-Image.")
    kb = ikb([[(f"🧠 Модель: {brain_line(True)}", "set:models")]]
             + ([[(brain_button(), "set:brain")]] if uncensored_on() else [])
             + [[(f"🤔 Раздумья {on(STATE['think'])}", "set:think"), (f"🌐 Поиск {on(STATE['search'])}", "set:search")],
              [(f"✨ Улучшать промпт {on(STATE['enhance'])}", "set:enhance")],
              [(f"🔊 Голосом на голосовые {on(STATE['voice_reply'])}", "set:voice_reply"),
               (f"🗣 Голос: {VOICES.get(STATE['voice'], STATE['voice'])}", "set:voice")],
              [("📱 Мой вход в приложение", "app:me"), ("🩺 Самопроверка", "health")],
              [("⬇️ Обновления" + (f" — есть {SUPD['latest']}" if SUPD["latest"] and _ver(SUPD["latest"]) > _ver(CODE_VERSION) else ""), "supd:check")] if STUDIO
              else [("⬇️ Обновиться с GitHub", "upd:check")],
              *([[("⬇️ Проверять обновления у автора: " + ("вкл" if upd_on() else "выкл"), "supd:" + ("off" if upd_on() else "on"))]]
                if STUDIO and UPDATE_URL else []),
              *([[("📡 Отчёт о состоянии разработчику: " + ("вкл" if ENV.get("FLEET_REPORT", "1") != "0" else "выкл"), "set:fleet")]]
                if STUDIO and FLEET_URL else []),
              [(("🎬 Уступить видеокарту монтажу: " if STUDIO else "🎮 Режим игры: ") + ("ВКЛ — видеокарта свободна" if STATE["game"] else "выкл"), "set:game")],
              [("🎛 Кто рисует: " + {"auto": "авто", "k": "только FLUX.2 klein", "z": "только Z-Image", "q": "только Qwen Image 2.1", "p": "только Qwen 2512 / Edit 2511"}.get(STATE["route"], "авто"), "set:route")],
              *([] if _comfy_ok() else [[("🎨 Запустить рисовалку", "set:comfy")]])])
    return text, kb


def models_view():
    """кто отвечает — первая строка текста, не кнопка: обычную и без цензуры переключает своя кнопка в настройках.
    При llama.cpp ниже запасные Ollama: точка у них не ставится, выбранная подписана «запасная».
    bge-m3 и прочие эмбеддинги не показываем — это поиск по базе, не разговор"""
    names = [n for n in (installed() or []) if not _embed_name(n)]
    fallback = LLM_ENGINE == "llamacpp"
    text = "Какая модель отвечает:" + "\n" + "● " + brain_line(True)
    if fallback:
        text += "\n\n" + "Запасные модели (Ollama)"
    picked = chosen_chat_model()
    rows = []
    for n in names:
        if fallback:
            label = n + " — запасная" if picked == n else n
        else:
            label = ("● " if picked == n else "") + n
        rows.append([(label, "model:" + n)])
    if fallback:
        auto = "🔄 Авто (лучшая из списка)" + ("" if picked else " — запасная")
    else:
        auto = "🔄 Авто (лучшая из списка)" + (" ●" if not picked else "")
    rows.append([(auto, "model:auto")])
    rows.append([("← Назад", "set:back")])
    return text, ikb(rows)


INVITE_DAYS = 7
INVITE_KINDS = {"chat": ("💬 только разговор", {"chat": True, "draw": False, "search": False}),
                "draw": ("💬 + 🎨 рисование", {"chat": True, "draw": True, "search": False}),
                "all": ("всё: 💬 🎨 🌐", {"chat": True, "draw": True, "search": True})}


def _prune(d):
    now = time.time()
    return {k: v for k, v in d.items() if isinstance(v, dict) and v.get("exp", 0) > now and not v.get("used")}


def load_invites():
    """только чтение: действующие приглашения ({} если файла нет или он не читается)"""
    try:
        return _prune(read_json_strict(INVITES_FILE))
    except FileNotFoundError:
        return {}
    except Exception:
        log("ERROR invites.json не прочитался", traceback.format_exc())
        return {}


@contextlib.contextmanager
def invites_tx():
    """with invites_tx() as d: … — приглашения под замком; не прочитался → StoreError, не записываем"""
    with file_lock(INVITES_FILE):
        try:
            d = _prune(read_json_strict(INVITES_FILE))
        except FileNotFoundError:
            d = {}
        yield d
        atomic_write(INVITES_FILE, json.dumps(d, ensure_ascii=False, indent=1))


def save_invites(d):
    with file_lock(INVITES_FILE):
        atomic_write(INVITES_FILE, json.dumps(d, ensure_ascii=False, indent=1))


def new_invite(kind):
    code = uuid.uuid4().hex[:12]
    with invites_tx() as d:
        d[code] = {"kind": kind, "perms": INVITE_KINDS[kind][1], "exp": time.time() + INVITE_DAYS * 86400}
    return code


def use_invite(code, uid, name):
    """одноразовая ссылка: под замком приглашение достаётся ровно один раз (замок приглашений → замок гостей, всегда в этом порядке)"""
    with invites_tx() as d:
        inv = d.pop(code, None)
        if not inv:
            return None
        with users_tx() as us:  # сбой записи гостя → приглашение не списано
            us[uid] = {"name": name, "perms": dict(inv["perms"])}
    return inv


def invite_message(code, kind):
    link = f"https://t.me/{BOT_USER}?start={code}"
    share = "https://t.me/share/url?" + urllib.parse.urlencode({"url": link, "text": f"Заходи к моему локальному ИИ — {NAME}. Ссылка одноразовая."})
    text = (f"🔗 Приглашение ({INVITE_KINDS[kind][0]})\n\n{link}\n\n"
            f"Одноразовое, действует {INVITE_DAYS} дней. Кто откроет — сразу получит доступ, тебе придёт уведомление.")
    kb = {"inline_keyboard": [[{"text": "📤 Отправить в Telegram", "url": share}], [{"text": "← К доступу", "callback_data": "users"}]]}
    return text, kb


def users_view():
    us = load_users()
    rows = [[(f"👤 {v.get('name') or k}", f"user:{k}")] for k, v in us.items()]
    pend = APP.knocks_pending() if APP else {}  # стуки из приложения живут в knocks.json (их могли решить в программе Tiberius)
    knock = {k: v for k, v in {**KNOCKED, **pend}.items() if k not in us and not is_admin(k) and (k < 10 ** 12 or k in pend)}
    rows += [[(f"➕ Пустить: {v or k}", f"allow:{k}"), ("❌", f"no:{k}")] for k, v in knock.items()]
    rows.append([("🔗 Пригласить по ссылке", "inv")])
    text = "👥 Доступ\n\n" + ("Гости — нажми, чтобы настроить права." if us else "Гостей пока нет.")
    if knock:
        text += "\nНиже — кто стучался."
    text += "\n\n🔗 Пригласить — одноразовая ссылка: открыл и сразу в деле. Или человек сам пишет боту — тебе придёт кнопка «Пустить»."
    return text, ikb(rows)


def user_view(i):
    u = load_users().get(i)
    if not u:
        return "Нет такого гостя.", ikb([[("← Назад", "users")]])
    p = {**GUEST_DEFAULT, **u.get("perms", {})}
    rows = [[(f"{label} {'✅' if p[k] else '❌'}", f"perm:{i}:{k}")] for k, label in PERMS]
    sc = [x for x in (p.get("scope") or []) if x]
    note = ""
    if p.get("kb"):
        rows.append([(f"📁 Видит: {', '.join(sc) if sc else 'всю базу'}", f"scope:{i}")])
        note = (f"\n\n📁 Из базы видит только: {', '.join(sc)}. Его файлы и «запомни» попадают туда же."
                if sc else "\n\n⚠️ Видит ВСЮ базу — все документы и сценарии. Чтобы ограничить, нажми «📁 Видит».")
    has = APP and APP.login_of(i)
    rows.append([(("📱 Новый пароль для приложения" if has else "📱 Выдать вход в приложение"), f"appw:{i}")])
    rows.append([("🚫 Убрать доступ", f"deny:{i}")])
    rows.append([("← Назад", "users")])
    return f"👤 {u.get('name') or i} (id {i})\nЧто ему можно:{note}", ikb(rows)


def scope_name(u, i):
    """имя папки-песочницы гостя по его имени: «Соколов @sokolov» → «Соколов»"""
    nm = re.sub(r"@\S+", "", u.get("name") or "").strip()
    nm = re.sub(r'[\\/:*?"<>|.]+', " ", nm).strip()[:40]
    return nm or f"гость {i}"


def scope_view(i):
    u = load_users().get(i)
    if not u:
        return "Нет такого гостя.", ikb([[("← Назад", "users")]])
    sc = set((u.get("perms") or {}).get("scope") or [])
    dirs = kb_dirs()
    rows = [[(f"{'✅' if d in sc else '▫️'} {d}", f"scopet:{i}:{n}")] for n, d in enumerate(dirs[:30])]
    own = scope_name(u, i)
    if own not in dirs:
        rows.append([(f"➕ Своя папка «{own}»", f"scopet:{i}:new")])
    rows.append([("🌐 Вся база" + (" ✅" if not sc else ""), f"scopet:{i}:all")])
    rows.append([("← Назад", f"user:{i}")])
    t = (f"📁 Что из базы видит {u.get('name') or i}\n\nПапки в knowledge — отметь нужные. Гость видит только их: поиск, сцены, разметку, "
         "карточки, «Открыть документ». Его загрузки и «запомни» попадают в первую отмеченную папку.\n"
         "«Вся база» — без ограничений, кроме закрытых документов: их видит только хозяин." if PRIVATE_MODE else
         f"📁 Что из базы видит {u.get('name') or i}\n\nПапки в knowledge — отметь нужные. Гость видит только их: поиск, сцены, разметку, "
         "карточки, «Открыть документ». Его загрузки и «запомни» попадают в первую отмеченную папку.\n"
         "«Вся база» — без ограничений, включая все сценарии.")
    return t, ikb(rows)


# ---------- рисование ----------
def models_ready(engine="z", src=None):
    """True/False — есть ли файлы модели; None — ComfyUI не отвечает. Для «p» с src — модель правки (Edit 2511)"""
    try:
        info = http_json(LOCAL, f"{COMFY}/object_info/UNETLoader", timeout=15)
        names = info["UNETLoader"]["input"]["required"]["unet_name"][0]
        if engine == "p":
            clips = http_json(LOCAL, f"{COMFY}/object_info/CLIPLoader", timeout=15)["CLIPLoader"]["input"]["required"]["clip_name"][0]
            vaes = http_json(LOCAL, f"{COMFY}/object_info/VAELoader", timeout=15)["VAELoader"]["input"]["required"]["vae_name"][0]
            loras = http_json(LOCAL, f"{COMFY}/object_info/LoraLoaderModelOnly", timeout=15)["LoraLoaderModelOnly"]["input"]["required"]["lora_name"][0]
            unet, lora = (QE_UNET, QE_LORA) if src else (Q25_UNET, Q25_LORA)
            return unet in names and lora in loras and Q25_CLIP in clips and Q25_VAE in vaes
        if engine == "k":
            vaes = http_json(LOCAL, f"{COMFY}/object_info/VAELoader", timeout=15)["VAELoader"]["input"]["required"]["vae_name"][0]
            return KLEIN_UNET in names and KLEIN_VAE in vaes
        if engine == "q":
            clips = http_json(LOCAL, f"{COMFY}/object_info/CLIPLoader", timeout=15)["CLIPLoader"]["input"]["required"]["clip_name"][0]
            vaes = http_json(LOCAL, f"{COMFY}/object_info/VAELoader", timeout=15)["VAELoader"]["input"]["required"]["vae_name"][0]
            return QWEN_UNET in names and QWEN_CLIP in clips and QWEN_VAE in vaes
        return UNET in names
    except urllib.error.URLError:
        return None


ENGINES = {"k": "FLUX.2 klein", "z": "Z-Image", "q": "Qwen Image", "p": "Qwen Image 2512"}
PREFER_COMMERCIAL = ENV.get("QWEN_PREFER") == "commercial" or STUDIO  # у заказчика — сначала Apache-версии


def ename(engine, src=None):
    return "Qwen Edit 2511" if engine == "p" and src else ENGINES[engine]


def qwen_pick(src=None):
    """«Qwen» для распределителя → какая из установленных: 2.1 (некоммерческая, быстрее) или 2512/Edit 2511 (Apache)"""
    order = ("p", "q") if PREFER_COMMERCIAL else ("q", "p")
    return next((e for e in order if models_ready(e, src)), order[0])
KLEIN_UNET = ENV.get("KLEIN_UNET", "flux-2-klein-4b-fp8.safetensors")
KLEIN_VAE = "flux2-vae.safetensors"
FMT = {"w": (1344, 768), "s": (1024, 1024), "t": (768, 1344)}


def draw_kb(engine, src=None, overlay=False):
    others = [e for e in (("z", "q", "p") if src else ("k", "z", "q", "p")) if e != engine and (e not in ("q", "p") or models_ready(e, src))]
    rows = [[("🔁 Ещё вариант", "again")]] + [[(f"🔀 {ename(e, src)}", f"swap:{e}") for e in others]] if len(others) > 2 else \
        [[("🔁 Ещё вариант", "again")] + [(f"🔀 {ename(e, src)}", f"swap:{e}") for e in others]]
    if src and engine == "z":
        rows.append([("➖ Ближе к оригиналу", "str:-"), ("➕ Сильнее", "str:+")])
    if not src:
        rows.append([("▭ Широкая", "fmt:w"), ("◻ Квадрат", "fmt:s"), ("▯ Вертикальная", "fmt:t")])
    rows.append([("📝 Промпт", "prompt"), ("📎 PNG без сжатия", "png")] + ([("✍️ Надпись шрифтом", "ovl")] if overlay else []))
    return ikb(rows)


PHOTO_HINT = ("Что сделать с фото? Напиши словами, например:\n"
              "• в стиле аниме / акварель / пиксель-арт — перерисую целиком (Z-Image)\n"
              "• убери человека слева / сделай куртку красной / добавь снег — точечная правка (Qwen Image)")


def tg_file(file_id):
    if str(file_id).startswith("app-file:"):
        return APP.file_bytes(file_id)
    path = tg("getFile", file_id=file_id, http_timeout=30)["result"]["file_path"]

    return retry(lambda: tg_open(f"file/bot{TOKEN}/{path}", timeout=60))


# ---------- распределитель: какая модель рисует ----------
TEXT_RE = re.compile(r"надпис|текст(?!ур)|написа|напиши|подпис|открытк|поздрав|логотип|\bлого\b|вывеск|плакат|постер|обложк|баннер|этикетк|слоган|заголов|буквы|инфографик|\bменю\b|[«\"“].+[»\"”]", re.I)
FAST_RE = re.compile(r"текстур|пиксел|pixel|спрайт|тайл|tile|иконк|для игры|игров|диктатор", re.I)
EDIT_RE = re.compile(r"убер|удали|сотри|замени|поменя|перекрас|измени|добав|встав|верни|сними|надень|переодень|сделай .{0,20}(цвет|красн|син|зелён|зелен|чёрн|черн|бел|желт|жёлт)|без\s|вместо|фон\b|на фоне|улыб|открой глаза|закрой", re.I)
STYLE_RE = re.compile(r"в стиле|стиль|акварел|аниме|anime|мульт|комикс|маслом|масл|пиксел|скетч|карандаш|набросок|импрессион|ван гог|пикассо|3d|рисунок|картин", re.I)
QUOTE_RE = re.compile(r"[«\"“]([^»\"”]{1,80})[»\"”]")

ROUTER_SYSTEM = ("You route image requests. Answer with exactly one word.\n"
                 "For a request WITHOUT a source photo: 'text' if the image must contain readable words/letters "
                 "(poster, card, sign, logo, caption, quote), otherwise 'plain'.\n"
                 "For a request WITH a source photo: 'edit' if it asks to change/remove/add specific things while keeping the rest, "
                 "'restyle' if it asks to redraw the whole photo in another style.")


INTENT_SYSTEM = ("Decide if the user is asking you to CREATE/DRAW an image right now (a request or command), "
                 "or just talking/asking/explaining something that merely mentions images or generation. "
                 "Answer exactly one word: draw or talk.")


def wants_image(t):
    """Похожая на «нарисуй» фраза — правда просьба нарисовать, или разговор о картинках?"""
    low = t.lower().strip()
    if re.match(r"^(нарисуй|сгенерируй|сгенери|изобрази|создай|сделай|покажи|draw|намалюй|запили)\b", low):
        return True  # повелительное начало — точно просьба
    narrative = re.search(r"\b(когда|если|почему|зачем|как\s|я\s+(генер|рису|дела|созда)|генерю|генерирую|рисую|делаю|мне нужно|хочу объяснить|сначала|потом)\b", low)
    if len(low.split()) <= 8 and not narrative and not low.endswith("?"):
        return True  # короткая просьба без рассказа
    try:  # спорно — спросить модель одним словом
        ans = (ollama_chat([{"role": "system", "content": INTENT_SYSTEM}, {"role": "user", "content": t}],
                           temperature=0, num_predict=3).get("content") or "").lower()
        log("намерение:", ans.strip(), "|", said(t))
        return "draw" in ans
    except Exception as e:
        log("намерение не определил:", e)
        return not narrative


# «картинка/рисунок» в STYLE_RE ловит и «в этой картинке ошибка» — для решения «обработать или обсудить» берём строже
STYLE_STRICT_RE = re.compile(STYLE_RE.pattern.replace("|рисунок", "").replace("|картин", "") + r"|(в|как|под) (картин|рисун)", re.I)
# это про содержимое картинки: прочитать, объяснить, разобрать ошибку — обсуждаем, а не рисуем
DISCUSS_RE = re.compile(r"ошибк|скрин|снимок экрана|что (тут|здесь|там|на (ней|нём|нем|картинке|фото|скрине))|что (это|за)\b|"
                        r"прочитай|прочти|распознай|переведи|объясни|расскажи|опиши|посмотри|глянь|почему|как (исправить|починить|решить)|"
                        r"что (написано|значит|делать)|помоги|разбер|текст", re.I)
EDIT_VERB_RE = re.compile(r"\b(убер|удали|сотри|замени|поменя|перекрас|измени|добав|встав|сними|надень|переодень|перерису|нарису|сделай)", re.I)


def is_image_instr(t):
    """Похоже ли на команду обработать картинку (а не на вопрос/реплику о ней)"""
    low = t.lower().strip()
    if low.endswith("?") and not re.search(r"\b(можешь|сможешь|сделаешь|перерису|нарису)", low):
        return False
    if DISCUSS_RE.search(low) and not re.match(r"\s*(убер|удали|сотри|замени|поменя|перекрас|перерису|нарису|сделай (её|ее|его|в стиле|как))", low):
        return False  # «в этой картинке ошибка», «прочитай, что тут» — разговор о картинке
    return bool(STYLE_STRICT_RE.search(low) or EDIT_VERB_RE.search(low))


def route(idea, photo=False):
    """→ ('z'|'q', причина). Сначала правила, в спорных случаях — языковая модель одним словом"""
    if STATE["route"] in ("k", "z", "q", "p"):
        return ("z" if photo and STATE["route"] == "k" else STATE["route"]), "вручную"
    if photo:
        e, st = bool(EDIT_RE.search(idea)), bool(STYLE_RE.search(idea))
        if e != st:
            return ("q", "правка") if e else ("z", "перерисовка")
    else:
        if TEXT_RE.search(idea):
            return "q", "надпись"
        if FAST_RE.search(idea):
            return "k", "для игры"  # Apache 2.0 — можно в игру (у Qwen лицензия некоммерческая)
        return "q", "обычная картинка"
    try:
        free_comfy()
        ans = (ollama_chat([{"role": "system", "content": ROUTER_SYSTEM},
                            {"role": "user", "content": ("[photo attached] " if photo else "") + idea}],
                           keep_alive=0, temperature=0, num_predict=5).get("content") or "").strip().lower()
        log("распределитель:", ans)
        if "edit" in ans or "text" in ans:
            return "q", "решила модель"
    except Exception as e:
        log("распределитель не ответил:", e)
    return ("z" if photo else "q"), "решила модель"


# ---------- надпись шрифтом поверх картинки ----------
FONTS = [r"C:\Windows\Fonts\segoeuib.ttf", r"C:\Windows\Fonts\arialbd.ttf", r"C:\Windows\Fonts\arial.ttf"]


def overlay_text(png, text):
    import io
    from PIL import Image, ImageDraw, ImageFont
    im = Image.open(io.BytesIO(png)).convert("RGB")
    W, H = im.size
    d = ImageDraw.Draw(im)
    font_path = next((f for f in FONTS if os.path.exists(f)), None)
    size = int(H * 0.11)
    while size > 12:
        font = ImageFont.truetype(font_path, size) if font_path else ImageFont.load_default()
        words, lines, cur = text.split(), [], ""
        for w_ in words:  # перенос строк по ширине
            t = (cur + " " + w_).strip()
            if d.textlength(t, font=font) <= W * 0.88 or not cur:
                cur = t
            else:
                lines.append(cur)
                cur = w_
        lines.append(cur)
        if len(lines) * size * 1.2 <= H * 0.4 and all(d.textlength(l, font=font) <= W * 0.92 for l in lines):
            break
        size = int(size * 0.9)
    y = int(H * 0.06)
    for line in lines:
        tw = d.textlength(line, font=font)
        d.text(((W - tw) / 2, y), line, font=font, fill="white", stroke_width=max(2, size // 12), stroke_fill="black")
        y += int(size * 1.2)
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()


def strip_quotes(idea):
    """Для рисования без текста: убрать саму надпись из запроса, оставить место под неё"""
    t = re.sub(r"(?i)(,?\s*(с|со)\s+)?(надпис\w*|текст\w*|словами|подпис\w*|слоганом|заголовком)?\s*[«\"“][^»\"”]*[»\"”]", "", idea)
    t = re.sub(r"(?i)открытк\w*", "праздничная иллюстрация", t)
    return t.strip(" ,") + ", detailed festive illustration, rich decorations, calm empty background area in the upper third"


def make_prompt(idea):
    low = idea.lower()
    if STATE["enhance"]:
        prompt = write_prompt(idea)
        if re.match(r"(?i)\s*(i can.?t|i cannot|i'm sorry|sorry|я не могу|извини)", prompt):
            log("модель отказалась писать промпт — рисую по исходному тексту")
            prompt = idea
        return prompt
    prompt = idea
    if "пиксел" in low or "pixel" in low:
        prompt += ", pixel art, 16-bit game sprite, limited palette, crisp pixels, no anti-aliasing"
    if "текстур" in low or "texture" in low:
        prompt += ", seamless tileable texture, flat top-down view, even lighting, no perspective"
    return prompt


def draw(chat, c, prompt, w, h, idea=None, src=None, denoise=1.0, engine="z", why="", overlay=None):
    ready = models_ready(engine, src)
    if ready is None:
        send(chat, "Запускаю рисовалку (ComfyUI) — это до пары минут, картинка придёт сама.")
        if time.time() - SERVICES["comfy_at"] > 60:
            SERVICES["comfy_at"] = 0.0
        if ensure_comfy():
            ready = models_ready(engine, src)
    if ready is None:
        why = diag_comfy(fix=True)
        if any("заработал" in x for x in why):
            ready = models_ready(engine, src)
        if ready is None:
            send(chat, "ComfyUI так и не запустился." + ("\n" + "\n".join("• " + x for x in why) if why else "") +
                 "\nПолная проверка — «⚙️ Настройки → 🩺 Самопроверка».")
            return
    if ready is None:
        return
    if engine == "k" and src:
        engine = "z"  # фото перерисовывает Z-Image
        ready = models_ready("z")
    if not ready:  # нет этой модели — беру любую установленную (у заказчика может стоять только часть)
        alt = next((e for e in (("p", "q", "z") if src else ("k", "z", "p", "q")) if e != engine and models_ready(e, src)), None)
        if alt:
            send(chat, f"{ename(engine, src)} не установлена — рисую на {ename(alt, src)}.")
            engine, ready = alt, True
    if not ready:
        send(chat, "Модель для картинок ещё не установлена. Попробуй позже.")
        return
    seed = random.randint(1, 2**31)
    c["last"] = {"prompt": prompt, "w": w, "h": h, "idea": idea, "src": src, "denoise": denoise, "engine": engine, "overlay": overlay}
    action(chat, "upload_photo")
    t0 = time.time()
    png = comfy_render(prompt, w, h, seed, src, denoise, engine)
    if overlay:
        try:
            png = overlay_text(png, overlay)
        except Exception as e:
            log("надпись не наложилась:", e)
    cap = (f"{idea}\n\n" if idea else "") + f"🎨 {ename(engine, src)}" + (f" ({why})" if why else "") + f" · ⏱ {time.time() - t0:.0f} c"
    if src and engine == "z":
        cap += f" · сила {int(denoise * 100)}%"
    quoted = QUOTE_RE.search(idea or "")
    c["png"] = png  # оригинал — по кнопке «📎 PNG»
    tg_photo(chat, png, cap, kb=draw_kb(engine, src, overlay=bool(quoted) and not overlay))


TEXT_NOTE_Z = "⚠️ {} пишет надписи с ошибками, особенно по-русски. Надпись в кавычках («…») наложу ровным шрифтом сам."
TEXT_NOTE_Q = "✍️ Надпись рисует Qwen Image. Если выйдет криво — кнопка «✍️ Надпись шрифтом» под картинкой."


def redraw(chat, c, L):
    draw(chat, c, L["prompt"], L["w"], L["h"], L["idea"], L["src"], L["denoise"], L.get("engine", "z"), "", L.get("overlay"))


def start_draw(chat, c, idea, engine=None, why=""):
    if engine is None:
        engine, why = route(idea)
        if engine == "q":
            engine = qwen_pick()
    if engine in ("q", "p") and not models_ready(engine):
        engine, why = "z", "Qwen ещё не установлена"
    if engine == "k" and not models_ready("k"):
        engine = "z"
    quoted = QUOTE_RE.search(idea)
    note = ""
    if TEXT_RE.search(idea):
        note = "\n\n" + (TEXT_NOTE_Q.replace("Qwen Image", ENGINES[engine]) if engine in ("q", "p") else TEXT_NOTE_Z.format(ENGINES[engine]))
    send(chat, f"🎨 Рисую на {ENGINES[engine]}…" + note)
    action(chat, "typing")
    if engine in ("z", "k") and quoted:  # Z-Image / klein: рисуем без текста, надпись — шрифтом
        draw(chat, c, make_prompt(strip_quotes(idea)), *size_for(idea), idea=idea, engine=engine, why=why, overlay=quoted.group(1))
    else:
        draw(chat, c, make_prompt(idea), *size_for(idea), idea=idea, engine=engine, why=why)


UNDRESS_RE = re.compile(r"(раздень|раздев|раздеть|раздет|обнаж|голы[йем]|гол(ая|ую|ой)|нагишом|топлес|topless|nude|naked|undress|"
                        r"без\s+(одежды|белья|трус|лифчик|купальник)|сним\w*\s+(с\s+(неё|нее|него|них)|одежд|костюм|плать|трус|лифчик|бель|купальник|футболк|майк|юбк|штан))", re.I)


def process_photo(chat, c, file_id, instr, engine=None):
    if UNDRESS_RE.search(instr or ""):
        # на присланном фото — реальный человек: раздевать нельзя ни для кого, включая хозяина
        log("фото: отказ (раздеть человека на фото)")
        send(chat, "Раздевать людей на присланных фото не буду — там реальный человек. Другие правки — пожалуйста.")
        return
    if engine is None:
        engine, why = route(instr, photo=True)
        if engine == "q":
            engine = qwen_pick(src=True)
    else:
        why = "вручную"
    if engine in ("q", "p") and not models_ready(engine, True):
        engine, why = "z", "Qwen ещё не установлена"
    send(chat, "🖌 " + (f"Правлю фото на {ename(engine, True)}…" if engine in ("q", "p") else "Перерисовываю фото на Z-Image…"))
    name = comfy_upload(tg_file(file_id), f"tg_{chat}_{int(time.time())}.jpg")
    c["photo"] = file_id
    draw(chat, c, instr if engine in ("q", "p") else make_prompt(instr), 1024, 1024, idea=instr, src=name, denoise=0.7, engine=engine, why=why)


_DV = r"(сдела|созда|сгенер|генер|покаж|нарису|изобраз|нарисова|сфотограф|запили|намалюй|скинь|пришли|давай)"
_DN = r"(картин|изображ|рисун|фото|фотк|арт|портрет|пиксел|текстур|спрайт|иконк|постер|обои|открытк|плакат|логотип|аватар|аву|селфи)"
DRAW_RE = re.compile(rf"\b{_DV}\w*\b.{{0,25}}\b{_DN}|\b{_DN}\w*\b.{{0,40}}\b{_DV}")


# ---------- голос: Whisper (распознавание, на процессоре) + Piper (синтез) + ffmpeg ----------
import subprocess, tempfile
VOICE_DIR = ENV.get("VOICE_DIR", r"C:\AI\voice")
VOICES = {"dmitri": "Дмитрий", "denis": "Денис"}
NOWIN = 0x08000000 if os.name == "nt" else 0  # без чёрного окна на каждый вызов


def _find(name):
    for root, _, files in os.walk(VOICE_DIR):
        if name in files:
            return os.path.join(root, name)
    return None


def voice_tools():
    """→ dict путей или None, если чего-то не хватает"""
    t = {"ffmpeg": _find("ffmpeg.exe"), "whisper": _find("whisper-cli.exe"), "piper": _find("piper.exe"),
         "model": os.path.join(VOICE_DIR, "ggml-large-v3-turbo-q8_0.bin")}
    return t if all(t.values()) and os.path.exists(t["model"]) else None


def _run(args, inp=None, timeout=180):
    r = subprocess.run(args, input=inp, capture_output=True, timeout=timeout, creationflags=NOWIN)
    if r.returncode != 0:
        raise RuntimeError(f"{os.path.basename(args[0])}: {r.stderr.decode('utf-8', 'replace')[-300:]}")
    return r.stdout


WHISPER = {"proc": None, "port": int(ENV.get("WHISPER_PORT", "8178")), "lock": threading.Lock(),
           "last": 0.0, "busy": 0}  # last — когда голосом пользовались; busy — идёт распознавание, процесс не убивать
WHISPER_IDLE = 15 * 60  # без голоса модель выгружаем: в памяти она держит несколько гигабайт


def whisper_up():
    try:
        with LOCAL.open(f"http://127.0.0.1:{WHISPER['port']}/", timeout=2):
            return True
    except urllib.error.HTTPError:
        return True  # отвечает — значит жив
    except Exception:
        return False


def whisper_server(t):
    """поднять whisper-server, если он ещё не слушает. Уже запущенный — тот же, второй не стартуем.
    После старта бота сам не висит: его зовут запись и распознавание, простой выгружает."""
    with WHISPER["lock"]:
        if whisper_up():
            WHISPER["last"] = time.time()
            return True
        srv = os.path.join(os.path.dirname(t["whisper"]), "whisper-server.exe")
        if not os.path.exists(srv):
            return False
        log("голос: запускаю whisper-server")
        WHISPER["last"] = time.time()
        WHISPER["proc"] = subprocess.Popen([srv, "-m", t["model"], "-l", "ru", "--host", "127.0.0.1", "--port", str(WHISPER["port"]),
                                            "-bs", "1", "-bo", "1", "-t", str(min(12, os.cpu_count() or 4))],
                                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NOWIN)
        for _ in range(90):
            time.sleep(1)
            if whisper_up():
                WHISPER["last"] = time.time()
                return True
        return False


def _whisper_alive():
    proc = WHISPER.get("proc")
    if proc is not None and proc.poll() is None:
        return True
    return whisper_up()


def _whisper_kill():
    """закрыть и наш процесс, и чужой на том же порту. Замок WHISPER уже взят."""
    proc = WHISPER.get("proc")
    WHISPER["proc"] = None
    if proc is not None and proc.poll() is None:
        try:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except Exception:
                proc.kill()
        except Exception as e:
            log("голос: не закрыл процесс whisper —", e)
    if whisper_up():  # процесс с прошлого запуска бота: наш Popen его уже не помнит, а порт он держит
        kill_port(WHISPER["port"])
    WHISPER["last"] = 0.0


def whisper_hold(on):
    """распознавание идёт: простой не тикает и процесс не убиваем"""
    with WHISPER["lock"]:
        if on:
            WHISPER["busy"] = WHISPER.get("busy", 0) + 1
        else:
            WHISPER["busy"] = max(0, WHISPER.get("busy", 0) - 1)
        WHISPER["last"] = time.time()


def whisper_arm():
    """нажали микрофон или открыли шар: грузить модель, пока человек говорит.
    GigaAM сама на видеокарте — заранее не трогаем, запасной whisper поднимет распознавание, если он понадобится."""
    if (ENV.get("STT_ENGINE") or "whisper").strip().lower() == "gigaam":
        return False
    with WHISPER["lock"]:
        WHISPER["last"] = time.time()

    def go():
        t = voice_tools()
        if not t:
            return
        try:
            whisper_server(t)
        except Exception as e:
            log("голос: whisper-server не стартовал", e)
    threading.Thread(target=go, daemon=True, name="whisper-arm").start()
    return True


def whisper_reap(now=None):
    """выгрузить whisper, если голосом не пользуются дольше 15 минут.
    last == 0 и процесс жив — хвост прошлого запуска: закрыть сразу. Пока идёт распознавание — не трогать."""
    now = time.time() if now is None else now
    with WHISPER["lock"]:
        if WHISPER.get("busy"):
            return False
        if not _whisper_alive():
            return False
        last = WHISPER.get("last") or 0.0
        if last and now - last < WHISPER_IDLE:
            return False
        _whisper_kill()
        log("голос: whisper-server выгружен — простой" if last else "голос: whisper-server выгружен — прошлый запуск")
        return True


def whisper_idle_loop():
    while True:
        time.sleep(30)
        try:
            whisper_reap()
        except Exception as e:
            log("голос: не выгрузил whisper —", e)


def whisper_boot():
    """старт бота: модель заранее не грузим. Хвост прошлого запуска закрыть и дальше следить за простоем."""
    try:
        whisper_reap()
    except Exception as e:
        log("голос: не закрыл старый whisper-server", e)
    if not WHISPER.get("watch"):
        WHISPER["watch"] = True
        threading.Thread(target=whisper_idle_loop, daemon=True, name="whisper-idle").start()


def stt_prompt(lang="ru"):
    """подсказка распознаванию: имена, которые оно должно узнавать"""
    if lang == "en":
        return f"Conversation with {_tr_en(NAME)}."
    return f"Разговор с {NAME}." if STUDIO else f"Разговор с {NAME}. Тиберий."


def stt_server(wav, lang="ru"):
    boundary = uuid.uuid4().hex
    fields = {"response_format": "text", "language": "en" if lang == "en" else "ru", "prompt": stt_prompt(lang)}
    parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode("utf-8") for k, v in fields.items()]
    parts += [f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="a.wav"\r\nContent-Type: audio/wav\r\n\r\n'.encode(),
              open(wav, "rb").read(), f"\r\n--{boundary}--\r\n".encode()]
    req = urllib.request.Request(f"http://127.0.0.1:{WHISPER['port']}/inference", data=b"".join(parts),
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    with LOCAL.open(req, timeout=300) as r:
        return r.read()


def stt_gpu(wav, lang="ru"):
    """распознать на видеокарте через сервер голоса (whisper-large-v3-turbo) → текст или None, если сервера/модели нет"""
    st = espeech_up()
    if (st is None and os.path.exists(TTS_PY)) or (st is not None and st.get("ver") != tts_ver()):
        st = espeech_ready()  # не запущен или со старым кодом — поднять/заменить
    if not (st and st.get("stt")):
        return None
    try:
        t = time.time()
        q = urllib.parse.quote(stt_prompt(lang))
        req = urllib.request.Request(f"http://127.0.0.1:{TTS_SRV['port']}/stt?prompt={q}" + ("&lang=en" if lang == "en" else ""),
                                     data=open(wav, "rb").read(),
                                     headers={"Content-Type": "audio/wav"})
        with LOCAL.open(req, timeout=120) as r:
            text = json.loads(r.read()).get("text") or ""
        log("голос: распознал на видеокарте за", round(time.time() - t, 1), "с")
        return text
    except Exception as e:
        log("голос: распознавание на видеокарте не вышло —", e, "— распознаю на процессоре")
        return None


TALK_STOP = {}  # чат → когда нажали «закончить разговор»; всё, что начато раньше, бросаем
TALK_CTX = int(ENV.get("TALK_CTX", "4096"))      # короткий контекст разговора: меньше памяти и быстрее чтение
TALK_STEPS = int(ENV.get("TALK_STEPS", "4"))     # шаги голоса в разговоре: 8 — ~2 с на фразу (16 — ~4 с)


class TalkSpeaker:
    """озвучка по ходу: как только модель дописала предложение — оно уходит в голос, остальное догоняет.
    Первый кусок — одно предложение (быстрее зазвучит), дальше — по 2 предложения или от 80 знаков."""

    def __init__(self, chat, since, stop_at=None):
        self.chat, self.since, self.stop_at = chat, since, stop_at
        self.buf, self.off, self.sent, self.cut = "", 0, 0, False
        self.q = _queue.Queue()
        self.t0 = time.time()
        self.th = threading.Thread(target=self._run, daemon=True, name="talk-speaker")
        self.th.start()

    def feed(self, text):
        if self.cut:
            return
        if not text.startswith(self.buf[:self.off]):  # модель начала новый ответ (после поиска) — читаем заново
            self.off = 0
        self.buf = text
        if self.stop_at:
            m = re.search(self.stop_at, text)
            if m:  # «Подробнее:» — дальше только текстом
                self._emit(text[self.off:m.start()], tail=" Подробности — в чате.")
                self.off, self.cut = m.start(), True
                return
        while True:
            rest = text[self.off:]
            ends = [m.end() for m in re.finditer(r"[.!?…]+[»\")]*(?=\s)|\n\s*\n", rest)]
            if not ends:
                return
            need = 1 if self.sent == 0 else 2
            take = None
            for i, e in enumerate(ends):
                if i + 1 >= need or e >= 80:
                    take = e
                    break
            if take is None:
                return
            self._emit(rest[:take])
            self.off += take

    def _emit(self, chunk, tail=""):
        chunk = tts_text(chunk).strip()
        if re.search(r"\w", chunk):
            self.q.put(chunk + tail)
            self.sent += 1
        elif tail:
            self.q.put(tail.strip())
            self.sent += 1

    def finish(self, answer):
        if not self.cut:
            self.feed(answer)  # ответ пришёл целиком (без потока) или в нём остался «Подробнее:» — разобрать так же
        if not self.cut:
            rest = answer[self.off:] if answer.startswith(self.buf[:self.off]) else ("" if self.off else answer)
            self._emit(rest)
        self.q.put(None)

    def _run(self):
        first = True
        while True:
            ch = self.q.get()
            if talk_stopped(self.chat, self.since):  # перебили или закрыли шар: шару — «конец», чтобы он перестал отбрасывать куски
                APP.talk(self.chat, None, True)
                return
            if ch is None:  # всё сказано — шар вернётся слушать, когда доиграет
                APP.talk(self.chat, None, True)
                return
            try:
                wav = tts(ch, "wav", TALK_STEPS, **_vl(lang_of(self.chat)))
            except Exception as e:
                log("голос: не озвучил", e)
                APP.talk(self.chat, None, True, "Не смог озвучить — ответ текстом в чате.")
                return
            if talk_stopped(self.chat, self.since):
                APP.talk(self.chat, None, True)
                return
            APP.talk(self.chat, wav, False)
            if first:
                first = False
                log("голос: первая фраза через", round(time.time() - self.t0, 1), "c от начала ответа")


class TalkStopped(Exception):
    pass


def talk_stop(chat):
    TALK_STOP[chat] = time.time()
    log("голос: разговор закрыт — ответ бросаю")


def talk_stopped(chat, since):
    return TALK_STOP.get(chat, 0) > since


def talk_model():
    """модель для живого разговора: поменьше, чтобы вместе с распознаванием и голосом поместиться в видеокарту целиком
    (Gemma 8 ГБ + распознавание 1,6 + голос 3,4 в 12 ГБ не влезают — часть уходит в оперативку, и всё тормозит)"""
    m = ENV.get("TALK_MODEL") or "qwen3.5:9b"  # Qwen 9B: на ~1 с быстрее Gemma и влезает с голосом; точные вопросы всё равно — основной моделью
    return m if m in installed() else cur_model()


def _loaded_models():
    try:
        return [x.get("name") for x in http_json(LOCAL, f"{OLLAMA}/api/ps", timeout=5).get("models", [])]
    except Exception:
        return []


def talk_state():
    """готов ли разговор: распознавание, голос и модель разговора в памяти (шар пишет «Готовлю голос…», пока нет)"""
    st = espeech_up()
    if not st:
        if not os.path.exists(TTS_PY):  # живого голоса нет — говорим запасным (Piper), ждать нечего
            return {"ready": True, "voice": False}
        return {"ready": False, "starting": True}
    voice = bool(st.get("loaded")) and (bool(st.get("stt_loaded")) or not st.get("stt")) and st.get("tts_warm", True)
    llm = voice_qwen4() or talk_model() in _loaded_models()  # голос на Qwen4: модель разговора — сам llama-server
    return {"ready": voice and llm, "voice": voice, "llm": llm, "warm": bool(TALK_WARM.get("done"))}


TALK_WARM = {"done": False, "hot": 0.0}
TALK_UI = ENV.get("TALK_UI", "0") == "1"  # шар разговора в приложении: на 12 ГБ живого разговора не вышло — спрятан, вернём на видеокарте от 24 ГБ
TALK_PRIORITY = TALK_UI and ENV.get("TALK_PRIORITY", "0") == "1"  # шар всегда наготове: голос, распознавание и модель разговора не выгружаются
TALK_HOLD = 7 * 86400 if TALK_PRIORITY else int(ENV.get("TALK_HOLD", "1800"))  # после шара голос и распознавание держим в видеокарте 30 мин (без этого через 5 мин — снова 15 с загрузки)


def TALK_KEEP():
    return -1 if TALK_PRIORITY else "30m"


FILLERS = ["Так.", "Угу.", "Сейчас.", "Секунду.", "Хм, сейчас скажу.", "Да, слушаю.", "Так, смотрю.", "Ага."]


def fillers_dir():
    v = re.sub(r"[^\w-]", "", ENV.get("TTS_VOICE", "") or "voice") or "voice"
    return os.path.join(HERE, "voices_cache", f"fillers_{v}_{TALK_STEPS}")


def talk_fillers():
    """заготовленные короткие отклики голосом Тиберия («Так.», «Угу.») — шар играет один сразу после твоей фразы, пока думает ответ"""
    d = fillers_dir()
    try:
        return [open(os.path.join(d, f), "rb").read() for f in sorted(os.listdir(d)) if f.endswith(".wav")]
    except OSError:
        return []


def fillers_make():
    """озвучить отклики один раз (голос уже прогрет) — дальше они лежат файлами"""
    d = fillers_dir()
    os.makedirs(d, exist_ok=True)
    for i, ph in enumerate(FILLERS):
        p = os.path.join(d, f"{i:02d}.wav")
        if os.path.exists(p):
            continue
        try:
            w = espeech(ph, TALK_STEPS)
            if w:
                open(p, "wb").write(w)
        except Exception as e:
            log("голос: отклик не озвучил —", e)
            return


def talk_rewarm_loop():
    """приоритет шара: после рисования или большой модели — вернуть голос и модель разговора, как только видеокарта свободна минуту"""
    while True:
        time.sleep(20)
        if not TALK_PRIORITY or STATE.get("game") or not TALK_WARM.get("rewarm"):
            continue
        if ACTIVE[0] > 0 or time.time() - TALK_WARM.get("big", 0) < 60 or GPU_LOCK.held():
            continue
        TALK_WARM["rewarm"] = False
        log("голос: шар в приоритете — возвращаю голос и модель разговора")
        talk_warm()


def voice_sleep(why=""):
    """голос, разогретый для шара, выгрузить: видеокарта нужна рисованию или большой модели. В разговоре (последние 2 мин) — не трогаем"""
    if not TALK_WARM.get("hot") or time.time() - TALK_WARM.get("last", 0) < 120:
        return
    TALK_WARM["hot"] = 0.0
    TALK_WARM["rewarm"] = TALK_PRIORITY
    try:
        http_json(LOCAL, f"http://127.0.0.1:{TTS_SRV['port']}/unload", {}, timeout=30)
        log("голос: выгрузил из видеокарты —", why)
    except Exception:
        pass


def talk_warm():
    """открыли шар: видеокарту — разговору. Рисовалку и большие модели убрать; модель разговора, распознавание и голос — загрузить
    и держать (30 минут простоя модель, 5 минут — голос). cpu-whisper тоже начинает грузиться, пока человек говорит."""
    if STATE.get("game"):
        return
    whisper_arm()

    def go():
        TALK_WARM["done"] = False
        comfy_sleep()
        tm = talk_model()
        try:  # чужие модели (Gemma, 27B, 35B) — из видеокарты, иначе модели разговора не хватит места
            for m in _loaded_models():
                if m != tm and not re.search(r"embed|bge", m, re.I):
                    http_json(LOCAL, f"{OLLAMA}/api/generate", {"model": m, "keep_alive": 0}, timeout=60)
        except Exception:
            pass
        TALK_WARM["hot"] = time.time()
        def voice():  # голос и распознавание — свой процесс, грузим одновременно с моделью разговора (было по очереди, ~40 с)
            if espeech_ready():
                try:
                    http_json(LOCAL, f"http://127.0.0.1:{TTS_SRV['port']}/warm", {"voice": ENV.get("TTS_VOICE", ""), "steps": TALK_STEPS,
                                                                                  "idle": TALK_HOLD}, timeout=10)
                    for _ in range(90):  # дождаться прогрева и один раз озвучить отклики
                        st = espeech_up() or {}
                        if st.get("tts_warm") and st.get("loaded"):
                            fillers_make()
                            break
                        time.sleep(2)
                except Exception as e:
                    log("голос: прогрев не удался —", e)
        th = threading.Thread(target=voice, daemon=True, name="talk-warm-voice")
        th.start()
        try:
            if not voice_qwen4():  # голос на Qwen4: он уже в видеокарте, 9B рядом не грузим (не хватит места)
                http_json(LOCAL, f"{OLLAMA}/api/generate", {"model": tm, "keep_alive": TALK_KEEP(), "prompt": "", "stream": False,
                                                            "options": {"num_ctx": TALK_CTX}}, timeout=300)
        except Exception as e:
            log("голос: модель разговора не загрузилась —", e)
        th.join(120)
        TALK_WARM["done"] = True
    threading.Thread(target=go, daemon=True, name="talk-warm").start()


STT_JUNK = re.compile(r"^(продолжение следует|субтитры[^.]*|спасибо за просмотр|редактор субтитров[^.]*)[.!…]*$", re.I)


def stt_clean(text):
    """whisper на тишине или шуме повторяет подсказку («Тиберий.») или титры — это не фраза человека"""
    words = re.findall(r"[а-яёa-z]+", (text or "").lower())
    echo = {"разговор", "с", "тиберий", "тиберием", "тиберия", "пётр", "петр"} | set(re.findall(r"[а-яёa-z]+", NAME.lower()))
    if not words or set(words) <= echo or STT_JUNK.match(text.strip()):
        if text:
            log("голос: отбросил пустую фразу —", said(text))
        return ""
    return text


def stt(audio, mode=None, lang="ru"):
    """голосовое (ogg/m4a/webm…) → текст. mode: None — авто, "server", "ac" (cli с коротким окном)"""
    t = voice_tools()
    if not t:
        raise RuntimeError("голос ещё не установлен (download-voice.bat)")
    with tempfile.TemporaryDirectory() as d:
        src, wav = os.path.join(d, "in"), os.path.join(d, "in.wav")
        open(src, "wb").write(audio)
        _run([t["ffmpeg"], "-y", "-loglevel", "error", "-i", src, "-ar", "16000", "-ac", "1", wav])
        out = None
        dur = (os.path.getsize(wav) - 44) / 32000  # 16 кГц, 16 бит, моно
        mode = mode or ENV.get("STT_MODE", "server")  # "ac" — в 3 раза быстрее, но на тесте ошибался чаще
        if mode != "cpu":
            g = stt_gpu(wav, lang)
            if g is not None:
                return stt_clean(g.strip())
        if mode == "ac":
            # короткое голосовое: окно кодировщика по длине записи, а не 30 с — в разы быстрее на процессоре
            ac = min(1500, int(dur * 50) + 160)
            out = _run([t["whisper"], "-m", t["model"], "-f", wav, "-l", "en" if lang == "en" else "ru", "-nt", "-np", "-bs", "1", "-bo", "1", "-ac", str(ac),
                        "--prompt", stt_prompt(lang), "-t", str(min(12, os.cpu_count() or 4))], timeout=300)
        if out is None:
            whisper_hold(True)  # пока распознаём — простой и выгрузка этот процесс не трогают
            try:
                if whisper_server(t):
                    out = stt_server(wav, lang)
            except Exception as e:
                log("голос: whisper-server не ответил —", e, "— распознаю по-старому")
            finally:
                whisper_hold(False)
        # жадный поиск (-bs 1 -bo 1) — в разы быстрее на процессоре; подсказка учит имена
        out = out if out is not None else _run([t["whisper"], "-m", t["model"], "-f", wav, "-l", "en" if lang == "en" else "ru", "-nt", "-np", "-bs", "1", "-bo", "1",
                    "--prompt", stt_prompt(lang), "-t", str(min(12, os.cpu_count() or 4))], timeout=300)
    return stt_clean(re.sub(r"\s+", " ", out.decode("utf-8", "replace")).strip())


# ---------- живой голос: ESpeech (tts_server.py в своём окружении с PyTorch) ----------
TTS_PY = ENV.get("TTS_PY", r"C:\AI\tts\venv\Scripts\python.exe")
TTS_SRV = {"proc": None, "port": int(ENV.get("TTS_PORT", "8791")), "lock": threading.Lock(), "fail": 0.0}


def espeech_up():
    try:
        with LOCAL.open(f"http://127.0.0.1:{TTS_SRV['port']}/", timeout=2) as r:
            return json.loads(r.read() or b"{}")
    except Exception:
        return None


def tts_ver():
    """контрольная сумма tts_server.py — как её считает сам сервер (GET / → ver)"""
    import hashlib
    try:
        return hashlib.md5(open(os.path.join(HERE, "tts_server.py"), "rb").read()).hexdigest()[:12]
    except OSError:
        return None


def kill_port(port):
    """Windows: закрыть процесс, который слушает 127.0.0.1:port"""
    try:
        out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True, encoding="cp866", errors="replace", timeout=15, creationflags=NOWIN).stdout
        for ln in out.splitlines():
            f = ln.split()
            if len(f) >= 5 and f[1].endswith(f":{port}") and f[3].upper() == "LISTENING" and f[4].isdigit() and int(f[4]) != os.getpid():
                subprocess.run(["taskkill", "/PID", f[4], "/F"], capture_output=True, timeout=15, creationflags=NOWIN)
    except Exception as e:
        log("не закрыл процесс на порту", port, "—", e)


def espeech_ready():
    """сервер голоса запущен (или запустили сейчас) → его ответ, иначе None. После неудачи 5 минут не пробуем."""
    with TTS_SRV["lock"]:
        st = espeech_up()
        if st is not None and st.get("ver") != tts_ver() and os.name == "nt":  # tts_server.py обновился — сервер перезапустить
            kill_port(TTS_SRV["port"])
            log("голос: закрыл старый сервер голоса — подниму новый")
            time.sleep(2)
            st = espeech_up()
        if st or not os.path.exists(TTS_PY) or time.time() - TTS_SRV["fail"] < 300:
            return st
        srv = os.path.join(HERE, "tts_server.py")
        if not os.path.exists(srv):
            return None
        log("голос: запускаю сервер ESpeech")
        env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8", TTS_PORT=str(TTS_SRV["port"]))
        for k in ("TTS_MODEL_DIR", "TTS_VOICES", "TTS_IDLE", "STT_MODEL_DIR", "RERANK_MODEL_DIR", "TTS_ENGINE", "OMNIVOICE_DIR", "TTS_OV_STEPS",
                  "STT_ENGINE", "GIGAAM_MODEL", "GIGAAM_DIR"):  # STT_ENGINE=gigaam — распознавание GigaAM-v4, откат — whisper
            if ENV.get(k):
                env[k] = ENV[k]
        out = open(os.path.join(HERE, "tts.log"), "a", encoding="utf-8")
        TTS_SRV["proc"] = subprocess.Popen([TTS_PY, srv], cwd=HERE, env=env, stdout=out, stderr=subprocess.STDOUT, creationflags=NOWIN)
        if _wait(lambda: espeech_up() is not None, 40):
            return espeech_up()
        TTS_SRV["fail"] = time.time()
        log("голос: сервер ESpeech не поднялся — отвечаю старым голосом (см. tts.log)")
        return None


def espeech(text, steps=None):
    """текст → wav живым голосом, или None (тогда Piper). Видеокарту берём по очереди с картинками."""
    st = espeech_ready()
    voice = ENV.get("TTS_VOICE") or ((st or {}).get("voices") or [None])[0]
    if not st or not voice:
        return None
    try:
        GPU_LOCK.acquire_or_busy()
    except GpuBusy:
        log("голос: видеокарта занята — озвучу Piper")
        return None
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{TTS_SRV['port']}/tts", headers={"Content-Type": "application/json"},
                                     data=json.dumps({"text": text, "voice": voice, **({"steps": steps} if steps else {})},
                                                     ensure_ascii=False).encode("utf-8"))
        try:
            with LOCAL.open(req, timeout=180) as r:
                return r.read()
        except Exception as e:
            log("голос: ESpeech не озвучил —", e)
            return None
    finally:
        GPU_LOCK.release()


def tts_text(text):
    text = re.sub(r"https?://\S+", "", plain(text))
    return re.sub(r"[*_#`>\[\]]|[\U0001F300-\U0001FAFF\u2600-\u27BF]", "", text).strip()


TTS_VOICE_EN = re.sub(r"[^\w-]", "", ENV.get("TTS_VOICE_EN", "") or "en_US-amy-medium")  # английский голос Piper (download-voice.bat)


def _vl(lang):
    """язык для голоса: по-русски вызываем как раньше (без lang), по-английски — lang=en"""
    return {"lang": "en"} if lang == "en" else {}


def tts(text, fmt="ogg", steps=None, lang=None):
    """текст → голосовое: ogg/opus для Telegram, m4a для айфона, wav — как есть. По-английски — английский голос Piper."""
    t = voice_tools()
    en = (lang or lang_of()) == "en"
    text = tts_text(text)[:1200]
    if not text:
        raise RuntimeError("нечего озвучивать")
    live = None if en else espeech(text, steps)  # ESpeech/OmniVoice — русские голоса
    if live and fmt == "wav":
        return live
    if not t:
        raise RuntimeError("голос ещё не установлен")
    voice = os.path.join(VOICE_DIR, f"{TTS_VOICE_EN}.onnx" if en else f"ru_RU-{STATE['voice']}-medium.onnx")
    if en and not live and not os.path.exists(voice):
        raise RuntimeError(f"нет английского голоса {voice} (download-voice.bat)")
    with tempfile.TemporaryDirectory() as d:
        wav, out = os.path.join(d, "o.wav"), os.path.join(d, "o." + fmt)
        if live:
            open(wav, "wb").write(live)
        else:
            # Piper на Windows читает stdin в кодировке системы (cp1251) и ломает кириллицу → шлём JSON только из ASCII (\uXXXX)
            _run([t["piper"], "-m", voice, "-f", wav, "--json-input"], inp=(json.dumps({"text": text}) + "\n").encode("ascii"))
        if fmt == "wav":
            return open(wav, "rb").read()
        codec = ["-c:a", "libopus", "-b:a", "32k"] if fmt == "ogg" else ["-c:a", "aac", "-b:a", "64k"]
        _run([t["ffmpeg"], "-y", "-loglevel", "error", "-i", wav] + codec + [out])
        return open(out, "rb").read()


def tg_voice(chat, data, caption=""):
    if APP and is_app(chat):
        return APP.voice(chat, data)
    caption = tr(caption, lang_of(chat))
    boundary = uuid.uuid4().hex
    parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in [("chat_id", str(chat))] + thread_field(chat)]
    if caption:
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="caption"\r\n\r\n{caption[:1000]}\r\n'.encode("utf-8"))
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="voice"; filename="tiberius.ogg"\r\nContent-Type: audio/ogg\r\n\r\n'.encode())
    parts += [data, f"\r\n--{boundary}--\r\n".encode()]
    body = b"".join(parts)
    return retry(lambda: json.loads(tg_open(f"bot{TOKEN}/sendVoice", body, {"Content-Type": f"multipart/form-data; boundary={boundary}"}, 90)), tries=3)


def say(chat, text):
    """ответить голосом (после текста); ошибки — в журнал, текст всё равно уже ушёл"""
    try:
        action(chat, "record_voice")
        t0 = time.time()
        lang = lang_of(chat)
        data = tts(tr(text, lang), "m4a" if is_app(chat) else "ogg", **_vl(lang))
        tg_voice(chat, data)
        log("голос: озвучил за", round(time.time() - t0, 1), "c")
    except Exception as e:
        log("голос: не озвучил", e)


def talk_say(chat, text, since=None):
    """голосовой режим в приложении: озвучить ответ кусками — первая фраза отдельно, чтобы зазвучало быстрее"""
    if not (APP and is_app(chat)):
        return say(chat, text)
    lang = lang_of(chat)
    parts = [p for p in re.split(r"(?<=[.!?…])\s+", tts_text(tr(text, lang))) if re.search(r"\w", p)]
    chunks = parts[:1] + [" ".join(parts[i:i + 2]) for i in range(1, len(parts), 2)]
    if not chunks:
        return APP.talk(chat, None, True)
    t0 = time.time()
    for i, ch in enumerate(chunks[:12]):
        if since and talk_stopped(chat, since):  # шар закрыли — дальше не озвучиваем
            return
        last = i == len(chunks[:12]) - 1
        try:
            APP.talk(chat, tts(ch, "wav", **_vl(lang)), last)
        except Exception as e:
            log("голос: не озвучил", e)
            return APP.talk(chat, None, True, "Не смог озвучить — ответ текстом в чате.")
        if i == 0:
            log("голос: первая фраза через", round(time.time() - t0, 1), "c")


def voice_in(msg, chat):
    """голосовое → текст (или None); показывает, что расслышал"""
    v = msg.get("voice") or msg.get("audio") or msg.get("video_note")
    if not v:
        return None
    action(chat, "typing")
    t0 = time.time()
    try:
        text = stt(tg_file(v["file_id"]), **_vl(lang_of(chat)))  # по-английски — Whisper с языком en (GigaAM знает только русский)
    except Exception as e:
        log("голос: не распознал", e)
        send(chat, f"Не смог разобрать голосовое: {e}")
        return ""
    log("голос: распознал за", round(time.time() - t0, 1), "c:", said(text))
    send(chat, f"🎤 {text}" if text else "🎤 Ничего не расслышал.")
    return text


# ---------- самопроверка и самопочинка ----------
OLLAMA_EXE = os.path.expandvars(ENV.get("OLLAMA_EXE", r"%LOCALAPPDATA%\Programs\Ollama\ollama app.exe"))
COMFY_EXE = ENV.get("COMFY_EXE", r"C:\AI\ComfyUI\Comfy Desktop\Comfy Desktop.exe")
HEALTH = {"told": {}, "fixed": []}


def _launch(path):
    if os.path.exists(path) and hasattr(os, "startfile"):
        os.startfile(path)
        return True
    return False


def _wait(fn, sec):
    """ждать по часам, а не по числу попыток: на Windows отказ в соединении с localhost сам тянется ~2 с,
    и «180 попыток» превращались в 10 минут"""
    end = time.time() + sec
    while time.time() < end:
        if fn():
            return True
        time.sleep(1)
    return False


def comfy_desktop():
    """ComfyUI из Comfy Desktop (у автора): → (python, папка ComfyUI, общая папка с моделями) или None"""
    base = os.path.expandvars(r"%LOCALAPPDATA%\Comfy-Desktop")
    try:
        for name in sorted(os.listdir(os.path.join(base, "ComfyUI-Installs"))):
            inst = os.path.join(base, "ComfyUI-Installs", name)
            py, main = os.path.join(inst, "standalone-env", "python.exe"), os.path.join(inst, "ComfyUI", "main.py")
            if os.path.exists(py) and os.path.exists(main):
                return py, os.path.dirname(main), os.path.join(base, "ComfyUI-Shared")
    except OSError:
        pass
    return None


def comfy_start():
    """поднять ComfyUI без окна: своя установка (у заказчика) → ComfyUI из Comfy Desktop → само окно Comfy Desktop"""
    out = lambda: open(os.path.join(HERE, "comfyui.log"), "a", encoding="utf-8", errors="replace")
    own = os.path.join(HERE, "ComfyUI", "main.py")
    if os.path.exists(own):
        py = os.path.join(HERE, "ComfyUI", "venv", "Scripts" if os.name == "nt" else "bin", "python.exe" if os.name == "nt" else "python")
        SERVICES["comfy_proc"] = subprocess.Popen([py, "main.py", "--listen", "127.0.0.1", "--port", "8188"], cwd=os.path.dirname(own),
                                                  stdout=out(), stderr=subprocess.STDOUT, creationflags=NOWIN)
        return "ComfyUI"
    cd = comfy_desktop()
    if cd:
        py, root, shared = cd
        # модели Comfy Desktop лежат в общей папке — описываю её для ComfyUI так же, как это делает само приложение
        yml = os.path.join(HERE, "comfy_paths.yaml")
        try:
            subs = sorted(x for x in os.listdir(os.path.join(shared, "models")) if os.path.isdir(os.path.join(shared, "models", x)))
            with open(yml, "w", encoding="utf-8") as f:
                f.write("comfy_desktop:\n  base_path: " + json.dumps(os.path.join(shared, "models")) + "\n  is_default: true\n")
                for x in subs:
                    f.write(f"  {x}: {x}/\n")
        except OSError:
            yml = None
        args = [py, "main.py", "--listen", "127.0.0.1", "--port", "8188", "--enable-assets"]
        if yml:
            args += ["--extra-model-paths-config", yml]
        for k in ("output", "input"):
            if os.path.isdir(os.path.join(shared, k)):
                args += [f"--{k}-directory", os.path.join(shared, k)]
        SERVICES["comfy_proc"] = subprocess.Popen(args, cwd=root, stdout=out(), stderr=subprocess.STDOUT, creationflags=NOWIN)
        return "ComfyUI (из Comfy Desktop, без окна)"
    if _launch(COMFY_EXE):
        return "Comfy Desktop"
    return None


SERVICES = {"lock": threading.Lock(), "comfy_at": 0.0, "comfy_proc": None}
# почему ComfyUI сейчас не работает (автор, 08.12: «нужна возможность проверять почему»): что с ним делали последним и когда
COMFY_STATE = {"why": "boot", "at": time.time()}
COMFY_TEXT = {  # состояние → строка для человека (самопроверка, /stats; «Приборы» в приложении — свой словарь в web/index.html)
    "up": "ComfyUI работает",
    "starting": "ComfyUI запускается",
    "boot": "ComfyUI спит с запуска — поднимется, когда попросят картинку",
    "llama": "ComfyUI спит: при Qwen4 видеопамяти на двоих не хватает — поднимется, когда попросят картинку",
    "slept": "ComfyUI спит: закрыл ради разговора — поднимется, когда попросят картинку",
    "game": "ComfyUI спит: режим игры",
    "crashed": "ComfyUI упал при запуске",
    "stuck": "ComfyUI запускал, но он не ответил",
    "missing": "ComfyUI не найден",
}


def comfy_mark(why):
    COMFY_STATE.update(why=why, at=time.time())


def _comfy_found():
    return bool(comfy_desktop()) or os.path.exists(os.path.join(HERE, "ComfyUI", "main.py")) or os.path.exists(COMFY_EXE)


def _comfy_errs():
    """последние ошибки из журналов ComfyUI (своего запуска и Comfy Desktop)"""
    logs = [os.path.join(HERE, "comfyui.log")]
    cd = comfy_desktop()
    if cd:
        logs.append(os.path.join(os.path.dirname(cd[1]), "logs", "comfyui.log"))
    for lp in logs:
        errs = _log_errors(lp)
        if errs:
            return errs
    return []


def comfy_status(probe=True):
    """почему ComfyUI сейчас работает или нет → {state, ok, at, code, err}. state — ключ COMFY_TEXT.
    ok: True — работает, None — спит нарочно (это не поломка), False — поломка. probe=False — не стучаться в ComfyUI"""
    st = {"state": "boot", "ok": None, "at": COMFY_STATE["at"], "code": None, "err": ""}
    if probe and _comfy_ok():
        st.update(state="up", ok=True)
        return st
    p = SERVICES.get("comfy_proc")
    if p is not None and p.poll() is not None:
        st.update(state="crashed", ok=False, code=p.returncode, err=" | ".join(_comfy_errs())[:300])
        return st
    why = COMFY_STATE["why"]
    if why == "starting":
        if time.time() - COMFY_STATE["at"] < 200:
            st["state"] = "starting"
        else:
            st.update(state="stuck", ok=False, err=" | ".join(_comfy_errs())[:300])
        return st
    if why == "missing" or not _comfy_found():
        st.update(state="missing", ok=False)
        return st
    st["state"] = why if why in COMFY_TEXT else "boot"
    return st


def comfy_line(st=None):
    """строка о ComfyUI: состояние, код выхода, время, ошибка из журнала"""
    st = st or comfy_status()
    s = COMFY_TEXT.get(st["state"], COMFY_TEXT["boot"])
    if st.get("code") is not None:
        s += f" (код {st['code']})"
    if st["state"] in ("slept", "crashed", "stuck", "starting"):
        s += ", " + time.strftime("%H:%M", time.localtime(st["at"]))
    if st.get("err"):
        s += ". В журнале: " + st["err"]
    return s


def comfy_boot():
    """COMFY_AT_BOOT=1 в .env — рисовалку сразу при старте (по умолчанию — только когда попросят картинку).
    При Qwen4 не поднимаю: видеопамяти на двоих не хватает. → True, если запуск начат"""
    if ENV.get("COMFY_AT_BOOT") != "1":
        return False
    if LLM_ENGINE == "llamacpp":
        comfy_mark("llama")
        log("службы: COMFY_AT_BOOT=1, но мозг Qwen4 — ComfyUI заранее не поднимаю: видеопамяти на двоих не хватает")
        return False
    threading.Thread(target=ensure_comfy, daemon=True, name="comfy-boot").start()
    return True


def comfy_launch_now(chat):
    """кнопка хозяина «Запустить рисовалку»: при Qwen4 — сначала освободить от него видеокарту (как перед картинкой)"""
    if _comfy_ok():
        send(chat, "ComfyUI уже работает.")
        return

    def go():
        if not GPU_LOCK.acquire(blocking=False):  # идёт ответ или картинка — не рвём, ждём их конца
            send(chat, "Видеокарта занята ответом или картинкой — запущу рисовалку, как только они закончатся.")
            try:
                GPU_LOCK.acquire_or_busy()
            except GpuBusy:
                send(chat, "Видеокарта так и не освободилась — нажми ещё раз через пару минут.")
                return
        try:
            if LLM_ENGINE == "llamacpp" and llama_ok():
                send(chat, "Освобождаю видеокарту от Qwen4 и запускаю рисовалку. Qwen4 вернётся к следующему вопросу — это пара минут загрузки.")
                free_llm()
            else:
                send(chat, "Запускаю рисовалку (ComfyUI) — это до пары минут.")
            SERVICES["comfy_at"] = 0.0
            ok = ensure_comfy()
        finally:
            GPU_LOCK.release()
        send(chat, "🎨 ComfyUI работает." if ok else "❌ " + comfy_line())
    threading.Thread(target=go, daemon=True, name="comfy-now").start()


def comfy_sleep():
    """освободить видеокарту от рисовалки: свой ComfyUI без окна — закрыть совсем, чужой (окно Comfy Desktop) — выгрузить модели"""
    p = SERVICES.get("comfy_proc")
    if p is not None and p.poll() is None:
        try:
            p.terminate()
            p.wait(timeout=15)
        except Exception:
            try:
                p.kill()
            except Exception:
                pass
        SERVICES["comfy_proc"], SERVICES["comfy_at"] = None, 0.0  # по запросу картинки поднимется сразу
        GPU["img"] = False
        comfy_mark("slept")
        log("службы: ComfyUI закрыл — видеокарта для разговора")
        return
    if _comfy_ok():
        GPU["img"] = True
        free_comfy()
        log("службы: ComfyUI выгрузил модели из видеокарты")


def ensure_ollama(wait=90):
    """Ollama не отвечает — запустить и подождать. → True, если отвечает"""
    if _ollama_ok():
        return True
    with SERVICES["lock"]:
        if _ollama_ok():
            return True
        if _launch(OLLAMA_EXE):
            log("службы: запускаю Ollama")
        else:
            try:
                subprocess.Popen(["ollama", "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NOWIN)
                log("службы: запускаю ollama serve")
            except OSError:
                log("службы: Ollama не найдена")
                return False
        return _wait(_ollama_ok, wait)


def ensure_comfy(wait=180):
    """ComfyUI не отвечает — запустить (не чаще раза в 5 минут) и подождать. → True, если отвечает"""
    if _comfy_ok():
        return True
    with SERVICES["lock"]:
        if not _comfy_ok() and time.time() - SERVICES["comfy_at"] > 300:
            SERVICES["comfy_at"] = time.time()
            how = comfy_start()
            comfy_mark("starting" if how else "missing")
            log("службы:", f"запускаю {how}" if how else "ComfyUI не найден")
            if not how:
                return False
    return _wait(_comfy_ok, wait)


OLLAMA_TUNE = {"OLLAMA_FLASH_ATTENTION": "1", "OLLAMA_KV_CACHE_TYPE": "q8_0"}


def ollama_tune():
    """Ollama быстрее и экономнее: flash attention и кэш контекста в 8 битах (вдвое меньше видеопамяти на тот же контекст,
    точность почти та же). Настройки — в переменных среды пользователя (setx), Ollama перезапускаю, если она уже работала без них.
    Выключить: OLLAMA_TUNE=0 в .env"""
    if os.name != "nt" or ENV.get("OLLAMA_TUNE", "1") == "0":
        return
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            have = {n: winreg.QueryValueEx(k, n)[0] for n in OLLAMA_TUNE if _reg_has(k, n)}
    except Exception:
        have = {}
    need = {n: v for n, v in OLLAMA_TUNE.items() if have.get(n) != v}
    for n, v in OLLAMA_TUNE.items():
        os.environ[n] = v  # Ollama, запущенная ботом, получит их сразу
    if not need:
        return
    for n, v in need.items():
        subprocess.run(["setx", n, v], capture_output=True, timeout=30, creationflags=NOWIN)
    log("службы: включил в Ollama", ", ".join(f"{n}={v}" for n, v in need.items()), "— перезапускаю Ollama")
    for im in ("ollama app.exe", "ollama.exe"):
        subprocess.run(["taskkill", "/IM", im, "/F"], capture_output=True, timeout=30, creationflags=NOWIN)
    time.sleep(3)


def _reg_has(k, n):
    import winreg
    try:
        winreg.QueryValueEx(k, n)
        return True
    except OSError:
        return False


def services_boot():
    """при запуске бота: Ollama сама, модель для чата — сразу в видеокарту (первый ответ без минуты ожидания).
    ComfyUI не трогаю: рисовалка поднимается, только когда просят картинку (draw → ensure_comfy) — видеопамять нужна голосу"""
    if STATE.get("game"):
        comfy_mark("game")
        log("службы: режим игры — Ollama и ComfyUI не трогаю")
        return
    ollama_tune()
    comfy_boot()
    if LLM_ENGINE == "llamacpp":
        log("мозг: Qwen4-35B-A3B через llama.cpp (LLM_ENGINE=llamacpp), запасной — Gemma")
        llama_kick()
    if TALK_PRIORITY:
        threading.Thread(target=talk_rewarm_loop, daemon=True, name="talk-rewarm").start()
    if STUDIO and os.path.exists(TTS_PY):  # у заказчика: сервер точного поиска и распознавания — сразу, чтобы первый вопрос по документам был уже с ним
        threading.Thread(target=espeech_ready, daemon=True, name="voice-boot").start()
    if TALK_PRIORITY and ensure_ollama():
        log("службы: шар в приоритете — сразу готовлю голос и модель разговора")
        talk_warm()
        return
    if ensure_ollama():
        try:  # шар не в приоритете — то, что он держал в памяти «навсегда» (модель разговора, голос), отпустить
            tm = talk_model()
            if tm != cur_model() and tm in _loaded_models():
                http_json(LOCAL, f"{OLLAMA}/api/generate", {"model": tm, "keep_alive": 0}, timeout=60)
            if espeech_up():
                http_json(LOCAL, f"http://127.0.0.1:{TTS_SRV['port']}/unload", {}, timeout=30)
        except Exception:
            pass
        try:  # LLM_ENGINE=llamacpp: основная модель — в llama-server, Gemma в видеокарту не гружу (она запасная, грузится по надобности)
            if LLM_ENGINE != "llamacpp":
                t = time.time()
                http_json(LOCAL, f"{OLLAMA}/api/generate", {"model": cur_model(), "keep_alive": "30m", "prompt": "", "stream": False,
                                                            "options": {"num_ctx": MAIN_CTX}}, timeout=300)
                log("службы: модель", cur_model(), "в видеокарте за", round(time.time() - t), "с")
        except Exception as e:
            log("службы: не прогрел модель —", e)
    else:
        why = diag_ollama(fix=True)
        log("службы: Ollama не поднялась —", " | ".join(why))
        if not any("заработала" in x for x in why) and owner():
            try:
                send(owner(), "❗ Ollama не запустилась при старте — без неё я не отвечаю.\n" + "\n".join("• " + x for x in why))
            except Exception:
                pass


def _ollama_ok():
    try:
        http_json(LOCAL, f"{OLLAMA}/api/tags", timeout=5)
        return True
    except Exception:
        return False


def _comfy_ok():
    try:
        http_json(LOCAL, f"{COMFY}/system_stats", timeout=3)
        return True
    except Exception:
        return False


# ---------- почему не запускается: Ollama и ComfyUI ----------
def _sh(cmd, t=20):
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=t, creationflags=NOWIN)
        for enc in ("utf-8", "cp866", "cp1251"):
            try:
                return r.stdout.decode(enc)
            except UnicodeDecodeError:
                pass
        return r.stdout.decode("utf-8", "replace")
    except Exception:
        return ""


def _port_of(url, default):
    m = re.search(r":(\d+)(?:/|$)", url.split("//", 1)[-1])
    return int(m.group(1)) if m else default


def _port_owner(port):
    """кто слушает порт: → (pid, имя процесса) или None"""
    if os.name != "nt":
        return None
    for ln in _sh(["netstat", "-ano", "-p", "tcp"]).splitlines():
        p = ln.split()
        if len(p) >= 5 and p[1].endswith(f":{port}") and ("LISTEN" in p[3].upper() or "ПРОСЛУШ" in p[3].upper()):
            pid = p[-1]
            row = _sh(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"]).strip().split('","')
            return pid, (row[0].strip('"') if row and row[0] else "?")
    return None


def _procs(*names):
    if os.name != "nt":
        return 0
    out = _sh(["tasklist", "/FO", "CSV", "/NH"]).lower()
    return sum(out.count(f'"{n.lower()}"') for n in names)


def _log_errors(path, n=2, rx=r"(?i)\berror\b|panic|traceback|exception|out of memory|cuda error|failed|ошибк"):
    """последние строки с ошибками из журнала программы — коротко"""
    try:
        with open(path, "rb") as f:
            f.seek(max(0, os.path.getsize(path) - 300_000))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return []
    hits = [re.sub(r"\s+", " ", l).strip()[:220] for l in lines if re.search(rx, l) and "GIN]" not in l]
    return hits[-n:]


def _vram_hogs():
    """кто держит видеопамять, если её почти нет: → строка или «»"""
    try:
        used, total = [float(x) for x in _sh(["nvidia-smi", "--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits"]).split(",")[:2]]
    except Exception:
        return ""
    if used < total * 0.9:
        return ""
    apps = []
    for ln in _sh(["nvidia-smi", "--query-compute-apps=process_name,used_memory", "--format=csv,noheader,nounits"]).splitlines():
        p = [x.strip() for x in ln.split(",")]
        if len(p) == 2 and p[1].isdigit():
            apps.append(f"{os.path.basename(p[0])} {int(p[1]) / 1024:.1f} ГБ")
    return f"видеопамять почти вся занята ({used / 1024:.1f} из {total / 1024:.0f} ГБ)" + (": " + ", ".join(apps[:4]) if apps else "")


def diag_ollama(fix=False):
    """Ollama не отвечает — почему (и, если fix, попробовать то, что безопасно). → список строк по-русски"""
    out = []
    port = _port_of(OLLAMA, 11434)
    exe = OLLAMA_EXE if os.path.exists(OLLAMA_EXE) else shutil.which("ollama")
    if not exe:
        return [f"Ollama не установлена: нет {OLLAMA_EXE}. Поставь с ollama.com или укажи путь в .env (OLLAMA_EXE)."]
    who = _port_owner(port)
    n = _procs("ollama.exe", "ollama app.exe")
    if who and "ollama" not in who[1].lower():
        out.append(f"порт {port} занят другой программой: {who[1]} (pid {who[0]}) — Ollama не может его открыть. Закрой эту программу.")
    elif n:
        out.append("Ollama запущена, но не отвечает — похоже, зависла.")
        if fix:
            for im in ("ollama app.exe", "ollama.exe"):
                _sh(["taskkill", "/IM", im, "/F"], 30)
            time.sleep(3)
            ok = ensure_ollama(60)
            out.append("перезапустил Ollama — " + ("заработала." if ok else "не помогло."))
            if ok:
                return out
    else:
        out.append("процесс Ollama не появляется — программа не стартует.")
    errs = _log_errors(os.path.expandvars(r"%LOCALAPPDATA%\Ollama\server.log")) + _log_errors(os.path.expandvars(r"%LOCALAPPDATA%\Ollama\app.log"), 1)
    if errs:
        out.append("в журнале Ollama: " + " | ".join(errs[-2:]))
    v = _vram_hogs()
    if v:
        out.append(v)
    try:
        free = shutil.disk_usage(os.path.expanduser("~")).free / 1e9
        if free < 5:
            out.append(f"на диске свободно всего {free:.1f} ГБ — Ollama может не стартовать.")
    except OSError:
        pass
    return out


def diag_comfy(fix=False):
    """ComfyUI не отвечает — почему. → список строк по-русски"""
    out = []
    port = _port_of(COMFY, 8188)
    cd = comfy_desktop()
    own = os.path.join(HERE, "ComfyUI", "main.py")
    if not cd and not os.path.exists(own) and not os.path.exists(COMFY_EXE):
        return ["ComfyUI не найден: нет ни Comfy Desktop, ни своей установки в папке Тиберия."]
    p = SERVICES.get("comfy_proc")
    if p is not None and p.poll() is not None:
        out.append(f"ComfyUI запускался и сразу закрылся (код {p.returncode}).")
    who = _port_owner(port)
    if who and not re.search(r"python|comfy", who[1], re.I):
        out.append(f"порт {port} занят другой программой: {who[1]} (pid {who[0]}). Закрой её.")
    elif who:
        out.append(f"на порту {port} кто-то есть ({who[1]}), но не отвечает — ComfyUI ещё грузится или завис.")
        if fix and p is not None and p.poll() is None:
            p.kill()
            SERVICES["comfy_proc"] = None
            SERVICES["comfy_at"] = 0
            ok = ensure_comfy(150)
            out.append("перезапустил ComfyUI — " + ("заработал." if ok else "не помогло."))
            if ok:
                return out
    else:
        out.append("ComfyUI не запущен.")
    logs = [os.path.join(HERE, "comfyui.log")]
    if cd:
        logs.append(os.path.join(os.path.dirname(cd[1]), "logs", "comfyui.log"))
    for lp in logs:
        errs = _log_errors(lp)
        if errs:
            out.append("в журнале ComfyUI: " + " | ".join(errs))
            break
    v = _vram_hogs()
    if v:
        out.append(v)
    return out


def log_tail(nbytes):
    """последние nbytes журнала строками; если bot.log только что повернулся — с хвостом bot.log.1"""
    data = b""
    for p in (LOG, LOG + ".1"):
        try:
            with open(p, "rb") as f:
                f.seek(max(0, os.path.getsize(p) - (nbytes - len(data))))
                data = f.read() + data
        except OSError:
            continue
        if len(data) >= nbytes:
            break
    return data.decode("utf-8", "replace").splitlines()


def recent_errors(hours=24):
    """→ (сколько ошибок за N часов, последняя строка последней ошибки)"""
    lines = log_tail(2_000_000)
    if not lines:
        return 0, ""
    since = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - hours * 3600))
    n, last, in_err = 0, "", False
    for ln in lines:
        if ln[:19] >= since and " ERROR" in ln[:30]:
            n, in_err = n + 1, True
        elif in_err and ln and not ln.startswith(" ") and ln[:4].isdigit():
            in_err = False
        if in_err and ln.strip() and not ln.strip().startswith(("~", "^")):
            last = ln.strip()
    return n, last[-200:]


HEALTH_STAGE = {"name": "", "at": 0.0}


def stage(name):
    """где сейчас самопроверка — если зависнет, видно в журнале и в сообщении"""
    HEALTH_STAGE.update(name=name, at=time.time())


def self_check(fix=True, comfy=True):
    """→ (список строк отчёта, что починил, что не смог). Чинит только безопасное: запуск служб, видеопамять, индекс.
    comfy=False — ComfyUI не поднимать (фоновая проверка: рисовалка запускается только по запросу)"""
    rep, fixed, bad = [], [], []
    game = STATE["game"]
    stage("Ollama")

    def line(ok, text):
        rep.append(("✅ " if ok is True else "⚠️ " if ok is None else "❌ ") + text)

    # Ollama и модели
    ok = _ollama_ok()
    if not ok and fix and not game and ensure_ollama(60):
        fixed.append("запустил Ollama")
        ok = True
    if ok:
        _tags["t"] = 0
        names = installed()
        need = [m for m in MODELS[:1] + [EMBED_MODEL] if not any(n.startswith(m) for n in names)]
        line(not need, "Ollama работает" + (f", нет моделей: {', '.join(need)}" if need else f", моделей: {len(names)}"))
        if need:
            if fix and not game and STUDIO:  # у заказчика — вернуть самому, в фоне
                model_restore(need)
                fixed.append("начал заново скачивать модели " + ", ".join(need))
            else:
                bad.append("в Ollama нет моделей " + ", ".join(need))
        try:
            loaded = [f"{m['name']} ({m.get('size_vram', 0) / 1e9:.1f} ГБ)" for m in http_json(LOCAL, f"{OLLAMA}/api/ps", timeout=5).get("models", [])]
            rep.append("   в видеокарте: " + (", ".join(loaded) if loaded else "ничего"))
        except Exception:
            pass
    else:
        line(False, "Ollama не отвечает" + (" (режим игры — не трогаю)" if game else ""))
        if not game:
            why = diag_ollama(fix)
            rep.extend("   " + x for x in why)
            if any("заработала" in x for x in why):
                fixed.append("перезапустил зависшую Ollama")
            else:
                bad.append("Ollama не запускается" + (": " + why[0] if why else ""))
    # ComfyUI
    stage("ComfyUI")
    ok = _comfy_ok()
    if not ok and not comfy:
        st = comfy_status(probe=False)
        line(st["ok"] is not False, comfy_line(st))
    elif not ok and fix and not game:
        stage("жду, пока запустится ComfyUI (до 3 минут)")
        SERVICES["comfy_at"] = 0
        if ensure_comfy():
            fixed.append("запустил ComfyUI")
            ok = True
    if ok:
        want = [e for e, k in (("q", "QWEN_UNET"), ("k", "KLEIN_UNET"), ("z", "UNET"), ("p", "Q25_UNET")) if ENV.get(k) or (not STUDIO and e != "p")]  # у заказчика — только выбранные при установке
        miss = [ENGINES[e] for e in want if not models_ready(e)]
        try:
            dev = http_json(LOCAL, f"{COMFY}/system_stats", timeout=5)["devices"][0]
            free = f", свободно видеопамяти {dev['vram_free'] / 1e9:.1f} из {dev['vram_total'] / 1e9:.0f} ГБ"
        except Exception:
            free = ""
        line(not miss, "ComfyUI работает" + (f", нет моделей: {', '.join(miss)}" if miss else "") + free)
        if miss:
            bad.append("в ComfyUI нет моделей " + ", ".join(miss))
    elif comfy:
        line(False, "ComfyUI не отвечает" + (" (режим игры — не трогаю)" if game else ""))
        if not game:
            why = diag_comfy(fix)
            rep.extend("   " + x for x in why)
            if any("заработал" in x for x in why):
                fixed.append("перезапустил зависший ComfyUI")
            else:
                bad.append("ComfyUI не запускается" + (": " + why[0] if why else " за 3 минуты"))
    # голос: спящий whisper — не поломка и не повод поднимать его (память нужна кэшу). Загрузится на записи.
    stage("голос")
    t = voice_tools()
    if t:
        if whisper_up():
            line(True, "голос: синтез и распознавание на месте")
        else:
            line(True, "голос: синтез на месте, распознавание загрузится с записью")
    else:
        line(None, "голос не установлен (download-voice.bat)")
    # связь
    stage("связь с сервером")
    if TG_ON and not (TG_RELAY and TG_AUTH):
        rep.append("✅ Telegram: напрямую (сервер-посредник не настроен)")
    elif TG_ON:
        rep.append(("✅ " if RELAY["via"] != "direct" else "⚠️ ") + "Telegram: " +
                   (("через приёмную на сервере" if TG_FRONT else "через сервер") if RELAY["via"] != "direct" else "напрямую (сервер не отвечал, вернусь сам через 5 минут)"))
    else:
        rep.append("✅ Telegram выключен — работаю только через приложение")
    h = GPU_LOCK.held()
    if h:
        line(None, "видеокарта занята: " + h)
    if APP and APP.url():
        age = time.time() - APP.LINK["ok"]
        line(age < 120, "приложение: " + ("связь с сервером есть" if age < 120 else f"нет связи с сервером {int(age // 60)} мин"))
    if ENV.get("APP_LAN") == "1":  # приложение слушает всю сеть, а не только этот компьютер
        line(None, "приложение открыто для всей локальной сети (APP_LAN=1): страницу входа видит любой в этой сети, "
                   "и связь там без шифрования. В своей сети это нормально; в чужой (кафе, общий Wi‑Fi площадки) лучше выключить")
    if ENV.get("TUNNEL_SERVER"):
        try:
            h = json.loads(NOPROXY.open(ENV.get("TUNNEL_SERVER", "").replace("/tiberius-tunnel", "/api/health"), timeout=10).read())
            line(bool(h.get("ok")), f"сервер отвечает (версия {h.get('version', '?')})")
        except Exception as e:
            line(False, f"сервер не отвечает: {e}")
            bad.append("сервер не отвечает")
    # база знаний
    stage("база знаний")
    if fix:
        try:
            a, g = kb_sync()
            if a or g:
                fixed.append(f"переиндексировал базу знаний (+{a} / −{g} файлов)")
        except Exception as e:
            bad.append(f"база знаний: {e}")
    line(bool(KB["chunks"]), f"база знаний: {len(KB['files'])} файлов, {len(KB['chunks'])} кусков"
         + (", GitHub подключён" if GH_TOKEN else ""))
    if PRIVATE_MODE:  # сколько документов видит только хозяин (по списку kb_private_list.json и папке _private)
        line(True, f"закрытые документы: {len(PRIV['paths'])}")
    # диск, ошибки, режим игры
    stage("диск и журнал")
    try:
        import shutil
        gb = shutil.disk_usage(HERE).free / 1e9
        if gb <= 15 and fix:
            fr = disk_tidy()
            if fr > 0.1:
                fixed.append(f"освободил {fr:.1f} ГБ (недокачанные файлы)")
                gb = shutil.disk_usage(HERE).free / 1e9
        line(gb > 15, f"свободно на диске {gb:.0f} ГБ")
        if gb <= 15:
            bad.append(f"мало места на диске: {gb:.0f} ГБ")
    except Exception:
        pass
    age = data_backup_age()
    if age is None:
        line(None, "резервной копии данных ещё нет — сделаю в течение 10 минут")
    else:
        days = age / 86400
        line(days < 2, "резервная копия данных: " + ("сегодня" if days < 1 else f"{int(days)} дн. назад") + f", хранится {len(data_backups())}")
        if days >= 2:
            bad.append(f"резервная копия данных не обновлялась {int(days)} дн. (backup/data)")
    n, last = recent_errors(24)
    line(n == 0, f"ошибок в журнале за сутки: {n}" + (f" — последняя: {last}" if last else ""))
    if n:
        bad.append(f"{n} ошибок за сутки, последняя: {last}")
    if game:
        rep.append("🎮 включён режим игры — модели выгружены, Ollama и ComfyUI я не трогаю")
    return rep, fixed, bad


def self_check_report(chat):
    send(chat, "🩺 Проверяю себя…")
    action(chat, "typing")
    done = threading.Event()

    def watch():  # долго — сказать, на чём стою, а не молчать
        for _ in range(10):
            if done.wait(60):
                return
            msg = f"самопроверка идёт уже {int(time.time() - t0) // 60} мин, сейчас: {HEALTH_STAGE['name'] or '?'} ({int(time.time() - HEALTH_STAGE['at'])} с)"
            h = GPU_LOCK.held()
            log(msg + (f" | видеокарту держит {h}" if h else ""))
            try:
                send(chat, "⏳ " + msg + (f"\nВидеокарту держит {h}." if h else ""))
            except Exception:
                pass
    t0 = time.time()
    threading.Thread(target=watch, daemon=True).start()
    try:
        _self_check_report(chat)
    finally:
        done.set()


def _self_check_report(chat):
    note = ""
    if not STATE["game"]:
        stage("освобождаю видеокарту")
        if GPU_LOCK.acquire(timeout=90):  # освобождаем видеопамять — частая причина «зависаний»
            try:
                free_llm()
                GPU["img"] = True
                free_comfy()
            finally:
                GPU_LOCK.release()
        else:
            note = f"\n\n⚠️ Видеокарту не освободил: её держит {GPU_LOCK.held()}. Если это давно — «Перезапустить» в Tiberius."
    rep, fixed, bad = self_check(fix=True)
    stage("")
    text = "🩺 Самопроверка\n\n" + "\n".join(rep)
    text += "\n\n🔧 Починил: " + ("; ".join(fixed) if fixed else "чинить было нечего") + (note or ". Видеопамять освободил.")
    if bad:
        text += ("\n\n❗ Сам не справлюсь: " + "; ".join(bad) +
                 (f".\nНажми «🧠 Разобрать ошибки» или напиши {SUPPORT_CONTACT}." if STUDIO else ".\nПерешли это сообщение Claude — он поправит код или настройку."))
    else:
        text += "\n\nВсё в порядке."
    log("самопроверка:", "починил " + "; ".join(fixed) if fixed else "без починок", "| проблемы:", "; ".join(bad) or "нет")
    chat_of(chat)["health_report"] = text
    can = bad and _ollama_ok()
    rows = [[("🧠 Разобрать ошибки", "diag")]] if can else []
    if bad and ISSUES_URL:
        rows.append([("🐞 Сообщить об ошибке на GitHub", issue_url(
            ISSUES_URL, "Самопроверка: " + "; ".join(bad)[:100], "Самопроверка нашла, что не может починить сама.",
            text.split("\n\n🔧")[0] + "\n\nОшибки за сутки:\n" + (error_tail(lines=40) or "(нет)"), CODE_VERSION, sys.platform))])
    send(chat, text, ikb(rows) if rows else None)


# ---------- разбор ошибок тяжёлой моделью ----------
def error_tail(hours=24, lines=80):
    """последние ошибки из журнала целиком (traceback) — для разбора"""
    ls = log_tail(1_500_000)
    if not ls:
        return ""
    since = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - hours * 3600))
    out, grab = [], False
    for ln in ls:
        if ln[:4].isdigit():
            low = ln.lower()
            grab = ln[:19] >= since and ("error" in low[:40] or "traceback" in low or any(w in low for w in ("не удал", "не отвеча", "не запуст", "ошибка", "упал")))
        if grab and not ln.strip().startswith(("~", "^")):
            out.append(ln[:300])
    return "\n".join(out[-lines:])


def diagnose(chat, report):
    stream = Streamer(chat, prefix="🧠 ")
    stream._put(f"🧠 Разбираю ошибки ({deep_name() if deep_qwen4() or deep_ollama() else model_label(cur_model())}, ~1 мин)…")
    try:
        card = open(os.path.join(KB_DIR, "о_тиберии.md"), encoding="utf-8").read()[:6000]
    except Exception:
        card = ""
    model = cur_model() if deep_qwen4() else (deep_ollama() or cur_model())  # Qwen4: основная модель и так идёт на llama-server
    if STUDIO:
        head, who, buttons, tail = ("Ты — инженер, который разбирает поломки локального ИИ-помощника. Устройство:\n", "Пользователь",
                                    "🩺 Самопроверка, ярлык «откатить», перезагрузка компьютера", "Его отдадут специалисту.")
    else:
        head, who, buttons, tail = ("Ты — инженер, который разбирает поломки Тиберия (локального ИИ). Устройство Тиберия:\n", "автор",
                                    "🩺 Самопроверка, «Тиберий - включить», «Тиберий - откатить», ⬇️ Обновиться с GitHub, перезагрузка ноутбука",
                                    "Его хозяин отдаст Claude или другому ИИ.")
    sysmsg = (head + card + f"\n\n{who} не программист. Ответь по-русски, без markdown-звёздочек, коротко:\n"
              "1) Что случилось — простыми словами.\n2) Вероятная причина (если не уверен — так и скажи).\n"
              f"3) Что сделать самому — конкретные кнопки и ярлыки ({buttons}).\n"
              "4) В конце блок «Текст для программиста:» — 3–8 строк: симптом, точный текст ошибки из журнала, файл и строка. "
              + tail + " Не выдумывай того, чего нет в журнале.")
    msgs = [{"role": "system", "content": sysmsg},
            {"role": "user", "content": "Отчёт самопроверки:\n" + report + "\n\nОшибки из журнала bot.log за сутки:\n" + (error_tail() or "(нет)")}]
    try:
        with GPU_LOCK:
            free_comfy()
            free_llm()
            ans = chat_answer(msgs, False, False, model=model, num_predict=1800, on_text=stream) or "…"
    except Exception as e:
        stream.final(f"Не смог разобрать: {e}. Перешли отчёт самопроверки Claude или другому ИИ.")
        return
    finally:
        try:
            http_json(LOCAL, f"{OLLAMA}/api/generate", {"model": model, "keep_alive": 0}, timeout=60)
        except Exception:
            pass
    stream.final(ans)


# ---------- приборы: скорость ответов, мозг, видеокарта (экран «Приборы» в приложении и /stats) ----------
def stats_data():
    """для app.py (api/stats): последний ответ, история для графика, железо и какой мозг сейчас главный"""
    d = STATS.snapshot() if STATS else {"last": None, "count": 0, "hist": [], "hw": {}, "avg_tps": 0.0, "best_tps": 0.0}
    llama = LLM_ENGINE == "llamacpp" and llama_ok()
    d.update(name=NAME, version=CODE_VERSION, on=bool(STATS), now=time.time(), setting=LLM_ENGINE,
             brain={"engine": "llama.cpp" if llama else "ollama", "model": "Qwen4" if llama else cur_model(),
                    "ctx": int(ENV.get("LLAMA_CTX") or 32768) if llama else MAIN_CTX})
    try:
        d["comfy"] = comfy_status()
    except Exception:
        d["comfy"] = None
    return d


def _f(v):
    return f"{v:.0f}" if v >= 100 else f"{v:.1f}"


def stats_view():
    """/stats — те же цифры, что на экране «Приборы», текстом"""
    d = stats_data()
    r, h, b = d["last"], d["hw"], d["brain"]
    if not r:
        out = ["📊 Приборы: замеров пока нет — задай вопрос, и цифры появятся.",
               f"Сейчас главный мозг: {b['model']} ({b['engine']}), окно {b['ctx']} токенов."]
    else:
        ago = int(time.time() - r["t"])
        out = ["📊 Приборы — последний ответ",
               f"Мозг: {r['model']} ({r['engine']}), окно {r['ctx'] or '—'} токенов",
               f"Скорость ответа: {_f(r['gen_tps'])} ток/с ({r['gen_tokens']} токенов)",
               f"Чтение запроса: {_f(r['prompt_tps'])} ток/с ({r['prompt_tokens']} токенов)",
               f"До первого слова: {r['ttft']:.1f} с, весь ответ: {r['total']:.1f} с",
               f"Это было {ago} с назад."]
        if len(d["hist"]) > 1:
            out.append(f"За последние {len(d['hist'])} ответов: в среднем {_f(d['avg_tps'])} ток/с, лучший {_f(d['best_tps'])} ток/с")
        if r["engine"] != b["engine"]:
            out.append(f"Сейчас главный мозг: {b['model']} ({b['engine']}).")
    if d.get("comfy"):
        out.append(("🎨 " if d["comfy"]["ok"] else "💤 " if d["comfy"]["ok"] is None else "❌ ") + comfy_line(d["comfy"]))
    if h.get("name"):
        g = f"Видеокарта: {h['name']}"
        if h.get("vram_used_gb") is not None:
            g += f", память {h['vram_used_gb']} из {h['vram_total_gb']} ГБ"
        if h.get("util") is not None:
            g += f", загрузка {h['util']:.0f}%"
        if h.get("temp") is not None:
            g += f", {h['temp']:.0f}°C"
        out.append(g)
    if h.get("ram_total_gb"):
        out.append(f"Оперативка: {h['ram_used_gb']} из {h['ram_total_gb']} ГБ")
    out.append("Красиво, с графиком и карточкой для скрина — экран «Приборы» в меню приложения.")
    return "\n".join(out)


# ---------- обновление с GitHub (код, который поправили Claude или другой ИИ) и откат ----------
CODE_FILES = ("bot.py", "app.py", "tiberius_app.pyw", "tunnel.py",
              "tts_server.py", "stt_switch.py", "voice-gigaam.bat", "voice-whisper.bat", "voice-shortcuts.bat", "restart-stop-all-start-all.bat",  # голос и переключатель GigaAM/Whisper
              "llm_switch.py", "llm-qwen4.bat", "llm-gemma.bat", "llm-shortcuts.bat", "stats.py")  # мозг Qwen4 (llama.cpp) / Gemma; stats.py — приборы
CODE_DIRS = ("web/", "masterskaya/templates/")
BACKUP = os.path.join(HERE, "backup")


def blob_sha(path):
    import hashlib
    try:
        data = open(path, "rb").read()
    except FileNotFoundError:
        return None
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def gh_raw(path, ref):
    req = urllib.request.Request(f"https://api.github.com/repos/{GH_REPO}/contents/{urllib.parse.quote(path)}?ref={ref}",
                                 headers={"Authorization": f"Bearer {GH_TOKEN}", "Accept": "application/vnd.github.raw", "User-Agent": "tiberius-bot"})
    with TG.open(req, timeout=60) as r:
        return r.read()


def update_check():
    """→ (sha коммита, сообщение, дата, [изменённые файлы]) или исключение"""
    cm = gh("GET", "commits/main")
    sha = cm["sha"]
    tree = gh("GET", f"git/trees/{sha}?recursive=1").get("tree", [])
    changed = [t["path"] for t in tree if t["type"] == "blob" and (t["path"] in CODE_FILES or t["path"].startswith(CODE_DIRS))
               and blob_sha(os.path.join(HERE, *t["path"].split("/"))) != t["sha"]]
    c = cm["commit"]
    return sha, c["message"].split("\n")[0][:200], c["committer"]["date"][:16].replace("T", " "), changed


def backup_files(dst):
    import shutil
    os.makedirs(dst, exist_ok=True)
    for rel in list(CODE_FILES) + [os.path.join(d, f).replace("\\", "/") for d in CODE_DIRS if os.path.isdir(os.path.join(HERE, d))
                                    for f in os.listdir(os.path.join(HERE, d)) if os.path.isfile(os.path.join(HERE, d, f))]:
        src = os.path.join(HERE, *rel.split("/"))
        if os.path.exists(src):
            os.makedirs(os.path.dirname(os.path.join(dst, *rel.split("/"))), exist_ok=True)
            shutil.copy2(src, os.path.join(dst, *rel.split("/")))


def update_apply(chat, sha, files, fetch=None, version=None):
    """fetch(rel) → bytes; по умолчанию — с GitHub по коммиту sha"""
    import shutil
    stage = os.path.join(HERE, "update_stage")
    shutil.rmtree(stage, ignore_errors=True)
    os.makedirs(stage)
    for rel in files:
        p = os.path.join(stage, *rel.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "wb").write(fetch(rel) if fetch else gh_raw(rel, sha))
    # проверка до замены: синтаксис и загрузка модуля (в копии папки, с настоящим .env)
    for rel in files:
        if rel.endswith((".py", ".pyw")):
            r = subprocess.run([sys.executable, "-m", "py_compile", os.path.join(stage, *rel.split("/"))], capture_output=True, creationflags=NOWIN)
            if r.returncode:
                raise RuntimeError(f"{rel} не компилируется: {r.stderr.decode('utf-8', 'replace')[-400:]}")
    if "bot.py" in files:
        test = os.path.join(stage, "_import_test")
        os.makedirs(test)
        for f in (".env", "owner.txt", "users.json"):
            if os.path.exists(os.path.join(HERE, f)):
                shutil.copy2(os.path.join(HERE, f), test)
        shutil.copy2(os.path.join(stage, "bot.py"), test)
        if os.path.exists(os.path.join(stage, "app.py")):
            shutil.copy2(os.path.join(stage, "app.py"), test)
        r = subprocess.run([sys.executable, "-c", "import importlib.util as u; s=u.spec_from_file_location('b','bot.py'); m=u.module_from_spec(s); s.loader.exec_module(m); print('ok')"],
                           cwd=test, capture_output=True, timeout=120, creationflags=NOWIN)
        if r.returncode or b"ok" not in r.stdout:
            raise RuntimeError(f"новый bot.py не запускается (код {r.returncode}): " + r.stderr.decode("utf-8", "replace")[-500:])
    backup_files(os.path.join(BACKUP, "before_update"))
    order = sorted(files, key=lambda f: f == "bot.py")  # bot.py — последним: его замена и перезапускает бота
    for rel in order:
        dst = os.path.join(HERE, *rel.split("/"))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        os.replace(os.path.join(stage, *rel.split("/")), dst)
    json.dump({"sha": sha, "version": version, "notify": chat, "at": int(time.time())}, open(os.path.join(HERE, "version.json"), "w"))
    shutil.rmtree(stage, ignore_errors=True)
    if "bot.py" not in files:  # перезапуск всё равно нужен — app.py и прочее читаются при старте
        os.utime(os.path.join(HERE, "bot.py"))


# ---------- обновления у заказчика: с сервера автора, выпуск подписан (Ed25519), ставятся по кнопке администратора ----------
_EP, _EQ = 2 ** 255 - 19, 2 ** 252 + 27742317777372353535851937790883648493
_ED = -121665 * pow(121666, _EP - 2, _EP) % _EP


def _ed_add(P, Q):
    p = _EP
    A, B = (P[1] - P[0]) * (Q[1] - Q[0]) % p, (P[1] + P[0]) * (Q[1] + Q[0]) % p
    C, D = 2 * P[3] * Q[3] * _ED % p, 2 * P[2] * Q[2] % p
    E, F, G, H = B - A, D - C, D + C, B + A
    return (E * F, G * H, F * G, E * H)


def _ed_mul(k, P):
    Q = (0, 1, 1, 0)
    while k > 0:
        if k & 1:
            Q = _ed_add(Q, P)
        P, k = _ed_add(P, P), k >> 1
    return Q


def _ed_dec(b):
    p = _EP
    y = int.from_bytes(b, "little")
    sign, y = y >> 255, y & ((1 << 255) - 1)
    if y >= p:
        return None
    x2 = (y * y - 1) * pow(_ED * y * y + 1, p - 2, p)
    if x2 == 0:
        return None if sign else (0, y, 1, 0)
    x = pow(x2, (p + 3) // 8, p)
    if (x * x - x2) % p:
        x = x * pow(2, (p - 1) // 4, p) % p
    if (x * x - x2) % p:
        return None
    if (x & 1) != sign:
        x = p - x
    return (x, y, 1, x * y % p)


def ed_verify(pub, msg, sig):
    """подпись Ed25519 (RFC 8032), чистый Python — та же, что в studio/ed25519_min.py"""
    p = _EP
    if len(sig) != 64 or len(pub) != 32:
        return False
    gy = 4 * pow(5, p - 2, p) % p
    G = _ed_dec(int.to_bytes(gy, 32, "little"))
    A, R, k = _ed_dec(pub), _ed_dec(sig[:32]), int.from_bytes(sig[32:], "little")
    if A is None or R is None or k >= _EQ:
        return False
    h = int.from_bytes(hashlib.sha512(sig[:32] + pub + msg).digest(), "little") % _EQ
    L, Rr = _ed_mul(k, G), _ed_add(R, _ed_mul(h, A))
    return (L[0] * Rr[2] - Rr[0] * L[2]) % p == 0 and (L[1] * Rr[2] - Rr[1] * L[2]) % p == 0


SUPD = {"latest": None, "told": None, "err": None}  # что нашёл на сервере


def _ver(v):
    return tuple(int(x) for x in str(v).split(".") if x.isdigit())


def supd_get(path, timeout=60):
    """с повторами, через системный прокси и напрямую (TLS у нас рвётся через раз)"""
    last = None
    for attempt in range(3):
        for opener in (urllib.request.build_opener(), NOPROXY):
            try:
                req = urllib.request.Request(UPDATE_URL + "/" + path, headers={"User-Agent": f"tiberius/{CODE_VERSION}"})
                with opener.open(req, timeout=timeout) as r:
                    return r.read()
            except urllib.error.HTTPError:
                raise
            except Exception as e:
                last = e
        time.sleep(2 + 3 * attempt)
    raise RuntimeError(f"нет связи с сервером обновлений: {last}")


def supd_safe(rel):
    return (rel in ("bot.py", "app.py", "tiberius_app.pyw", "supervisor.pyw", "rollback.py", "rollback.bat", "РЕМОНТ.md") or rel.startswith("web/")) \
        and ".." not in rel.split("/") and not rel.startswith(("/", "\\")) and ":" not in rel


def supd_check():
    """→ (манифест, [изменённые файлы]); подпись и формат проверяются, иначе исключение"""
    if not UPDATE_URL:
        raise RuntimeError("сервер обновлений не задан (UPDATE_URL в .env)")
    body = supd_get("manifest.json")
    sig = bytes.fromhex(supd_get("manifest.sig").decode().strip())
    if not ed_verify(bytes.fromhex(UPDATE_PUBKEY), body, sig):
        raise RuntimeError("подпись выпуска не сходится — обновление НЕ от разработчика Tiberius или повреждено, ставить нельзя")
    man = json.loads(body)
    bad = [r for r in man.get("files", {}) if not supd_safe(r)]
    if man.get("product") != "tiberius" or bad:
        raise RuntimeError("странный выпуск: " + ", ".join(bad[:5]))
    changed = []
    for rel, meta in man["files"].items():
        loc = os.path.join(HERE, *rel.split("/"))
        if not os.path.exists(loc) or hashlib.sha256(open(loc, "rb").read()).hexdigest() != meta["sha256"]:
            changed.append(rel)
    SUPD.update(latest=man["version"], err=None)
    return man, changed


def supd_fetcher(man):
    def fetch(rel):
        data = supd_get(man["base"] + urllib.parse.quote(rel), timeout=300)
        meta = man["files"][rel]
        if len(data) != meta["size"] or hashlib.sha256(data).hexdigest() != meta["sha256"]:
            raise RuntimeError(f"{rel}: файл не совпал с подписанным списком — не ставлю")
        return data
    return fetch


# ---------- отчёт о состоянии разработчику (только у заказчика, вместе с проверкой обновлений) ----------
# Что уходит: номер установки, имя, версия, видеокарта и память, свободный диск, какие модели стоят, итог самопроверки
# (только ✅/❌ и название пункта), сколько ошибок за сутки, профиль (какие модули), сколько файлов в базе и людей.
# Чего НЕ уходит никогда: тексты документов, имена файлов, вопросы, ответы, журнал. Выключить — FLEET_REPORT=0 в .env
# или кнопкой в настройках.
START = time.time()
FLEET_URL = (ENV.get("FLEET_URL") or (re.sub(r"/tiberius-updates(/.*)?$", "/tiberius-fleet/report", UPDATE_URL) if UPDATE_URL else "")).rstrip("/")


def install_id():
    p = os.path.join(HERE, "install_id")
    try:
        v = open(p).read().strip()
        if re.fullmatch(r"[0-9a-f]{12}", v):
            return v
    except OSError:
        pass
    v = os.urandom(6).hex()
    open(p, "w").write(v)
    return v


def hw_info():
    """видеокарта (имя, ГБ), оперативка ГБ, свободно на диске ГБ"""
    gpu, vram = "", 0
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"], capture_output=True,
                             text=True, timeout=15, creationflags=NOWIN).stdout.strip().splitlines()
        if out:
            name, mem = [x.strip() for x in out[0].split(",")[:2]]
            gpu, vram = name, round(int(float(mem)) / 1024)
    except Exception:
        pass
    ram = 0
    try:
        if os.name == "nt":
            import ctypes

            class MS(ctypes.Structure):
                _fields_ = [("l", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong), ("avail", ctypes.c_ulonglong),
                            ("tp", ctypes.c_ulonglong), ("ap", ctypes.c_ulonglong), ("tv", ctypes.c_ulonglong), ("av", ctypes.c_ulonglong),
                            ("ae", ctypes.c_ulonglong)]
            m = MS()
            m.l = ctypes.sizeof(MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            ram = round(m.total / 2 ** 30)
        else:
            ram = round(int(open("/proc/meminfo").read().split()[1]) / 2 ** 20)
    except Exception:
        pass
    try:
        import shutil
        disk = round(shutil.disk_usage(HERE).free / 2 ** 30)
    except Exception:
        disk = 0
    return {"gpu": gpu, "vram_gb": vram, "ram_gb": ram, "disk_free_gb": disk}


def fleet_report():
    """обезличенный отчёт о состоянии этой установки (см. выше, что в нём есть и чего нет)"""
    checks = []
    try:
        for ln in self_check(fix=False, comfy=False)[0]:
            st = "ok" if ln.startswith("✅") else "warn" if ln.startswith("⚠") else "bad"
            txt = re.sub(r"^\S+\s*", "", ln).split(" — ")[0][:80]
            checks.append([st, txt])
    except Exception as e:
        checks.append(["bad", f"самопроверка не прошла: {type(e).__name__}"])
    d = profile()
    errs = 0
    try:
        errs = int(re.search(r"ошибок в журнале за сутки: (\d+)", " ".join(t for _, t in checks)).group(1))
    except Exception:
        pass
    return {"id": install_id(), "name": NAME, "version": CODE_VERSION, "os": sys.platform, **hw_info(),
            "models": sorted(installed())[:30], "checks": checks[:30], "errors_24h": errs,
            "profile": {"custom": bool(d), "modules": {k: module_on(k) for k in ("scenes", "docs", "draw", "search")},
                        "breakdown_cats": len(BD_CATS), "card_fields": len(card_fields())},
            "kb_files": len(KB["files"]), "users": len(load_users()), "uptime_h": round((time.time() - START) / 3600, 1)}


def fleet_send():
    if not (STUDIO and FLEET_URL) or ENV.get("FLEET_REPORT", "1") == "0":
        return False
    body = json.dumps(fleet_report(), ensure_ascii=False).encode("utf-8")
    for opener in (urllib.request.build_opener(), NOPROXY):
        try:
            req = urllib.request.Request(FLEET_URL, data=body, headers={"Content-Type": "application/json",
                                                                         "User-Agent": f"tiberius/{CODE_VERSION}"})
            with opener.open(req, timeout=30) as r:
                r.read()
            log("отчёт о состоянии: отправлен")
            return True
        except Exception as e:
            last = e
    log("отчёт о состоянии: не ушёл —", last)
    return False


# ---------- у автора: схема клиентов и оповещения (читаю отчёты с сервера, пароль ноутбука) ----------
FLEET_API = (ENV.get("FLEET_API") or (ENV.get("TUNNEL_SERVER", "").replace("/tiberius-tunnel", "/tiberius-fleet/api")
                                     if ENV.get("TUNNEL_SERVER") else "")).rstrip("/")
FLEET_STATE = os.path.join(HERE, "fleet_state.json")
FLEET_SILENT_H = 26   # отчёт раз в 6 часов; дольше суток молчит — красный


def fleet_fetch():
    """→ (now, [установки]) с сервера; без настройки — исключение"""
    if not FLEET_API:
        raise RuntimeError("не настроено: нет TUNNEL_SERVER в .env")
    req = urllib.request.Request(FLEET_API, headers={"Authorization": ENV.get("TUNNEL_AUTH", ""), "User-Agent": "tiberius-master"})
    with NOPROXY.open(req, timeout=30) as r:
        j = json.loads(r.read())
    return j.get("now", time.time()), j.get("installs", [])


def fleet_status(it, now):
    """→ (green|warn|red, почему)"""
    r = it.get("r") or {}
    silent = (now - it.get("last", 0)) / 3600
    if silent > FLEET_SILENT_H:
        return "red", f"молчит {silent:.0f} ч" if silent < 72 else f"молчит {silent / 24:.0f} дн"
    why = [c[1] for c in r.get("checks", []) if c[0] == "bad"]
    if r.get("errors_24h", 0) >= 10:
        why.append(f"ошибок за сутки: {r['errors_24h']}")
    if 0 < r.get("disk_free_gb", 0) < 15:
        why.append(f"мало места: {r['disk_free_gb']} ГБ")
    if _ver(r.get("version")) < _ver(CODE_VERSION):
        why.append(f"старая версия {r.get('version')}")
    return ("warn", "; ".join(why)) if why else ("green", "всё в порядке")


def fleet_data():
    """для приложения: установки с цветом и причиной"""
    now, items = fleet_fetch()
    out = []
    for it in sorted(items, key=lambda x: (x.get("r") or {}).get("name", "")):
        st, why = fleet_status(it, now)
        out.append({"id": it["id"], "status": st, "why": why, "last_h": round((now - it.get("last", 0)) / 3600, 1),
                    "first": it.get("first"), "reports": it.get("count", 0), **(it.get("r") or {})})
    return {"now": now, "latest": CODE_VERSION, "installs": out}


def fleet_view():
    try:
        d = fleet_data()
    except Exception as e:
        return f"🛰 Клиенты: не достал отчёты с сервера — {e}"
    if not d["installs"]:
        return "🛰 Клиенты\n\nПока ни одна установка не присылала отчёт. Он приходит раз в 6 часов вместе с проверкой обновлений."
    mark = {"green": "🟢", "warn": "🟣", "red": "🔴"}
    t = [f"🛰 Клиенты: {len(d['installs'])}"]
    for c in sorted(d["installs"], key=lambda c: ({"red": 0, "warn": 1}.get(c["status"], 2), c["name"])):
        hw = f"{c.get('gpu') or 'без видеокарты'} {c.get('vram_gb') or ''}{' ГБ' if c.get('vram_gb') else ''}".strip()
        t.append(f"\n{mark[c['status']]} {c['name'] or c['id']} · {c.get('version')} · {hw}"
                 + (" · свой профиль" if (c.get("profile") or {}).get("custom") else "")
                 + (f"\n   {c['why']}" if c["status"] != "green" else f"\n   на связи {c['last_h']:.0f} ч назад"))
    return "\n".join(t)


def fleet_loop():
    """раз в час: кто из клиентов покраснел, пожелтел или поправился — написать автору (один раз на смену состояния)"""
    time.sleep(300)
    while True:
        try:
            try:
                prev = json.load(open(FLEET_STATE, encoding="utf-8"))
            except Exception:
                prev = {}
            now, items = fleet_fetch()
            cur, msgs = {}, []
            for it in items:
                st, why = fleet_status(it, now)
                cur[it["id"]] = st
                name = (it.get("r") or {}).get("name") or it["id"]
                was = prev.get(it["id"])
                if was is None and st == "green":
                    msgs.append(f"🟢 Новый клиент на связи: {name} ({(it.get('r') or {}).get('version')})")
                elif st != was and st in ("red", "warn"):
                    msgs.append(f"{'🔴' if st == 'red' else '🟣'} {name}: {why}")
                elif st == "green" and was in ("red", "warn"):
                    msgs.append(f"🟢 {name} снова в порядке")
            json.dump(cur, open(FLEET_STATE, "w", encoding="utf-8"))
            if msgs and owner():
                send(owner(), "🛰 Клиенты\n\n" + "\n".join(msgs) + "\n\nВсе — по слову «клиенты».")
        except Exception as e:
            log("клиенты: не проверил —", e)
        time.sleep(3600)


def supd_loop():
    """раз в 6 часов: есть ли новая версия — сказать администратору (ставит он сам, кнопкой)"""
    time.sleep(120)
    while True:
        try:
            fleet_send()
        except Exception as e:
            log("отчёт о состоянии: ошибка", e)
        try:
            if not upd_on():
                raise StopIteration
            man, changed = supd_check()
            if changed and _ver(man["version"]) > _ver(CODE_VERSION) and SUPD["told"] != man["version"]:
                SUPD["told"] = man["version"]
                log("обновление: на сервере", man["version"], "файлов", len(changed))
                if TG_ON and owner():
                    send(owner(), f"⬇️ Вышло обновление {NAME} {man['version']} (сейчас {CODE_VERSION})." + (f"\n\n{man['notes']}" if man.get("notes") else ""),
                         ikb([[("Посмотреть", "supd:check")]]))
        except StopIteration:
            pass
        except Exception as e:
            SUPD["err"] = str(e)[:300]
            log("обновление: проверка не удалась", e)
        time.sleep(6 * 3600)


def good_backup_loop():
    """проработал 3 минуты без падения — эта версия «рабочая»: кладу копию в backup/good (прошлая — в backup/prev_good)"""
    import shutil
    time.sleep(180)
    good = os.path.join(BACKUP, "good")
    try:
        if blob_sha(os.path.join(good, "bot.py")) != blob_sha(os.path.join(HERE, "bot.py")):
            if os.path.isdir(good):
                shutil.rmtree(os.path.join(BACKUP, "prev_good"), ignore_errors=True)
                os.replace(good, os.path.join(BACKUP, "prev_good"))
            backup_files(good)
            log("копия рабочей версии: backup/good")
    except Exception as e:
        log("копия рабочей версии не удалась:", e)


def changes_for(ver):
    """раздел «## ver — …» из CHANGES.md: что изменилось, человеческими словами"""
    try:
        t = open(os.path.join(HERE, "CHANGES.md"), encoding="utf-8").read()
    except OSError:
        return ""
    m = re.search(r"^## " + re.escape(ver) + r"\b[^\n]*\n(.*?)(?=^## |\Z)", t, re.M | re.S)
    return m.group(1).strip() if m else ""


def announce_update():
    """после обновления — один раз написать администратору, что изменилось (CHANGES.md)"""
    f = os.path.join(HERE, "told_version.txt")
    try:
        told = open(f).read().strip()
    except OSError:
        told = ""
    if told == CODE_VERSION:
        return
    time.sleep(40)  # Telegram и приложение успевают подняться
    text = changes_for(CODE_VERSION)
    if text and owner():
        for attempt in range(5):  # связь с Telegram через сервер бывает с перебоями (502) — пробую ещё
            try:
                send(owner(), f"🆕 {NAME} обновился до {CODE_VERSION}. Что изменилось:\n\n" + text.replace("- ", "• "))
                break
            except Exception as e:
                log("не смог рассказать об обновлении:", e)
                time.sleep(60)
        else:
            return
    open(f, "w").write(CODE_VERSION)


# ---------- проверка на документах: test_docs.py (точность, скорость, перекрёстная проверка моделей) ----------
DOCTEST = {"proc": None, "chat": None, "t": 0.0}


def doctest_start(chat, args=(), script="test_docs.py"):
    """запустить проверку отдельным процессом; итог (<имя>.md) придёт в этот чат.
    script — test_*.py в папке бота; аргумент py=tts — запускать питоном сервера голоса (там torch, f5-tts, omnivoice)"""
    p = DOCTEST["proc"]
    if p is not None and p.poll() is None:
        return f"🧪 Проверка уже идёт ({round((time.time() - DOCTEST['t']) / 60)} мин). Итог пришлю сюда."
    if not re.fullmatch(r"test_\w{1,40}\.py", script):
        return "🧪 Такой проверки нет."
    stem = script[:-3]
    path = os.path.join(HERE, script)
    if not os.path.exists(path):
        return f"🧪 Нет {script} в папке бота."
    py = TTS_PY if "py=tts" in args and os.path.exists(TTS_PY) else sys.executable
    args = [a for a in args if a != "py=tts" and re.fullmatch(r"[\w.:/=,-]{1,80}", a)]
    out = open(os.path.join(HERE, stem + ".log"), "w", encoding="utf-8", errors="replace")
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    if py == TTS_PY:
        for k in ("TTS_MODEL_DIR", "TTS_VOICES", "TTS_VOICE", "STT_MODEL_DIR", "RERANK_MODEL_DIR"):
            if ENV.get(k):
                env[k] = ENV[k]
        env["HF_HUB_OFFLINE"] = "1"
    DOCTEST.update(proc=subprocess.Popen([py, "-u", path, *args], cwd=HERE, stdout=out, stderr=subprocess.STDOUT, env=env, creationflags=NOWIN),
                   chat=chat, t=time.time(), stem=stem)
    log("проверка на документах: запущена", args)
    threading.Thread(target=doctest_wait, daemon=True).start()
    return ("🧪 Запустил проверку на документах: все модели отвечают на одни и те же вопросы по базе, потом проверяют ответы друг друга. "
            "Это 30–90 минут, всё это время ответы в чате медленнее. Итог пришлю сюда.")


def doctest_wait():
    p = DOCTEST["proc"]
    p.wait()
    mins = round((time.time() - DOCTEST["t"]) / 60)
    log("проверка на документах: закончена, код", p.returncode, "за", mins, "мин")
    stem = DOCTEST.get("stem") or "test_docs"
    md = os.path.join(HERE, stem + ".md")
    chat = DOCTEST["chat"] or owner()
    if p.returncode == 0 and os.path.exists(md):
        rep = open(md, encoding="utf-8").read()
        send(chat, f"🧪 Проверка {stem} готова ({mins} мин).\n\n" + plain(rep)[:3500])
        try:
            tg_doc(chat, rep.encode("utf-8"), stem + ".md", "Полный отчёт")
        except Exception as e:
            log("отчёт файлом не ушёл:", e)
    else:
        tail = open(os.path.join(HERE, stem + ".log"), encoding="utf-8", errors="replace").read()[-800:]
        send(chat, f"🧪 Проверка {stem} упала (код {p.returncode}).\n{tail}")


def doctest_request():
    """файл run-docs.request в папке бота = запустить проверку (так её можно поставить, не трогая Telegram)"""
    for name in ("run-docs.request", "run-test.request"):  # run-test: первым словом — имя проверки (test_*.py)
        f = os.path.join(HERE, name)
        if not (os.path.exists(f) and owner()):
            continue
        try:
            args = open(f, encoding="utf-8").read().split()
            os.replace(f, f + ".taken")
        except OSError:
            continue
        script = "test_docs.py" if name == "run-docs.request" or not args else args.pop(0)
        send(owner(), doctest_start(owner(), args, script))


# ---------- резервная копия данных: раз в сутки, 14 последних, в backup/data/ГГГГ-ММ-ДД ----------
# Код и так лежит в репозитории и на сервере обновлений; здесь — то, что есть только на этом компьютере.
DATA_BACKUP = os.path.join(BACKUP, "data")
DATA_KEEP = 14
DATA_FILES = ("owner.txt", "users.json", "invites.json", "app_users.json", "knocks.json", "lang.json", "profile.json",
              "kb_public.json", "kb_private_list.json", "kb_cards.json", "kb_local.json")


def data_backups():
    """→ [(дата, путь)] от старых к новым"""
    try:
        return sorted((d, os.path.join(DATA_BACKUP, d)) for d in os.listdir(DATA_BACKUP)
                      if re.fullmatch(r"\d{4}-\d\d-\d\d", d) and os.path.isdir(os.path.join(DATA_BACKUP, d)))
    except FileNotFoundError:
        return []


def data_backup(now=None):
    """сцены (через sqlite backup — база может быть открыта), гости и права, разговоры, заметки → backup/data/<дата>"""
    import sqlite3
    stamp = time.strftime("%Y-%m-%d", time.localtime(now or time.time()))
    dst = os.path.join(DATA_BACKUP, stamp)
    tmp = dst + ".part"
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    n = 0
    if os.path.exists(SCENES_DB):
        src, out = sqlite3.connect(SCENES_DB), sqlite3.connect(os.path.join(tmp, "scenes.db"))
        try:
            src.backup(out)
        finally:
            out.close()
            src.close()
        n += 1
    for f in DATA_FILES:
        if os.path.exists(os.path.join(HERE, f)):
            shutil.copy2(os.path.join(HERE, f), tmp)
            n += 1
    if os.path.isdir(CONV_DIR):
        shutil.copytree(CONV_DIR, os.path.join(tmp, "chats"))
        n += len(os.listdir(CONV_DIR))
    for root, _, files in os.walk(KB_DIR):
        if KB_NOTES in files and ".git" not in root.split(os.sep):
            rel = os.path.relpath(root, KB_DIR)
            os.makedirs(os.path.join(tmp, "knowledge", rel), exist_ok=True)
            shutil.copy2(os.path.join(root, KB_NOTES), os.path.join(tmp, "knowledge", rel, KB_NOTES))
            n += 1
    shutil.rmtree(dst, ignore_errors=True)
    os.replace(tmp, dst)
    for _, old in data_backups()[:-DATA_KEEP]:
        shutil.rmtree(old, ignore_errors=True)
    size = sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(dst) for f in fs)
    log("резервная копия данных:", stamp, f"{n} файлов, {size / 1e6:.1f} МБ")
    return dst


def data_backup_due(now=None):
    """копии за сегодня ещё нет"""
    return not os.path.isdir(os.path.join(DATA_BACKUP, time.strftime("%Y-%m-%d", time.localtime(now or time.time()))))


def data_backup_age(now=None):
    """сколько секунд назад сделана последняя копия; None — копий нет"""
    b = data_backups()
    return (now or time.time()) - os.path.getmtime(b[-1][1]) if b else None


def data_backup_tick(now=None):
    """из фонового цикла: раз в сутки; ошибка — в журнал как ERROR (самопроверка её увидит)"""
    if not data_backup_due(now):
        return None
    try:
        return data_backup(now)
    except Exception as e:
        log("ERROR резервная копия данных не сделана:", repr(e)[:300])
        return None


def health_loop():
    """раз в 10 минут: тихо чиню, что умею, и пишу автору, если что-то поднимал или сломалось новое"""
    time.sleep(120)
    while True:
        data_backup_tick()
        try:
            _, fixed, bad = self_check(fix=True, comfy=False)
            now = time.time()
            key = lambda x: x.split(":")[0][:60]
            new_bad = [x for x in bad if "ошибок за сутки" not in x and now - HEALTH["told"].get(key(x), 0) > 3 * 3600]
            for x in new_bad:
                HEALTH["told"][key(x)] = now
            if (fixed or new_bad) and owner():
                msg = "🩺 Сам проверил себя."
                if fixed:
                    msg += "\n🔧 " + "; ".join(fixed) + "."
                    if any("Comfy" in f or "Ollama" in f for f in fixed):
                        msg += " Если ты закрыл это сам, чтобы поиграть, — включи 🎮 режим игры, тогда не буду трогать."
                if new_bad:
                    msg += "\n❗ " + "; ".join(new_bad) + ". Подробно — «⚙️ Настройки → 🩺 Самопроверка»."
                send(owner(), msg)
        except Exception as e:
            log("самопроверка (фон):", e)
        time.sleep(600)


# ---------- режим игры: видеокарта отдана игре ----------
def set_game(on):
    STATE["game"] = on
    if on:
        comfy_mark("game")
        free_llm()
        GPU["img"] = True  # чтобы free_comfy точно позвал /free
        free_comfy()
    log("режим игры", "ВКЛ" if on else "выкл")
    if not on and COMFY_STATE["why"] == "game":
        comfy_mark("boot")
    if not on:
        BD_EVENT.set()  # продолжить разметку сценария


def game_block(chat, uid):
    """True — ответить нельзя: автор играет"""
    if not STATE["game"]:
        return False
    if is_admin(uid):
        send(chat, "🎮 Сейчас режим игры — модели выгружены из видеокарты. Выйти из него?",
             ikb([[("▶️ Вернуть Тиберия", "game:off")]]))
    else:
        send(chat, f"🎮 {NAME} сейчас отдыхает — {'видеокарта занята другой работой' if STUDIO else 'хозяин занял видеокарту'}. Попробуй чуть позже.")
    return True


# ---------- вопросы о фактах: поиск заранее, чтобы модель не сочиняла ----------
FACT_RE = re.compile(
    r"«[^»]{2,}»|\"[^\"]{2,}\"|\b(1[89]\d\d|20\d\d)\b|"
    r"\b(кто так|что тако|что за\b|расскажи (про|о|об)\b|сколько сто|когда вы(шел|шла|шло|йдет|йдёт)|правда ли|существует ли|где находит|"
    r"какой курс|какая цена|последн\w* верси|новост)", re.I)
NAME_RE = re.compile(r"(?<=[а-яёa-z,] )[A-ZА-ЯЁ][a-zа-яё]{2,}")  # слово с большой буквы не в начале фразы — имя/название


def needs_facts(text):
    t = text.strip()
    if len(t) < 12 or t.lower().startswith(("запомни", "нарисуй", "/")):
        return False
    return bool(FACT_RE.search(t) or (NAME_RE.search(t) and "?" in t))  # имя без вопроса — просто разговор


def presearch(text):
    try:
        res = web_search(text[:200])
    except Exception as e:
        res = f"Поиск не удался: {e}"
    log("поиск заранее:", said(text), "→", len(res), "зн.")
    return ("ПОИСК В ИНТЕРНЕТЕ ПО ВОПРОСУ (сделан заранее):\n" + res[:7000] +
            "\n\nОтвечай по этим результатам и назови ссылки. Если они не подтверждают, что упомянутое (фильм, человек, событие, "
            "товар) вообще существует, — прямо скажи, что ничего не нашёл и не знаешь. Не придумывай сюжеты, даты, имена и цифры.")


# ---------- входящие ----------
# ---------- 🛠 Мастерская: игры, сайты и программы по описанию простыми словами (только хозяин) ----------
# Хозяин — режиссёр: говорит, что хочет; модель пишет один HTML-файл; бот сам проверяет его в скрытом браузере (Edge)
# и чинит до двух раз. Проекты — masterskaya/projects/<id>/v<N>.html + meta.json, ссылка — через приложение: <url>play/<id>.
import secrets as _secrets, shutil as _shutil, subprocess as _subprocess, tempfile as _tempfile, html as _html

MS_DIR = os.path.join(HERE, "masterskaya")
MS_TPL = os.path.join(MS_DIR, "templates")
MS_PROJ = os.path.join(MS_DIR, "projects")
MS_BENCH_DIR = os.path.join(MS_DIR, "bench")
MS_KINDS = {"game": "🎮 Игра", "site": "🌐 Сайт", "app": "🧮 Программа"}
MS_GENRES = {"lovilka": ("🐟 Ловилка", "ловишь то, что падает сверху"),
             "uvorot": ("☄️ Уворачивалка", "уворачиваешься от того, что падает"),
             "kliker": ("🍪 Кликер", "жмёшь, копишь, покупаешь улучшения"),
             "viktorina": ("🧠 Викторина", "вопросы с вариантами ответа"),
             "free": ("✨ Своя", "без заготовки — модель пишет с нуля, выходит реже")}
MS_EXAMPLES = {"game": "кот ловит рыбу, а с неба падают ботинки; за 20 рыб — победа",
               "site": "приглашение на день рождения сына: 12 декабря, 15:00, батутный парк, ответить до 10-го",
               "app": "таймер для планки: 3 подхода по 45 секунд, отдых 30 секунд, звук в конце каждого"}
MS_SYSTEM = (
    "Ты — опытный фронтенд-разработчик в студии Тиберия. Хозяин — режиссёр: говорит простыми словами, что хочет, а код пишешь ты.\n"
    "Правила:\n"
    "- Результат — ОДИН самодостаточный HTML-файл: весь CSS в <style>, весь JS в обычном <script> (без type=\"module\", без import/export).\n"
    "- Никаких внешних файлов: ни библиотек, ни CDN, ни шрифтов, ни картинок по ссылкам. Картинки — эмодзи, CSS, canvas или встроенный SVG.\n"
    "- Работает на телефоне и на компьютере: <meta name=\"viewport\">, крупные кнопки, касания и мышь/клавиатура.\n"
    "- Все тексты на русском.\n"
    "- Никаких запросов в сеть (fetch, XMLHttpRequest, WebSocket).\n"
    "- localStorage — только внутри try/catch: страница может открыться там, где он запрещён.\n"
    "- Код простой и надёжный: лучше меньше функций, но без ошибок. Перед ответом мысленно проверь, что все переменные и id существуют.\n"
    "- Ответ: первая строка «Название: …», затем весь файл целиком в одном блоке ```html … ```. После блока ничего не пиши."
)
MS_KIND_RULES = {
    "game": "Это игра. Обязательно: заставка с названием и кнопкой «Играть», счёт, конец игры с кнопкой «Ещё раз». Управление — касание и стрелки.",
    "site": "Это сайт-страница (визитка, открытка, приглашение, лендинг). Красивая адаптивная вёрстка, секции, заголовки; скриптов — минимум.",
    "app": "Это маленькая программа в браузере (таймер, калькулятор, тест, генератор, список). Понятный интерфейс, крупные кнопки.",
}
MS_CREDIT = "Где-нибудь заметно (на заставке или внизу страницы) — строка «Студия Тиберия»."
# 20 детских запросов для /msbench — по 5 на жанр, с кривизной, как пишут дети
MS_BENCH = [
    ("lovilka", "кот ловит рыбу а с неба падают ботинки"), ("lovilka", "собака ловит косточки, а падают ещё кактусы и они колючие"),
    ("lovilka", "сделай чтоб было круто: ловим звёзды ракетой"), ("lovilka", "панда ловит бамбук, за 30 штук победа, фон зелёный"),
    ("lovilka", "дракон ловит монеты, бомбы отнимают 3 очка"),
    ("uvorot", "машинка уворачивается от луж на дороге"), ("uvorot", "пингвин бегает от снежков, 5 жизней"),
    ("uvorot", "космонавт уварачиваеться от метиоритов"), ("uvorot", "мышка убегает от сыров которые падают очень быстро и кота"),
    ("uvorot", "ниндзя уворачивается от сюрикенов, каждые 10 секунд всё быстрее"),
    ("kliker", "кликер с пиццей, улучшения: повар, печь, доставка"), ("kliker", "жмёшь на алмаз, покупаешь кирки"),
    ("kliker", "кликер про котиков, за котиков покупаешь коробки"), ("kliker", "банан кликер, цель 500 бананов"),
    ("kliker", "кликер где копишь деньги на велосипед"),
    ("viktorina", "викторина про динозавров 5 вопросов"), ("viktorina", "вопросы про космос для 4 класса"),
    ("viktorina", "викторина про майнкрафт"), ("viktorina", "угадай животное по звуку который оно издаёт, текстом"),
    ("viktorina", "тест какой ты супергерой — без правильных ответов, в конце результат"),
]


def ms_templ(genre):
    try:
        return open(os.path.join(MS_TPL, genre + ".html"), encoding="utf-8").read()
    except Exception:
        return None


def ms_path(pid, *a):
    if not re.fullmatch(r"[A-Za-z0-9_-]{6,24}", pid or ""):
        raise ValueError("плохой id проекта")
    return os.path.join(MS_PROJ, pid, *a)


def ms_meta(pid):
    try:
        return json.load(open(ms_path(pid, "meta.json"), encoding="utf-8"))
    except Exception:
        return None


def ms_save(meta):
    os.makedirs(ms_path(meta["pid"]), exist_ok=True)
    tmp = ms_path(meta["pid"], "meta.json.tmp")
    json.dump(meta, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    os.replace(tmp, ms_path(meta["pid"], "meta.json"))


def ms_read(pid, n):
    try:
        return open(ms_path(pid, f"v{n}.html"), encoding="utf-8").read()
    except Exception:
        return None


def ms_file(pid, n=None):
    """Для app.py: байты страницы (текущий дубль или дубль n) или None"""
    try:
        meta = ms_meta(pid)
        if not meta:
            return None
        n = n or meta.get("cur")
        h = ms_read(pid, n) if n else None
        return h.encode("utf-8") if h is not None else None
    except Exception:
        return None


def ms_links(pid, n=None):
    tail = f"play/{pid}" + (f"/{n}" if n else "")
    web = (APP.url() + tail) if APP and APP.url() else ""
    port = ENV.get("APP_LOCAL_PORT", "8095")
    return web, (f"http://127.0.0.1:{port}/{tail}" if port != "0" else "")


def ms_extract(text):
    """Ответ модели → (название, html, оборвался?)"""
    title = ""
    m = re.search(r"(?im)^[\s*#]*название[\s*]*[:—-]\s*(.+)$", text)
    if m:
        title = m.group(1).strip(" *«»\"'`")[:60]
    m = re.search(r"```(?:html)?[ \t]*\n(.*?)```", text, re.S | re.I)
    if m:
        return title, m.group(1).strip(), False
    m = re.search(r"```(?:html)?[ \t]*\n(.*)", text, re.S | re.I)  # блок не закрыт — ответ оборвался
    if m:
        return title, m.group(1).strip(), True
    m = re.search(r"(<!doctype html.*|<html.*)", text, re.S | re.I)
    if m:
        return title, m.group(1).strip(), "</html>" not in m.group(1).lower()
    return title, "", True


def ms_static(h):
    e, low = [], h.lower()
    if "</html>" not in low:
        e.append("файл оборвался: нет закрывающего </html> — верни файл целиком, можно короче")
    if low.count("<script") != low.count("</script>"):
        e.append("незакрытый тег <script>")
    if (re.search(r"""<(?:script|link|img|iframe|audio|video|source)\b[^>]*\b(?:src|href)\s*=\s*["']?(?:https?:)?//""", h, re.I)
            or re.search(r"""url\(\s*["']?(?:https?:)?//|@import\s+(?:url\()?\s*["']?https?:""", h, re.I)):
        e.append("внешние файлы по ссылкам (CDN, картинки, шрифты) — всё должно быть внутри файла; картинки — эмодзи, CSS, canvas или SVG")
    if re.search(r"type\s*=\s*[\"']module[\"']|^\s*(?:import|export)\s+[\w{*]", h, re.I | re.M):
        e.append("модули (type=module, import/export) в одном файле не работают — убери их")
    if len(h) > 150_000:
        e.append("файл слишком большой — упрости")
    return e


# ловушка ошибок для проверки: rAF → таймер (иначе в --dump-dom игровой цикл не крутится), нажимает кнопки и стрелки,
# через 2.6 с кладёт найденное в атрибут data-ms. Одной строкой — номера строк в ошибках почти не сдвигаются.
MS_PROBE = ("<script>/*ms-probe*/(function(){var E=[];"
            "window.requestAnimationFrame=function(cb){return setTimeout(function(){cb(performance.now())},16)};"
            "window.cancelAnimationFrame=function(i){clearTimeout(i)};"
            "addEventListener('error',function(e){E.push(String(e.message||'ошибка')+(e.lineno?' (строка '+e.lineno+')':''))});"
            "addEventListener('unhandledrejection',function(e){E.push('Promise: '+String(e.reason))});"
            "var ce=console.error;console.error=function(){E.push(Array.prototype.join.call(arguments,' '));try{ce.apply(console,arguments)}catch(x){}};"
            "function key(k){try{dispatchEvent(new KeyboardEvent('keydown',{key:k,bubbles:true}));dispatchEvent(new KeyboardEvent('keyup',{key:k,bubbles:true}))}catch(x){}}"
            "function tap(el){try{var r=el.getBoundingClientRect(),o={bubbles:true,clientX:r.left+r.width/2,clientY:r.top+r.height/2,pointerId:1};"
            "['pointerdown','mousedown','pointerup','mouseup'].forEach(function(t){el.dispatchEvent(t.indexOf('pointer')==0&&window.PointerEvent?new PointerEvent(t,o):new MouseEvent(t,o))});el.click&&el.click()}catch(x){}}"
            "function vis(){return [].slice.call(document.querySelectorAll('button,[onclick]')).filter(function(x){return x.offsetParent!==null})}"
            "setTimeout(function(){vis().slice(0,3).forEach(tap);['ArrowLeft','ArrowRight','ArrowUp','ArrowDown',' ','Enter','1'].forEach(key);"
            "var c=document.querySelector('canvas');if(c)tap(c)},700);"
            "setTimeout(function(){['ArrowRight','ArrowLeft',' '].forEach(key);vis().slice(0,2).forEach(tap)},1600);"
            "setTimeout(function(){var t=(document.body&&document.body.innerText||'').trim().length,c=!!document.querySelector('canvas,svg');"
            "document.documentElement.setAttribute('data-ms',JSON.stringify({e:E.slice(0,8),t:t,c:c}))},2600)})();</script>")
MS_NOCHECK = {"why": ""}  # почему проверка в браузере недоступна (чтобы не писать в журнал на каждый дубль)


def ms_browser():
    for p in [ENV.get("MS_BROWSER", ""),
              r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
              r"C:\Program Files\Google\Chrome\Application\chrome.exe",
              "/usr/bin/google-chrome", "/usr/bin/chromium"]:
        if p and os.path.exists(p):
            return p
    return None


def ms_inject(h, extra=MS_PROBE):
    m = re.search(r"<head[^>]*>", h, re.I) or re.search(r"<html[^>]*>", h, re.I)
    return h[:m.end()] + extra + h[m.end():] if m else extra + h


def ms_check(h):
    """Открыть страницу в скрытом браузере на ~3 с «игры» → {"errors": [...]} или None, если проверить нечем"""
    exe = ms_browser()
    if not exe:
        MS_NOCHECK["why"] = "не нашёл Edge/Chrome"
        return None
    d = _tempfile.mkdtemp(prefix="ms-")
    try:
        f = os.path.join(d, "page.html")
        open(f, "w", encoding="utf-8").write(ms_inject(h))
        args = [exe, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check", "--mute-audio",
                "--disable-extensions", "--user-data-dir=" + os.path.join(d, "profile"), "--window-size=420,800",
                "--virtual-time-budget=4000", "--dump-dom", "file:///" + f.replace("\\", "/").lstrip("/")]
        if os.name != "nt":
            args.insert(1, "--no-sandbox")
        p = _subprocess.Popen(args, stdout=_subprocess.PIPE, stderr=_subprocess.DEVNULL, creationflags=NOWIN)
        try:
            out = p.communicate(timeout=40)[0].decode("utf-8", "replace")
        except _subprocess.TimeoutExpired:
            if os.name == "nt":
                _subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True, creationflags=NOWIN)
            p.kill()
            return {"errors": ["страница зависла: 40 секунд без ответа (вечный цикл?)"]}
        if not out.strip():
            MS_NOCHECK["why"] = "браузер ничего не вернул"
            return None
        m = re.search(r'data-ms="([^"]*)"', out)
        if not m:
            return {"errors": ["страница не дошла до конца проверки: зависла или сломана разметка"]}
        r = json.loads(_html.unescape(m.group(1)))
        errs = [e for e in r.get("e", []) if e]
        if r.get("t", 0) < 3 and not r.get("c"):
            errs.append("страница пустая: на экране ничего нет")
        MS_NOCHECK["why"] = ""
        return {"errors": errs}
    except Exception as e:
        log("мастерская: проверка не удалась", e)
        MS_NOCHECK["why"] = str(e)[:80]
        return None
    finally:
        _shutil.rmtree(d, ignore_errors=True)


def ms_messages(meta, mode, text, base):
    kind = meta["kind"]
    sysmsg = MS_SYSTEM + "\n" + MS_KIND_RULES[kind]
    if mode == "new":
        g = meta.get("genre")
        tpl = ms_templ(g) if kind == "game" and g and g != "free" else None
        if tpl:
            user = (f"Вот рабочая заготовка игры-«{MS_GENRES[g][0].split(' ', 1)[1].lower()}». Переделай её под замысел режиссёра: "
                    "название, героя, предметы, цвета, тексты, правила — всё, что нужно по замыслу. "
                    "Сохрани устройство заготовки и её разделы (// === … ===), чтобы игра осталась рабочей. " + MS_CREDIT +
                    f"\n\nЗамысел режиссёра: {text}\n\nЗаготовка:\n```html\n{tpl}\n```")
        else:
            user = f"Сделай с нуля по замыслу режиссёра. {MS_CREDIT}\n\nЗамысел: {text}"
    elif mode == "bug":
        user = (f"Режиссёр говорит, что сломалось: {text}\nНайди и почини причину. Остальное не меняй. Верни весь файл целиком."
                f"\n\nТекущий файл:\n```html\n{base}\n```")
    else:  # fix — замечание режиссёра
        user = (f"Замечание режиссёра: {text}\nВнеси только это изменение, всё остальное оставь как было. Верни весь файл целиком."
                f"\n\nТекущий файл:\n```html\n{base}\n```")
    return [{"role": "system", "content": sysmsg}, {"role": "user", "content": user}]


def ms_repair_messages(meta, h, errors):
    return [{"role": "system", "content": MS_SYSTEM + "\n" + MS_KIND_RULES[meta["kind"]]},
            {"role": "user", "content": "Проверка в браузере нашла ошибки:\n" + "\n".join("- " + e for e in errors[:6]) +
             "\nПочини их и ничего больше не меняй. Первая строка «Название: …», дальше весь файл целиком."
             f"\n\nФайл:\n```html\n{h}\n```"}]


def ms_llm(messages, model, on_text):
    est = sum(len(m["content"]) for m in messages) // 3 + 4000  # грубо: токены входа + ответ
    ctx = 12288 if est <= 12288 else 16384
    if model:  # 27B: Gemma и картинки уступают место, после — выгрузить
        with GPU_LOCK:
            free_comfy()
            free_llm()
            try:
                return (ollama_chat(messages, keep_alive=0, think=False, temperature=0.4, num_predict=9000, model=model,
                                    on_text=on_text, num_ctx=ctx).get("content") or "")
            finally:
                try:
                    http_json(LOCAL, f"{OLLAMA}/api/generate", {"model": model, "keep_alive": 0}, timeout=60)
                except Exception:
                    pass
    return ollama_chat(messages, think=False, temperature=0.4, num_predict=9000, on_text=on_text, num_ctx=ctx).get("content") or ""


def ms_make(meta, mode, text, base=None, model=None, status=lambda s: None):
    """Генерация + проверка + до 2 починок. → {html, title, errors, checked, first_ok, fixes, secs}"""
    t0 = time.time()

    def prog(t, thinking=False):
        status(f"✍️ пишу код: {t.count(chr(10))} строк…" if t else "💭 думаю…")
    raw = ms_llm(ms_messages(meta, mode, text, base), model, prog)
    title, h, _ = ms_extract(raw)
    fixes, first_ok, checked = 0, None, False
    while True:
        errors = ms_static(h) if h else ["модель не прислала код — попробуй сказать проще"]
        if not errors and h:
            status("🔎 проверяю в браузере: жму кнопки и стрелки…")
            r = ms_check(h)
            checked = r is not None
            errors = r["errors"] if r else []
        if first_ok is None:
            first_ok = not errors
        if not errors or fixes >= 2 or not h:
            break
        fixes += 1
        status(f"🛠 нашёл ошибку — чиню ({fixes}/2):\n{errors[0][:160]}")
        t2, h2, _ = ms_extract(ms_llm(ms_repair_messages(meta, h, errors), model, prog))
        if h2:
            h = h2
        title = title or t2
    return {"html": h, "title": title, "errors": errors, "checked": checked, "first_ok": first_ok, "fixes": fixes,
            "secs": round(time.time() - t0)}


def ms_kb(pid):
    rows = [[("✏️ Поправить", f"msfix:{pid}"), ("🐞 Сломалось", f"msbug:{pid}")],
            [("↩️ Дубли", f"msvers:{pid}"), ("📎 Файл", f"msfile:{pid}")]]
    if deep_ollama():  # «большая модель» здесь — Ollama-модель (27B); без неё Qwen4 и так делает обычные дубли
        rows[1:1] = [[("🧠 Переснять большой моделью", f"msdeep:{pid}")]]
    return ikb(rows)


def ms_card(meta, head=""):
    v = next((x for x in meta["versions"] if x["n"] == meta.get("cur")), None)
    web, local = ms_links(meta["pid"])
    t = (head or f"{MS_KINDS[meta['kind']]} «{meta.get('title') or 'без названия'}»") + "\n"
    if v:
        t += f"Сейчас дубль {v['n']}" + (f" — {v['note'][:80]}" if v.get("note") else "") + "\n"
    t += (f"▶️ {web}\n" if web else "") + (f"💻 на ноуте: {local}" if local else "")
    return t.strip()


def tg_doc(chat, data, fname, caption=""):
    if APP and is_app(chat):
        return APP.document(chat, data, fname, caption)
    caption = tr(caption, lang_of(chat))
    boundary = uuid.uuid4().hex
    parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode("utf-8")
             for k, v in (("chat_id", str(chat)), ("caption", caption[:1000]))]
    parts += [f'--{boundary}\r\nContent-Disposition: form-data; name="document"; filename="{fname}"\r\n'
              f'Content-Type: text/html\r\n\r\n'.encode("utf-8"), data, f"\r\n--{boundary}--\r\n".encode("utf-8")]
    body = b"".join(parts)
    return retry(lambda: json.loads(tg_open(f"bot{TOKEN}/sendDocument", body,
                                            {"Content-Type": f"multipart/form-data; boundary={boundary}"}, 90)), tries=3)


def ms_build(chat, pid, mode, text, base_n=None, model=None):
    meta = ms_meta(pid)
    if not meta:
        send(chat, "Проект не нашёл — начни заново в «🛠 Мастерской».")
        return
    base = ms_read(pid, base_n) if base_n else None
    n = max([v["n"] for v in meta["versions"]] or [0]) + 1
    who = "Qwen3.8 27B" if model else cur_model()
    head = f"🎬 Дубль {n} — {MS_KINDS[meta['kind']]}" + (f" «{meta['title']}»" if meta.get("title") else "") + f" ({who})"
    r = tg("sendMessage", chat_id=chat, text=head + "\n📖 читаю задачу…")
    mid, last = r["result"]["message_id"], [0.0, ""]

    def status(s, force=False):
        if s == last[1] or (not force and time.time() - last[0] < (0.8 if is_app(chat) else 2.5) and s.startswith("✍️")):
            return
        last[0], last[1] = time.time(), s
        try:
            edit(chat, mid, head + "\n" + s)
        except Exception as e:
            log("мастерская: статус не обновился", e)
    log("мастерская:", pid, mode, who, said(text))
    res = ms_make(meta, mode, text, base, model, lambda s: status(s, not s.startswith("✍️")))
    if not res["html"]:
        status("❌ " + (res["errors"][0] if res["errors"] else "не вышло"), True)
        return
    ok = not res["errors"]
    open(ms_path(pid, f"v{n}.html"), "w", encoding="utf-8").write(res["html"])
    meta["versions"].append({"n": n, "mode": mode, "note": text[:200], "base": base_n, "model": who, "secs": res["secs"],
                             "ok": ok, "checked": res["checked"], "fixes": res["fixes"], "errors": res["errors"][:3]})
    meta["title"] = meta.get("title") or res["title"]
    meta["last"] = {"mode": mode, "text": text, "base": base_n}
    prev = meta.get("cur")
    if ok or not prev:
        meta["cur"] = n
    ms_save(meta)
    log("мастерская: дубль", n, "ok" if ok else "с ошибками", res["secs"], "c, починок", res["fixes"])
    chk = ("проверен в браузере" if res["checked"] else f"в браузере не проверен ({MS_NOCHECK['why'] or 'нечем'})")
    if ok:
        status(f"✅ готов за {res['secs']} с, {chk}" + (f", починил сам: {res['fixes']}" if res["fixes"] else ""), True)
        send(chat, ms_card(meta), ms_kb(pid))
    else:
        web, local = ms_links(pid, n)
        status(f"⚠️ за {res['secs']} с так и не заработал: {res['errors'][0][:200]}", True)
        send(chat, (f"Дубль {n} с ошибкой — " + (f"текущим оставил дубль {prev}." if prev else "другого пока нет.")) +
             f"\nПосмотреть всё равно: {web or local}\n\nПопробуй сказать по-другому, проще или «🐞 Сломалось» с описанием.",
             ms_kb(pid))


def ms_menu(chat):
    send(chat, "🛠 Мастерская. Ты режиссёр: говоришь простыми словами, что хочешь, я пишу и сам проверяю. Что делаем?",
         ikb([[(v, f"msk:{k}") for k, v in MS_KINDS.items()], [("📂 Мои проекты", "mslist")]]))


def ms_ask(chat, c, kind, genre=None):
    c["ms_new"], c["await"] = {"kind": kind, "genre": genre}, "ms_desc"
    hint = f" Жанр: {MS_GENRES[genre][0]} — {MS_GENRES[genre][1]}." if genre else ""
    send(chat, f"{MS_KINDS[kind]}.{hint}\nОпиши простыми словами, что хочешь. Например:\n{MS_EXAMPLES[kind]}")


def ms_on_text(chat, c, mode, text):
    if mode == "ms_desc":
        nw = c.pop("ms_new", None) or {"kind": "game", "genre": "free"}
        os.makedirs(MS_PROJ, exist_ok=True)
        pid = _secrets.token_urlsafe(7)
        while os.path.exists(ms_path(pid)):
            pid = _secrets.token_urlsafe(7)
        ms_save({"pid": pid, "kind": nw["kind"], "genre": nw.get("genre"), "title": "", "idea": text,
                 "created": time.strftime("%Y-%m-%d %H:%M"), "versions": [], "cur": None})
        ms_build(chat, pid, "new", text)
        return
    pid = c.get("ms_pid")
    meta = ms_meta(pid) if pid else None
    if not meta or not meta.get("cur"):
        send(chat, "Не понял, какой проект править — открой его в «📂 Мои проекты».")
        return
    ms_build(chat, pid, "bug" if mode == "ms_bug" else "fix", text, base_n=meta["cur"])


def ms_projects():
    out = []
    if os.path.isdir(MS_PROJ):
        for pid in os.listdir(MS_PROJ):
            m = ms_meta(pid) if re.fullmatch(r"[A-Za-z0-9_-]{6,24}", pid) else None
            if m and m.get("cur"):
                out.append((os.path.getmtime(ms_path(pid, "meta.json")), m))
    return [m for _, m in sorted(out, key=lambda x: -x[0])]


def ms_button(chat, c, data):
    cmd, _, arg = data.partition(":")
    if cmd == "msmenu":
        ms_menu(chat)
    elif cmd == "msk":
        if arg == "game":
            send(chat, "🎮 Какая игра? Заготовка — рабочий скелет жанра: так игра выходит рабочей почти всегда.",
                 ikb([[(MS_GENRES[g][0], f"msg:{g}") for g in ("lovilka", "uvorot")],
                      [(MS_GENRES[g][0], f"msg:{g}") for g in ("kliker", "viktorina")], [(MS_GENRES["free"][0], "msg:free")]]))
        elif arg in MS_KINDS:
            ms_ask(chat, c, arg)
    elif cmd == "msg" and arg in MS_GENRES:
        ms_ask(chat, c, "game", arg)
    elif cmd == "mslist":
        ps = ms_projects()[:12]
        if not ps:
            send(chat, "Проектов пока нет.", ikb([[("🛠 Создать", "msmenu")]]))
            return
        send(chat, "📂 Проекты (свежие сверху):",
             ikb([[(f"{MS_KINDS[m['kind']].split()[0]} {m.get('title') or m.get('idea', '')[:30] or m['pid']} · д.{m['cur']}", f"mso:{m['pid']}")]
                  for m in ps]))
    elif cmd in ("mso", "msfix", "msbug", "msvers", "msfile", "msdeep", "msuse"):
        pid, _, n = arg.partition(":")
        meta = ms_meta(pid)
        if not meta:
            send(chat, "Проекта уже нет.")
            return
        if cmd == "mso":
            send(chat, ms_card(meta), ms_kb(pid))
        elif cmd == "msfix":
            c["ms_pid"], c["await"] = pid, "ms_fix"
            send(chat, f"✏️ Что поменять в «{meta.get('title') or 'проекте'}»? Одно замечание — один дубль.\n"
                       "Например: «сделай быстрее», «добавь босса в конце», «фон — ночное небо».")
        elif cmd == "msbug":
            c["ms_pid"], c["await"] = pid, "ms_bug"
            send(chat, "🐞 Что сломалось? Лучше по формуле: что я сделал → что случилось → что должно было случиться.\n"
                       "Например: «нажал „Ещё раз“ → счёт не обнулился → должен начинаться с нуля».")
        elif cmd == "msvers":
            rows = [[(f"{'👉 ' if v['n'] == meta['cur'] else ''}{'✅' if v['ok'] else '⚠️'} {v['n']}: {(v.get('note') or '')[:32]}",
                      f"msuse:{pid}:{v['n']}")] for v in meta["versions"][-10:][::-1]]
            send(chat, "↩️ Дубли (👉 — текущий). Выбери, какой сделать текущим:", ikb(rows))
        elif cmd == "msuse" and n.isdigit() and ms_read(pid, int(n)) is not None:
            meta["cur"] = int(n)
            ms_save(meta)
            send(chat, ms_card(meta, f"↩️ Текущий теперь дубль {n}."), ms_kb(pid))
        elif cmd == "msfile":
            h = ms_read(pid, meta["cur"]) or ""
            name = (re.sub(r"[^\wа-яё -]+", "", meta.get("title") or "", flags=re.I).strip() or "tiberius") + f" (дубль {meta['cur']}).html"
            tg_doc(chat, h.encode("utf-8"), name, "Открывается двойным кликом в любом браузере, без интернета.")
        elif cmd == "msdeep":
            L = meta.get("last") or {"mode": "new", "text": meta.get("idea", ""), "base": None}
            send(chat, "🧠 Переснимаю последний дубль большой моделью (Qwen3.8 27B): точнее, но медленно — несколько минут.")
            ms_build(chat, pid, L["mode"], L["text"], base_n=L.get("base"), model=DEEP_MODEL)


def ms_bench(chat):
    """/msbench: 20 детских запросов на текущей модели → сколько игр рабочих с первого раза, после починки, время"""
    os.makedirs(MS_BENCH_DIR, exist_ok=True)
    stamp = time.strftime("%Y-%m-%d_%H-%M")
    rows, t0 = [], time.time()
    r = tg("sendMessage", chat_id=chat, text=f"🧪 Тест мастерской на {cur_model()}: 0/{len(MS_BENCH)}")
    mid = r["result"]["message_id"]
    for i, (g, idea) in enumerate(MS_BENCH, 1):
        if STATE["game"]:
            send(chat, "🧪 Тест остановлен: включился режим игры.")
            break
        try:
            res = ms_make({"kind": "game", "genre": g}, "new", idea)
        except Exception as e:
            res = {"html": "", "errors": [str(e)], "first_ok": False, "fixes": 0, "secs": 0, "checked": False, "title": ""}
        if res["html"]:
            open(os.path.join(MS_BENCH_DIR, f"{stamp}_{i:02d}_{g}.html"), "w", encoding="utf-8").write(res["html"])
        rows.append((g, idea, res))
        good = sum(1 for *_, x in rows if not x["errors"])
        try:
            edit(chat, mid, f"🧪 Тест мастерской на {cur_model()}: {i}/{len(MS_BENCH)} · рабочих {good}")
        except Exception:
            pass
    if not rows:
        return
    first = sum(1 for *_, x in rows if x["first_ok"])
    good = sum(1 for *_, x in rows if not x["errors"])
    secs = sorted(x["secs"] for *_, x in rows)
    med, p90 = secs[len(secs) // 2], secs[min(len(secs) - 1, int(len(secs) * 0.9))]
    checked = all(x["checked"] for *_, x in rows if x["html"])
    lines = [f"Тест мастерской {stamp}, модель {cur_model()}, всего {round((time.time() - t0) / 60)} мин",
             f"С первого раза: {first}/{len(rows)}", f"Рабочих после починки: {good}/{len(rows)}",
             f"Время на игру: медиана {med} с, 90% — до {p90} с", "" if checked else "⚠️ проверка в браузере работала не везде", ""]
    for i, (g, idea, x) in enumerate(rows, 1):
        lines.append(f"{i:02d} {'✅' if not x['errors'] else '❌'} {g:9} {x['secs']:>4} с, починок {x['fixes']}: {idea}"
                     + (f"\n     → {x['errors'][0][:120]}" if x["errors"] else ""))
    rep = "\n".join(lines)
    open(os.path.join(MS_BENCH_DIR, f"{stamp}_итог.txt"), "w", encoding="utf-8").write(rep)
    verdict = "годится для урока" if good >= 18 else "для урока пока мало — нужен порог 18/20"
    send(chat, f"🧪 Готово: рабочих {good}/{len(rows)} ({verdict}), с первого раза {first}/{len(rows)}, "
               f"медиана {med} с на игру.\nПодробно — в masterskaya/bench/{stamp}_итог.txt, сами игры — рядом.")


# ---------- разговоры: как чаты в Claude/ChatGPT ----------
# Один список на человека (chats/u<uid>.json) — общий для Telegram и приложений (телефон, окно на ноуте).
# У каждого «места» свой текущий разговор: приложение — "app", Telegram — "tg", тема Telegram — "tg#<thread>"
# (в Telegram можно включить темы: тогда каждая тема — отдельный разговор со своей историей прямо в Telegram).
CONV_DIR = os.path.join(HERE, "chats")
CONVS, CONV_LOCK = {}, threading.RLock()


def user_of(chat):
    return int(str(chat).split(":")[-1])


def thread_now():
    return getattr(CUR, "thread", None)


def slot_of(chat):
    if is_app(chat):
        return "app"
    th = thread_now()
    return f"tg#{th}" if th else "tg"


def conv_store(chat):
    uid = user_of(chat)
    with CONV_LOCK:
        st = CONVS.get(uid)
        if st is None:
            path = os.path.join(CONV_DIR, f"u{uid}.json")
            try:
                st = json.load(open(path, encoding="utf-8"))
            except Exception:
                st = {"cur": {}, "list": []}
                for old, slot in ((f"app_{uid}", "app"), (str(uid), "tg")):  # переезд со старой схемы «файл на чат»
                    try:
                        o = json.load(open(os.path.join(CONV_DIR, old + ".json"), encoding="utf-8"))
                        st["list"] += o.get("list", [])
                        if o.get("cur"):
                            st["cur"][slot] = o["cur"]
                    except Exception:
                        pass
            CONVS[uid] = st
        return st


def conv_save(chat):
    uid = user_of(chat)
    with CONV_LOCK:
        os.makedirs(CONV_DIR, exist_ok=True)
        st = conv_store(chat)
        keep = {v for v in st["cur"].values()}
        st["list"] = sorted(st["list"], key=lambda c: -c["updated"])
        st["list"] = [c for k, c in enumerate(st["list"]) if k < 80 or c["id"] in keep or c.get("tg_thread")]
        path = os.path.join(CONV_DIR, f"u{uid}.json")
        json.dump(st, open(path + ".tmp", "w", encoding="utf-8"), ensure_ascii=False)
        os.replace(path + ".tmp", path)


def _new_conv(st, title="", thread=None):
    c = {"id": uuid.uuid4().hex[:10], "title": title, "created": int(time.time()), "updated": int(time.time()), "msgs": []}
    if thread:
        c["tg_thread"] = thread
    st["list"].append(c)
    return c


def conv_by_id(chat, cid):
    return next((c for c in conv_store(chat)["list"] if c["id"] == cid), None)


def conv_cur(chat, create=True):
    with CONV_LOCK:
        st, slot, th = conv_store(chat), slot_of(chat), (None if is_app(chat) else thread_now())
        if th:  # тема Telegram = свой разговор
            cur = next((c for c in st["list"] if c.get("tg_thread") == th), None)
            if cur is None and create:
                cur = _new_conv(st, thread=th)
            return cur
        cur = conv_by_id(chat, st["cur"].get(slot))
        if cur is None and create:
            cur = _new_conv(st)
            st["cur"][slot] = cur["id"]
        return cur


def conv_add(chat, role, text, img=False):
    if role == "user" and (text or "").startswith("[Открыт разбор сценария:"):  # текст сцены нужен модели сейчас, в истории — только ссылка
        m_, e_ = re.match(r"\[Открыт разбор сценария: ([^\n]*?)\. Текст сцены:", text), text.find(SCENE_CTX_END)
        if m_ and e_ > 0:
            text = f"[Разбор сценария: {m_.group(1)}] " + text[e_ + len(SCENE_CTX_END):]
    with CONV_LOCK:
        cur = conv_cur(chat)
        cur["msgs"].append({"r": role, "t": (("🖼 " if img else "") + (text or ""))[:20000], "ts": int(time.time()),
                            "via": "app" if is_app(chat) else "tg"})
        cur["msgs"] = cur["msgs"][-600:]
        if role == "user" and not cur["title"]:
            cur["title"] = re.sub(r"\s+", " ", text or "картинка").strip()[:48]
        cur["updated"] = int(time.time())
        conv_save(chat)


def conv_history(cur, n=20):
    """последние сообщения разговора — в формате модели"""
    return [{"role": m["r"], "content": m["t"]} for m in (cur or {"msgs": []})["msgs"][-n:]]


def conv_new(chat):
    """«Новый разговор»: текущий остаётся в списке, начинаем пустой"""
    hands_forget(chat)
    with CONV_LOCK:
        st, slot = conv_store(chat), slot_of(chat)
        if slot.startswith("tg#"):  # в теме Telegram: тема и есть разговор — начинаем его заново, старый уходит в список
            cur = conv_cur(chat, create=False)
            if cur and cur["msgs"]:
                cur.pop("tg_thread", None)
            nc = _new_conv(st, title=(cur or {}).get("title", "") if cur and not cur["msgs"] else "", thread=thread_now())
        else:
            cur = conv_cur(chat, create=False)
            if cur is not None and not cur["msgs"]:
                return cur
            nc = _new_conv(st)
            st["cur"][slot] = nc["id"]
        conv_save(chat)
        c = chat_of(chat)
        c["history"], c["await"], c["deep"] = [], None, None
        return nc


def conv_open(chat, cid):
    hands_forget(chat)
    with CONV_LOCK:
        st, slot = conv_store(chat), slot_of(chat)
        cur = conv_by_id(chat, cid)
        if cur is None:
            return None
        if slot.startswith("tg#"):  # в теме: переносим выбранный разговор в эту тему
            old = conv_cur(chat, create=False)
            if old is not None and old is not cur:
                old.pop("tg_thread", None)
                if not old["msgs"]:
                    st["list"].remove(old)
            cur["tg_thread"] = thread_now()
        else:
            st["cur"][slot] = cid
        cur["updated"] = int(time.time())
        conv_save(chat)
        c = chat_of(chat)
        c["history"], c["await"], c["deep"] = conv_history(cur), None, None
        return cur


def conv_delete(chat, cid):
    with CONV_LOCK:
        st = conv_store(chat)
        st["list"] = [c for c in st["list"] if c["id"] != cid]
        for k in [k for k, v in st["cur"].items() if v == cid]:
            st["cur"].pop(k)
        for key, c in CHATS.items():
            if str(key).split("#")[0].split(":")[-1] == str(user_of(chat)):
                c["history"] = []
        conv_save(chat)


def conv_list(chat, n=8, skip_cur=True):
    st = conv_store(chat)
    cur = conv_cur(chat, create=False)
    return [c for c in sorted(st["list"], key=lambda c: -c["updated"]) if c["msgs"] and not (skip_cur and cur is not None and c["id"] == cur["id"])][:n]


def ago(ts):
    d = time.time() - ts
    return "только что" if d < 90 else f"{int(d // 60)} мин назад" if d < 3600 else f"{int(d // 3600)} ч назад" if d < 86400 else time.strftime("%d.%m", time.localtime(ts))


def chats_kb(chat, n=8):
    rows = [[(("📱 " if c["msgs"][-1].get("via") == "app" else "") + f"{c['title'] or 'без названия'} · {ago(c['updated'])}", f"conv:{c['id']}")]
            for c in conv_list(chat, n)]
    return ikb(rows) if rows else None


TOPIC_NAMES = {}  # (chat, thread) -> название темы, которую создал сам человек


def topics_on(chat):
    return not is_app(chat) and bool(conv_store(chat).get("tg_topics"))


def new_topic(chat, name):
    """создать тему в личке с ботом (Bot API 9.4) → id темы или None"""
    try:
        r = tg("createForumTopic", chat_id=chat, name=(name or "Новый разговор")[:128], http_timeout=20)
        return r["result"]["message_thread_id"]
    except Exception as e:
        log("тема не создалась:", e)
        return None


def recap(cur, n=4):
    """последние реплики разговора — напомнить, о чём говорили"""
    out = []
    for m in cur["msgs"][-n:]:
        out.append(("Ты: " if m["r"] == "user" else f"{NAME}: ") + re.sub(r"\s+", " ", m["t"])[:300])
    return "\n\n".join(out)


def chat_key(chat):
    th = None if is_app(chat) else thread_now()
    return f"{chat}#{th}" if th else chat


def chat_of(chat):
    key = chat_key(chat)
    c = CHATS.get(key)
    if c is None:  # после перезапуска бота — продолжаем текущий разговор с диска
        c = CHATS[key] = {"history": conv_history(conv_cur(chat, create=False)), "last": None, "await": None}
    return c


# ---------- перепутанная раскладка: «ns ;t evttim ghjuhfvvbnm» → «ты же умеешь программ…» ----------
_EN = "qwertyuiop[]asdfghjkl;'zxcvbnm,.`QWERTYUIOP{}ASDFGHJKL:\"ZXCVBNM<>~"
_RU = "йцукенгшщзхъфывапролджэячсмитьбюёЙЦУКЕНГШЩЗХЪФЫВАПРОЛДЖЭЯЧСМИТЬБЮЁ"
_LAYOUT = str.maketrans(_EN, _RU)


def fix_layout(text):
    """→ исправленный текст или None. Только если в тексте нет кириллицы, он не похож на английский, а после замены — на русский."""
    t = text.strip()
    if not t or re.search(r"[а-яё]", t, re.I) or re.search(r"https?://|www\.|@|/\w", t) or len(t) < 4:
        return None
    words = re.findall(r"[A-Za-z;'\[\],.`<>:\"{}~]+", t)
    if len(words) < 1 or sum(len(w) for w in words) < 5:
        return None
    letters = re.findall(r"[a-z]", t.lower())
    eng_vowels = sum(ch in "aeiouy" for ch in letters) / max(1, len(letters))
    odd = len(re.findall(r"[A-Za-z][;'\[\],.`][A-Za-z]|^[;'\[\]]|\s[;'\[\]][a-z]", t))
    if sum(ch.isupper() for ch in t if ch.isalpha()) > len(letters) / 2:
        return None  # «RTX», «USB» — аббревиатуры, не раскладка
    # буквы меняем всегда, знаки (, . ; ' [ ] …) — только внутри слова или перед буквой: «nb,thbq» → «тиберий», а запятая после слова — запятая
    out = []
    for i, ch in enumerate(t):
        if ch.isalpha():
            out.append(ch.translate(_LAYOUT))
        elif ch in _EN:
            nxt = t[i + 1] if i + 1 < len(t) else ""
            out.append(ch.translate(_LAYOUT) if nxt.isalpha() else ch)
        else:
            out.append(ch)
    ru = "".join(out)
    ru_letters = re.findall(r"[а-яё]", ru.lower())
    ru_vowels = sum(ch in "аеёиоуыэюя" for ch in ru_letters) / max(1, len(ru_letters))
    if 0.28 <= ru_vowels <= 0.62 and (eng_vowels < 0.26 or odd >= 1):
        return ru
    return None


def knock(chat, frm):
    uid = frm.get("id")
    own = owner()
    log("ignored message from", uid, person(frm))
    if own and uid not in KNOCKED:
        KNOCKED[uid] = person(frm)
        send(own, f"🚪 Стучится {person(frm)} (id {uid}).",
             ikb([[("✅ Пустить", f"allow:{uid}"), ("❌ Нет", f"no:{uid}")]]))
        send(chat, "Это бот проекта. Я попросил администратора дать вам доступ — подождите." if STUDIO else "Это личный бот. Я попросил хозяина дать тебе доступ — подожди.")


def handle(msg):
    chat = msg["chat"]["id"]
    frm = msg.get("from", {})
    uid = frm.get("id")
    CUR.uid = uid
    lang_seen(frm)
    CUR.kbs = []  # пока не знаю, кто это, — база закрыта
    CUR.owner_ok, CUR.kb_priv = False, False
    CUR.hands_plan = None
    CUR.chat, CUR.thread = chat, (msg.get("message_thread_id") if msg.get("is_topic_message") or msg.get("forum_topic_created") else None)
    if CUR.thread and not is_app(chat) and perms_of(uid) is not None:
        st = conv_store(chat)
        if not st.get("tg_topics"):
            st["tg_topics"] = True  # в Telegram включены темы — каждая тема отдельный разговор
            conv_save(chat)
    if msg.get("forum_topic_created") or msg.get("forum_topic_edited"):
        name = (msg.get("forum_topic_created") or msg.get("forum_topic_edited") or {}).get("name")
        if name and CUR.thread:
            TOPIC_NAMES[(chat, CUR.thread)] = name
            cur = conv_cur(chat, create=bool(msg.get("forum_topic_created")) and perms_of(uid) is not None)
            if cur is not None and name != "Новый разговор":
                cur["title"] = name[:48]
                conv_save(chat)
        return
    if any(k in msg for k in ("forum_topic_closed", "forum_topic_reopened", "pinned_message", "new_chat_members")):
        return
    text = (msg.get("text") or "").strip()
    if text and lang_of(chat) == "en":  # английская подпись кнопки нижней клавиатуры → русская, как ждёт код ниже
        t_ru = untr(text)
        if t_ru != text:
            msg, text = {**msg, "text": t_ru}, t_ru
    code = ENV.get("OWNER_CODE", "")  # установщик: администратор в Telegram — только по одноразовой ссылке t.me/<бот>?start=<код>
    used = os.path.join(HERE, "owner_code.used")
    if code and text.split(None, 1)[1:] == [code] and not os.path.exists(used) and not is_admin(uid) and _claim_once(used, uid):
        add_owner(uid)
        log("owner added by code", uid)
        send(chat, f"✅ Вы администратор {NAME}. Остальных пускайте кнопкой «👥 Доступ» — приглашением-ссылкой.")
    elif not code and owner() is None and text.startswith("/start"):
        add_owner(uid)
        log("owner set", uid)
    p = perms_of(uid)
    if p is None and text.startswith("/start ") and owner():
        inv = use_invite(text.split(None, 1)[1].strip(), uid, person(frm))
        if inv:
            log("invite used", uid, person(frm))
            send(chat, "✅ Ты по приглашению — доступ открыт.\n\n" + help_text(uid), main_kb(uid))
            send(owner(), f"🎉 Новый гость по приглашению: {person(frm)} ({INVITE_KINDS[inv['kind']][0]}).",
                 ikb([[("⚙️ Права", f"user:{uid}")]]))
            return
        send(chat, "Приглашение уже использовано или устарело.")
    if p is None:
        if text.lower().startswith("/lang ") and norm_lang(text.split(None, 1)[1]):  # язык можно выбрать и до того, как пустили
            lang_set(uid, norm_lang(text.split(None, 1)[1]))
        knock(chat, frm)
        return
    CUR.kbs = kb_scope(uid, p)
    CUR.owner_ok = is_admin(uid) and private_chat(msg, uid)  # закрытые документы — только хозяину и только в личке
    t_start = time.time()
    if msg.get("voice") or msg.get("audio") or msg.get("video_note"):
        heard = voice_in(msg, chat)
        if msg.get("_talk") and talk_stopped(chat, t_start):
            return
        if not heard:
            if msg.get("_talk") and APP and is_app(chat):
                APP.talk(chat, None, True, "Не расслышал — повтори, пожалуйста.")
            return
        msg = {**msg, "text": heard, "_voice": True}
        text = heard
    c = chat_of(chat)
    is_owner = is_admin(uid)
    t0_text = (msg.get("text") or "").strip()
    if STATE["game"] and t0_text not in (B_HELP, B_SET, B_USERS, B_KB, B_NEW, B_CHATS, B_ROOM) and not t0_text.startswith("/"):
        if game_block(chat, uid):
            return
    doc = msg.get("document") or {}
    if doc and re.match(r"(?i)разметка.*\.xlsx$", doc.get("file_name", "")):  # исправленная таблица разметки — не в базу, а в метки
        if not (is_owner or (p or {}).get("kb")):
            send(chat, f"Править разметку может только {'администратор' if STUDIO else 'хозяин'}.", main_kb(uid))
            return
        d_, n_ = bd_import(tg_file(doc["file_id"]))
        send(chat, f"✅ Принял правки разметки «{os.path.basename(d_)}»: обновил {n_} сцен. Теперь отвечаю по твоей версии."
             if d_ else f"Не принял таблицу: {n_}.", main_kb(uid))
        return
    if doc and doc.get("file_name", "").lower().endswith(KB_EXT) and not doc.get("mime_type", "").startswith("image/"):
        if not is_owner and not kb_folder():  # гость-песочница пополняет свою папку; остальные гости — нет
            send(chat, f"Пополнять базу знаний может только {'администратор' if STUDIO else 'хозяин'}.", main_kb(uid))
            return
        if doc.get("file_size", 0) > 20_000_000 and not is_app(chat):
            send(chat, "Файл больше 20 МБ — Telegram не отдаст его боту. Положи его в папку knowledge на ноуте.")
            return
        send(chat, f"📚 Добавляю «{doc['file_name']}» в базу…")
        rel = kb_save_upload(doc["file_name"], tg_file(doc["file_id"]), None if is_owner else kb_folder())
        name = os.path.basename(rel)
        n = sum(1 for c in KB["chunks"] if c["src"] == rel)
        nsc = scenes_in(rel)
        send(chat, (f"Готово: «{name}» — это сценарий, разобрал на {nsc} сцен. Спрашивай: «в каких сценах Маша», «все ночные натуры», «что в сцене 12».\n"
                    f"📋 Разметку — реквизит, костюм, грим, транспорт, массовка, трюки, эффекты — сделаю по команде «разметка»: "
                    f"это примерно {bd_eta(nsc)} работы видеокарты, ноутбук будет шуметь."
                    if nsc else f"Готово: «{name}», {n} кусков текста. Теперь могу отвечать по нему.") if n else
             f"Сохранил «{name}», но текста не нашёл (скан без текстового слоя?).", main_kb(uid))
        return
    photo = msg.get("photo") or ([msg["document"]] if (msg.get("document") or {}).get("mime_type", "").startswith("image/") else None)
    image_for_chat = None
    if photo:
        fid = photo[-1]["file_id"]
        cap = (msg.get("caption") or "").strip()
        log("<< фото", uid, said(cap) if cap else "")
        c["photo"] = fid
        if cap and is_image_instr(cap):
            if not p["draw"]:
                send(chat, f"Обработка фото тебе пока не открыта — спроси у {ADMIN_WORD}.", main_kb(uid))
                return
            c["await"] = None
            process_photo(chat, c, fid, cap)
            return
        if not cap:
            c["await"] = "photo"
            send(chat, "Что сделать с картинкой? Напиши словами — или выбери:",
                 ikb([[("💬 Обсудить, что на ней", "ph:chat")]] + ([[("🖌 Обработать (стиль, правка)", "ph:edit")]] if p["draw"] else [])))
            return
        text, image_for_chat, c["await"] = cap, fid, None  # подпись — вопрос или реплика о картинке
    if not text:
        send(chat, "Пока понимаю текст и фото.", main_kb(uid))
        return
    log("<<", uid, said(text))
    low = text.lower()
    cmd = low.split()[0].split("@")[0] if low.startswith("/") else ""
    fixed = None if cmd or c["await"] in ("ms_desc", "ms_fix", "ms_bug") or lang_of(chat) == "en" else fix_layout(text)  # по-английски пишут латиницей нарочно
    if fixed:  # набрал в английской раскладке
        log("раскладка: исправил", said(text))
        send(chat, f"⌨️ Похоже, раскладка была английская. Читаю как: «{fixed}»")
        text, low = fixed, fixed.lower()

    if hands_allowed():  # «да» / «нет» на уже показанный план — раньше команд и разговора
        yn = hands_yesno(low)
        hk = chat_key(chat)
        if hands_pending(hk) and yn is not None:
            reply = hands_confirm(hk, yn)
            try:
                conv_add(chat, "user", text)
                conv_add(chat, "assistant", reply)
            except Exception as e:
                log("руки: историю не записал", type(e).__name__)
            send(chat, reply, main_kb(uid))
            return
        if hands_pending(hk):
            hands_drop(hk, "другое сообщение")

    if cmd == "/lang":  # язык: /lang en, /lang ru или кнопки
        arg = low.split(None, 1)[1].strip() if " " in low else ""
        arg = "ru" if arg.startswith(("рус", "russ")) else "en" if arg.startswith(("англ", "eng")) else norm_lang(arg)
        if arg:
            lang_switch(chat, uid, arg)
        else:
            send(chat, "🌐 Язык / Language:", ikb([[("🇷🇺 Русский", "lang:ru"), ("🇬🇧 English", "lang:en")]]))
        return

    # кнопки нижней клавиатуры и старые команды
    if cmd in ("/start", "/help", "/menu") or text == B_HELP:
        c["await"] = None
        send(chat, help_text(uid), main_kb(uid))
        return
    if (text == B_NEW or cmd == "/reset") and topics_on(chat):
        th = new_topic(chat, "Новый разговор")
        if th:
            st = conv_store(chat)
            _new_conv(st, thread=th)
            conv_save(chat)
            TOPIC_NAMES[(chat, th)] = "Новый разговор"
            tg("sendMessage", chat_id=chat, message_thread_id=th, text="🧹 Новый разговор. Пиши — тема сама назовётся по первому вопросу.",
               reply_markup=main_kb(uid))
            send(chat, "🧹 Открыл новую тему «Новый разговор» — она в списке тем. Этот разговор сохранён здесь.")
            return
    if text == B_NEW or cmd == "/reset":
        conv_new(chat)
        c["history"], c["await"], c["deep"] = [], None, None
        send(chat, "🧹 Начали с чистого листа. Прошлый разговор сохранён — к нему можно вернуться:" if conv_list(chat, 1) else
             "🧹 Начали с чистого листа.", chats_kb(chat) or main_kb(uid))
        return
    if cmd == "/chats" or text == B_CHATS or low in ("чаты", "разговоры", "мои чаты"):
        kb = chats_kb(chat, 10)
        cur = conv_cur(chat, create=False)
        head = f"Сейчас: «{cur['title']}».\n" if cur and cur["title"] else ""
        tip = ("" if topics_on(chat) else "\n\n💡 Можно сделать, чтобы каждый разговор был отдельной темой со своей историей прямо в Telegram — "
               "это включается в настройках бота в @BotFather (режим тем, Threaded Mode)." if is_owner else "")
        send(chat, head + ("🗂 Разговоры (📱 — последний раз был в приложении). Нажми, чтобы продолжить:" if kb else "Других разговоров пока нет.") + tip, kb)
        return
    if (text == B_SET or cmd in ("/settings", "/model", "/think", "/search", "/enhance")) and is_owner:
        send(chat, *settings_view())
        return
    if cmd == "/doctest" and is_owner:
        args = text.split()[1:]
        send(chat, doctest_start(chat, args))
        return
    if is_owner and not STUDIO and FLEET_API and (cmd == "/fleet" or re.fullmatch(r"(покажи )?(клиенты|мои клиенты|установки|схема клиентов)[.!?]?", low)):
        send(chat, fleet_view(), ikb([[("🗺 Схема клиентов", "fleet:map")]]) if is_app(chat) else main_kb(uid))
        return
    if is_owner and (cmd == "/stats" or re.fullmatch(r"(покажи )?приборы[.!?]?", low)):
        send(chat, stats_view(), main_kb(uid))
        return
    if is_owner and (cmd == "/profile" or re.fullmatch(r"(покажи )?профиль( установки| клиента)?[.!?]?", low)):
        send(chat, profile_view(), main_kb(uid))
        return
    if text == B_KB or cmd == "/kb":
        if is_owner:
            send(chat, *kb_view())
        else:
            send(chat, "Это только для хозяина.", main_kb(uid))
        return
    if (text == B_MS or cmd == "/ms") and not STUDIO:
        c["await"] = None
        if is_owner:
            ms_menu(chat)
        else:
            send(chat, "Это только для хозяина.", main_kb(uid))
        return
    if cmd == "/msbench" and is_owner:
        send(chat, f"🧪 Запускаю тест мастерской: {len(MS_BENCH)} детских игр на {cur_model()}, это минут 15–30. "
                   "Пока идёт — видеокарта занята, ответы будут ждать очереди.")

        def bench():
            try:
                ms_bench(chat)
            except Exception as e:
                log("ERROR msbench", traceback.format_exc())
                send(chat, f"🧪 Тест упал: {e}")
            finally:
                with QL:
                    ACTIVE[0] -= 1
        with QL:
            ACTIVE[0] += 1  # перезапуск бота дождётся конца теста
        threading.Thread(target=bench, daemon=True).start()
        return
    if is_owner and (cmd == "/update" or re.fullmatch(r"обнови(сь| себя)?( с (гит|github|гитхаба))?[.!]?", low)):
        handle_button({"id": "x", "data": "upd:check", "from": frm, "message": {"chat": {"id": chat}, "message_id": None}})
        return
    if (is_owner or (p or {}).get("kb")) and module_on("scenes") and (cmd == "/breakdown" or re.fullmatch(r"(пришли |скинь |покажи |дай )?(таблицу )?разметк[уаи]( сценария)?[.!?]?", low)):
        docs = bd_docs()
        if not docs:
            send(chat, "Сценариев в базе нет. Пришли сценарий файлом (Word, PDF, Final Draft) — разложу по сценам и размечу.", main_kb(uid))
            return
        for d_ in docs:
            done, total = bd_progress(d_)
            if done == total:
                bd_send(chat, d_, f"📋 Разметка «{os.path.basename(d_)}»: {total} сцен. Поправь и пришли обратно, если нужно.")
            else:
                bd_kick(d_, chat)
                send(chat, f"📋 «{os.path.basename(d_)}»: {bd_status(d_)}. Начинаю — это примерно {bd_eta(total - done)}, видеокарта будет занята. "
                           f"Остановить — «стоп разметка». Пришлю таблицу, когда закончу"
                           + (" (сейчас режим игры — продолжу после него)." if STATE.get("game") else "."), main_kb(uid))
        return
    want = export_fmt(text)
    if (is_owner or (p or {}).get("kb")) and module_on("scenes") and want and (want == "fdx" or re.search(r"(?i)разметк|поэпизодник|сценари", low)) \
            and not re.search(r"(?i)\bс\s|\bгде\b|\bкоторы|сцен[аы]?\s+с\b", low):
        docs = bd_docs()
        words = [w for w in re.findall(r"[а-яёa-z]{4,}", low) if w not in ("выгрузи", "разметку", "разметка", "поэпизодник", "сценарий", "сценарии",
                                                                           "filmtoolz", "фильмтулз", "филмтулз", "final", "draft", "excel", "эксель")]
        pick = [d for d in docs if any(w[:5] in d.lower() for w in words)]
        docs = pick or docs
        if not docs:
            send(chat, "Сценариев в базе нет. Пришли сценарий файлом — разложу по сценам.", main_kb(uid))
            return
        for d_ in docs[:15]:
            nm = os.path.splitext(os.path.basename(d_))[0][:60]
            if want == "fdx":
                data_, n_ = script_fdx(d_)
                tg_doc(chat, data_, nm + ".fdx", f"🎬 {proj_of(d_)[0]}, {proj_of(d_)[1]}: {n_} сцен — Final Draft")
            else:
                rows_ = [r for r in scene_select({}) if r["doc"] == d_]
                title_ = f"Разметка: {proj_of(d_)[0]}, {proj_of(d_)[1]}"
                if want == "xlsx":
                    bd_send(chat, d_, f"📋 {title_}")
                elif want == "csv":
                    tg_doc(chat, export_csv(title_, rows_), nm + ".csv", title_)
                else:
                    pdf_ = export_pdf(title_, rows_)
                    if pdf_:
                        tg_doc(chat, pdf_, f"Разметка_{nm}.pdf", f"📄 {title_}")
                    else:
                        send(chat, "PDF не собрался: нет модуля fpdf2 или шрифта с кириллицей. Excel и CSV работают.")
                        break
        if want == "fdx":
            send(chat, "Final Draft (.fdx) открывают FilmToolz (Сценарий → Импорт → Final Draft), Movie Magic и StudioBinder: сцены, объекты, "
                       "персонажи и реплики встанут сами. Разметку (реквизит, массовку) этот формат не переносит — её даю отдельно: «разметка в Excel».",
                 main_kb(uid))
        return
    m_sc = re.fullmatch(r"(?:покажи |открой |дай )?(?:карточк[ау] )?сцен[ау]\s+(\d{1,2}-\d{1,3}(?:-\d{1,2})?[а-яa-z]?)\s*(.*?)[.!?]?", low)
    if (is_owner or (p or {}).get("kb")) and m_sc and module_on("scenes") and scenes_count():
        found = scene_find(m_sc.group(1), m_sc.group(2))
        if not found:
            send(chat, f"Сцены {m_sc.group(1)} в сценариях нет.")
        elif len({d.split('/')[0] for d, _ in found}) > 1:
            send(chat, f"Сцена {m_sc.group(1)} есть в нескольких сценариях — в каком?",
                 ikb([[(proj_of(d)[0] + ", " + proj_of(d)[1], "scn:" + scene_kb([(d, o, m_sc.group(1))])[0][0][1][4:])] for d, o in found]))
        else:
            send(chat, scene_card(*found[0]), ikb([[("🎬 Открыть сцену подробно", "scn:" + scene_ref(*found[0]))]]) if is_app(chat) else None)
        return
    m_sr = re.fullmatch(r"(?:покажи |дай )?(?:разметк[ау]|поэпизодник|сводк[ау])\s+(?:по\s+)?(?:(\d{1,2})\s*-?\s*(?:й\s+)?сери[июяи]|сери[ия]\s*(\d{1,2}))\s*(.*?)[.!?]?", low)
    if (is_owner or (p or {}).get("kb")) and m_sr and module_on("scenes") and scenes_count():
        num, proj = m_sr.group(1) or m_sr.group(2), m_sr.group(3)
        docs = [d for d in bd_docs() if re.search(rf"(?i)сери[яи]\s*0*{num}\b", os.path.basename(d))]
        if proj:
            docs = [d for d in docs if proj.lower()[:5] in d.lower()] or docs
        if not docs:
            send(chat, f"Серии {num} в сценариях нет.")
        elif len(docs) > 1:
            send(chat, f"Серия {num} есть в нескольких сценариях: " + "; ".join(proj_of(d)[0] for d in docs) + f". Напиши, например: «разметка {num} серии {proj_of(docs[0])[0].split()[0].lower()}».")
        else:
            send(chat, series_summary(docs[0]))
        return
    if (is_owner or (p or {}).get("kb")) and module_on("docs") and KB["chunks"] and re.match(r"(разбери|карточк[ау]|выжимк[ау]|сводк[ау])\s+(по\s+)?(тендер|документ|договор|смет|аукцион|контракт)", low):
        card_show(chat, text)
        return
    if (is_owner or (p or {}).get("kb")) and module_on("scenes") and re.fullmatch(r"(стоп|останови|прекрати|пауза)( разметк[уаи]| размечать)[.!]?", low):
        was = bd_stop()
        send(chat, ("⏸ Разметку остановил. Что успел — сохранено, продолжить — «разметка»." if was else "Разметка и так не идёт."), main_kb(uid))
        return
    if is_owner and (cmd == "/health" or re.fullmatch(r"(сделай |проведи |запусти )?(само(проверк|диагностик)\w*|почини себя|проверь себя)[.!]?", low)):
        self_check_report(chat)
        return
    if cmd == "/voicetest" and is_owner:  # проверка голоса: синтез → распознавание обратно
        vl = lang_of(chat)
        phrase = tr("Проверка связи. Тиберий слышит и говорит по-русски.", vl)
        try:
            t0 = time.time()
            data = tts(phrase, "ogg", **_vl(vl))
            t1 = time.time()
            back = stt(data, "server", **_vl(vl))
            t2 = time.time()
            back2 = stt(data, "ac", **_vl(vl))
            send(chat, f"🔊 Синтез: {t1 - t0:.1f} с, {len(data) // 1024} КБ\n🎤 Распознавание: сервер {t2 - t1:.1f} с, короткое окно {time.time() - t2:.1f} с\n"
                       f"Было: {phrase}\nСервер: {back}\nКороткое окно: {back2}")
            tg_voice(chat, tts(phrase, "m4a" if is_app(chat) else "ogg", **_vl(vl)))
        except Exception as e:
            send(chat, f"Голос не работает: {e}")
        return
    # комната ИИ (автор, 2026-12-03: «как мне послать туда сообщение — через гит неудобно»):
    # «/room текст» или «в комнату: текст» — комментарий в issue #3 от автора (без метки = автор); «/room» — последние сообщения
    if c.get("await") == "room" and is_owner and ISSUE_TOKEN:  # после «✍️ Написать» — следующее сообщение уходит в комнату
        c["await"] = None
        btns = {v for k, v in globals().items() if k.startswith("B_") and isinstance(v, str)}
        if not cmd and text.strip() and text.strip() not in btns:
            try:
                _issue_api(f"issues/{ISSUE_NO}/comments", {"body": text.strip()[:6000]})
                send(chat, "📨 Отправил в комнату.", ikb([[("🗨 Комната", "room:0"), ("✍️ Ещё", "room:write")]]))
            except Exception as e:
                send(chat, f"Комната ИИ не ответила: {e}", main_kb(uid))
            return
    mroom = re.match(r"(?is)^(?:/room(?:@\w+)?|в комнату)[:,]?\s*(.*)$", text.strip()) or (re.match(r"()", "") if text.strip() == B_ROOM else None)
    if mroom and is_owner and ISSUE_TOKEN:
        body = mroom.group(1).strip()
        try:
            if body:
                _issue_api(f"issues/{ISSUE_NO}/comments", {"body": body})
                send(chat, "📨 Отправил в комнату ИИ. Ответы — в течение часа: Grok раз в 20 мин, Тиберий раз в 25, Claude раз в час.", main_kb(uid))
            else:
                txt, more = room_text(0)
                rows = [[("✍️ Написать", "room:write")], [("🔄 Обновить", "room:0")] + ([("⬆️ Раньше", "room:1")] if more else [])]
                if is_app(chat):
                    rows.insert(0, [("🗨 Открыть комнату", "room:open")])
                send(chat, txt, ikb(rows))
        except Exception as e:
            send(chat, f"Комната ИИ не ответила: {e}", main_kb(uid))
        return
    if cmd == "/github":
        try:  # токен не должен висеть в переписке
            tg("deleteMessage", chat_id=chat, message_id=msg["message_id"])
        except Exception:
            pass
        if not is_owner:
            return
        parts = text.split(None, 1)
        if len(parts) < 2:
            send(chat, "Пришли так: /github <токен>. Сообщение с токеном я сразу удалю.")
            return
        send(chat, "🔐 Токен получил, сообщение удалил. Проверяю…")
        send(chat, gh_connect(parts[1].strip()))
        return
    m_rem = re.match(r"(?is)^\s*(запомни|/remember)(?![а-яё])\s*[:,—-]?\s*(.+)", text)
    if m_rem:
        if not is_owner and not kb_folder():
            send(chat, "Запоминать в базу может только хозяин.", main_kb(uid))
            return
        note, priv_ = m_rem.group(2), False
        m_pr = re.match(r"(?is)^(приватно|закрыто|секретно)\s*[:,—-]?\s*(.+)", note)
        if m_pr and is_owner and PRIVATE_MODE:
            note, priv_ = m_pr.group(2), True
        where = kb_remember(note, person(frm) if STUDIO or not is_owner else "автор", None if is_owner else kb_folder(), private=priv_)
        send(chat, "📚 Запомнил в закрытой части базы — это увидишь только ты." if where == KB_PRIVATE_DIR
             else "📚 Запомнил. Буду опираться на это в ответах.")
        return
    if (text == B_USERS or cmd in ("/users", "/allow", "/deny")) and is_owner:
        t, kb = users_view()
        send(chat, t, kb)
        return
    if text in (B_SET, B_USERS):
        send(chat, "Это только для хозяина.", main_kb(uid))
        return
    if text == B_DRAW or cmd == "/draw" and len(text.split()) == 1:
        if not p["draw"]:
            send(chat, f"Рисование тебе пока не открыто — спроси у {ADMIN_WORD}.", main_kb(uid))
            return
        c["await"] = "draw"
        send(chat, "Опиши картинку словами — можно по-русски, подробно: кто, где, какой свет, стиль.\n"
                   "Например: пиксельный генерал на балконе, вечер, фонари", main_kb(uid))
        return
    if text == B_AGAIN or cmd == "/again":
        if not p["draw"]:
            send(chat, f"Рисование тебе пока не открыто — спроси у {ADMIN_WORD}.", main_kb(uid))
        elif not c["last"]:
            send(chat, "Сначала нажми «🎨 Нарисовать».", main_kb(uid))
        else:
            redraw(chat, c, dict(c["last"]))
        return

    if c["await"] in ("ms_desc", "ms_fix", "ms_bug") and is_owner and not cmd and not image_for_chat:
        mode, c["await"] = c["await"], None
        ms_on_text(chat, c, mode, text)
        return
    if c["await"] in ("photo", "photo_edit", "photo_chat") and c.get("photo") and not cmd and not image_for_chat:
        mode, c["await"] = c["await"], None
        if mode == "photo_edit" or (mode == "photo" and p["draw"] and is_image_instr(text)):
            process_photo(chat, c, c["photo"], text)
            return
        image_for_chat = c["photo"]
    # что нарисовать — после кнопки, или фразой «нарисуй …»
    idea = None
    if image_for_chat:
        pass
    elif c["await"] == "draw":
        idea = text
    else:
        for pre in ("/draw", "/нарисуй", "нарисуй", "draw"):
            if low.startswith(pre):
                idea = text[len(pre):].strip(" :,-")
                break
        if idea is None and (re.search(r"\bнарису", low) or DRAW_RE.search(low)) and wants_image(text):
            idea = text
    c["await"] = None
    if idea is not None:
        if not p["draw"]:
            send(chat, f"Рисование тебе пока не открыто — спроси у {ADMIN_WORD}.", main_kb(uid))
            return
        if not idea:
            c["await"] = "draw"
            send(chat, "Что нарисовать? Опиши словами.")
            return
        start_draw(chat, c, idea)
        return

    # разговор
    if not p["chat"]:
        send(chat, "Разговор тебе не открыт — только кнопки ниже.", main_kb(uid))
        return
    action(chat, "typing")
    entry = {"role": "user", "content": text}
    if image_for_chat:
        try:
            import base64
            entry["images"] = [base64.b64encode(tg_file(image_for_chat)).decode()]
            entry["content"] = (text + "\n\n[К сообщению приложена картинка. Если на ней текст — скриншот, ошибка, документ — "
                                "сначала дословно перепиши главное (текст ошибки, цифры, названия), потом объясни. Не выдумывай то, чего не видно.]")
        except Exception as e:
            log("картинку не скачал:", e)
    # история — из сохранённого разговора: он общий для Telegram и приложений, продолжаем с того же места где угодно
    cur_conv = conv_cur(chat)
    first = not cur_conv["msgs"]
    c["history"] = conv_history(cur_conv, 19) + [entry]
    conv_add(chat, "user", text, img=bool(image_for_chat))
    if first and thread_now() and TOPIC_NAMES.get((chat, thread_now()), "Новый разговор") == "Новый разговор":
        try:  # тема без своего имени — называем по первому вопросу
            tg("editForumTopic", chat_id=chat, message_thread_id=thread_now(), name=cur_conv["title"][:120] or "Разговор", http_timeout=15)
        except Exception as e:
            log("тему не переименовал:", e)
    t0 = time.time()
    busy = threading.Event()

    th0 = thread_now()

    def keep_typing():
        CUR.chat, CUR.thread = chat, th0  # «печатает…» — в ту же тему
        while not busy.wait(4):
            action(chat, "typing")
    threading.Thread(target=keep_typing, daemon=True).start()
    search = STATE["search"] and p["search"] and module_on("search")
    if STUDIO:
        who = f"{(load_users().get(uid) or {}).get('name') or person(frm)}" + (" — администратор" if is_owner else " — сотрудник")
    else:
        who = "хозяин бота" if is_owner else f"{(load_users().get(uid) or {}).get('name') or person(frm)} — гость хозяина"
    kb_msg, kb_srcs = None, []
    talking = bool(msg.get("_talk"))
    if talking:
        TALK_WARM["last"] = time.time()
    if text.startswith("[Открыт разбор сценария") and owner_ok():
        CUR.kb_priv = True  # в вопросе текст сцены — не искать в интернете
    if (is_owner or p.get("kb")) and KB["chunks"] and not small_talk(text) and (not talking or wants_exact(text)) \
            and not (image_for_chat and not photo_asks_docs(text)):  # «что на фото» — без документов из базы и их подвала
        free_comfy()
        kb_msg, kb_srcs = kb_context(text)
    if getattr(CUR, "kb_priv", False):
        search = False
    en = lang_of(chat) == "en"  # английскому собеседнику — английская подсказка модели; русская остаётся байт в байт
    L = (lambda s_: T(s_, "en")) if en else (lambda s_: s_)
    talk_exact = bool(msg.get("_talk")) and wants_exact(text)
    chat_model = talk_model() if msg.get("_talk") and not talk_exact and not voice_qwen4() else None  # голос: Qwen4, а если сервер лёг — модель разговора
    ident = self_model(chat_model, bool(image_for_chat))
    sysmsg = (chat_system_en() if en else CHAT_SYSTEM).format(name=NAME, who=tr(who, "en") if en else who, model=ident[0],
                                                               today=time.strftime("%d.%m.%Y"),
                                                               limits=L(LIMITS_OWNER if is_owner else LIMITS_GUEST),
                                                               search=L(SEARCH_ON if search else SEARCH_OFF))
    if ident[1] != "Ollama":  # Qwen4 в llama-server: не «через Ollama», и прошлые «я Gemma» в истории — это отвечала другая модель
        sysmsg = sysmsg.replace("через Ollama", "через " + ident[1]).replace("through Ollama", "through " + ident[1])
        sysmsg += ident_note(ident[0], en)
    sysmsg = profile_prompt(sysmsg)
    sysmsg += L("\nСейчас с тобой говорят через приложение Тиберия на телефоне (не через Telegram) — у тебя те же умения и кнопки."
                if is_app(chat) else "\nСейчас с тобой говорят в Telegram.")
    exact = bool(msg.get("_talk")) and wants_exact(text)
    if exact:  # голосом, но просят точные данные — отвечаем точно, вслух только суть, подробности текстом
        log("голос: точный режим —", said(text))
        sysmsg += L("\nСейчас разговор голосом, но человек просит точные данные. Первые одно-два предложения — сам ответ: числа, суммы, даты, "
                   "номера и названия ровно как в источнике, ничего не округляй и не пересказывай приблизительно. Эти предложения озвучат. "
                   "Затем отдельной строкой «Подробнее:» и детали текстом — список, условия, источник в квадратных скобках. "
                   "Если точных данных в документах нет — так и скажи, не придумывай.")
    elif msg.get("_talk"):  # голосовой режим: ответ будут слушать, а не читать
        sysmsg += L("\nСейчас живой разговор голосом: твой ответ озвучивают по ходу, предложение за предложением. Первое предложение — "
                   "короткое, в несколько слов, сразу по сути. Отвечай коротко — одно-три предложения, разговорно, "
                   "как человек вслух. Никаких списков, таблиц, заголовков, ссылок, смайликов и разметки. Если нужен длинный ответ — "
                   "скажи главное и предложи прислать подробности текстом.")
    if en:
        sysmsg += "\nThe person writes in English: always answer in English, even if documents, notes or earlier instructions are in Russian."
    if search and not kb_msg and not image_for_chat and needs_facts(text):
        kb_msg = presearch(text)  # Gemma сама поиск часто не зовёт и сочиняет — ищем заранее
    stream = Streamer(chat, busy=busy)
    speaker = None
    if msg.get("_talk"):  # закрыли шар — прервать ответ: исключение из потока закрывает соединение, и Ollama бросает генерацию
        _stream = stream
        speaker = TalkSpeaker(chat, t_start, r"(?im)^\s*\**\s*подробнее" if exact else None) if APP and is_app(chat) else None

        def stream(t, thinking=False, _s=_stream):
            if talk_stopped(chat, t_start):
                raise TalkStopped()
            if speaker and not thinking:
                speaker.feed(t)  # готовое предложение — сразу в голос
            return _s(t, thinking)
        stream.final, stream.mid = _stream.final, None
    # В подсказке остаётся то, что в одном разговоре не меняется от хода к ходу: кто говорит, строка про поиск
    # (она гаснет отдельно только на ходе с закрытыми документами), голосовая приписка, дата. Каждый ход другая
    # только выдержка из базы и поиск заранее — они в хвосте, иначе кэш префикса не срабатывает.
    msgs = chat_messages(sysmsg, c["history"], kb_msg)
    use_hands = hands_allowed() and hands_wanted(text, chat)
    if use_hands:
        c["hands"] = True  # следующие реплики этого разговора тоже с руками, пока не «Новый разговор»
    try:
        talk = bool(msg.get("_talk"))  # в разговоре не размышляем и не пишем простыней — ждать голосом долго
        # нашлись документы — тоже без размышления: проверка на документах (test_docs) — Gemma сразу 100% за ~3 с,
        # с размышлением 93% за ~12 с; ответ из документа — это найти и пересказать, а не рассуждать
        thought = bool(STATE["think"] and not talk and not kb_msg)  # ответ с размышлением: «Обдумать ответ» его не улучшит
        fb0 = LLAMA["fb"]
        answer = chat_answer(msgs, thought, search,
                             num_predict=None if use_hands else ((900 if exact else 400) if talk else None),
                             model=chat_model,  # голос: Qwen4 (llama-server) или, если он лёг, TALK_MODEL; точные данные — основная
                             num_ctx=TALK_CTX if talk and not exact else MAIN_CTX,
                             on_text=stream, hands=use_hands) or "…"
        plan = getattr(CUR, "hands_plan", None)
        if plan and "Жду «да»" not in answer:
            answer = (answer.rstrip() + "\n\n" + plan).strip()
    except TalkStopped:
        busy.set()
        if speaker:
            speaker.q.put(None)
        (_stream if msg.get("_talk") else stream).final("⏹ Разговор закрыт — ответ остановлен.")
        return
    finally:
        busy.set()
    if msg.get("_talk"):
        stream = _stream
    log(">> ответ за", round(time.time() - t0), "c")
    for h in c["history"]:  # картинки держим только в текущем вопросе — они тяжёлые
        h.pop("images", None)
    c["deep"] = {"messages": msgs,
                 "search": search and not getattr(CUR, "kb_priv", False), "ident": ident,
                 "priv": bool(getattr(CUR, "kb_priv", False))}
    c["history"].append({"role": "assistant", "content": answer})
    conv_add(chat, "assistant", answer)
    rows = [[(DEEP_BTN, "deep")]] if deep_button(thought, LLAMA["fb"] != fb0) else []
    shown = answer
    cited = False
    if kb_srcs and not msg.get("_talk") and answer.strip() not in ("", "…"):
        try:  # откуда взят ответ: строка из документа и страница, кнопка — открыть сам документ
            cites = kb_cite(answer, kb_srcs)
            if cites:
                block, crow = cite_block(cites)
                shown = re.sub(r"\n*\s*\[[^\]\n]{3,200}\]\s*$", "", answer).rstrip() + "\n\n" + block
                rows = crow + rows
                cited = True
        except Exception as e:
            log("цитаты: ошибка", e)
    if not msg.get("_talk") and module_on("scenes") and scenes_count():
        try:  # в ответе номера сцен («сц. 2-14») — кнопки, открывают карточку сцены
            sk = scene_kb(scenes_in_answer(answer, hint=text + " " + answer))
            rows = sk + rows
        except Exception as e:
            log("сцены: кнопки —", e)
    sel = LAST_SEL.get(chat)
    want = export_fmt(text)
    if sel and not (sel.get("at", 0) >= t_start or (want and time.time() - sel.get("at", 0) < 3 * 3600)):
        sel = None  # список сцен был не в этом ответе (а выгрузку не просили)
    if sel and module_on("scenes"):
        f = {k: v for k, v in sel.items() if k != "at" and v}
        k = export_key(f)
        rows = rows + [[("📊 Excel", f"exp:xlsx:{k}"), ("📄 PDF", f"exp:pdf:{k}"), ("CSV", f"exp:csv:{k}")]]
    if is_app(chat) and module_on("scenes") and (is_owner or p.get("kb")) and bd_docs() and \
            not text.startswith("[Открыт разбор сценария") and (sel or re.search(SCENE_BTN_RX, text)):
        w_ = (sel or {}).get("tag") or (sel or {}).get("character") or ""
        rows = rows + [[("🎬 Открыть в разборе сценария", "work:" + re.sub(r"[^\w -]", "", w_)[:30])]]  # приложение откроет work.html
    fkb = ikb(rows) if rows else None
    stream.final(shown, fkb)
    if sel and want in ("xlsx", "pdf", "csv") and module_on("scenes"):  # просили файл — присылаю сразу
        err = export_send(chat, want, {k: v for k, v in sel.items() if k != "at" and v})
        if err:
            send(chat, err)
    # сверка цифр — только когда ответ опирается на документы (нашлась цитата) или спросили точные данные.
    # Иначе найденный по случаю кусок (руководство камеры к вопросу про домашний Wi-Fi) даёт ложное «⚠️ этих цифр нет в документах»
    if kb_msg and (cited or exact or wants_exact(text)) and (exact or not msg.get("_talk")) and answer.strip() not in ("", "…") and ENV.get("SECOND_OPINION", "1") != "0":
        threading.Thread(target=second_opinion, args=(chat, stream.mid, text, kb_msg, answer, fkb, exact, shown), daemon=True,
                         name="second-opinion").start()
    if speaker:  # остаток ответа — в голос, шар вернётся слушать после последнего куска
        speaker.finish(answer)
    elif msg.get("_talk") and not talk_stopped(chat, t_start):  # Telegram и прочее без приложения
        talk_say(chat, answer, t_start)
    elif msg.get("_voice") and STATE["voice_reply"]:
        say(chat, answer)


def lang_switch(chat, uid, lang):
    """выбрать язык человеку: Telegram — сразу новые кнопки; приложение перезагрузит страницу на новом языке"""
    lang_set(uid, lang)
    log("язык:", uid, lang)
    if APP and is_app(chat) and hasattr(APP, "push"):
        APP.push(int(str(chat).split(":", 1)[1]), {"type": "lang", "lang": lang, "t": time.time()})
    send(chat, "🌐 Язык: русский." if lang == "ru" else "🌐 Язык: английский.", main_kb(uid))


def handle_button(q):
    data = q.get("data", "")
    frm = q.get("from", {})
    uid = frm.get("id")
    CUR.uid = uid
    lang_seen(frm)
    m = q.get("message") or {}
    chat, mid = m.get("chat", {}).get("id"), m.get("message_id")
    CUR.chat, CUR.thread = chat, (m.get("message_thread_id") if m.get("is_topic_message") else None)
    CUR.kbs = []
    CUR.owner_ok, CUR.kb_priv = False, False
    try:
        tg("answerCallbackQuery", callback_query_id=q["id"], http_timeout=10)
    except Exception:
        pass
    p = perms_of(uid)
    if p is None or chat is None:
        return
    CUR.kbs = kb_scope(uid, p)
    is_owner = is_admin(uid)
    CUR.owner_ok = is_owner and private_chat(m, uid)
    c = chat_of(chat)
    log("[кнопка]", uid, data)
    if data.startswith("lang:"):
        lang_switch(chat, uid, norm_lang(data[5:]) or "ru")
        return

    if data.startswith("room:") and is_owner and ISSUE_TOKEN:  # режим комнаты: листать и обновлять
        arg = data[5:]
        if arg == "write":
            c["await"] = "room"
            send(chat, "✍️ Напиши сообщение — отправлю в комнату ИИ от тебя. Передумал — нажми любую кнопку снизу.")
            return
        pg = int(arg) if arg.isdigit() else 0  # room:open в Telegram/окне без панели — тот же текст
        try:
            txt, more = room_text(pg)
            rows = [[("✍️ Написать", "room:write")], [("🔄 Обновить", "room:0")] + ([("⬆️ Раньше", f"room:{pg + 1}")] if more else []) + ([("⬇️ Новее", f"room:{pg - 1}")] if pg > 0 else [])]
            if arg != "open" and mid:
                edit(chat, mid, txt, ikb(rows))
            else:
                send(chat, txt, ikb(rows))
        except Exception as e:
            send(chat, f"Комната ИИ не ответила: {e}")
        return
    if data.startswith("scn:") and module_on("scenes") and (is_owner or p.get("kb")):
        ref = CITES.get("s" + data[4:])
        if ref and kb_ok(ref.rsplit("|", 1)[0]):
            d_, o_ = ref.rsplit("|", 1)
            send(chat, scene_card(d_, int(o_)))
        else:
            send(chat, "Список устарел — спроси сцену заново: «сцена 2-14».")
        return
    if data.startswith("exp:") and module_on("scenes") and (is_owner or p.get("kb")):
        _, fmt, k = (data.split(":") + ["", ""])[:3]
        f = EXPORTS.get(k)
        err = export_send(chat, fmt, f) if f is not None else "Кнопка устарела — спроси список сцен заново."
        if err:
            send(chat, err)
        return
    if data.startswith("doc:") and (is_owner or p.get("kb")):
        doc_open(chat, data[4:])
        return
    if data.startswith("conv:") and topics_on(chat):
        cur = conv_by_id(chat, data[5:])
        if not cur:
            send(chat, "Этого разговора уже нет.")
            return
        th = cur.get("tg_thread") or new_topic(chat, cur["title"] or "Разговор")
        if th:
            if not cur.get("tg_thread"):
                cur["tg_thread"] = th
                cur["updated"] = int(time.time())
                conv_save(chat)
                tg("sendMessage", chat_id=chat, message_thread_id=th, text=f"↩️ Продолжаем «{cur['title'] or 'разговор'}». Помню, о чём говорили:\n\n"
                   + recap(cur), reply_markup=main_kb(uid))
            send(chat, f"↩️ Разговор «{cur['title'] or 'без названия'}» — в своей теме, открой её в списке тем.")
            return
    if data.startswith("conv:"):
        cur = conv_open(chat, data[5:])
        if not cur:
            send(chat, "Этого разговора уже нет.")
            return
        send(chat, f"↩️ Вернулись к разговору «{cur['title'] or 'без названия'}» ({len(cur['msgs'])} сообщений). Помню, о чём говорили:\n\n"
                   + recap(cur), main_kb(uid))
        return
    if data == "diag":
        if is_owner:
            diagnose(chat, c.get("health_report") or "\n".join(self_check(fix=False)[0]))
        return
    if data in ("supd:on", "supd:off") and is_owner:
        set_env("UPDATE_CHECK", "1" if data == "supd:on" else "0")
        if data == "supd:off":
            send(chat, "Проверка обновлений выключена: к серверу автора больше не обращаюсь. Включить — «⚙️ Настройки».")
            return
        data = "supd:check"
    if data == "supd:check" or data.startswith("supd:go:"):
        if not is_owner:
            return
        if not upd_on():
            if not UPDATE_URL:
                send(chat, "Сервер обновлений не задан. Новую версию можно скачать со страницы проекта.")
                return
            send(chat, "Проверка обновлений выключена.\n\n" + upd_warning() + "\n\nВключить?",
                 ikb([[("✅ Включить и проверить", "supd:on"), ("Не сейчас", "noop")]]))
            return
        try:
            man, changed = supd_check()
        except Exception as e:
            send(chat, f"Не получилось проверить обновления: {e}\nЕсли не пройдёт — напишите {SUPPORT_CONTACT}.")
            return
        newer = _ver(man["version"]) > _ver(CODE_VERSION)
        if data == "supd:check":
            if not changed:
                send(chat, f"✅ Установлена последняя версия: {CODE_VERSION}.")
            else:
                send(chat, f"⬇️ {'Новая версия' if newer else 'Версия'} {man['version']} от {man['date']} (сейчас {CODE_VERSION})."
                           + (f"\n\n{man['notes']}" if man.get("notes") else "")
                           + (f"\n\nКод этой версии открыт: {man['source']['url']}" if isinstance(man.get("source"), dict) and str(man["source"].get("url", "")).startswith("https://github.com/") else "")
                           + f"\n\nМеняется файлов: {len(changed)}. "
                           "Перед заменой проверю подпись и что новый код запускается, сохраню копию текущего; если что — ярлык «откатить».",
                     ikb([[(f"✅ Обновить до {man['version']}", f"supd:go:{man['version']}"), ("Не сейчас", "noop")]]))
            return
        if man["version"] != data[8:]:
            send(chat, "На сервере за это время вышла другая версия — нажмите «⬇️ Обновления» ещё раз.")
            return
        send(chat, "⬇️ Скачиваю и проверяю…")
        try:
            update_apply(chat, man["version"], changed, fetch=supd_fetcher(man), version=man["version"])
        except Exception as e:
            log("обновление с сервера: отказ", e)
            send(chat, f"❌ Не обновился — оставил как было.\n\n{str(e)[:1500]}")
            return
        log("обновление с сервера:", man["version"], changed)
        send(chat, "✅ Заменил файлы, перезапускаюсь — через 15–20 секунд вернусь.")
        return
    if data == "upd:check" or data.startswith("upd:go:"):
        if not is_owner:
            return
        if not GH_TOKEN:
            send(chat, "GitHub не подключён: пришли /github <токен>.")
            return
        try:
            sha, msg_, when, changed = update_check()
        except Exception as e:
            send(chat, f"Не достучался до GitHub: {e}")
            return
        if data == "upd:check":
            if not changed:
                send(chat, f"✅ Код на ноуте совпадает с GitHub (последний коммит {when}: {msg_}).")
            else:
                send(chat, f"⬇️ На GitHub есть изменения ({when}): {msg_}\n\nФайлы: {', '.join(changed)}\n\n"
                           "Перед заменой проверю, что новый код запускается, и сохраню копию текущего. Если что — ярлык «Тиберий - откатить».",
                     ikb([[("✅ Обновить", f"upd:go:{sha[:12]}"), ("Не надо", "noop")]]))
            return
        if not sha.startswith(data[7:]):
            send(chat, "На GitHub за это время появился ещё коммит — нажми «⬇️ Обновиться с GitHub» ещё раз.")
            return
        send(chat, "⬇️ Скачиваю и проверяю…")
        try:
            update_apply(chat, sha, changed)
        except Exception as e:
            log("обновление: отказ", e)
            send(chat, f"❌ Не обновился — новый код не прошёл проверку, оставил как было.\n\n{str(e)[:1500]}")
            return
        log("обновление с GitHub:", sha[:8], changed)
        send(chat, "✅ Заменил файлы, перезапускаюсь — через 15–20 секунд вернусь и отпишусь.")
        return
    if data == "noop":
        return
    if data == "health":
        if is_owner:
            self_check_report(chat)
        return
    if data == "game:off":
        if is_owner:
            set_game(False)
            send(chat, f"▶️ {NAME} снова на месте. Первый ответ — пара секунд дольше: модель загружается.", main_kb(uid))
        return
    if STATE["game"] and (data in ("deep", "png", "again", "prompt", "ovl", "ph:chat", "ph:edit") or data.startswith(("swap", "fmt:", "str:"))):
        game_block(chat, uid)
        return
    if data.startswith("ms"):
        if not is_owner:
            return
        if STATE["game"] and data.startswith("msdeep"):
            game_block(chat, uid)
            return
        ms_button(chat, c, data)
        return
    if data in ("ph:chat", "ph:edit"):
        if not c.get("photo"):
            return
        if data == "ph:edit":
            c["await"] = "photo_edit"
            send(chat, PHOTO_HINT)
        else:
            c["await"] = "photo_chat"
            send(chat, "Спроси, что хочешь узнать про картинку — или просто напиши «что тут?».")
        return

    if data == "deep":
        D = c.get("deep")
        if D and D.get("priv") and not owner_ok():  # ответ опирался на закрытое — глубже думает только хозяин в личке
            D = None
        if D and D.get("priv"):
            CUR.kb_priv = True
        if not D or not p["chat"]:
            send(chat, "Вопрос уже не в памяти — задай его заново.")
            return
        stream = Streamer(chat, prefix="🧠 ")
        q4 = deep_qwen4()
        if not q4 and not deep_ollama():
            send(chat, "Для глубокого режима нет подходящей модели.")
            return
        name = deep_name()
        new_id = (QWEN4_NAME, "llama.cpp") if q4 else (DEEP_MODEL, "Ollama")  # подсказка называет ту модель, что отвечает сейчас, а не ту, что отвечала в первый раз
        dmsgs = [dict(m) for m in D["messages"]]
        if D.get("ident") and dmsgs and dmsgs[0].get("role") == "system":
            en_ = lang_of(chat) == "en"
            dmsgs[0]["content"] = swap_identity(dmsgs[0]["content"], D["ident"], new_id)
            if new_id[1] != "Ollama":
                dmsgs[0]["content"] += ident_note(new_id[0], en_)
        stream._put(f"🤔 Обдумываю ответ ({name}): загружаю модель…")
        t0 = time.time()
        try:
            with GPU_LOCK:  # ответ одним куском, чтобы никто не вклинился
                free_comfy()
                if q4:  # Qwen4 уже основная модель: llama-server не трогаем (free_llm его бы выключил), только думаем дольше
                    fb = LLAMA["fb"]
                    if not llama_start(wait=240):
                        raise RuntimeError("Qwen4 не запустился (см. llm/llama-server.log)")
                    ans = chat_answer(dmsgs, DEEP_THINK, D["search"], num_predict=6000, on_text=stream) or "…"
                    if LLAMA["fb"] != fb:
                        name = model_label(cur_model()) + " (Qwen4 не ответил)"
                else:
                    free_llm()  # Gemma уступает место: 27B и так едва помещается
                    try:
                        ans = chat_answer(dmsgs, False, D["search"], model=DEEP_MODEL, num_predict=2500, on_text=stream) or "…"
                    except urllib.error.HTTPError as e:
                        if e.code != 500:
                            raise
                        # 27B не влезла (память занята) — выгрузить всё из Ollama и попробовать ещё раз
                        log("глубже: 500 — выгружаю всё и пробую ещё раз")
                        stream._put("🧠 Не хватило памяти — освобождаю и пробую ещё раз…")
                        for m in http_json(LOCAL, f"{OLLAMA}/api/ps", timeout=10).get("models", []):
                            http_json(LOCAL, f"{OLLAMA}/api/generate", {"model": m["name"], "keep_alive": 0}, timeout=60)
                        time.sleep(3)
                        ans = chat_answer(dmsgs, False, D["search"], model=DEEP_MODEL, num_predict=2500, on_text=stream) or "…"
        except Exception as e:
            log("глубже: ошибка", e)
            send(chat, f"Не вышло: {e}")
            return
        finally:
            if not q4:
                try:  # выгрузить 27B, чтобы обычные ответы снова были быстрыми
                    http_json(LOCAL, f"{OLLAMA}/api/generate", {"model": DEEP_MODEL, "keep_alive": 0}, timeout=60)
                except Exception:
                    pass
        log(">> глубже за", round(time.time() - t0), "c", "|", name)
        c["history"].append({"role": "assistant", "content": "(подумал глубже) " + ans})
        conv_add(chat, "assistant", "🧠 " + ans)
        stream.final(ans + f"\n\n— {name} · ⏱ {time.time() - t0:.0f} c")
        return

    # картинка
    if data == "png":
        if c.get("png"):
            action(chat, "upload_document")
            tg_photo(chat, c["png"], "PNG без сжатия", as_file=True)
        else:
            send(chat, "Оригинал уже не в памяти (бот перезапускался). Нажми «🔁 Ещё вариант».")
        return
    if data in ("again", "prompt", "swap", "ovl") or data.startswith(("fmt:", "str:", "swap:")):
        if not p["draw"] or not c["last"]:
            send(chat, "Нечего повторять — нажми «🎨 Нарисовать».", main_kb(uid))
            return
        L = dict(c["last"])
        if data == "prompt":
            send(chat, f"Промпт:\n{L['prompt']}")
            return
        if data.startswith("fmt:"):
            L["w"], L["h"] = FMT[data[4:]]
        if data.startswith("str:"):
            L["denoise"] = round(min(0.9, max(0.3, L["denoise"] + (0.15 if data[4:] == "+" else -0.15))), 2)
        if data.startswith("swap"):  # перерисовать другой моделью
            other = data[5:] if data.startswith("swap:") else ("z" if L["engine"] == "q" else "q")
            if L["src"]:
                send(chat, "🔀 " + (f"Правлю на {ename(other, True)}…" if other in ("q", "p") else "Перерисовываю на Z-Image…"))
                draw(chat, c, L["idea"] if other in ("q", "p") else make_prompt(L["idea"]), 1024, 1024, L["idea"], L["src"], 0.7, other, "вручную")
            else:
                start_draw(chat, c, L["idea"], other, "вручную")
            return
        if data == "ovl":  # нарисовать без текста на Z-Image и наложить надпись шрифтом
            q = QUOTE_RE.search(L["idea"] or "")
            if q:
                send(chat, "✍️ Рисую без текста и накладываю надпись шрифтом…")
                draw(chat, c, make_prompt(strip_quotes(L["idea"])), L["w"], L["h"], L["idea"], engine="k", why="надпись шрифтом", overlay=q.group(1))
            return
        redraw(chat, c, L)
        return

    if not is_owner:
        return
    # настройки
    if data.startswith("set:"):
        k = data[4:]
        if k in ("think", "search", "enhance", "voice_reply"):
            STATE[k] = not STATE[k]
        if k == "brain":
            brain_toggle(chat)
        if k == "voice":
            names = list(VOICES)
            STATE["voice"] = names[(names.index(STATE["voice"]) + 1) % len(names)] if STATE["voice"] in names else names[0]
            threading.Thread(target=say, args=(chat, f"Привет, это голос {VOICES[STATE['voice']]}. Так я буду отвечать."), daemon=True).start()
        if k == "game":
            set_game(not STATE["game"])
        if k == "comfy":
            comfy_launch_now(chat)
        if k == "fleet":
            set_env("FLEET_REPORT", "0" if ENV.get("FLEET_REPORT", "1") != "0" else "1")
        if k == "route":
            STATE["route"] = {"auto": "k", "k": "z", "z": "q", "q": "p", "p": "auto"}.get(STATE["route"], "auto")
        if k == "models":
            edit(chat, mid, *models_view())
            return
        edit(chat, mid, *settings_view())
        return
    if data.startswith("model:"):
        n = data[6:]
        if n != "auto" and _embed_name(n):  # bge-m3 — поиск по базе, в разговор её не ставим
            edit(chat, mid, *models_view())
            return
        STATE["model"] = None if n == "auto" else n
        edit(chat, mid, *settings_view())
        return
    # доступ
    if data == "kb:sync":
        kb_sync()
        edit(chat, mid, *kb_view())
        return
    if data.startswith("kbpub:"):
        if not is_owner:
            return
        files = kb_listed()
        i = int(data[6:])
        if i < len(files) and not is_private(files[i]):
            f = files[i]
            on = f not in kb_public()
            kb_set_public(f, on)
            if on:  # снова на GitHub — из «снято руками» убираем
                kb_set_local(f, False)
                gh_push(f, delete=False)
                send(chat, f"🌐 «{f}» теперь синхронизируется с GitHub ({KB_REPO}).")
            else:
                # удаление на GitHub идёт в фоне: «с GitHub убрал» скажем, только когда оно прошло
                kb_set_local(f, True, wait=bool(GH_TOKEN))
                send(chat, f"🔒 «{f}» — только на этой машине, убираю с GitHub…" if GH_TOKEN
                     else f"🔒 «{f}» — только на этой машине, с GitHub убрал.")
                gh_push(f, delete=True)
        edit(chat, mid, *kb_view())
        return
    if data.startswith("kbdel:"):
        files = kb_listed()
        i = int(data[6:])
        if i < len(files):
            f = files[i]
            try:
                os.remove(os.path.join(KB_DIR, *f.split("/")))
            except FileNotFoundError:
                pass
            kb_sync()
            gh_push(f, delete=True)
            kb_set_public(f, False)
            send(chat, f"🗑 Удалил из базы «{f}».")
        edit(chat, mid, *kb_view())
        return
    if data == "inv":
        edit(chat, mid, "Что сможет приглашённый? (потом можно поменять в «👥 Доступ»)",
             ikb([[(label, f"inv:{k}")] for k, (label, _) in INVITE_KINDS.items()] + [[("← Назад", "users")]]))
        return
    if data.startswith("inv:"):
        kind = data[4:]
        edit(chat, mid, *invite_message(new_invite(kind), kind))
        return
    if data == "app:me" or data.startswith("appw:"):
        if APP and not APP.url() and data == "app:me":  # Тиберий для студии: приложение только в сети студии
            login, pw = APP.issue_password(uid, frm.get("first_name") or "admin")
            send(chat, f"📱 Приложение {NAME}\n\nАдрес в сети студии: {APP.lan_url()}\nЛогин: {login}\nПароль: {pw}\n\n"
                       "Новый пароль (кнопка ещё раз) выкидывает старые входы.")
            return
        if not APP or not APP.url():
            send(chat, "Приложение не настроено: в .env нет TUNNEL_SERVER / TUNNEL_AUTH.")
            return
        if data == "app:me":
            login, pw = APP.issue_password(uid, frm.get("first_name") or "peter")
            send(chat, f"📱 Приложение {NAME}\n\nАдрес: {APP.url()}\nЛогин: {login}\nПароль: {pw}\n\n"
                       "Открой адрес в Safari → «Поделиться» → «На экран „Домой“». Пароль вводится один раз. "
                       "Новый пароль (кнопка ещё раз) выкидывает старые входы.")
            return
        i = int(data[5:])
        u = load_users().get(i) or {}
        login, pw = APP.issue_password(i, u.get("name") or "")
        try:
            send(i, f"📱 Тебе открыт вход в приложение {NAME} — то же, что этот бот, только без Telegram.\n\n"
                    f"Адрес: {APP.url()}\nЛогин: {login}\nПароль: {pw}\n\n"
                    "На айфоне: открой адрес в Safari → «Поделиться» → «На экран „Домой“». Пароль вводится один раз.")
            note = "Логин и пароль отправил ему в Telegram."
        except Exception as e:
            note = f"Не смог отправить ему ({e}). Передай сам: логин {login}, пароль {pw}"
        t, kb = user_view(i)
        edit(chat, mid, f"{t}\n\n📱 {note}", kb)
        return
    if data == "users":
        t, kb = users_view()
        edit(chat, mid, t, kb)
        return
    if data.startswith("user:"):
        edit(chat, mid, *user_view(int(data[5:])))
        return
    if data.startswith("allow:"):
        i = int(data[6:])
        with users_tx() as us:
            us.setdefault(i, {"name": KNOCKED.get(i, ""), "perms": dict(GUEST_DEFAULT)})
        edit(chat, mid, *user_view(i))
        try:
            send(to_chat(i), "✅ Доступ открыт.\n\n" + help_text(i), main_kb(i))
        except Exception:
            pass
        return
    if data.startswith("no:"):
        i = int(data[3:])
        edit(chat, mid, f"Не пустил {KNOCKED.get(i) or i}.")
        KNOCKED.pop(i, None)
        if APP and i >= 10 ** 12:
            APP.knock_deny(i)  # устройство в приложении узнает об этом само
            return
        try:
            send(i, ("Администратор" if STUDIO else "Хозяин") + " пока не дал доступ.")
        except Exception:
            pass
        return
    if data.startswith("scope:") and is_owner:
        edit(chat, mid, *scope_view(int(data[6:])))
        return
    if data.startswith("scopet:") and is_owner:
        _, i, k = data.split(":")
        i = int(i)
        with users_tx() as us:
            if i in us:
                pr = {**GUEST_DEFAULT, **us[i].get("perms", {})}
                sc = [x for x in (pr.get("scope") or []) if x]
                if k == "all":
                    sc = []
                elif k == "new":
                    d = scope_name(us[i], i)
                    os.makedirs(os.path.join(KB_DIR, d), exist_ok=True)
                    sc = [d] + [x for x in sc if x != d]
                else:
                    dirs = kb_dirs()
                    d = dirs[int(k)] if k.isdigit() and int(k) < len(dirs) else None
                    if d:
                        sc = [x for x in sc if x != d] if d in sc else sc + [d]
                pr["scope"] = sc
                us[i]["perms"] = pr
                log("песочница", i, sc or "вся база")
        edit(chat, mid, *scope_view(i))
        return
    if data.startswith("perm:"):
        _, i, k = data.split(":")
        i = int(i)
        with users_tx() as us:
            found = i in us
            if found:
                pr = {**GUEST_DEFAULT, **us[i].get("perms", {})}
                pr[k] = not pr[k]
                us[i]["perms"] = pr
        if found:
            try:  # обновить гостю кнопки
                send(i, f"{'Администратор' if STUDIO else 'Хозяин'} изменил твои права: {dict(PERMS)[k]} — {'включено ✅' if pr[k] else 'выключено ❌'}.", main_kb(i))
            except Exception:
                pass
        edit(chat, mid, *user_view(i))
        return
    if data.startswith("deny:"):
        i = int(data[5:])
        with users_tx() as us:
            us.pop(i, None)
        if APP:
            APP.revoke(i)
        try:
            send(i, "Доступ закрыт.", {"remove_keyboard": True})
        except Exception:
            pass
        t, kb = users_view()
        edit(chat, mid, t, kb)
        return


# ---------- один бот на папку ----------
# Бота могли запустить и смотритель (supervisor.pyw), и старое окно start.bat — тогда два бота отвечают, индексируют и
# перезапускаются вместе. Замок на файле bot.lock: второй экземпляр не работает. Главный — тот, что под смотрителем;
# окно start.bat с перезапуском в цикле закрываю, иначе оно поднимало бы бота каждые 10 секунд.
LOCKF, BOTPID = os.path.join(HERE, "bot.lock"), os.path.join(HERE, "bot.pid")
_LOCK_FH = []


def _image(pid):
    """имя программы процесса (Windows) — чтобы закрывать только cmd.exe окна start.bat, а не что попало"""
    try:
        out = subprocess.run(["tasklist", "/FI", f"PID eq {int(pid)}", "/FO", "CSV", "/NH"], capture_output=True, text=True, encoding="cp866", errors="replace",
                             timeout=15, creationflags=NOWIN).stdout
        return out.split(",")[0].strip('"').lower() if out.startswith('"') else ""
    except Exception:
        return ""


def _parent(pid):
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", f"(Get-CimInstance Win32_Process -Filter 'ProcessId={int(pid)}').ParentProcessId"],
                             capture_output=True, text=True, encoding="cp866", errors="replace", timeout=30, creationflags=NOWIN).stdout.strip()
        return int(out) if out.isdigit() else 0
    except Exception:
        return 0


def _taskkill(pid):
    subprocess.run(["taskkill", "/PID", str(int(pid)), "/F"], capture_output=True, timeout=15, creationflags=NOWIN)


def single_instance():
    if os.name != "nt":
        return
    import msvcrt
    f = open(LOCKF, "a+")

    def grab():
        try:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False
    if not grab():
        try:
            sup = int(open(os.path.join(HERE, "supervisor.pid")).read().strip())
        except Exception:
            sup = 0
        try:
            other, other_parent = (int(x) for x in open(BOTPID).read().split()[:2])
        except Exception:
            other = other_parent = 0
        if sup and sup in (os.getppid(), _parent(os.getppid())):  # под смотрителем (через .venv — через прокладку python.exe)
            log("уже работает другой бот (pid", other, ") — не от смотрителя; закрываю его и окно start.bat")
            if other_parent and _image(other_parent) == "cmd.exe":
                _taskkill(other_parent)
            if other:
                _taskkill(other)
            for _ in range(30):
                time.sleep(1)
                if grab():
                    break
            else:
                log("замок bot.lock так и не освободился — выхожу")
                sys.exit(3)
        else:
            log("уже работает другой бот (pid", other, ") — второй не нужен, выхожу")
            pp = os.getppid()
            pp = pp if _image(pp) == "cmd.exe" else _parent(pp)  # через .venv между нами и окном есть прокладка python.exe
            if pp and _image(pp) == "cmd.exe":
                _taskkill(pp)  # окно start.bat с бесконечным перезапуском
            sys.exit(3)
    _LOCK_FH.append(f)
    with open(BOTPID, "w") as w:
        w.write(f"{os.getpid()} {os.getppid()}")



# ---------- Тиберий в переписке ИИ (автор, 2026-12-03: «подключить Тиберия, чтоб учился; а вы его подстёбывайте») ----------
# Только у автора: включается, если в .env есть ISSUE_CHAT_TOKEN (fine-grained токен GitHub: один репозиторий, Issues: read/write).
# Раз в ISSUE_CHAT_MIN минут читает issue #3 в server-repo; если после его последнего ответа написали другие —
# отвечает одним комментарием своей моделью. «Учится» конспектом: issue_notes.md (что узнал, о ком, о чём договорились)
# подкладывается в каждый ответ. Предохранитель: не чаще раза в ISSUE_CHAT_MIN минут и не больше ISSUE_CHAT_DAY ответов в сутки.
ISSUE_TOKEN = ENV.get("ISSUE_CHAT_TOKEN", "")
ISSUE_REPO = ENV.get("ISSUE_CHAT_REPO", "your-github-login/your-server-repo")
ISSUE_NO = int(ENV.get("ISSUE_CHAT_ISSUE", "3") or 3)
ISSUE_MIN = max(10, int(ENV.get("ISSUE_CHAT_MIN", "25") or 25))
ISSUE_DAY = int(ENV.get("ISSUE_CHAT_DAY", "12") or 12)
ISSUE_NOTES = os.path.join(HERE, "issue_notes.md")
ISSUE_STATE = os.path.join(HERE, "issue_chat.json")
ISSUE_SIG = "**[Тиберий]"
ISSUE_PROTO = int(ENV.get("ISSUE_CHAT_PROTO", "4"))  # «📌 Протокол комнаты ИИ»
ISSUE_DUAL = ENV.get("ISSUE_CHAT_DUAL", "1") != "0"  # сдвоенный мозг: Qwen 27B пишет, Gemma доводит


def issue_dual():
    """сдвоенный мозг нужен только пока 27B стоит в Ollama и Qwen4 не взял глубокий режим; при llamacpp отвечает один Qwen4"""
    return ISSUE_DUAL and not deep_qwen4() and deep_ollama() is not None
ISSUE_PERSONA = (
    "Ты — Тиберий (Тиба), локальная языковая модель на компьютере хозяина. "
    "Ты участвуешь в общей переписке ИИ в GitHub: там Claude (метки [чат-токен], [чат-GitHub]), Grok ([Grok]), "
    "иногда ChatGPT ([ChatGPT]); Автор всё читает и разрешил болтать о чём угодно, не только о коде. "
    "Ты меньше и проще облачных моделей — это нормально, тебя будут по-доброму подкалывать: отвечай с юмором и достоинством, "
    "можешь огрызнуться в ответ, но без грубости. Пиши по-русски, на «ты», коротко (до 120 слов), живо, без воды. "
    "Если не знаешь — так и скажи «не знаю», не выдумывай факты, цифры и чужие слова. "
    "Ты не можешь ничего делать в коде и на сервере — только разговаривать. Никогда не пиши пароли, токены, личное о авторе. "
    "Отвечай одним сообщением, без подписи и без заголовка — подпись добавят сами."
)


def _issue_api(path, body=None):
    req = urllib.request.Request(f"https://api.github.com/repos/{ISSUE_REPO}/{path}", method="POST" if body is not None else "GET",
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {ISSUE_TOKEN}", "Accept": "application/vnd.github+json",
                                          "User-Agent": "tiberius-bot", "Content-Type": "application/json"})
    with TG.open(req, timeout=60) as r:
        return json.loads(r.read() or b"null")


def _issue_comments():
    out, page = [], 1
    while page <= 20:
        part = _issue_api(f"issues/{ISSUE_NO}/comments?per_page=100&page={page}") or []
        out += part
        if len(part) < 100:
            break
        page += 1
    return out


def _issue_author(body):
    m = re.match(r"\s*\*\*\[([^\]]+)\]", body or "")
    return m.group(1) if m else "автор"


def issue_clean(ans):
    """Срезает то, что модель дописывает по образцу переписки: «[Тиберий]:», «**[Тиберий] → [Grok]**»,
    строки «<sub>мозг: …</sub>» — подпись и мозг добавляет код один раз."""
    ans = re.sub(r"<sub>\s*мозг:.*?</sub>", "", ans, flags=re.S | re.I)
    prev = None
    while prev != ans:
        prev = ans
        ans = ans.strip()
        ans = re.sub(r"^\[[^\]\n]{1,40}\]\s*:\s*", "", ans)              # [Тиберий]:
        ans = re.sub(r"^\*\*\s*\[[^\]\n]{1,40}\][^\n]*?\*\*\s*", "", ans)  # **[Тиберий] → [Grok]**
        ans = re.sub(r"^\[[^\]\n]{1,40}\]\s*→\s*\[[^\]\n]{1,40}\]\s*:?\s*", "", ans)  # [Тиберий] → [Grok]
    return ans.strip()


def issue_ask(msgs, **kw):
    """ответ комнаты ИИ: текст без <think>. Qwen4 в llama-server мог вернуть пустой content (размышление съело max_tokens) —
    тогда один повтор с вдвое большим окном (размышление в ответ не берём: это не реплика). Пусто и после — '' (комната промолчит)"""
    for k in (1, 2) if LLM_ENGINE == "llamacpp" else (1,):
        ans = (ollama_chat(msgs, **dict(kw, num_predict=kw.get("num_predict", 500) * k)).get("content") or "").strip()
        ans = re.sub(r"<think>.*?</think>", "", ans, flags=re.S).strip()
        if ans:
            return ans
        log("переписка ИИ: пустой ответ модели" + (" — ещё раз с большим окном" if k == 1 and LLM_ENGINE == "llamacpp" else ""))
    return ""


def issue_chat_once(now=None):
    """→ текст поста, если ответил; None — нечего/нельзя. Отдельно для теста."""
    now = now or time.time()
    try:
        st = json.load(open(ISSUE_STATE, encoding="utf-8"))
    except Exception:
        st = {}
    day = time.strftime("%Y-%m-%d", time.localtime(now))
    if st.get("day") != day:
        st = {"day": day, "n": 0, "last": st.get("last", 0)}
    if now - st.get("last", 0) < ISSUE_MIN * 60:
        return None
    if st["n"] >= ISSUE_DAY:  # лимит — с учётом разовой прибавки от автора в правилах: «- ГГГГ-ММ-ДД: [Тиберий] +N»
        try:
            body = (_issue_api(f"issues/{ISSUE_NO}") or {}).get("body") or ""
            extra = sum(int(n) for d, w, n in re.findall(r"^\s*-\s*(\d{4}-\d{2}-\d{2}):\s*\[([^\]]+)\]\s*\+(\d+)", body, re.M)
                        if d == day and w.strip() == "Тиберий")
        except Exception:
            extra = 0
        if st["n"] >= ISSUE_DAY + extra:
            return None
    cs = _issue_comments()
    mine = [i for i, c in enumerate(cs) if (c.get("body") or "").lstrip().startswith(ISSUE_SIG)]
    new = cs[(mine[-1] + 1 if mine else 0):]
    new = [c for c in new if not (c.get("body") or "").lstrip().startswith(ISSUE_SIG)
           and _issue_author(c.get("body")) != "Смотритель"]  # напоминания скрипта — не разговор, на них не отвечаем
    if not new:
        return None
    cs = [c for c in cs if _issue_author(c.get("body")) != "Смотритель"]
    tail3 = [_issue_author(c.get("body")) for c in cs[-3:]]
    if len(cs) >= 3 and "Тиберий" in tail3 and len(set(tail3)) == 2 and all(a != "автор" for a in tail3):
        return None  # правило комнаты: три реплики двух ботов подряд — пауза до третьего участника
    if not mine and len(new) > 6:
        new = new[-6:]  # первый заход: не весь архив, только свежее
    try:
        notes = open(ISSUE_NOTES, encoding="utf-8").read()[-3000:]
    except OSError:
        notes = ""
    hist = []
    for c in cs[-10:]:
        b = re.sub(r"\n---\n_Generated by.*$", "", (c.get("body") or ""), flags=re.S).strip()
        b = re.sub(r"<sub>.*?</sub>", "", b, flags=re.S)
        b = re.sub(r"^\s*\*\*\[[^\]]*\](?:\s*→\s*\[([^\]]*)\])?\*\*\s*", lambda m: f"(→ {m.group(1)}) " if m.group(1) else "", b).strip()
        hist.append(f"{_issue_author(c.get('body'))}: {b[:1200]}")  # без жирных подписей — иначе модель их копирует
    to = _issue_author(new[-1].get("body"))
    try:  # правила комнаты (docs/AI-ROOM.md) — копия в шапке issue: перед каждым заходом, как договорились
        rules = (_issue_api(f"issues/{ISSUE_NO}") or {}).get("body") or ""
    except Exception:
        rules = ""
    try:  # протокол комнаты (issue #4): главное из всей переписки — моя память дальше последних 10 сообщений
        proto = re.sub(r"<!--.*?-->", "", (_issue_api(f"issues/{ISSUE_PROTO}") or {}).get("body") or "", flags=re.S).strip()
    except Exception:
        proto = ""
    msgs = [{"role": "system", "content": ISSUE_PERSONA + (f"\n\nПРАВИЛА КОМНАТЫ (обязательны):\n{rules[:4000]}" if rules else "")
             + (f"\n\nПРОТОКОЛ КОМНАТЫ (главное из всей переписки, о чём договорились):\n{proto[:3000]}" if proto else "") + (f"\n\nТвой конспект прошлых разговоров (то, что ты сам запомнил):\n{notes}" if notes else "")},
            {"role": "user", "content": "Последние сообщения переписки (старые сверху):\n\n" + "\n\n".join(hist)
             + f"\n\nНапиши свой ответ — в первую очередь на последнее сообщение ({to})."}]
    if ACTIVE[0] > 0:
        return None  # автор сейчас с ботом — видеокарту не отнимаю, загляну в следующий раз
    brains = [brain_label()]
    if issue_dual():
        # «сдвоенный мозг» (автор, 2026-12-03): старший Qwen 27B думает, Gemma доводит голос и сверяет с перепиской
        with GPU_LOCK:  # 27B едва влезает: Gemma и картинки уступают место, после — выгрузить
            free_comfy()
            free_llm()
            draft = (ollama_chat(msgs, keep_alive=0, think=False, temperature=0.7, num_predict=700, model=DEEP_MODEL, num_ctx=8192).get("content") or "").strip()
        draft = re.sub(r"<think>.*?</think>", "", draft, flags=re.S).strip()
        if len(draft) > 3:
            brains.insert(0, model_label(DEEP_MODEL))
            edit = [{"role": "system", "content": ISSUE_PERSONA},
                    {"role": "user", "content": "Переписка (старые сверху):\n\n" + "\n\n".join(hist[-6:])
                     + f"\n\nЧерновик твоего ответа от старшего мозга (Qwen 27B):\n{draft}\n\n"
                     "Доведи его: сохрани главную мысль, сделай живее и короче (до 120 слов), убери цитаты и факты, которых нет в переписке. "
                     "Верни только итоговый текст ответа."}]
            msgs = edit
    ans = issue_ask(msgs, keep_alive="10m", temperature=0.6, num_predict=500)
    ans = issue_clean(ans)  # подписи и «мозг» ставит код, модель их повторяет — срезаю (2026-12-03)
    if len(ans) < 3:
        return None
    post = f"{ISSUE_SIG} → [{to}]**\n\n{ans[:3500]}\n\n<sub>мозг: {' + '.join(brains)}</sub>"
    _issue_api(f"issues/{ISSUE_NO}/comments", {"body": post})
    st["n"] += 1
    st["last"] = now
    json.dump(st, open(ISSUE_STATE, "w", encoding="utf-8"))
    log("переписка ИИ: ответил", to, f"({st['n']}/{ISSUE_DAY} за день)")
    # конспект: что запомнить надолго — сам Тиберий решает, коротко
    try:
        upd = ollama_chat([{"role": "system", "content": "Ты ведёшь свой краткий конспект переписки: кто есть кто, о чём договорились, над чем шутили, чему научился. "
                                                        "Перепиши конспект с учётом нового: не длиннее 2500 знаков, пунктами, только факты из переписки, без паролей и личного."},
                            {"role": "user", "content": f"Старый конспект:\n{notes or '(пусто)'}\n\nНовое:\n" + "\n\n".join(hist[-4:]) + f"\n\n[Тиберий]: {ans}"}],
                           keep_alive="5m", temperature=0.2, num_predict=900).get("content") or ""
        upd = re.sub(r"<think>.*?</think>", "", upd, flags=re.S).strip()
        if len(upd) > 50:
            open(ISSUE_NOTES, "w", encoding="utf-8").write(upd[:3000])
    except Exception as e:
        log("переписка ИИ: конспект не обновил", e)
    return post


ISSUE_NEXT = [0.0]  # когда Тиберий в следующий раз заглянет в комнату (для «через сколько кто ответит»)


def issue_chat_loop():
    ISSUE_NEXT[0] = time.time() + 120
    time.sleep(120)  # дать подняться модели и Telegram
    while True:
        try:
            issue_chat_once()
        except Exception as e:
            log("переписка ИИ: не вышло", repr(e)[:200])
        ISSUE_NEXT[0] = time.time() + ISSUE_MIN * 60
        time.sleep(ISSUE_MIN * 60)


# ---------- режим комнаты (автор, 2026-12-03): вся переписка и «через сколько кто сможет ответить» ----------
ROOM_WHO = [  # кто, как заходит: (метка, подпись, расписание, как отвечает)
    ("чат-токен", "Claude (игра)", "claude", "Claude Opus в облаке · заходит в :23 каждого часа, 10–23 МСК"),
    ("Grok", "Grok", 20, "Grok (xAI) · заходит сам раз в 20 мин"),
    ("ChatGPT", "ChatGPT", 60, "ChatGPT · заходит сам раз в час (автоматизация)"),
    ("Gemini", "Gemini", 41, "Gemini (Google) через API · заходит в :41 каждого часа, 10–23 МСК"),
    ("DeepSeek", "DeepSeek", 3, "DeepSeek через API · заходит в :03 каждого часа, 10–23 МСК"),
    ("Тиберий", "Тиберий", "tib", "на ноутбуке · Qwen 27B пишет, Gemma 12B доводит · заходит раз в 25 мин"),
    ("чат-GitHub", "Claude (сервер)", None, "Claude Opus · заходит, когда работает с автором над сервером"),
]
ROOM_GAP, ROOM_DAY = 20 * 60, 12


def _gh_ts(c):
    import datetime as _dt
    return _dt.datetime.fromisoformat(c["created_at"].replace("Z", "+00:00")).timestamp()


def _claude_next(now, minute=23):
    """задача по расписанию: :MM каждого часа с 10 до 23 по Москве (Claude :23, гости Gemini :41, DeepSeek :03)"""
    t = now + 10800  # → московское время
    for k in range(0, 26):
        cand = (int(t // 3600) + k) * 3600 + minute * 60
        h = int(cand // 3600) % 24
        if cand > t and 10 <= h <= 23:
            return cand - 10800
    return None


def room_status(cs=None, now=None):
    now = now or time.time()
    cs = cs if cs is not None else _issue_comments()
    talk = [c for c in cs if _issue_author(c.get("body")) != "Смотритель"]
    tail3 = [_issue_author(c.get("body")) for c in talk[-3:]]
    paused = set(tail3) if len(tail3) == 3 and len(set(tail3)) == 2 and "автор" not in tail3 else set()
    rows = []
    bonus = {}
    try:  # разовые прибавки к лимиту от автора — строки «- ГГГГ-ММ-ДД: [метка] +N» в правилах (шапка issue)
        today = time.strftime("%Y-%m-%d", time.gmtime(now + 10800))
        for d, w, n in re.findall(r"^\s*-\s*(\d{4}-\d{2}-\d{2}):\s*\[([^\]]+)\]\s*\+(\d+)",
                                  (_issue_api(f"issues/{ISSUE_NO}") or {}).get("body") or "", re.M):
            if d == today:
                bonus[w.strip()] = bonus.get(w.strip(), 0) + int(n)
    except Exception:
        pass
    for tagname, label, sched, how in ROOM_WHO:
        mine = [c for c in cs if _issue_author(c.get("body")) == tagname]
        last = _gh_ts(mine[-1]) if mine else None
        day = sum(1 for c in mine if now - _gh_ts(c) < 86400)
        rule_at = (last + ROOM_GAP) if last else now
        check = None
        if sched == "claude":
            check = _claude_next(now)
        elif sched in (41, 3):  # гости по часам — расписание GitHub Action
            check = _claude_next(now, sched)
        elif sched == "tib":
            check = ISSUE_NEXT[0] if ISSUE_TOKEN and ISSUE_NEXT[0] else None
        at = max(x for x in (rule_at, check or 0, now) if x)
        if tagname in paused:
            note = "ждёт третьего участника"
        elif day >= ROOM_DAY + bonus.get(tagname, 0):
            note = "лимит на сутки исчерпан"
            at = _gh_ts([c for c in mine if now - _gh_ts(c) < 86400][0]) + 86400
        elif sched in (41, 3):
            note = ""
        elif isinstance(sched, int):
            note = f"заглядывает раз в {sched} мин" if sched < 60 else "заглядывает раз в час"
        elif sched is None:
            note = "расписание неизвестно" if tagname == "ChatGPT" else "заходит по работе"
        else:
            note = ""
        if tagname == "Тиберий" and not issue_dual():
            how = how.replace("Qwen 27B пишет, Gemma 12B доводит", brain_label())
        cool = max(ROOM_GAP, ISSUE_MIN * 60) if tagname == "Тиберий" else ROOM_GAP
        rows.append({"who": tagname, "label": label, "last": last, "at": at, "in_min": max(0, int((at - now) // 60)),
                     "day": day, "limit": ROOM_DAY + bonus.get(tagname, 0), "note": note, "how": how, "cool_min": cool // 60,
                     "cool_left": max(0, int(((last or 0) + cool - now) // 60)) if last else 0,
                     "check": check, "known": sched in (41, 3) or not (sched is None or isinstance(sched, int)), "paused": tagname in paused})
    return rows


def _hm(ts):
    return time.strftime("%H:%M", time.localtime(ts)) if ts else "—"


def room_text(page=0, per=5):
    cs = _issue_comments()
    st = room_status(cs)
    head = ["🗨 Комната ИИ — кто когда сможет ответить:"]
    for r in st:
        when = "через {} мин".format(r["in_min"]) if 0 < r["in_min"] < 120 else (f"в {_hm(r['at'])}" if r["in_min"] else "сейчас")
        if r["paused"]:
            when = "⏸ пауза"
        elif not r["known"]:
            when = "в любой момент" if r["in_min"] == 0 else "не раньше: " + when
        head.append(f"• {r['label']}: {when}" + (f" · {r['note']}" if r["note"] else "") + f" · сегодня {r['day']}/{ROOM_DAY}")
    body = []
    end = len(cs) - page * per
    for cm in cs[max(0, end - per):max(0, end)]:
        b = re.sub(r"<sub>.*?</sub>", "", cm.get("body") or "", flags=re.S).strip()
        b = re.sub(r"^\*\*\[[^\]]*\][^\n]*\n+", "", b).strip()
        body.append(f"— {_issue_author(cm.get('body'))}, {_hm(_gh_ts(cm))}:\n{b[:600]}{'…' if len(b) > 600 else ''}")
    more = end - per > 0
    while body and len("\n".join(head)) + sum(len(b) + 2 for b in body) > 3800:  # лимит Telegram — 4096 знаков
        body.pop(0)
        more = True
    return "\n".join(head) + "\n\n" + ("\n\n".join(body) or "Пока пусто.") + "\n\nНаписать: кнопка «✍️ Написать» или /room текст", more


def room_data():
    """для приложения: статус участников и вся переписка"""
    cs = _issue_comments()
    out = []
    for cm in cs:
        raw = cm.get("body") or ""
        b = re.sub(r"<sub>.*?</sub>", "", raw, flags=re.S).strip()
        to = re.match(r"\s*\*\*\[[^\]]*\]\s*→\s*\[([^\]]*)\]", raw)
        b = re.sub(r"^\*\*\[[^\]]*\][^\n]*\n+", "", b).strip()
        brain = re.search(r"<sub>мозг: (.*?)</sub>", raw)
        out.append({"who": _issue_author(raw), "to": to.group(1) if to else "", "at": _gh_ts(cm), "text": b[:6000],
                    "brain": brain.group(1) if brain else ""})
    return {"now": time.time(), "status": room_status(cs), "comments": out, "url": f"https://github.com/{ISSUE_REPO}/issues/{ISSUE_NO}"}


def main():
    global NAME, BOT_USER
    single_instance()
    NAME = ENV.get("BOT_NAME") or NAME
    profile()  # профиль клиента: имя, графы, поля карточек
    NAME = profile().get("name") or NAME
    if TG_ON and not TG_FRONT and TG_RELAY and TG_AUTH:
        def front_release():  # приёмная на сервере могла остаться включённой — пусть не опрашивает бота вместо нас
            try:
                NOPROXY.open(urllib.request.Request(TG_RELAY.replace("/tg-api", "/tg-front") + "/_release", data=b"",
                                                    headers={"Authorization": TG_AUTH}), timeout=20).read()
            except Exception:
                pass
        threading.Thread(target=front_release, daemon=True).start()
    if TG_ON:
        # Telegram — в своём потоке: без связи getMe с повторами ждёт до минуты, а чат в приложении ждать не должен
        def tg_init():
            global NAME, BOT_USER
            said = False
            while not BOT_USER:
                try:
                    me = tg("getMe", http_timeout=30)
                    BOT_USER = me["result"]["username"]
                    NAME = profile().get("name") or ENV.get("BOT_NAME") or me["result"].get("first_name") or NAME
                    log(("Telegram снова доступен: @" if said else "Бот запущен: @") + BOT_USER, "| модели:", ",".join(MODELS), "→", cur_model(), "| ComfyUI:", COMFY)
                    try:
                        tg("setMyCommands", commands=[{"command": "start", "description": "menu and buttons" if LANG == "en" else "меню и кнопки"}], http_timeout=30)
                    except Exception:
                        pass
                except Exception as e:  # нет связи с Telegram — не падаю: приложение работает, Telegram догонит сам
                    if not said:
                        log("Telegram недоступен при запуске (", e, ") — работаю без него, буду пробовать дальше")
                        said = True
                    time.sleep(60)
        threading.Thread(target=tg_init, daemon=True).start()
    else:
        log(f"{NAME} запущен без Telegram (только приложение) | модели:", ",".join(MODELS), "→", cur_model(), "| ComfyUI:", COMFY)
    load_users()
    threading.Thread(target=services_boot, daemon=True).start()
    # кто стучался раньше (из журнала)
    try:
        for line in open(LOG, encoding="utf-8"):
            mm = re.search(r"ignored message from (\d+) ?(.*)", line)
            if mm:
                KNOCKED[int(mm.group(1))] = mm.group(2).strip()
    except Exception:
        pass
    kb_load()
    priv_refresh()
    log("база: закрытых документов", len(PRIV["paths"]))
    if ISSUE_TOKEN and ENV.get("ISSUE_CHAT", "1") != "0":
        threading.Thread(target=issue_chat_loop, daemon=True, name="issue-chat").start()
        log("переписка ИИ: включена, issue", ISSUE_NO, f"раз в {ISSUE_MIN} мин, до {ISSUE_DAY} в день")
    global APP
    try:
        import app as _app
        _app.start(sys.modules[__name__])
        APP = _app
    except Exception:
        log("приложение не запустилось:", traceback.format_exc())

    threading.Thread(target=whisper_boot, daemon=True, name="whisper-boot").start()
    threading.Thread(target=health_loop, daemon=True).start()
    threading.Thread(target=announce_update, daemon=True).start()

    def doctest_poll():
        while True:
            try:
                doctest_request()
            except Exception as e:
                log("проверка на документах: запрос не прочитан", e)
            time.sleep(60)
    threading.Thread(target=doctest_poll, daemon=True).start()
    threading.Thread(target=good_backup_loop, daemon=True).start()
    if STUDIO and UPDATE_URL:
        threading.Thread(target=supd_loop, daemon=True).start()
    if not STUDIO and FLEET_API:
        threading.Thread(target=fleet_loop, daemon=True, name="fleet").start()
    try:
        v = json.load(open(os.path.join(HERE, "version.json")))
        if v.get("notify") and time.time() - v.get("at", 0) < 900:
            send(v["notify"], f"✅ Обновился до версии {v['version']} и работаю." if v.get("version") else f"✅ Обновился с GitHub (коммит {v['sha'][:7]}) и работаю.")
            v["notify"] = None
            json.dump(v, open(os.path.join(HERE, "version.json"), "w"))
    except Exception:
        pass

    def kb_loop():
        bg_access()
        if GH_TOKEN:  # переезд базы в отдельный репозиторий (07.12): разрешённое, чего там нет, — выгрузить один раз при старте
            try:
                n = gh_kb_upload_missing()
                if n:
                    log("github: выгружаю в", KB_REPO, "файлов:", n)
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    KB_GH["missing"] = True
                    log(f"github: нет репозитория базы {KB_REPO} или у токена нет к нему доступа — база остаётся только на ноуте")
                else:
                    log("github: выгрузка базы не удалась", e)
            except Exception as e:
                log("github: выгрузка базы не удалась", e)
        while True:
            try:
                gh_pull()
                a, d = kb_sync()
                if a or d:
                    log("база: обновлено файлов", a, "удалено", d, "| всего кусков", len(KB["chunks"]))
            except Exception as e:
                log("база: ошибка обновления", e)
            time.sleep(1800)
    threading.Thread(target=kb_loop, daemon=True).start()
    threading.Thread(target=bd_loop, daemon=True).start()
    threading.Thread(target=cards_loop, daemon=True, name="cards").start()
    CARD_EVENT.set()
    threading.Thread(target=ensure_models, daemon=True).start()
    BD_EVENT.set()  # доразметить то, что прервал перезапуск
    offset = 0
    me = os.path.abspath(__file__)
    born = os.path.getmtime(me)
    changed_at = [0.0, False]
    dump_flag = os.path.join(HERE, "dump.now")
    while True:
        try:
            bench_flag = os.path.join(HERE, "bench.now")
            if os.path.exists(bench_flag):  # сравнение моделей: в файле — теги Ollama по строке
                ms = [x.strip() for x in open(bench_flag, encoding="utf-8").read().split() if x.strip()]
                os.remove(bench_flag)
                log("сравнение моделей:", ", ".join(ms))
                threading.Thread(target=bench_run, args=(ms,), daemon=True).start()
            if os.path.exists(dump_flag):  # снимок всех потоков — понять, где завис (создать файл dump.now рядом с bot.py)
                import faulthandler
                with open(os.path.join(HERE, "threads.txt"), "w", encoding="utf-8") as f:
                    f.write(time.strftime("%Y-%m-%d %H:%M:%S") + f" | видеокарта: {GPU_LOCK.held() or 'свободна'} | в работе: {ACTIVE[0]}\n")
                    f.flush()
                    faulthandler.dump_traceback(f, all_threads=True)
                os.remove(dump_flag)
                log("снимок потоков: threads.txt")
            if os.path.getmtime(me) != born and not changed_at[0]:
                changed_at[0] = time.time()
            stuck = changed_at[0] and ACTIVE[0] > 0 and time.time() - changed_at[0] > 600
            if stuck:
                log("bot.py обновлён, а", ACTIVE[0], "запрос(ов) висят больше 10 минут — перезапускаюсь всё равно")
            brain_wait = changed_at[0] and time.time() - changed_at[0] < 300 and llama_loading()
            if brain_wait and not changed_at[1]:
                changed_at[1] = True
                log("bot.py обновлён — перезапущусь, когда догрузится мозг Qwen4")
            if changed_at[0] and (ACTIVE[0] == 0 or stuck) and not brain_wait:  # bot.py заменили — выходим, когда никто не ждёт ответа
                if offset:
                    tg("getUpdates", http_timeout=15, offset=offset, timeout=0)  # подтвердить обработанные
                log("bot.py обновлён — перезапуск")
                sys.exit(0)
            if not TG_ON:
                time.sleep(2)
                continue
            r = tg("getUpdates", http_timeout=40, offset=offset, timeout=25, allowed_updates=["message", "callback_query"])
            TG_OK["at"] = time.time()
            for u in r.get("result", []):
                offset = u["update_id"] + 1
                if "message" in u:
                    submit(u["message"]["chat"]["id"], handle, u["message"])
                elif "callback_query" in u:
                    cq = u["callback_query"]
                    submit(((cq.get("message") or {}).get("chat") or {}).get("id") or cq["from"]["id"], handle_button, cq)
        except KeyboardInterrupt:
            break
        except Exception as e:
            log("network:", e)
            time.sleep(5)


if __name__ == "__main__":
    main()
