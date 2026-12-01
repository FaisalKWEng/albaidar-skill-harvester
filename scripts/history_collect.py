"""جامع سجل التصفح في البيدر: يقرأ سجل المتصفحات على هذا الجهاز ويضيف ما يصلح مادةً «مرشّحةً» إلى الوارد.

أمثلة:
    python scripts/history_collect.py --dry-run
    python scripts/history_collect.py --days 3 --browser firefox,chrome
    python scripts/history_collect.py --json

الخصوصية:
  - يقرأ ملف السجل وحده (places.sqlite أو History) مع ملف -wal إن وُجد، من نسخة في مجلد مؤقت للنظام.
    لا يقرأ الكوكيز ولا كلمات المرور ولا المفضلة ولا بيانات النماذج.
  - ما يُستبعد بالمرشحات لا يُكتب في أي ملف ولا سجل ولا يُطبع: تُعدّ أسبابه فقط.
  - الإعدادات في config/browsing.json، وقيمها الافتراضية مبنية هنا عند غياب الملف أو المفتاح.
المرشّحة لا تُقرأ ولا تُحصد حتى تُعتمد.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import baidar_store as S  # noqa: E402

FIREFOX_EPOCH_US = 1_000_000
CHROME_EPOCH_OFFSET_S = 11_644_473_600  # الثواني بين 1601-01-01 و 1970-01-01

REASONS = ("scheme", "private_host", "denied_domain", "denied_label", "denied_host_part", "denied_url_part",
           "denied_query_key", "long_query", "no_title", "denied_title", "youtube_non_video", "social_non_post",
           "duplicate", "over_cap", "short_visit")
REASON_LABELS = {
    "scheme": "ليس http/https", "private_host": "عنوان محلي أو خاص", "denied_domain": "موقع ممنوع",
    "denied_label": "جزء ممنوع في اسم الموقع", "denied_host_part": "كلمة ممنوعة في اسم الموقع",
    "denied_url_part": "مسار ممنوع", "denied_query_key": "مفتاح استعلام حساس", "long_query": "ذيل الرابط طويل", "no_title": "بلا عنوان كافٍ",
    "denied_title": "عنوان ممنوع", "youtube_non_video": "صفحة يوتيوب ليست فيديو",
    "social_non_post": "صفحة تواصل ليست منشورًا", "duplicate": "موجودة من قبل",
    "over_cap": "فوق الحد اليومي", "short_visit": "زيارة أقصر من الحد",
}
BROWSER_LABELS = {"firefox": "فايرفوكس", "chrome": "كروم", "edge": "إيدج", "brave": "بريف", "chromium": "كروميوم"}

FIREFOX_SQL = (
    "SELECT p.url, p.title, COUNT(v.id), MAX(v.visit_date) FROM moz_historyvisits v "
    "JOIN moz_places p ON p.id = v.place_id "
    "WHERE v.visit_date > ? AND v.visit_type NOT IN (4,7,8) AND p.hidden = 0 GROUP BY p.id"
)
CHROMIUM_SQL = (
    "SELECT u.url, u.title, COUNT(v.id), MAX(v.visit_time), SUM(v.visit_duration) FROM visits v "
    "JOIN urls u ON u.id = v.url "
    "WHERE v.visit_time > ? AND (v.transition & 255) NOT IN (3,4,7) AND u.hidden = 0 GROUP BY u.id"
)


# ---------------------------------------------------------------- الوقت

def firefox_to_epoch(us) -> float:
    return float(us) / FIREFOX_EPOCH_US


def epoch_to_firefox(seconds: float) -> int:
    return int(seconds * FIREFOX_EPOCH_US)


def chrome_to_epoch(us) -> float:
    return float(us) / 1_000_000 - CHROME_EPOCH_OFFSET_S


def epoch_to_chrome(seconds: float) -> int:
    return int((seconds + CHROME_EPOCH_OFFSET_S) * 1_000_000)


# ---------------------------------------------------------------- الإعدادات

def flatten(value) -> list[str]:
    if isinstance(value, dict):
        out = []
        for v in value.values():
            out += flatten(v)
        return out
    if isinstance(value, (list, tuple)):
        return [str(v).strip().lower() for v in value if str(v).strip()]
    if isinstance(value, str) and value.strip():
        return [value.strip().lower()]
    return []


def load_config() -> dict:
    cfg = S.browsing_config()
    for key in ("deny_domains", "allow_domains", "deny_host_labels", "deny_host_parts", "deny_url_parts",
                "deny_query_keys", "js_only_hosts"):
        cfg[key] = flatten(cfg.get(key))
    cfg["deny_title_parts"] = [s.casefold() for s in flatten(cfg.get("deny_title_parts"))]
    for key in ("lookback_days_first_run", "max_candidates_per_run", "min_title_chars", "min_seconds_chromium",
                "max_query_chars"):
        cfg[key] = S.num(cfg.get(key), S.BROWSING_DEFAULTS[key])
    return cfg


# ---------------------------------------------------------------- المرشّح

def strip_youtube_title(title: str) -> str:
    title = re.sub(r"^\(\d+\)\s*", "", title.strip())
    return re.sub(r"\s*-\s*YouTube\s*$", "", title).strip()


def judge(url: str, title, cfg: dict) -> tuple[bool, str | None, dict | None]:
    """يحكم على رابط وعنوانه. يعيد (يُبقى؟، سبب الاستبعاد، بيانات المرشّحة)."""
    try:
        parts = urlsplit(url or "")
        scheme = parts.scheme.lower()
        host = (parts.hostname or "").lower().rstrip(".")
    except ValueError:
        return False, "scheme", None
    # 1. المخطط
    if scheme not in ("http", "https"):
        return False, "scheme", None
    # 2. العناوين الخاصة
    if S.is_private_host(host):
        return False, "private_host", None
    # 3-4. الممنوع بالموقع، والمسموح يتقدم عليه وحده
    allowed = any(S.host_matches(host, d) for d in cfg["allow_domains"])
    if not allowed and any(S.host_matches(host, d) for d in cfg["deny_domains"]):
        return False, "denied_domain", None
    # 5. أجزاء الاسم عدا الأخير
    labels = host.split(".")[:-1]
    if any(lbl in cfg["deny_host_labels"] for lbl in labels):
        return False, "denied_label", None
    # 6. كلمات في الاسم
    if any(part and part in host for part in cfg["deny_host_parts"]):
        return False, "denied_host_part", None
    # 7. أجزاء المسار
    path_q = (parts.path or "").lower() + (("?" + parts.query.lower()) if parts.query else "")
    if any(part and part in path_q for part in cfg["deny_url_parts"]):
        return False, "denied_url_part", None
    # 8. ذيل الرابط الطويل، ثم مفاتيح الاستعلام الحساسة
    if len(parts.query) > cfg["max_query_chars"]:
        return False, "long_query", None
    try:
        keys = {k.lower() for k, _ in parse_qsl(parts.query, keep_blank_values=True)}
    except ValueError:
        keys = set()
    if keys & set(cfg["deny_query_keys"]):
        return False, "denied_query_key", None
    # 9. العنوان
    clean_title = " ".join(str(title or "").split())
    if len(clean_title) < cfg["min_title_chars"]:
        return False, "no_title", None
    folded = clean_title.casefold()
    if any(part and part in folded for part in cfg["deny_title_parts"]):
        return False, "denied_title", None
    # 10. يوتيوب
    if host in S.YOUTUBE_HOSTS:
        yt = S.youtube_info(url)
        if not yt:
            return False, "youtube_non_video", None
        return True, None, {"kind": "youtube", "id": f"yt-{yt['video_id']}",
                            "ref": S.youtube_ref(yt["video_id"], yt["format"]), "video_id": yt["video_id"],
                            "format": yt["format"], "title": strip_youtube_title(clean_title) or clean_title,
                            "site": "youtube.com"}
    # 11. مواقع لا تُقرأ إلا بمتصفح
    if any(S.host_matches(host, h) for h in cfg["js_only_hosts"]):
        post = S.post_ref(url)
        if post:
            return True, None, {"kind": "post", "id": S.url_id(post), "ref": post, "title": clean_title, "site": "x.com"}
        return False, "social_non_post", None
    # 12. التطبيع: كل مفاتيح الاستعلام عدا مفاتيح التتبع، كما في الإضافة اليدوية
    ref = S.normalize_url(url)
    iid = S.url_id(url)
    return True, None, {"kind": "web", "id": iid, "ref": ref, "title": clean_title, "site": S.site_of(ref)}


# ---------------------------------------------------------------- المتصفحات

def _glob(pattern: str) -> list[Path]:
    return [Path(p) for p in sorted(glob.glob(pattern)) if Path(p).is_file()]


def discover(browsers: list[str], cfg: dict) -> list[dict]:
    """يعيد [{browser, kind, name, path}] لما يوجد فعلًا. لا يقرأ أي ملف غير ملف السجل."""
    home = Path.home()
    appdata = os.environ.get("APPDATA")
    local = os.environ.get("LOCALAPPDATA")
    found: list[dict] = []

    def add(browser, kind, path: Path, name: str):
        key = os.path.normcase(str(path))
        if any(os.path.normcase(str(f["path"])) == key for f in found):
            return
        found.append({"browser": browser, "kind": kind, "name": name, "path": path})

    if "firefox" in browsers:
        roots = []
        if appdata:
            roots.append(Path(appdata) / "Mozilla" / "Firefox" / "Profiles")
        if local:
            for pkg in sorted(glob.glob(str(Path(local) / "Packages" / "Mozilla.Firefox_*"))):
                roots.append(Path(pkg) / "LocalCache" / "Roaming" / "Mozilla" / "Firefox" / "Profiles")
        roots.append(home / ".mozilla" / "firefox")
        roots.append(home / "snap" / "firefox" / "common" / ".mozilla" / "firefox")
        roots.append(home / "Library" / "Application Support" / "Firefox" / "Profiles")
        for r in roots:
            for db in _glob(str(r / "*" / "places.sqlite")):
                add("firefox", "firefox", db, db.parent.name)

    chromium_dirs = {
        "chrome": [(Path(local) / "Google" / "Chrome" / "User Data") if local else None,
                   home / ".config" / "google-chrome",
                   home / "Library" / "Application Support" / "Google" / "Chrome"],
        "edge": [(Path(local) / "Microsoft" / "Edge" / "User Data") if local else None,
                 home / ".config" / "microsoft-edge",
                 home / "Library" / "Application Support" / "Microsoft Edge"],
        "brave": [(Path(local) / "BraveSoftware" / "Brave-Browser" / "User Data") if local else None,
                  home / ".config" / "BraveSoftware" / "Brave-Browser",
                  home / "Library" / "Application Support" / "BraveSoftware" / "Brave-Browser"],
    }
    for browser, dirs in chromium_dirs.items():
        if browser not in browsers:
            continue
        for d in dirs:
            if d is None or not d.is_dir():
                continue
            for db in _glob(str(d / "Default" / "History")) + _glob(str(d / "Profile *" / "History")):
                add(browser, "chromium", db, db.parent.name)

    extras = cfg.get("extra_profiles") or []
    if isinstance(extras, list):
        for ex in extras:
            if not isinstance(ex, dict) or not ex.get("path"):
                continue
            kind = ex.get("kind") if ex.get("kind") in ("firefox", "chromium") else None
            if not kind:
                continue
            browser = ex.get("browser") or ("firefox" if kind == "firefox" else "chromium")
            p = Path(str(ex["path"])).expanduser()
            if p.is_file():
                add(browser, kind, p, str(ex.get("name") or p.parent.name))
    return found


def read_profile(profile: dict, since_epoch: float, cfg: dict) -> list[dict]:
    """ينسخ ملف السجل (و -wal) إلى مجلد مؤقت للنظام ويقرؤه. يرفع OSError/sqlite3.Error عند الفشل."""
    tmp = tempfile.mkdtemp(prefix="baidar-history-")
    try:
        src = Path(profile["path"])
        copy = Path(tmp) / "history.sqlite"
        shutil.copyfile(src, copy)
        wal = src.with_name(src.name + "-wal")
        if wal.is_file():
            try:
                shutil.copyfile(wal, Path(tmp) / "history.sqlite-wal")
            except OSError:
                pass
        con = sqlite3.connect(str(copy), timeout=5)
        try:
            if profile["kind"] == "firefox":
                rows = con.execute(FIREFOX_SQL, (epoch_to_firefox(since_epoch),)).fetchall()
                out = [{"url": r[0], "title": r[1], "visits": int(r[2] or 0), "last": firefox_to_epoch(r[3] or 0),
                        "duration": None} for r in rows]
            else:
                rows = con.execute(CHROMIUM_SQL, (epoch_to_chrome(since_epoch),)).fetchall()
                out = [{"url": r[0], "title": r[1], "visits": int(r[2] or 0), "last": chrome_to_epoch(r[3] or 0),
                        "duration": (float(r[4]) / 1_000_000) if r[4] else None} for r in rows]
        finally:
            con.close()
        return out
    finally:
        shutil.rmtree(tmp, ignore_errors=True)  # مجلد مؤقت للنظام خارج البيدر


# ---------------------------------------------------------------- الجمع

def _source_key(profile: dict) -> str:
    return f"{profile['browser']}:{profile['name']}"


def collect(days=None, dry_run: bool = False, browsers=None) -> dict:
    """يجمع المرشّحات. لا يعيد ولا يطبع أي رابط مستبعد: أعداد فقط."""
    cfg = load_config()
    wanted = [b.strip().lower() for b in (browsers or cfg.get("browsers") or []) if str(b).strip()]
    if browsers is None:
        wanted = list(dict.fromkeys(wanted + ["chromium"]))
    profiles = discover(wanted, cfg)
    state_path = S.root() / "state" / "browsing.json"
    state = S.read_json(state_path, {}) or {}
    src_state = state.get("sources") if isinstance(state.get("sources"), dict) else {}
    now = time.time()

    existing_ids = {it["id"] for it in S.load_items()}
    sources_out = []
    excluded: dict = {}
    warnings: list[str] = []
    pool: dict = {}  # id -> مرشّحة
    new_state = dict(src_state)

    for prof in profiles:
        key = _source_key(prof)
        label = BROWSER_LABELS.get(prof["browser"], prof["browser"])
        if days is not None:
            since = now - float(days) * 86400
        else:
            last = (src_state.get(key) or {}).get("last_visit")
            since = float(last) if isinstance(last, (int, float)) else now - cfg["lookback_days_first_run"] * 86400
        info = {"source": key, "browser": prof["browser"], "found": 0, "kept": 0, "excluded": {}}
        try:
            rows = read_profile(prof, since, cfg)
        except Exception as exc:
            warnings.append(f"تعذّرت قراءة سجل {label} ({prof['name']}): {type(exc).__name__}. قد يكون المتصفح مفتوحًا؛ تخطّيته.")
            info["error"] = type(exc).__name__
            sources_out.append(info)
            continue
        info["found"] = len(rows)
        max_seen = since
        for row in rows:
            if row["last"] > max_seen:
                max_seen = row["last"]
            ok, reason, cand = judge(row["url"], row["title"], cfg)
            if ok and prof["kind"] == "chromium" and row["duration"] and row["duration"] < cfg["min_seconds_chromium"]:
                ok, reason, cand = False, "short_visit", None
            if ok and cand["id"] in existing_ids:
                ok, reason = False, "duplicate"
            if not ok:
                info["excluded"][reason] = info["excluded"].get(reason, 0) + 1
                continue
            prev = pool.get(cand["id"])
            if prev:
                prev["visits"] += row["visits"]
                prev["_last"] = max(prev["_last"], row["last"])
                info["excluded"]["duplicate"] = info["excluded"].get("duplicate", 0) + 1
                continue
            cand["visits"] = row["visits"]
            cand["_last"] = row["last"]
            cand["browser"] = prof["browser"]
            cand["_source"] = key
            pool[cand["id"]] = cand
        new_state[key] = {"last_visit": max_seen, "checked_at": S.now_iso()}
        sources_out.append(info)

    ranked = sorted(pool.values(), key=lambda c: (c["visits"], c["_last"]), reverse=True)
    cap = max(0, cfg["max_candidates_per_run"])
    kept, over = ranked[:cap], ranked[cap:]
    by_source = {s["source"]: s for s in sources_out}
    for c in over:
        ex = by_source[c["_source"]]["excluded"]
        ex["over_cap"] = ex.get("over_cap", 0) + 1
    for c in kept:
        by_source[c["_source"]]["kept"] += 1
    for s in sources_out:
        for r, n in s["excluded"].items():
            excluded[r] = excluded.get(r, 0) + n

    written_file = None
    written = 0
    if not dry_run:
        items = []
        for c in kept:
            item = {"id": c["id"], "kind": c["kind"], "ref": c["ref"]}
            if c["kind"] == "youtube":
                item["video_id"] = c["video_id"]
                item["format"] = c["format"]
            item.update({"title": c["title"], "site": c["site"], "visits": c["visits"],
                         "last_visit": S.iso_from_epoch(c["_last"]), "browser": c["browser"], "cat": None,
                         "origin": "سجل التصفح", "via": "browsing", "added": S.today(), "status": "candidate",
                         "status_at": S.now_iso(), "status_by": "system"})
            items.append(item)
        if items:
            target = S.target_file("browsing")
            results = S.add_items(items, target)
            written = sum(1 for _, created in results if created)
            written_file = S.rel(target)
        S.write_json(state_path, {"sources": new_state, "last_run": S.now_iso()})

    return {"ok": True, "dry_run": dry_run, "sources": sources_out, "kept": len(kept), "written": written,
            "excluded": excluded, "written_file": written_file, "warnings": warnings}


def summary_lines(res: dict) -> list[str]:
    lines = []
    if not res["sources"]:
        lines.append("لم أجد سجل متصفح على هذا الجهاز.")
    for s in res["sources"]:
        label = BROWSER_LABELS.get(s["browser"], s["browser"])
        if s.get("error"):
            lines.append(f"{label} ({s['source']}): تعذّرت القراءة.")
            continue
        ex = "، ".join(f"{REASON_LABELS.get(r, r)} {n}" for r, n in sorted(s["excluded"].items(), key=lambda x: -x[1]))
        lines.append(f"{label} ({s['source']}): وُجد {s['found']}، أُبقي {s['kept']}، استُبعد {sum(s['excluded'].values())}"
                     + (f" ({ex})" if ex else ""))
    total_ex = sum(res["excluded"].values())
    if res["dry_run"]:
        lines.append(f"الخلاصة (تجربة بلا كتابة): {res['kept']} مرشّحة كانت ستُضاف، {total_ex} مستبعدة.")
    else:
        where = f" في {res['written_file']}" if res["written_file"] else ""
        lines.append(f"الخلاصة: أُضيفت {res['written']} مرشّحة{where}، {total_ex} مستبعدة.")
    return lines


def main(argv=None) -> int:
    S.setup_console()
    parser = argparse.ArgumentParser(prog="history_collect.py", description="جامع سجل التصفح في البيدر")
    parser.add_argument("--root", help="جذر البيدر")
    parser.add_argument("--days", type=float, default=None, help="انظر هذا العدد من الأيام إلى الوراء بدل آخر قراءة")
    parser.add_argument("--dry-run", action="store_true", help="اعرض الأعداد دون كتابة شيء")
    parser.add_argument("--browser", default=None, help="متصفحات بعينها: firefox,chrome,edge,brave")
    parser.add_argument("--json", action="store_true", help="مخرجات JSON")
    try:
        args = parser.parse_args(argv)
    except SystemExit as e:
        return 0 if e.code in (0, None) else 1
    if args.root:
        S.set_root(args.root)
    browsers = [b for b in args.browser.split(",")] if args.browser else None
    try:
        res = collect(days=args.days, dry_run=args.dry_run, browsers=browsers)
    except S.StoreError as exc:
        if args.json:
            print(json.dumps({"ok": False, "code": exc.code, "error": exc.message}, ensure_ascii=False))
        else:
            print(f"خطأ: {exc.message}", file=sys.stderr)
        return 1
    for w in res["warnings"]:
        print(f"تنبيه: {w}", file=sys.stderr)
    if args.json:
        print(json.dumps(res, ensure_ascii=False))
    else:
        print("\n".join(summary_lines(res)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
