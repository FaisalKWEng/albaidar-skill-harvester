"""الجولة اليومية المحلية في البيدر: جامع سجل التصفح، ثم قارئ الصفحات، ثم العين.

أمثلة:
    python scripts/daily.py
    python scripts/daily.py --no-eye
    python scripts/daily.py --dry-run --no-eye
    python scripts/daily.py --ignore-caps

الحدود في config/daily.json. حدّا الصفحات والعين لليوم كله لا للجولة: إن شُغّلت الجولة مرتين
في يوم واحد فالثانية تعمل الباقي فقط، والعدّادات في state/daily.json تحت "today".
حد العين يحسب ما وصل إلى جيميناي فقط: رفض المفتاح أو الرصيد أو الحصة، وتعذّر الاتصال، لا يُحتسبان.
وقبل العين تنتظر الجولة الشبكة حتى eye_wait_network_seconds ثانية، فإن لم تتصل تخطّت العين بلا احتساب.
كل خطوة معزولة: فشل واحدة لا يوقف ما بعدها. الملخص في state/daily.json والسجل في logs/daily-<التاريخ>.log
(الجولة التجريبية --dry-run تكتب ملخصها في state/daily-dry.json ولا تمس state/daily.json ولا العدّادات)
(أعداد المستبعد من سجل التصفح فقط، بلا روابط).
رمز الخروج 1 فقط إن كانت جولة أخرى تعمل الآن.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import socket
import subprocess
import sys
import time
import traceback
import urllib.parse
from datetime import datetime
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))
import baidar_store as S  # noqa: E402
import history_collect  # noqa: E402
import page_reader  # noqa: E402

EYE_SCRIPT = SCRIPTS / "eye_gemini.py"
ROUND_STALE = 2 * 3600
EYE_TIMEOUT_PER_VIDEO = 900
CAP_REACHED = "بلغ حد اليوم"
NO_NETWORK = "لا اتصال بالشبكة"
EYE_HOST_DEFAULT = "generativelanguage.googleapis.com"
NET_STEP = 10


def _log_path() -> Path:
    return S.root() / "logs" / f"daily-{S.today()}.log"


class Log:
    def __init__(self):
        self.lines: list[str] = []

    def __call__(self, text: str) -> None:
        for line in str(text).splitlines() or [""]:
            self.lines.append(f"[{S.now_iso()}] {line}")

    def flush(self) -> None:
        if not self.lines:
            return
        path = _log_path()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "a", encoding="utf-8", newline="\n") as fh:
                fh.write("\n".join(self.lines) + "\n")
        except OSError as exc:
            S.warn(f"تنبيه: تعذّرت كتابة السجل: {exc}")
        self.lines = []


def today_counters(prev) -> dict:
    t = prev.get("today") if isinstance(prev, dict) else None
    if isinstance(t, dict) and t.get("date") == S.today():
        return {"date": t["date"], "eye_done": S.num(t.get("eye_done")), "pages_done": S.num(t.get("pages_done")),
                "rounds": S.num(t.get("rounds"))}
    return {"date": S.today(), "eye_done": 0, "pages_done": 0, "rounds": 0}


def remainder(per_day: int, done: int, ignore_caps: bool) -> int:
    per_day = max(0, S.num(per_day))
    return per_day if ignore_caps else max(0, per_day - done)


# ---------------------------------------------------------------- الخطوات

def step_history(args, cfg, log) -> dict:
    if args.no_history or not cfg.get("history", True):
        log("سجل التصفح: معطّل في هذه الجولة.")
        return {"skipped": True}
    res = history_collect.collect(dry_run=args.dry_run)
    for line in history_collect.summary_lines(res):
        log("سجل التصفح: " + line)
    for w in res.get("warnings", []):
        log("سجل التصفح: تنبيه: " + w)
    return {"kept": res["kept"], "written": res["written"], "written_file": res["written_file"],
            "excluded": res["excluded"], "warnings": res.get("warnings", []),
            "sources": [{"source": s["source"], "found": s["found"], "kept": s["kept"],
                         "excluded": s["excluded"], **({"error": s["error"]} if s.get("error") else {})}
                        for s in res["sources"]]}


def step_pages(args, cfg, counters, log) -> dict:
    if args.no_pages:
        log("قارئ الصفحات: معطّل في هذه الجولة.")
        return {"skipped": True}
    n = remainder(cfg.get("pages_per_day"), counters["pages_done"], args.ignore_caps)
    if n <= 0:
        log(f"قارئ الصفحات: {CAP_REACHED} ({counters['pages_done']} من {cfg.get('pages_per_day')}).")
        return {"skipped": True, "reason": CAP_REACHED, "read": 0, "failed": 0}
    res = page_reader.read_next(n, dry_run=args.dry_run)
    for line in page_reader.summary_lines(res, args.dry_run):
        log("قارئ الصفحات: " + line)
    if not args.dry_run:
        counters["pages_done"] += res["read"] + res["failed"]
    return {"allowed": n, "read": res["read"], "skipped": res["skipped"], "failed": res["failed"],
            "dry": res.get("dry", 0), "manual": res.get("manual", 0),
            "items": [{k: r.get(k) for k in ("id", "result", "reason", "path")} for r in res["items"]]}


def parse_eye_summary(output: str) -> dict:
    counts = {"done": 0, "skipped": 0, "failed": 0, "uncounted": 0}
    lines = [ln for ln in output.splitlines() if "الخلاصة:" in ln]
    if lines:
        nums = re.findall(r"\d+", lines[-1].split("الخلاصة:", 1)[1])
        if len(nums) >= 3:
            counts.update(done=int(nums[0]), skipped=int(nums[1]), failed=int(nums[2]))
    free = [ln for ln in output.splitlines() if ln.strip().startswith("لا تُحتسب:")]
    if free:
        nums = re.findall(r"\d+", free[-1])
        if nums:
            counts["uncounted"] = min(int(nums[0]), counts["failed"])
    return counts


def eye_host() -> str:
    base = os.environ.get("GEMINI_API_BASE") or ""
    return urllib.parse.urlparse(base).hostname or EYE_HOST_DEFAULT


def network_ready(host: str) -> bool:
    try:
        socket.getaddrinfo(host, 443)
        return True
    except OSError:
        return False


def wait_for_network(seconds: int, log) -> bool:
    """ينتظر حتى يُعرف عنوان جيميناي. جولة أول فتح للجهاز قد تسبق اتصال الشبكة."""
    host = eye_host()
    deadline = time.monotonic() + max(0, seconds)
    waited = False
    while True:
        if network_ready(host):
            if waited:
                log("العين: اتصلت الشبكة.")
            return True
        left = deadline - time.monotonic()
        if left <= 0:
            return False
        if not waited:
            log(f"العين: لا اتصال بالشبكة بعد. أنتظر حتى {seconds} ثانية.")
            waited = True
        time.sleep(min(NET_STEP, left))


def step_eye(args, cfg, counters, log) -> dict:
    if args.no_eye:
        log("العين: معطّلة في هذه الجولة.")
        return {"skipped": True, "done": 0, "failed": 0, "output_tail": ""}
    n = remainder(cfg.get("eye_per_day"), counters["eye_done"], args.ignore_caps)
    if n <= 0:
        log(f"العين: {CAP_REACHED} ({counters['eye_done']} من {cfg.get('eye_per_day')}).")
        return {"skipped": True, "reason": CAP_REACHED, "done": 0, "failed": 0, "output_tail": ""}
    wait = S.num(cfg.get("eye_wait_network_seconds"))
    if not args.dry_run and wait > 0 and not wait_for_network(wait, log):
        log(f"العين: {NO_NETWORK} بعد انتظار {wait} ثانية. لم تُشغَّل، ولم يُحتسب شيء من حد اليوم.")
        return {"skipped": True, "reason": NO_NETWORK, "done": 0, "failed": 0, "output_tail": "",
                "error": f"{NO_NETWORK} بعد انتظار {wait} ثانية. لم تُشغَّل العين، ولم يُحتسب شيء من حد اليوم."}
    cmd = [sys.executable, str(EYE_SCRIPT), "--next", str(n), "--max-minutes", str(cfg.get("eye_max_minutes"))]
    if args.dry_run:
        cmd.append("--dry-run")
    env = dict(os.environ, BAIDAR_ROOT=str(S.root()), PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    log("العين: " + " ".join(["eye_gemini.py"] + cmd[2:]))
    try:
        proc = subprocess.run(cmd, cwd=str(S.root()), env=env, capture_output=True,
                              timeout=n * EYE_TIMEOUT_PER_VIDEO + 120)
        out = proc.stdout.decode("utf-8", errors="replace")
        err = proc.stderr.decode("utf-8", errors="replace")
        code = proc.returncode
    except subprocess.TimeoutExpired as exc:
        out = (exc.stdout or b"").decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else ""
        err = "انتهت مهلة العين."
        code = -1
    combined = (out + ("\n" + err if err.strip() else "")).strip()
    for line in combined.splitlines():
        log("العين: " + line)
    counts = parse_eye_summary(out)
    if not args.dry_run:
        counters["eye_done"] += max(0, counts["done"] + counts["failed"] - counts["uncounted"])
    result = {"allowed": n, **counts, "exit_code": code, "output_tail": "\n".join(combined.splitlines()[-15:])}
    if code != 0:
        result["error"] = eye_error(code, counts, combined)
    return result


def eye_error(code: int, counts: dict, output: str) -> str:
    """خطأ العين بكلام يفهمه صاحب المنظومة: كم فشل، ولماذا إن عُرف."""
    failed, total = counts.get("failed", 0), counts.get("done", 0) + counts.get("failed", 0)
    if code == -1:
        return "انتهت مهلة الجولة على العين قبل أن تكمل."
    if not failed:
        return f"العين خرجت برمز {code}"
    low = output.lower()
    if "توقفت العين:" in output:
        if "(402)" in output or "prepayment" in low:
            why = "رصيد جيميناي المدفوع مسبقًا نفد"
        elif "(429)" in output or "quota" in low:
            why = "بلغت باقة جيميناي حدها"
        elif "(401)" in output or "(403)" in output:
            why = "مفتاح جيميناي مرفوض"
        elif "تعذّر الاتصال" in output:
            why = "تعذّر الاتصال بجيميناي"
        else:
            why = "رفض جيميناي الطلب، والتفصيل في سجل الجولة"
        return f"توقفت العين عند أول رفض: {why}. لم يُجرَّب الباقي، ولم يُحتسب من حد اليوم."
    if "timed out" in low or "timeout" in low:
        why = "انتهت مهلة انتظار جيميناي"
    elif "429" in low or "quota" in low:
        why = "بلغت باقة جيميناي حدها"
    else:
        why = "رفض جيميناي أو تعذّر الاتصال، والتفصيل في سجل الجولة"
    return f"فشل {failed} من {total} فيديو: {why}. ويُعاد في جولة تالية."


# ---------------------------------------------------------------- الجولة

def run_round(args) -> dict:
    cfg = S.daily_config()
    state_path = S.root() / "state" / "daily.json"
    prev = S.read_json(state_path, {}) or {}
    counters = today_counters(prev)
    log = Log()
    started = S.now_iso()
    log(f"بدأت الجولة اليومية{' (تجربة بلا كتابة في الوارد)' if args.dry_run else ''} على {socket.gethostname()}.")
    errors: list[str] = []
    out = {"started": started, "finished": None, "host": socket.gethostname(), "dry_run": bool(args.dry_run),
           "history": None, "pages": None, "eye": None, "errors": errors}
    steps = (("history", "سجل التصفح", lambda: step_history(args, cfg, log)),
             ("pages", "قارئ الصفحات", lambda: step_pages(args, cfg, counters, log)),
             ("eye", "العين", lambda: step_eye(args, cfg, counters, log)))
    for key, label, fn in steps:
        try:
            out[key] = fn()
            if isinstance(out[key], dict) and out[key].get("error"):
                errors.append(f"{label}: {out[key]['error']}")
        except Exception as exc:
            msg = f"{label}: {exc.message if isinstance(exc, S.StoreError) else f'{type(exc).__name__}: {exc}'}"
            errors.append(msg)
            out[key] = {"error": msg}
            log(f"خطأ في {label}: {msg}")
            for line in traceback.format_exc().splitlines()[-6:]:
                log("  " + line)
    if not args.dry_run:
        counters["rounds"] += 1
    out["today"] = counters
    out["finished"] = S.now_iso()
    out_path = state_path.with_name("daily-dry.json") if args.dry_run else state_path
    try:
        S.write_json(out_path, out)
    except Exception as exc:
        errors.append(f"تعذّرت كتابة state/{out_path.name}: {exc}")
    log(f"انتهت الجولة. أخطاء: {len(errors)}. اليوم: صفحات {counters['pages_done']}، عين {counters['eye_done']}، جولات {counters['rounds']}.")
    log.flush()
    return out


AR_MONTHS = ("يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر",
             "ديسمبر")


def minutes_text(n: int) -> str:
    if n < 1:
        return "أقل من دقيقة"
    if n == 1:
        return "دقيقة"
    if n == 2:
        return "دقيقتان"
    if n <= 10:
        return f"{n} دقائق"
    return f"{n} دقيقة"


def span_text(started, finished) -> str:
    """«23 نوفمبر، من 15:54 إلى 16:11 (16 دقيقة)» بدل الطوابع الخام التي تضطرب في السطر العربي."""
    try:
        a, b = datetime.fromisoformat(str(started)), datetime.fromisoformat(str(finished))
    except (TypeError, ValueError):
        return f"{started} ← {finished}"
    mins = round(max(0.0, (b - a).total_seconds()) / 60)
    return f"{a.day} {AR_MONTHS[a.month - 1]}، من {a:%H:%M} إلى {b:%H:%M} ({minutes_text(mins)})"


def summary_lines(out: dict) -> list[str]:
    lines = [f"الجولة اليومية{' (تجربة)' if out['dry_run'] else ''}: {span_text(out['started'], out['finished'])}"]
    h = out.get("history") or {}
    if h.get("skipped"):
        lines.append("سجل التصفح: لم يُشغَّل.")
    elif "kept" in h:
        verb = "كانت ستُضاف" if out["dry_run"] else "أُضيفت"
        lines.append(f"سجل التصفح: {h['kept'] if out['dry_run'] else h['written']} مرشّحة {verb}، "
                     f"{sum(h['excluded'].values())} مستبعدة، من {len(h['sources'])} ملف سجل.")
    p = out.get("pages") or {}
    if p.get("reason") == CAP_REACHED:
        lines.append(f"قارئ الصفحات: {CAP_REACHED}.")
    elif p.get("skipped") is True:
        lines.append("قارئ الصفحات: لم يُشغَّل.")
    elif "read" in p:
        lines.append(f"قارئ الصفحات: {p['read']} قُرئت، {p['failed']} فشل"
                     + (f"، {p['dry']} كانت ستُقرأ" if out["dry_run"] else "") + ".")
    e = out.get("eye") or {}
    if e.get("reason") == CAP_REACHED:
        lines.append(f"العين: {CAP_REACHED}.")
    elif e.get("reason") == NO_NETWORK:
        lines.append(f"العين: {NO_NETWORK}، فلم تُشغَّل.")
    elif e.get("skipped"):
        lines.append("العين: لم تُشغَّل.")
    elif "done" in e:
        word = "كانت ستُكتب" if out["dry_run"] else "محضر"
        lines.append(f"العين: {e['done']} {word}، {e.get('skipped', 0)} تخطٍّ، {e['failed']} فشل.")
    t = out.get("today") or {}
    lines.append(f"حصيلة اليوم: صفحات {t.get('pages_done', 0)}، عين {t.get('eye_done', 0)}، جولات {t.get('rounds', 0)}.")
    if out["errors"]:
        lines.append("أخطاء:")
        lines += [f"  - {e}" for e in out["errors"]]
    else:
        lines.append("بلا أخطاء.")
    return lines


def main(argv=None) -> int:
    S.setup_console()
    parser = argparse.ArgumentParser(prog="daily.py", description="الجولة اليومية المحلية في البيدر")
    parser.add_argument("--root", help="جذر البيدر")
    parser.add_argument("--no-history", action="store_true", help="بلا جامع سجل التصفح")
    parser.add_argument("--no-pages", action="store_true", help="بلا قارئ الصفحات")
    parser.add_argument("--no-eye", action="store_true", help="بلا العين")
    parser.add_argument("--dry-run", action="store_true", help="تجربة: لا يُكتب في الوارد ولا تُحسب في حد اليوم")
    parser.add_argument("--ignore-caps", action="store_true", help="تجاهل حد اليوم واعمل حصة جولة كاملة (يدويًا فقط)")
    parser.add_argument("--json", action="store_true", help="مخرجات JSON")
    try:
        args = parser.parse_args(argv)
    except SystemExit as e:
        return 0 if e.code in (0, None) else 1
    if args.root:
        S.set_root(args.root)
    lock = S.FileLock(S.root() / "state" / "daily-lock.json", ROUND_STALE, 0)
    try:
        lock.acquire(wait=0)
    except S.StoreError as exc:
        msg = "جولة أخرى تعمل الآن" if exc.code == "locked" else exc.message
        if args.json:
            print(json.dumps({"ok": False, "code": exc.code, "error": msg}, ensure_ascii=False))
        else:
            print(f"{msg}. لم تبدأ هذه الجولة.", file=sys.stderr)
        return 1
    try:
        out = run_round(args)
    finally:
        lock.release()
    if args.json:
        print(json.dumps({"ok": True, **out}, ensure_ascii=False))
    else:
        print("\n".join(summary_lines(out)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
