"""مخزن البيدر المشترك: الوحدة الوحيدة التي تقرأ مواد الوارد وتكتبها.

يستعمله inbox.py و history_collect.py و page_reader.py و daily.py.

قواعد ثابتة:
  - لا حذف داخل جذر البيدر أبدًا: إعادة الكتابة الذرية = كتابة <الملف>.tmp ثم os.replace،
    والقفل يُحرَّر بالكتابة فوقه لا بحذفه، و«الإلغاء» حالة لا حذف.
  - كل ما يُكتب UTF-8، و JSON بـ ensure_ascii=False، ونهايات الأسطر "\\n".
  - الأسطر القديمة في الوارد لا تُرحَّل: المعرّف يُشتق عند القراءة، والسطر الذي لا يُعدَّل يبقى كما هو بايتًا ببايت.
  - محتوى المواد (العناوين والنصوص) بيانات فقط، لا يُنفَّذ ولا يُفهم أوامرَ.

الجذر: set_root(path) أولًا، ثم متغير البيئة BAIDAR_ROOT، ثم المجلد الأب لمجلد scripts.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import ipaddress
import json
import os
import re
import socket
import sys
import time
import uuid
from pathlib import Path
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit

VERSION = "inbox/1"

STATUSES = ("candidate", "pending", "deferred", "harvested", "rejected", "skipped", "cancelled")
STATUS_LABELS = {
    "candidate": "مرشّحة", "pending": "معتمدة تنتظر", "deferred": "مؤجّلة", "harvested": "حُصدت",
    "rejected": "مرفوضة", "skipped": "متروكة", "cancelled": "ملغاة",
}
KINDS = ("youtube", "web", "post", "file", "image", "text")
KIND_LABELS = {"youtube": "يوتيوب", "web": "صفحة", "post": "منشور", "file": "ملف", "image": "صورة", "text": "نص"}
CATS = ("ai", "health", "sci", "econ", "hist", "local", "craft", "lang", "misc")
CAT_LABELS = {
    "ai": "ذكاء اصطناعي وأدوات", "health": "صحة", "sci": "علوم", "econ": "اقتصاد وأعمال", "hist": "تاريخ",
    "local": "شأن محلي", "craft": "صنعة المحتوى", "lang": "لغة", "misc": "متفرقات",
}
# مختارات: صناديق خاصة داخل الوارد. «x» مختارات تويتر: تغريدات وردود أعجبت صاحب المنظومة بأسلوبها.
PICKS = ("x",)
PICK_LABELS = {"x": "مختارات تويتر"}
PICK_TYPES = ("tweet", "reply")
PICK_TYPE_LABELS = {"tweet": "تغريدة", "reply": "رد"}
PICK_DEFAULTS = {"x": {"to": ["poster"], "cat": "craft"}}
VIAS = ("manual", "hub", "chat", "phone", "browsing", "youtube-history", "daily")
VIA_LABELS = {
    "manual": "إضافة يدوية", "hub": "لوحة التطبيقات", "chat": "محادثة كلود", "phone": "الهاتف",
    "browsing": "سجل التصفح", "youtube-history": "سجل يوتيوب", "daily": "الجولة اليومية",
}
BYS = ("owner", "baidar", "system")
BY_LABELS = {"owner": "صاحب المنظومة", "baidar": "البيدر", "system": "النظام"}
HIDDEN_BY_DEFAULT = ("skipped", "cancelled", "harvested", "rejected")
PROMOTABLE = ("candidate", "deferred", "skipped", "cancelled")

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp")
MAX_FILE_BYTES = 50 * 1024 * 1024
MAX_B64_BYTES = 15 * 1024 * 1024
MAX_INLINE_TEXT = 4000
YOUTUBE_HOSTS = ("youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be")
POST_HOSTS = ("x.com", "www.x.com", "mobile.x.com", "twitter.com", "www.twitter.com", "mobile.twitter.com")
TRACKING_KEYS = ("fbclid", "gclid", "dclid", "msclkid", "igshid", "mc_cid", "mc_eid", "ref_src", "si")

LOCK_STALE = 60.0     # ثوانٍ: القفل الأقدم من هذا يُعدّ متروكًا
LOCK_WAIT = 15.0      # أقصى انتظار للقفل قبل الخطأ locked
LOCK_POLL = 0.2
REPLACE_TRIES = 20    # ويندوز: os.replace قد يفشل لحظيًا إن كان قارئ آخر يفتح الملف

BROWSING_DEFAULTS = {   'browsers': ['firefox', 'chrome', 'edge', 'brave'],
    'lookback_days_first_run': 2,
    'max_candidates_per_run': 80,
    'min_title_chars': 8,
    'min_seconds_chromium': 8,
    'max_query_chars': 200,
    'deny_query_keys': [   'token', 'access_token', 'id_token', 'auth', 'key', 'apikey', 'api_key', 'password',
                           'pwd', 'pass', 'session', 'sid', 'code', 'otp', 'secret', 'signature', 'sig',
                           'state', 'nonce', 'q', 'query', 'search', 's', 'keyword', 'keywords', 'term',
                           'email', 'mail', 'user', 'userid', 'uid', 'username', 'phone', 'mobile', 'name',
                           'account', 'order', 'orderid', 'invoice', 'redirect', 'redirect_uri', 'return',
                           'returnurl', 'return_to', 'next', 'continue', 'callback', 'url', 'target'],
    'deny_domains': {   'بريد وحسابات': [   'mail.google.com', 'accounts.google.com', 'myaccount.google.com',
                                            'outlook.live.com', 'outlook.office.com', 'login.live.com',
                                            'login.microsoftonline.com', 'account.microsoft.com',
                                            'mail.yahoo.com', 'icloud.com', 'proton.me'],
                        'مراسلة وعمل جماعي': [   'web.whatsapp.com', 'web.telegram.org', 'messenger.com',
                                                 'discord.com', 'slack.com', 'teams.microsoft.com',
                                                 'teams.live.com', 'zoom.us', 'meet.google.com'],
                        'ملفات ومستندات خاصة': [   'drive.google.com', 'docs.google.com', 'photos.google.com',
                                                   'calendar.google.com', 'contacts.google.com',
                                                   'keep.google.com', 'onedrive.live.com', 'sharepoint.com',
                                                   'dropbox.com', 'notion.so', 'canva.com', 'figma.com'],
                        'محادثات الذكاء الاصطناعي ولوحات التحكم': [   'claude.ai', 'chatgpt.com',
                                                                      'chat.openai.com', 'gemini.google.com',
                                                                      'aistudio.google.com',
                                                                      'copilot.microsoft.com',
                                                                      'chat.deepseek.com', 'grok.com',
                                                                      'perplexity.ai', 'console.anthropic.com',
                                                                      'platform.claude.com',
                                                                      'platform.openai.com',
                                                                      'console.cloud.google.com',
                                                                      'elevenlabs.io', 'supabase.com',
                                                                      'vercel.com', 'app.netlify.com',
                                                                      'dash.cloudflare.com', 'n8n.io',
                                                                      'remotedesktop.google.com'],
                        'بنوك ودفع': [   'chase.com', 'bankofamerica.com', 'wellsfargo.com', 'hsbc.com', 'citi.com',
                                         'barclays.co.uk', 'paypal.com', 'stripe.com', 'wise.com', 'revolut.com',
                                         'binance.com', 'coinbase.com'],
                        'جهات حكومية وجهة العمل': ['.gov', '.gov.uk', '.gov.sa', '.gov.ae', '.gov.kw'],
                        'تسوق وحجوزات': [   'amazon.com', 'amazon.ae', 'amazon.sa', 'noon.com',
                                            'aliexpress.com', 'ebay.com', 'talabat.com', 'deliveroo.com',
                                            'booking.com', 'airbnb.com', 'agoda.com', 'expedia.com',
                                            ],
                        'محركات بحث وخرائط وترجمة': [   'google.com', 'bing.com',
                                                        'duckduckgo.com', 'yandex.com', 'search.yahoo.com'],
                        'ترفيه وبث': [   'music.youtube.com', 'netflix.com', 'shahid.mbc.net', 'osn.com',
                                         'primevideo.com', 'disneyplus.com', 'spotify.com', 'anghami.com',
                                         'twitch.tv', 'tod.tv', 'bein.com']},
    'deny_host_labels': [   'login', 'signin', 'auth', 'sso', 'accounts', 'account', 'myaccount', 'secure',
                            'webmail', 'mail', 'owa', 'intranet', 'portal', 'admin', 'my', 'pay', 'checkout',
                            'billing'],
    'deny_host_parts': ['bank', 'knet', 'paypal', 'porn', 'xxx', 'casino'],
    'deny_url_parts': [   '/login', '/signin', '/sign-in', '/signup', '/sign-up', '/register', '/logout',
                          '/auth', '/oauth', '/sso', '/checkout', '/cart', '/basket', '/payment', '/billing',
                          '/invoice', '/account', '/settings', '/password', '/reset', '/verify', '/otp',
                          '/admin', '/dashboard', '/wp-admin', '/inbox', '/messages', '/notifications',
                          '/orders', '/patient', '/appointment', '/search', '/profile', '/member'],
    'deny_title_parts': [   'تسجيل الدخول', 'تسجيل دخول', 'sign in', 'log in', 'login', 'inbox',
                            'البريد الوارد', 'checkout', 'سلة التسوق', 'رمز التحقق', 'password', 'كلمة المرور',
                            'online banking', 'internet banking', 'المصرفية', 'كشف حساب', 'my account', '404',
                            'not found', 'access denied', 'just a moment'],
    'js_only_hosts': [   'x.com', 'twitter.com', 'instagram.com', 'facebook.com', 'tiktok.com', 'linkedin.com',
                         'threads.net', 'snapchat.com'],
    'allow_domains': [   'developers.google.com', 'support.google.com', 'cloud.google.com', 'blog.google',
                         'research.google'],
    'extra_profiles': []}

DAILY_DEFAULTS = {
    "history": True,
    "pages_per_day": 5,
    "eye_per_day": 3,
    "eye_max_minutes": 60,
    "eye_wait_network_seconds": 180,
    "approve_per_day": 5,
    "harvest_per_day": 3,
    "candidate_max_age_days": 7,
}


class StoreError(Exception):
    """خطأ برمز ثابت ورسالة عربية. الرموز: bad_request, not_found, locked, too_large, io."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def setup_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def warn(message: str) -> None:
    try:
        print(message, file=sys.stderr)
    except Exception:
        pass


# ---------------------------------------------------------------- الجذر والوقت

_ROOT: Path | None = None


def set_root(path) -> None:
    global _ROOT
    _ROOT = Path(path).expanduser().resolve() if path else None


def root() -> Path:
    if _ROOT is not None:
        return _ROOT
    env = os.environ.get("BAIDAR_ROOT")
    if env:
        return Path(env).expanduser().resolve()
    return Path(__file__).resolve().parent.parent


def intake_dir() -> Path:
    return root() / "intake"


def now_iso() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def today() -> str:
    return dt.date.today().isoformat()


def iso_from_epoch(seconds: float) -> str:
    return dt.datetime.fromtimestamp(seconds).astimezone().isoformat(timespec="seconds")


def rel(path: Path) -> str:
    try:
        return Path(path).resolve().relative_to(root()).as_posix()
    except ValueError:
        return Path(path).as_posix()


# ---------------------------------------------------------------- كتابة آمنة بلا حذف

def dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False)


def _replace(tmp: Path, target: Path) -> None:
    last = None
    for attempt in range(REPLACE_TRIES):
        try:
            os.replace(tmp, target)
            return
        except PermissionError as exc:  # ويندوز: ملف مفتوح عند عملية أخرى
            last = exc
            time.sleep(0.05 + 0.05 * attempt)
    raise StoreError("io", f"تعذّر استبدال الملف {target.name}: {last}")


def atomic_write_bytes(path: Path, data: bytes) -> None:
    """يكتب <الملف>.tmp ثم يستبدل به الملف. لا يحذف شيئًا."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as fh:
        fh.write(data)
        fh.flush()
        try:
            os.fsync(fh.fileno())
        except OSError:
            pass
    _replace(tmp, path)


def atomic_write_text(path: Path, text: str) -> None:
    atomic_write_bytes(path, text.encode("utf-8"))


def write_json(path: Path, obj) -> None:
    atomic_write_text(path, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def read_json(path: Path, default=None):
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return default
    except (OSError, ValueError):
        return default


def append_line(path: Path, line: str) -> None:
    """يضيف سطرًا إلى ملف jsonl، ويضمن أن السطر السابق منتهٍ بـ \\n."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    prefix = ""
    try:
        size = path.stat().st_size
        if size:
            with open(path, "rb") as fh:
                fh.seek(size - 1)
                if fh.read(1) != b"\n":
                    prefix = "\n"
    except FileNotFoundError:
        pass
    with open(path, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(prefix + line.rstrip("\n") + "\n")


# ---------------------------------------------------------------- الإعدادات

def _merge(defaults: dict, data) -> dict:
    out = json.loads(json.dumps(defaults))
    if isinstance(data, dict):
        for key, value in data.items():
            if not str(key).startswith("_"):
                out[key] = value
    return out


def browsing_config() -> dict:
    return _merge(BROWSING_DEFAULTS, read_json(root() / "config" / "browsing.json"))


def daily_config() -> dict:
    return _merge(DAILY_DEFAULTS, read_json(root() / "config" / "daily.json"))


def js_only_hosts() -> list[str]:
    hosts = browsing_config().get("js_only_hosts")
    return [str(h).lower() for h in hosts] if isinstance(hosts, list) else list(BROWSING_DEFAULTS["js_only_hosts"])


def host_matches(host: str, entry: str) -> bool:
    """مطابقة بنهاية الاسم: «chase.com» يطابق chase.com و *.chase.com، والمدخل الذي يبدأ بنقطة يطابق ما ينتهي به."""
    host = (host or "").lower().rstrip(".")
    entry = (entry or "").strip().lower()
    if not host or not entry:
        return False
    if entry.startswith("."):
        return host.endswith(entry)
    return host == entry or host.endswith("." + entry)


def is_private_host(host: str) -> bool:
    host = (host or "").lower().strip("[]").rstrip(".")
    if not host:
        return True
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        pass
    if host.endswith((".local", ".lan", ".internal", ".test", ".home.arpa")):
        return True
    return "." not in host


# ---------------------------------------------------------------- الروابط والتصنيف

def _path_norm(path: str) -> str:
    path = path or "/"
    path = quote(unquote(path), safe="/:@!$&'()*+,;=-._~")
    if len(path) > 1:
        path = path.rstrip("/") or "/"
    return path


def normalize_url(url: str, for_id: bool = False) -> str:
    """تطبيع الرابط: مخطط ومضيف بحروف صغيرة، بلا جزء #، بلا منفذ افتراضي، بلا / أخيرة (إلا الجذر)،
    وكل مفاتيح الاستعلام عدا مفاتيح التتبع (utm_* و TRACKING_KEYS)، مرتبة.
    for_id=True (لحساب المعرّف فقط): يحذف «www.» ويوحّد http و https. لا يعتمد على أي إعداد."""
    url = (url or "").strip()
    if url.lower().startswith("www."):
        url = "https://" + url
    parts = urlsplit(url)
    scheme = (parts.scheme or "https").lower()
    host = (parts.hostname or "").lower().rstrip(".")
    if for_id:
        scheme = "https" if scheme in ("http", "https") else scheme
        if host.startswith("www."):
            host = host[4:]
    try:
        port = parts.port
    except ValueError:
        port = None
    netloc = f"[{host}]" if ":" in host else host
    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        netloc += f":{port}"
    pairs = parse_qsl(parts.query, keep_blank_values=True)
    pairs = [(k, v) for k, v in pairs if not k.lower().startswith("utm_") and k.lower() not in TRACKING_KEYS]
    pairs.sort()
    query = urlencode(pairs, quote_via=quote)
    return f"{scheme}://{netloc}{_path_norm(parts.path)}" + (f"?{query}" if query else "")


def is_url(value: str) -> bool:
    v = (value or "").strip().lower()
    return (v.startswith(("http://", "https://")) or v.startswith("www.")) and not re.search(r"\s", v)


def youtube_info(url: str) -> dict | None:
    """يعيد {video_id, format} لروابط المشاهدة والشورتس والبث، أو None."""
    url = url.strip()
    if url.lower().startswith("www."):
        url = "https://" + url
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if host not in YOUTUBE_HOSTS:
        return None
    path = parts.path or "/"
    if host == "youtu.be":
        m = re.fullmatch(r"/([\w-]{11})/?", path, re.ASCII)
        return {"video_id": m.group(1), "format": "video"} if m else None
    if path.rstrip("/") == "/watch":
        for k, v in parse_qsl(parts.query):
            if k == "v" and re.fullmatch(r"[\w-]{11}", v, re.ASCII):
                return {"video_id": v, "format": "video"}
        return None
    m = re.fullmatch(r"/(shorts|live|embed)/([\w-]{11})/?", path, re.ASCII)
    if m:
        return {"video_id": m.group(2), "format": "short" if m.group(1) == "shorts" else "video"}
    return None


def youtube_ref(video_id: str, fmt: str) -> str:
    if fmt == "short":
        return f"https://www.youtube.com/shorts/{video_id}"
    return f"https://www.youtube.com/watch?v={video_id}"


def post_ref(url: str) -> str | None:
    """رابط منشور x.com / twitter.com بصيغة موحّدة، أو None."""
    url = url.strip()
    if url.lower().startswith("www."):
        url = "https://" + url
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if host not in POST_HOSTS:
        return None
    m = re.match(r"^/([A-Za-z0-9_]{1,15})/status(?:es)?/(\d+)", parts.path or "")
    if not m:
        return None
    return f"https://x.com/{m.group(1)}/status/{m.group(2)}"


X_STATUS_RE = re.compile(r"^/(?:[A-Za-z0-9_]{1,15}|i(?:/web)?)/status(?:es)?/(\d{5,25})(?:/|$)")


def x_status_url(url: str) -> str | None:
    """رابط تغريدة بعينها على x.com أو twitter.com، بصيغة موحّدة؛ أو None."""
    try:
        parts = urlsplit(str(url or "").strip())
    except ValueError:
        return None
    host = (parts.hostname or "").lower()
    if host not in POST_HOSTS:
        return None
    m = X_STATUS_RE.match(parts.path or "")
    if not m:
        return None
    user = parts.path.split("/")[1]
    if user in ("i",):
        user = "i/web"
    return f"https://x.com/{user}/status/{m.group(1)}"


def site_of(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def sha10(data: bytes) -> str:
    return hashlib.sha1(data).hexdigest()[:10]


def url_id(url: str) -> str:
    return "w-" + sha10(normalize_url(url, for_id=True).encode("utf-8"))


def classify_url(url: str) -> dict:
    url = url.strip()
    if url.lower().startswith("www."):
        url = "https://" + url
    scheme = urlsplit(url).scheme.lower()
    if scheme not in ("http", "https"):
        raise StoreError("bad_request", "الرابط يجب أن يبدأ بـ http أو https.")
    yt = youtube_info(url)
    if yt:
        return {"kind": "youtube", "ref": youtube_ref(yt["video_id"], yt["format"]),
                "video_id": yt["video_id"], "format": yt["format"]}
    post = post_ref(url)
    if post:
        return {"kind": "post", "ref": post, "site": "x.com"}
    if not urlsplit(url).hostname:
        raise StoreError("bad_request", "الرابط بلا اسم موقع.")
    ref = normalize_url(url)
    return {"kind": "web", "ref": ref, "site": site_of(ref)}


def classify(value: str, as_text: bool = False, as_youtube: bool = False) -> dict:
    """يصنّف قيمة: رابط، أو مسار ملف موجود، أو نص. يعيد عنصرًا جزئيًا.
    لملف: {"kind": "file"|"image", "_src": "<المسار>"} والنسخ يجري عند الإضافة.
    معرّف يوتيوب مجرّد (11 حرفًا) لا يُقبل إلا مع as_youtube=True؛ وإلا فهو نص."""
    if value is None:
        raise StoreError("bad_request", "القيمة فارغة.")
    raw = str(value)
    text = raw.strip()
    if not text:
        raise StoreError("bad_request", "القيمة فارغة.")
    if as_text:
        return {"kind": "text", "text": text}
    if as_youtube and re.fullmatch(r"[\w-]{11}", text, re.ASCII):
        return {"kind": "youtube", "ref": youtube_ref(text, "video"), "video_id": text, "format": "video"}
    if is_url(text):
        return classify_url(text)
    if "\n" not in text and len(text) < 1024:
        try:
            p = Path(text.strip("\"'")).expanduser()
            if p.is_file():
                kind = "image" if p.suffix.lower() in IMAGE_EXTS else "file"
                return {"kind": kind, "_src": str(p.resolve())}
            if p.is_dir() and len(text) > 3:
                raise StoreError("bad_request", "هذا مجلد لا ملف: أضف الملفات واحدًا واحدًا.")
        except (OSError, ValueError):
            pass
    if as_youtube:
        raise StoreError("bad_request", f"«{text[:40]}» ليس رابط يوتيوب ولا معرّفًا من 11 حرفًا.")
    return {"kind": "text", "text": text}


def item_id(item: dict) -> str:
    """المعرّف الفعلي: المخزَّن إن وُجد، وإلا يُشتق (للأسطر القديمة)."""
    if item.get("id"):
        return str(item["id"])
    kind = item.get("kind")
    ref = item.get("ref") or ""
    if kind == "youtube" or item.get("video_id"):
        vid = item.get("video_id") or (youtube_info(ref) or {}).get("video_id")
        if vid:
            return f"yt-{vid}"
    if kind in ("web", "post") and ref:
        return url_id(ref)
    if kind in ("file", "image") and ref:
        p = root() / ref
        try:
            return "f-" + sha10(p.read_bytes())
        except OSError:
            return "f-" + sha10(ref.encode("utf-8"))
    if kind == "text":
        return "t-" + sha10((item.get("text") or ref).encode("utf-8"))
    return "x-" + sha10(dumps({"kind": kind, "ref": ref}).encode("utf-8"))


def public(item: dict) -> dict:
    out = {"id": item_id(item)}
    for k, v in item.items():
        if not k.startswith("_") and k != "id":
            out[k] = v
    return out


# ---------------------------------------------------------------- القفل

class FileLock:
    """قفل استشاري قائم على المحتوى: {"holder": token, "at": epoch} أو {"holder": null}.
    يُحرَّر بالكتابة فوقه، ولا يُحذف الملف أبدًا. متداخل داخل العملية الواحدة."""

    def __init__(self, path: Path, stale: float, wait: float):
        self.path = Path(path)
        self.stale = stale
        self.wait = wait
        self.token = None
        self.depth = 0

    def _read(self) -> dict:
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write(self, obj: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(obj, ensure_ascii=False) + "\n")

    def held_by_other(self) -> bool:
        data = self._read()
        holder = data.get("holder")
        if not holder or holder == self.token:
            return False
        try:
            age = time.time() - float(data.get("at") or 0)
        except (TypeError, ValueError):
            return False
        return -self.stale < age < self.stale

    def acquire(self, wait: float | None = None) -> None:
        if self.depth:
            self.depth += 1
            return
        wait = self.wait if wait is None else wait
        deadline = time.monotonic() + wait
        token = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:12]}"
        while True:
            if not self.held_by_other():
                try:
                    self._write({"holder": token, "at": time.time(), "pid": os.getpid(), "host": socket.gethostname()})
                except OSError as exc:
                    raise StoreError("io", f"تعذّرت كتابة القفل {self.path.name}: {exc}")
                time.sleep(0.05)
                if self._read().get("holder") == token:
                    self.token = token
                    self.depth = 1
                    return
            if time.monotonic() >= deadline:
                raise StoreError("locked", "البيدر مشغول بعملية كتابة أخرى. أعد المحاولة بعد قليل.")
            time.sleep(LOCK_POLL)

    def release(self) -> None:
        if not self.depth:
            return
        self.depth -= 1
        if self.depth:
            return
        try:
            if self._read().get("holder") == self.token:
                self._write({"holder": None})
        except OSError:
            pass
        self.token = None

    def refresh(self) -> None:
        if self.depth and self.token:
            self._write({"holder": self.token, "at": time.time(), "pid": os.getpid(), "host": socket.gethostname()})

    @contextlib.contextmanager
    def held(self, wait: float | None = None):
        self.acquire(wait)
        try:
            yield self
        finally:
            self.release()


_LOCKS: dict[str, FileLock] = {}


def _write_lock() -> FileLock:
    path = root() / "state" / "lock.json"
    key = str(path)
    lk = _LOCKS.get(key)
    if lk is None:
        lk = _LOCKS[key] = FileLock(path, LOCK_STALE, LOCK_WAIT)
    lk.stale, lk.wait = LOCK_STALE, LOCK_WAIT  # تسمح للاختبارات بتقصير المهلة
    return lk


@contextlib.contextmanager
def lock():
    """قفل الكتابة على الوارد (state/lock.json)."""
    lk = _write_lock()
    with lk.held():
        yield


# ---------------------------------------------------------------- القراءة

def intake_files() -> list[Path]:
    d = intake_dir()
    if not d.is_dir():
        return []
    return sorted(p for p in d.glob("*.jsonl") if p.is_file() and p.name != "comments.jsonl")


def _split_lines(data: bytes) -> list[bytes]:
    return data.split(b"\n")


def _parse_line(raw: bytes):
    text = raw.decode("utf-8").strip().lstrip("\ufeff")
    if not text:
        return None
    return json.loads(text)


def load_items() -> list[dict]:
    """كل مواد intake/*.jsonl (عدا comments.jsonl) بالترتيب: الملفات بالاسم ثم الأسطر.
    لكل مادة: _file (اسم الملف)، _line (رقم السطر من 0)، id (فعلي). السطر المعطوب يُتخطى بتنبيه ولا يُمس."""
    items = []
    for path in intake_files():
        try:
            data = path.read_bytes()
        except OSError as exc:
            warn(f"تنبيه: تعذّرت قراءة {path.name}: {exc}")
            continue
        for n, raw in enumerate(_split_lines(data)):
            try:
                obj = _parse_line(raw)
            except (ValueError, UnicodeDecodeError) as exc:
                warn(f"تنبيه: سطر غير صالح في {path.name}:{n + 1}: {type(exc).__name__}")
                continue
            if obj is None:
                continue
            if not isinstance(obj, dict):
                warn(f"تنبيه: سطر ليس كائنًا في {path.name}:{n + 1}")
                continue
            obj["_has_id"] = bool(obj.get("id"))
            obj["id"] = str(obj["id"]) if obj.get("id") else item_id(obj)
            obj["_file"] = path.name
            obj["_line"] = n
            items.append(obj)
    return items


def find(key: str, items: list[dict] | None = None) -> dict | None:
    """يبحث بالمعرّف، أو معرّف الفيديو، أو الرابط كما هو، أو الرابط بعد التطبيع."""
    if key is None:
        return None
    key = str(key).strip()
    if not key:
        return None
    items = load_items() if items is None else items
    for it in items:
        if it["id"] == key:
            return it
    for it in items:
        if it.get("video_id") == key or it.get("ref") == key:
            return it
    if is_url(key):
        try:
            cid = item_id(classify_url(key))
        except StoreError:
            return None
        for it in items:
            if it["id"] == cid:
                return it
    return None


# ---------------------------------------------------------------- الكتابة

def target_file(via: str | None) -> Path:
    suffix = "browsing" if via == "browsing" else "inbox"
    return intake_dir() / f"{today()}-{suffix}.jsonl"


def _stored(item: dict) -> dict:
    return {k: v for k, v in item.items() if not k.startswith("_")}


def add_items(new_items: list[dict], target: Path | None = None) -> list[tuple[dict, bool]]:
    """يضيف عدة مواد تحت قفل واحد. المادة الموجودة (نفس المعرّف) لا تُكرَّر: تُعاد مع created=False."""
    results = []
    with lock():
        existing = {it["id"]: it for it in load_items()}
        for item in new_items:
            item = dict(item)
            item.setdefault("added", today())
            item.setdefault("status", "pending")
            iid = item.get("id") or item_id(item)
            stored = {"id": iid}
            stored.update({k: v for k, v in _stored(item).items() if k != "id"})
            if iid in existing:
                results.append((existing[iid], False))
                continue
            path = target or target_file(stored.get("via"))
            try:
                append_line(path, dumps(stored))
            except OSError as exc:
                raise StoreError("io", f"تعذّرت الكتابة في {path.name}: {exc}")
            stored = dict(stored, _file=path.name)
            existing[iid] = stored
            results.append((stored, True))
    return results


def add_item(item: dict, target: Path | None = None) -> tuple[dict, bool]:
    return add_items([item], target)[0]


def _locate(lines: list[bytes], index: int, iid: str) -> int | None:
    def matches(i):
        try:
            obj = _parse_line(lines[i])
        except (ValueError, UnicodeDecodeError):
            return False
        return isinstance(obj, dict) and item_id(obj) == iid
    if 0 <= index < len(lines) and matches(index):
        return index
    for i in range(len(lines)):
        if matches(i):
            return i
    return None


def update_item(iid: str, changes: dict, by: str = "owner") -> dict:
    """يعدّل سطر مادة واحدة في ملفها، ذريًا، تحت القفل. بقية الأسطر تبقى بايتًا ببايت.
    ترتيب مفاتيح المادة محفوظ، والجديدة تُلحق بآخرها."""
    with lock():
        it = find(iid)
        if it is None:
            raise StoreError("not_found", f"لا توجد مادة بالمعرّف «{iid}».")
        real_id = it["id"]
        path = intake_dir() / it["_file"]
        try:
            lines = _split_lines(path.read_bytes())
        except OSError as exc:
            raise StoreError("io", f"تعذّرت قراءة {path.name}: {exc}")
        idx = _locate(lines, it["_line"], real_id)
        if idx is None:
            raise StoreError("not_found", f"لم أجد سطر المادة «{real_id}» في {path.name}.")
        raw = lines[idx]
        cr = raw.endswith(b"\r")
        bom = raw.startswith(b"\xef\xbb\xbf")
        obj = _parse_line(raw)
        old_status = obj.get("status")
        for key, value in changes.items():
            if key.startswith("_") or key == "id":
                continue
            obj[key] = value
        if "status" in changes and changes["status"] != old_status:
            obj["status_at"] = now_iso()
            obj["status_by"] = by
            if changes["status"] == "harvested":
                obj["harvested_at"] = today()
        new = dumps(obj).encode("utf-8")
        lines[idx] = (b"\xef\xbb\xbf" if bom else b"") + new + (b"\r" if cr else b"")
        atomic_write_bytes(path, b"\n".join(lines))
        obj["_file"] = path.name
        obj["_line"] = idx
        obj["id"] = real_id
        return obj


# ---------------------------------------------------------------- التعليقات

def comments_path() -> Path:
    return intake_dir() / "comments.jsonl"


def comments(iid: str | None = None) -> list[dict]:
    path = comments_path()
    out = []
    try:
        data = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return out
    except OSError as exc:
        warn(f"تنبيه: تعذّرت قراءة التعليقات: {exc}")
        return out
    for n, line in enumerate(data.splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            c = json.loads(line)
        except ValueError:
            warn(f"تنبيه: سطر تعليق غير صالح comments.jsonl:{n}")
            continue
        if isinstance(c, dict) and (iid is None or c.get("id") == iid):
            out.append(c)
    return out


def add_comment(iid: str, text: str, by: str = "owner", via: str = "manual") -> dict:
    text = (text or "").strip()
    if not text:
        raise StoreError("bad_request", "نص التعليق فارغ.")
    if by not in ("owner", "baidar"):
        raise StoreError("bad_request", "كاتب التعليق: owner أو baidar.")
    with lock():
        it = find(iid)
        if it is None:
            raise StoreError("not_found", f"لا توجد مادة بالمعرّف «{iid}».")
        c = {"id": it["id"], "at": now_iso(), "by": by, "via": via or "manual", "text": text}
        try:
            append_line(comments_path(), dumps(c))
        except OSError as exc:
            raise StoreError("io", f"تعذّرت كتابة التعليق: {exc}")
    return c


# ---------------------------------------------------------------- الملفات والبرامج

_BAD_CHARS = re.compile(r'[\\/<>:"|?*\x00-\x1f\x7f]')
_RESERVED = {"con", "prn", "aux", "nul"} | {f"com{i}" for i in range(1, 10)} | {f"lpt{i}" for i in range(1, 10)}


def sanitize_name(name: str) -> str:
    name = Path(str(name).replace("\\", "/")).name if name else ""
    name = _BAD_CHARS.sub("_", name).strip().strip(".")
    if not name:
        name = "ملف"
    stem, dot, ext = name.rpartition(".")
    if not dot:
        stem, ext = name, ""
    if stem.lower() in _RESERVED:
        stem = "_" + stem
    if len(stem) > 100:
        stem = stem[:100]
    return f"{stem}.{ext}" if ext else stem


SENSITIVE_MSG = "هذا الملف يبدو من ملفات المفاتيح أو الجلسات، فلا يُضاف إلى البيدر."
SENSITIVE_NAMES = {"secrets.json", "accounts.json", "remote.json", "phone.json", "cookies.txt", "cookies.sqlite",
                   "logins.json", "key4.db", "places.sqlite", "login data", "cookies", "history", "web data"}
SENSITIVE_EXTS = (".pem", ".key", ".pfx", ".p12", ".kdbx")
SENSITIVE_PREFIXES = ("id_rsa", "id_ed25519")
SENSITIVE_SEGMENTS = {"appdata", ".ssh", ".aws", ".gnupg", ".config", ".claude", "whatsapp"}


def sensitive_name(name: str) -> bool:
    n = str(name or "").replace("\\", "/").rstrip("/").split("/")[-1].strip().lower()
    if n == ".env" or n.startswith(".env.") or n.endswith(".env"):
        return True
    if n in SENSITIVE_NAMES or n.endswith(SENSITIVE_EXTS) or n.startswith(SENSITIVE_PREFIXES):
        return True
    return False


def sensitive_path(path) -> bool:
    """الاسم الحساس، أو أي جزء من المسار من مجلدات المفاتيح والجلسات. يقبل مسارات ويندوز ولينكس."""
    raw = str(path or "")
    try:
        raw = str(Path(raw).expanduser())
    except (OSError, RuntimeError):
        pass
    segments = [s.strip().lower() for s in re.split(r"[\\/]+", raw) if s.strip()]
    if any(s in SENSITIVE_SEGMENTS for s in segments):
        return True
    return sensitive_name(raw)


def store_bytes(data: bytes, name: str) -> str:
    """يحفظ بايتات في intake/files/<التاريخ>-<الاسم> دون الكتابة فوق ملف موجود. يعيد المسار النسبي."""
    files = intake_dir() / "files"
    files.mkdir(parents=True, exist_ok=True)
    base = f"{today()}-{sanitize_name(name)}"
    stem, dot, ext = base.rpartition(".")
    if not dot or "." in ext or len(ext) > 10:
        stem, ext = base, ""
    n = 1
    while True:
        candidate = base if n == 1 else (f"{stem}-{n}.{ext}" if ext else f"{stem}-{n}")
        path = files / candidate
        try:
            with open(path, "xb") as fh:
                fh.write(data)
            return f"intake/files/{candidate}"
        except FileExistsError:
            n += 1
        except OSError as exc:
            raise StoreError("io", f"تعذّر حفظ الملف: {exc}")


def programs() -> list[str]:
    d = root() / "programs"
    if not d.is_dir():
        return []
    return sorted(p.stem for p in d.glob("*.json") if p.stem != "claude-project")


def program_names() -> dict:
    out = {}
    for pid in programs():
        card = read_json(root() / "programs" / f"{pid}.json", {}) or {}
        out[pid] = card.get("name") if isinstance(card, dict) and card.get("name") else pid
    return out


def report_of(item: dict) -> str | None:
    """مسار التقرير إن وُجد: eye/<video_id>.md لليوتيوب، أو حقل report."""
    vid = item.get("video_id")
    if vid and (root() / "eye" / f"{vid}.md").is_file():
        return f"eye/{vid}.md"
    rep = item.get("report")
    if rep and (root() / rep).is_file():
        return rep
    return None


def num(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default
