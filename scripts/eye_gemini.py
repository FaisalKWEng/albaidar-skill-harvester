"""العين في منظومة البيدر: يرسل رابط يوتيوب إلى جيميناي ويكتب محضرًا في eye/<video_id>.md

لا يحتاج إلى أي مكتبة خارجية: بايثون وحده يكفي.

أمثلة:
    python scripts/eye_gemini.py --check-key
    python scripts/eye_gemini.py Vid00000001
    python scripts/eye_gemini.py https://www.youtube.com/watch?v=Vid00000001
    python scripts/eye_gemini.py --next 3
    python scripts/eye_gemini.py --next 3 --dry-run

المفتاح لا يُنسخ إلى البيدر. يُقرأ وقت التشغيل من أول مصدر يوجد فيه، بهذا الترتيب:
  1. متغيرات البيئة، أو ملف .env في جذر البيدر.
  2. ملف المفاتيح المذكور في KEYS_FILE: مسار كامل، أو مسار نسبي من مجلد البيدر.
     يقبل ملف .env أو JSON، ويجوز أكثر من مسار بينها فاصلة منقوطة.
  أو ضع GEMINI_API_KEY مباشرة في ملف .env بجذر البيدر.
مفتاح خاص بالعين: الاسم ALBAIDAR_GEMINI_API_KEY يتقدم على كل اسم آخر في المصدر نفسه. ضعه في .env بجذر
البيدر حين تريد للعين مشروعًا مستقلًا عن مفتاح مشترك يشير إليه KEYS_FILE.
السكربت لا يطبع المفتاح أبدًا.

الرفض قبل المشاهدة (401 أو 402 أو 403 أو 429) وتعذّر الاتصال يوقفان الدفعة عند أول فيديو: الباقي لا
يُجرَّب، والمحاولة لا تُحتسب من حد اليوم. والسكربت لا ينتقل إلى مفتاح آخر إن رُفض مفتاحه.
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(os.environ.get("BAIDAR_ROOT") or Path(__file__).resolve().parents[1]).expanduser().resolve()
INTAKE_DIR = ROOT / "intake"
EYE_DIR = ROOT / "eye"
DEFAULT_MODEL = "gemini-3.8-flash"
API_BASE_DEFAULT = "https://generativelanguage.googleapis.com/v1beta"
LOW_RES_ABOVE_MIN = 45  # فوق هذه المدة تُطلب دقة منخفضة لتتسع نافذة السياق للفيديو كله

OWN_KEY_NAME = "ALBAIDAR_GEMINI_API_KEY"  # مفتاح خاص بالعين، يتقدم على غيره
STOP_CODES = (401, 402, 403, 429)  # رفض قبل المشاهدة: مفتاح أو رصيد أو حصة. يوقف الدفعة ولا يُحتسب
EXACT_KEY_NAMES = (
    OWN_KEY_NAME,
    "GEMINI_API_KEY",
    "GOOGLE_GEMINI_API_KEY",
    "GEMINI_KEY",
    "GOOGLE_GENERATIVE_AI_API_KEY",
    "GOOGLE_AI_API_KEY",
    "GOOGLE_API_KEY",
)
LOOSE_KEY_NAME = re.compile(r"(GEMINI|GOOGLE_?(AI|GENAI|GENERATIVE))\w*(KEY|TOKEN)", re.IGNORECASE)
JSON_EXACT = {"googleapikey", "googleaiapikey", "googlegenerativeaiapikey"}
MIN_KEY_LEN = 20
MAX_KEY_FILE_BYTES = 1_000_000

HOME = Path.home()
DEFAULT_KEY_FILES = (
    ROOT / ".env",
)

PROMPT = """أنت «العين» في منظومة البيدر. شاهد الفيديو المرفق، الصورة والصوت معًا، واكتب محضرًا محايدًا بالعربية لما فيه.
لا تقيّم ولا تنصح، ولا تضف معلومة من خارج الفيديو. ما لم تتأكد منه اكتب بجانبه: (غير مؤكد).
اكتب الأزمنة بصيغة MM:SS، أو HH:MM:SS إن تجاوز الفيديو ساعة. وانقل الاقتباسات بلغتها الأصلية.

اكتب هذه الأقسام بهذا الترتيب:

## الغلاف
- العنوان كما هو: «{title}».
- الصورة المصغرة المرفقة: صف عناصرها وعددها، والوجوه وتعابيرها، وكل نص مكتوب عليها حرفيًا، والألوان الغالبة، وعلاقتها بالعنوان. إن لم تُرفق صورة فاكتب: لم تُرفق.
- لغة الفيديو ولهجته.

## أول ثلاثين ثانية
ما قيل، مع اقتباس الجمل المهمة، وما ظهر على الشاشة، ومتى جاء الوعد أو السؤال الذي يُبقي المشاهد.

## المحضر الزمني
جدول بهذه الأعمدة: الزمن | ما قيل | ما ظهر على الشاشة | الوسيلة | القطع والانتقال | الصوت
- صفّ لكل مشهد أو لكل تغيّر في الوسيلة.
- الوسيلة واحدة من: متحدث، تسجيل شاشة، رسوم، لقطات، نص على الشاشة، أو مزيج يُذكر.
- الصوت: موسيقى، أو مؤثر، أو صمت، أو كلام فقط.
- انقل النصوص المكتوبة على الشاشة حرفيًا.

## البنية
المحطات الكبرى بأزمنتها، وأين فُتح كل سؤال أو حلقة تشويق وأين أُغلق.

## الإيقاع
متوسط مدة المشهد تقريبًا، وعدد مرات تبدّل الوسيلة، وأطول مشهد وأقصره.

## الخاتمة
كيف انتهى الفيديو، والدعوة إلى الفعل بنصها إن وُجدت.

## الأدوات والأرقام والمصادر المذكورة
كل أداة أو برنامج أو موقع أو رقم أو مصدر ذُكر أو ظهر، مع زمنه.
"""


def setup_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


# ---------------------------------------------------------------- المفتاح

def read_text_safely(path: Path) -> str:
    """يقرأ نص ملف صغير. يرفع PermissionError إن مُنعت القراءة."""
    if path.stat().st_size > MAX_KEY_FILE_BYTES:
        return ""
    raw = path.read_bytes()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", errors="replace")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def parse_pairs(text: str) -> dict[str, str]:
    """يستخرج أزواج الاسم والقيمة من ملف .env أو ما يشبهه، دون أن يطبع شيئًا."""
    values: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith(("#", "//", ";")):
            continue
        sep = "=" if "=" in line else (":" if ":" in line else None)
        if not sep:
            continue
        left, value = line.split(sep, 1)
        left = left.strip().strip("\"'")
        key = left.split()[-1].strip("\"'") if left else ""
        value = value.strip()
        if value[:1] in ("'", '"'):
            quote = value[0]
            end = value.find(quote, 1)
            value = value[1:end] if end > 0 else value[1:]
        else:
            value = value.split(" #", 1)[0].strip().rstrip(";,").strip()
        if key and value:
            values[key] = value
    return values


def pick_from_pairs(values: dict[str, str]) -> tuple[str, str] | None:
    for name in EXACT_KEY_NAMES:
        if len(values.get(name, "")) >= MIN_KEY_LEN:
            return name, values[name]
    for name, value in values.items():
        if LOOSE_KEY_NAME.search(name) and len(value) >= MIN_KEY_LEN:
            return name, value
    return None


def find_in_json(data, under_gemini: bool = False) -> tuple[str, str] | None:
    """يبحث عن مفتاح جيميناي في ملف JSON بأي عمق."""
    if isinstance(data, dict):
        for key, value in data.items():
            norm = re.sub(r"[^a-z0-9]", "", str(key).lower())
            if isinstance(value, str) and len(value.strip()) >= MIN_KEY_LEN:
                is_gemini = "gemini" in norm and ("key" in norm or "token" in norm or norm == "gemini")
                if is_gemini or norm in JSON_EXACT or (under_gemini and ("key" in norm or "token" in norm)):
                    return str(key), value.strip()
        for key, value in data.items():
            norm = re.sub(r"[^a-z0-9]", "", str(key).lower())
            found = find_in_json(value, under_gemini or "gemini" in norm)
            if found:
                return found
    elif isinstance(data, list):
        for value in data:
            found = find_in_json(value, under_gemini)
            if found:
                return found
    return None


def key_from_file(path: Path) -> tuple[str, str] | None:
    text = read_text_safely(path)
    if not text:
        return None
    if path.suffix.lower() == ".json":
        try:
            found = find_in_json(json.loads(text))
            if found:
                return found
        except Exception:
            pass
    return pick_from_pairs(parse_pairs(text))


def load_local_env() -> None:
    env = ROOT / ".env"
    if not env.is_file():
        return
    try:
        pairs = parse_pairs(read_text_safely(env))
    except Exception:
        return
    for key, value in pairs.items():
        if key not in os.environ:
            os.environ[key] = value


def resolve_key_path(raw: str) -> Path:
    raw = os.path.expandvars(os.path.expanduser(raw.strip().strip("\"'")))
    path = Path(raw)
    if not path.is_absolute():
        path = ROOT / path
    if not path.exists() and "\\" in raw and os.sep == "/":
        alt = Path(raw.replace("\\", "/"))
        path = alt if alt.is_absolute() else ROOT / alt
    if path.is_dir():
        path = path / ".env"
    return path


def key_files() -> list[Path]:
    paths: list[Path] = []
    for part in (os.environ.get("KEYS_FILE") or "").split(";"):
        if part.strip():
            paths.append(resolve_key_path(part))
    paths.extend(DEFAULT_KEY_FILES)
    seen, unique = set(), []
    for p in paths:
        s = str(p)
        if s not in seen:
            seen.add(s)
            unique.append(p)
    return unique


def find_gemini_key() -> tuple[str | None, str | None, str | None, list[str]]:
    """يعيد (المفتاح، اسم المتغير، المصدر، ما فُحص). لا يطبع المفتاح."""
    env_pick = pick_from_pairs({k: v for k, v in os.environ.items() if k != "KEYS_FILE"})
    if env_pick:
        return env_pick[1], env_pick[0], "متغيرات البيئة أو ملف .env في مجلد البيدر", []
    checked: list[str] = []
    for path in key_files():
        try:
            if not path.is_file():
                checked.append(f"غير موجود: {path}")
                continue
            found = key_from_file(path)
        except PermissionError:
            checked.append(f"موجود لكن قراءته ممنوعة: {path}")
            continue
        except Exception as exc:
            checked.append(f"تعذّرت قراءته ({type(exc).__name__}): {path}")
            continue
        if found:
            return found[1], found[0], str(path), checked
        checked.append(f"موجود وليس فيه مفتاح جيميناي باسم معروف: {path}")
    return None, None, None, checked


def no_key_help(checked: list[str]) -> str:
    lines = ["لم أجد مفتاح جيميناي. بحثت في متغيرات البيئة، وفي ملف .env داخل مجلد البيدر، ثم في:"]
    lines += [f"  - {c}" for c in checked] or ["  - (لا مسارات)"]
    lines.append("الحل: انسخ .env.example إلى .env، وضع بعد KEYS_FILE= مسار ملف المفاتيح.")
    return "\n".join(lines)


# ---------------------------------------------------------------- الوارد

def video_id_of(text: str) -> str | None:
    text = text.strip()
    if re.fullmatch(r"[\w-]{11}", text):
        return text
    for pattern in (r"[?&]v=([\w-]{11})", r"youtu\.be/([\w-]{11})", r"/shorts/([\w-]{11})", r"/embed/([\w-]{11})", r"/live/([\w-]{11})"):
        m = re.search(pattern, text)
        if m:
            return m.group(1)
    return None


def intake_items() -> list[dict]:
    items = []
    for path in sorted(p for p in INTAKE_DIR.glob("*.jsonl") if p.name != "comments.jsonl"):
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError as exc:
                print(f"تنبيه: سطر غير صالح في {path.name}:{n}: {exc}", file=sys.stderr)
                continue
            item["_file"] = path.name
            items.append(item)
    return items


def _num(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def minutes_of(duration: str | None) -> float | None:
    if not duration:
        return None
    try:
        parts = [int(p) for p in duration.split(":")]
    except ValueError:
        return None
    seconds = 0
    for p in parts:
        seconds = seconds * 60 + p
    return seconds / 60


# ---------------------------------------------------------------- جيميناي

def fetch_thumbnail(vid: str) -> bytes | None:
    for name in ("maxresdefault.jpg", "hqdefault.jpg"):
        url = f"https://i.ytimg.com/vi/{vid}/{name}"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = resp.read()
            if len(data) > 2000:  # يوتيوب يعيد صورة رمادية صغيرة حين لا توجد النسخة المطلوبة
                return data
        except Exception:
            continue
    return None


def post_gemini(api_key: str, model: str, body: dict, timeout: float) -> dict:
    base = (os.environ.get("GEMINI_API_BASE") or API_BASE_DEFAULT).rstrip("/")
    url = f"{base}/models/{urllib.parse.quote(model, safe='')}:generateContent"
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        try:
            message = json.loads(detail)["error"]["message"]
        except Exception:
            message = detail[:400]
        message = message.replace(api_key, "***")
        hint = {
            400: "تحقّق من أن الفيديو عام، ومن اسم النموذج في GEMINI_MODEL.",
            401: "المفتاح غير صالح.",
            402: "رصيد المشروع المدفوع مسبقًا نفد. اشحنه، أو ضع للعين مفتاح مشروع آخر.",
            403: "المفتاح مرفوض أو غير مفعّل لواجهة جيميناي.",
            404: "النموذج غير موجود. غيّر GEMINI_MODEL في .env.",
            429: "بلغتَ حد الباقة. انتظر، أو أكمل غدًا.",
        }.get(exc.code, "")
        err = RuntimeError(f"جيميناي رفض الطلب ({exc.code}): {message} {hint}".strip())
        err.http_code = exc.code  # type: ignore[attr-defined]
        err.stop = exc.code in STOP_CODES  # type: ignore[attr-defined]
        raise err from None
    except urllib.error.URLError as exc:
        err = RuntimeError(f"تعذّر الاتصال بجيميناي: {exc.reason}")
        err.stop = True  # type: ignore[attr-defined]
        raise err from None


def ask_gemini(api_key: str, model: str, parts: list[dict], low_res: bool, timeout: float) -> tuple[dict, bool]:
    body: dict = {"contents": [{"parts": parts}]}
    if low_res:
        body["generation_config"] = {"media_resolution": "MEDIA_RESOLUTION_LOW"}
        try:
            return post_gemini(api_key, model, body, timeout), True
        except RuntimeError as exc:
            if getattr(exc, "http_code", None) != 400:
                raise
            body.pop("generation_config")
    return post_gemini(api_key, model, body, timeout), False


def run_eye(vid: str, meta: dict, model: str, api_key: str | None, dry_run: bool, timeout: float) -> Path:
    watch_url = f"https://www.youtube.com/watch?v={vid}"
    title = meta.get("title") or "(العنوان غير معروف)"
    minutes = minutes_of(meta.get("duration"))
    low_res = minutes is not None and minutes > LOW_RES_ABOVE_MIN
    out_path = EYE_DIR / f"{vid}.md"

    if dry_run:
        print(f"[تجربة] {vid} | {title} | المدة: {meta.get('duration') or 'قصير أو غير معروفة'} | دقة منخفضة: {'نعم' if low_res else 'لا'} | النموذج: {model} | الملف: eye/{vid}.md")
        return out_path

    parts: list[dict] = [{"file_data": {"file_uri": watch_url}}]
    thumb = fetch_thumbnail(vid)
    if thumb:
        parts.append({"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(thumb).decode("ascii")}})
    parts.append({"text": PROMPT.format(title=title)})

    data, used_low = ask_gemini(api_key or "", model, parts, low_res, timeout)

    candidates = data.get("candidates") or []
    if not candidates:
        feedback = data.get("promptFeedback") or data.get("prompt_feedback")
        raise RuntimeError("جيميناي لم يُعد نصًا. السبب: " + (json.dumps(feedback, ensure_ascii=False) if feedback else "غير مذكور"))
    cand = candidates[0]
    out_parts = (cand.get("content") or {}).get("parts") or []
    text = "".join(p.get("text", "") for p in out_parts if isinstance(p, dict) and not p.get("thought")).strip()
    finish = cand.get("finishReason") or cand.get("finish_reason")
    if not text:
        raise RuntimeError(f"جيميناي أعاد ردًا فارغًا. سبب التوقف: {finish or 'غير مذكور'}")
    usage = data.get("usageMetadata") or data.get("usage_metadata") or {}

    now = dt.datetime.now().astimezone().isoformat(timespec="seconds")
    front = {
        "video_id": vid,
        "url": watch_url,
        "title": title,
        "channel": meta.get("channel"),
        "duration": meta.get("duration"),
        "watched": meta.get("watched"),
        "eye_model": model,
        "eye_date": now,
        "thumbnail_attached": bool(thumb),
        "low_resolution": used_low,
        "finish_reason": finish,
        "tokens_in": usage.get("promptTokenCount") or usage.get("prompt_token_count"),
        "tokens_out": usage.get("candidatesTokenCount") or usage.get("candidates_token_count"),
    }
    header = "---\n" + "\n".join(f"{k}: {json.dumps(v, ensure_ascii=False)}" for k, v in front.items()) + "\n---\n\n"
    EYE_DIR.mkdir(exist_ok=True)
    out_path.write_text(header + f"# محضر العين: {title}\n\n" + text + "\n", encoding="utf-8")
    if finish == "MAX_TOKENS":
        print(f"تنبيه: محضر {vid} مقطوع عند حد الإخراج. راجع آخره قبل الحصاد.", file=sys.stderr)
    return out_path


# ---------------------------------------------------------------- التشغيل

def main() -> None:
    setup_console()
    load_local_env()
    parser = argparse.ArgumentParser(description="العين: محضر جيميناي لفيديو يوتيوب")
    parser.add_argument("videos", nargs="*", help="روابط يوتيوب أو معرّفات من 11 حرفًا")
    parser.add_argument("--next", type=int, default=0, help="خذ هذا العدد من أول المواد المنتظرة في الوارد")
    parser.add_argument("--force", action="store_true", help="أعد كتابة المحضر إن كان موجودًا")
    parser.add_argument("--max-minutes", type=float, default=120, help="تخطَّ الفيديو الأطول من هذا الحد")
    parser.add_argument("--model", default=None, help="نموذج جيميناي؛ الافتراضي من GEMINI_MODEL")
    parser.add_argument("--timeout", type=float, default=600, help="أقصى انتظار للرد بالثواني")
    parser.add_argument("--dry-run", action="store_true", help="اعرض ما سيحدث دون اتصال بجيميناي")
    parser.add_argument("--check-key", action="store_true", help="أخبرني أين وُجد مفتاح جيميناي، دون عرضه")
    args = parser.parse_args()

    api_key, key_name, key_source, checked = find_gemini_key()
    if args.check_key:
        if api_key:
            own = " (المفتاح الخاص بالعين)" if key_name == OWN_KEY_NAME else ""
            print(f"وُجد مفتاح جيميناي باسم {key_name}{own} في: {key_source}")
        else:
            print(no_key_help(checked))
            sys.exit(1)
        return

    model = args.model or os.environ.get("GEMINI_MODEL") or DEFAULT_MODEL
    items = intake_items()
    by_id = {it.get("video_id"): it for it in items if it.get("video_id")}

    targets: list[tuple[str, dict]] = []
    for raw in args.videos:
        vid = video_id_of(raw)
        if not vid:
            print(f"تخطٍّ: لم أتعرف على رابط يوتيوب في «{raw}»", file=sys.stderr)
            continue
        targets.append((vid, by_id.get(vid, {})))
    if args.next:
        picked = 0
        # الأولوية (priority) ثم ترتيب البيدر (rank) تنازليًا، ثم ترتيب الملف والسطر كما هو (ترتيب مستقر)
        ordered = sorted(items, key=lambda it: (_num(it.get("priority")), _num(it.get("rank"))), reverse=True)
        for it in ordered:
            if picked >= args.next:
                break
            vid = it.get("video_id")
            if it.get("kind") != "youtube" or it.get("status") != "pending" or not vid:
                continue
            if (EYE_DIR / f"{vid}.md").exists() and not args.force:
                continue
            if any(t[0] == vid for t in targets):
                continue
            targets.append((vid, it))
            picked += 1
    if not targets:
        print("لا شيء للعين: لا مواد منتظرة بلا محضر، ولا روابط في الأمر.")
        return

    if args.dry_run:
        print("المفتاح: " + (f"وُجد باسم {key_name} في {key_source}" if api_key else "غير موجود"))
    elif not api_key:
        sys.exit(no_key_help(checked))

    done = skipped = failed = uncounted = 0
    stopped = ""
    for vid, meta in targets:
        out_path = EYE_DIR / f"{vid}.md"
        if out_path.exists() and not args.force and not args.dry_run:
            print(f"موجود من قبل: eye/{vid}.md (استعمل --force لإعادته)")
            skipped += 1
            continue
        minutes = minutes_of(meta.get("duration"))
        if minutes is not None and minutes > args.max_minutes:
            print(f"تخطٍّ: {vid} مدته {meta.get('duration')}، أطول من {args.max_minutes:g} دقيقة. ارفع --max-minutes إن أردته.")
            skipped += 1
            continue
        try:
            path = run_eye(vid, meta, model, api_key, args.dry_run, args.timeout)
            if not args.dry_run:
                print(f"تم: {path.relative_to(ROOT).as_posix()}")
            done += 1
        except Exception as exc:
            print(f"فشل: {vid}: {exc}", file=sys.stderr)
            failed += 1
            if getattr(exc, "stop", False):
                # رفض المفتاح أو الرصيد أو الحصة، أو لا اتصال: ما بعده سيفشل مثله، فلا يُجرَّب ولا يُحتسب
                uncounted += 1
                stopped = str(exc)
                break

    print(f"الخلاصة: {done} {'للتجربة' if args.dry_run else 'محضر'}، {skipped} تخطٍّ، {failed} فشل.")
    if uncounted:
        print(f"لا تُحتسب: {uncounted}")
    if stopped:
        left = len(targets) - (done + skipped + failed)
        print(f"توقفت العين: {stopped}" + (f" بقي {left} بلا محاولة." if left > 0 else ""))
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
