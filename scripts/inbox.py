"""باب البيدر الواحد: إضافة المواد وعرضها والتحكم فيها والتعليق عليها.

كل واجهة (الصفحة المحلية، الهاتف، جلسات كلود) تمر من هنا، والكتابة كلها عبر baidar_store.

أمثلة:
    python scripts/inbox.py add https://example.com/article --note "للمقاطع" --cat ai --first --to clips
    python scripts/inbox.py add "C:\\Users\\you\\Downloads\\shot.png" --via hub
    python scripts/inbox.py add "نص فكرة قصيرة" --as text
    python scripts/inbox.py add https://x.com/someone/status/1234567890 --pick x
    python scripts/inbox.py list --pick x --pick-type none
    python scripts/inbox.py set f-abcdef1234 --pick-type reply --by baidar
    python scripts/inbox.py add Vid00000001 --as youtube
    python scripts/inbox.py add https://www.youtube.com/watch?v=XXXXXXXXXXX --candidate --via youtube-history --title "..."
    python scripts/inbox.py list --status candidate,pending --limit 20
    python scripts/inbox.py show yt-Vid00000001
    python scripts/inbox.py comment yt-Vid00000001 "ركّز على الافتتاح"
    python scripts/inbox.py set w-1234567890 --status deferred --note "بعد أسبوع"
    python scripts/inbox.py approve|defer|cancel|restore <id>...
    python scripts/inbox.py stats
    echo {"op":"meta"} | python scripts/inbox.py api

وضع api: طلب JSON واحد على الدخل، ورد JSON واحد على الخرج، ولا شيء غيره على الخرج.
الإضافة من شخص اعتماد: المادة الجديدة «معتمدة تنتظر» (pending). مع --candidate تُضاف «مرشّحة» من البيدر.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import contextlib
import io
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import baidar_store as S  # noqa: E402

StoreError = S.StoreError

META_FIELDS = ("title", "channel", "channel_url", "duration", "watched", "site", "title_shown")
FETCH_TIMEOUT = 8
FETCH_MAX_BYTES = 200 * 1024
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:128.0) Gecko/20100101 Firefox/128.0"

FIELD_LABELS = {
    "id": "المعرّف", "kind": "النوع", "ref": "المرجع", "title": "العنوان", "title_shown": "العنوان الظاهر",
    "video_id": "معرّف الفيديو", "format": "القالب", "duration": "المدة", "channel": "القناة",
    "channel_url": "رابط القناة", "watched": "تاريخ المشاهدة", "site": "الموقع", "text": "النص",
    "cat": "الفئة", "origin": "المصدر", "via": "طريق الوصول", "added": "تاريخ الإضافة", "status": "الحالة",
    "status_at": "وقت الحالة", "status_by": "قرّرها", "note": "السبب", "priority": "الأولوية",
    "rank": "ترتيب البيدر", "hints": "موجّهة إلى", "visits": "الزيارات", "last_visit": "آخر زيارة",
    "browser": "المتصفح", "report": "التقرير", "harvested_at": "تاريخ الحصاد",
    "pick": "الصندوق", "pick_type": "نوع المختارة",
}


# ---------------------------------------------------------------- أدوات

def label_status(s):
    return S.STATUS_LABELS.get(s, s or "—")


def label_kind(k):
    return S.KIND_LABELS.get(k, k or "—")


def label_cat(c):
    return S.CAT_LABELS.get(c) if c else None


def as_list(value) -> list[str] | None:
    if value is None:
        return None
    if isinstance(value, str):
        parts = [p.strip() for p in value.split(",")]
    elif isinstance(value, (list, tuple)):
        parts = [str(p).strip() for p in value]
    else:
        raise StoreError("bad_request", "قيمة القائمة غير صالحة.")
    return [p for p in parts if p]


def check_cat(cat):
    if cat in (None, ""):
        return None
    if cat == "none":
        return "none"
    if cat not in S.CATS:
        raise StoreError("bad_request", f"فئة غير معروفة «{cat}». المسموح: {', '.join(S.CATS)}.")
    return cat


def check_pick(pick):
    """None (بلا تغيير)، أو "none" (إخراج من الصناديق)، أو صندوق معروف."""
    if pick in (None, ""):
        return None
    pick = str(pick).strip()
    if pick == "none":
        return "none"
    if pick not in S.PICKS:
        raise StoreError("bad_request", f"صندوق غير معروف «{pick}». المسموح: {', '.join(S.PICKS)}.")
    return pick


def check_pick_type(pt):
    """None (بلا تغيير)، أو "none" (غير مصنّفة)، أو tweet أو reply."""
    if pt in (None, ""):
        return None
    pt = str(pt).strip()
    if pt == "none":
        return "none"
    if pt not in S.PICK_TYPES:
        raise StoreError("bad_request", f"نوع مختارة غير معروف «{pt}». المسموح: {', '.join(S.PICK_TYPES)}.")
    return pt


def pick_defaults(pick, cat, hints):
    """ما يُفترض لمادة الصندوق إن لم يذكره صاحب المنظومة: فئتها وفرعها."""
    d = S.PICK_DEFAULTS.get(pick or "", {})
    if not cat and d.get("cat") in S.CATS:
        cat = d["cat"]
    if hints is None and d.get("to"):
        known = S.programs()
        hints = [p for p in d["to"] if p in known] or None
    return cat, hints


def check_to(to) -> list[str] | None:
    """يعيد None (بلا تغيير)، أو [] (مسح)، أو قائمة فروع صالحة."""
    if to is None:
        return None
    values = as_list(to)
    if values == ["none"] or values == []:
        return []
    valid = S.programs()
    bad = [v for v in values if v not in valid]
    if bad:
        raise StoreError("bad_request", f"فرع غير معروف: {', '.join(bad)}. الفروع المعروفة: {', '.join(valid) or '(لا شيء)'}.")
    out = []
    for v in values:
        if v not in out:
            out.append(v)
    return out


def check_via(via):
    via = via or "manual"
    if via not in S.VIAS:
        raise StoreError("bad_request", f"طريق وصول غير معروف «{via}». المسموح: {', '.join(S.VIAS)}.")
    return via


def check_by(by, allow_system=False):
    by = by or "owner"
    allowed = S.BYS if allow_system else ("owner", "baidar")
    if by not in allowed:
        raise StoreError("bad_request", f"«{by}» غير مسموح. المسموح: {', '.join(allowed)}.")
    return by


def check_status(status):
    if status is None:
        return None
    if status not in S.STATUSES:
        raise StoreError("bad_request", f"حالة غير معروفة «{status}». المسموح: {', '.join(S.STATUSES)}.")
    return status


def display_title(it: dict) -> str:
    t = it.get("title")
    if t:
        return str(t)
    if it.get("kind") == "text" and it.get("text"):
        return str(it["text"]).splitlines()[0][:80]
    return it.get("ref") or "(بلا عنوان)"


# ---------------------------------------------------------------- جلب البيانات (اختياري، بمهلة، يفشل بهدوء)

def _private_blocked(url: str) -> bool:
    if os.environ.get("BAIDAR_ALLOW_PRIVATE") == "1":
        return False
    return S.is_private_host(urllib.parse.urlsplit(url).hostname or "")


def fetch_meta(partial: dict) -> dict:
    out: dict = {}
    try:
        if partial.get("kind") == "youtube":
            url = "https://www.youtube.com/oembed?format=json&url=" + urllib.parse.quote(partial["ref"], safe="")
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT) as resp:
                meta = json.loads(resp.read(FETCH_MAX_BYTES).decode("utf-8", errors="replace"))
            if meta.get("title"):
                out["title"] = str(meta["title"]).strip()
            if meta.get("author_name"):
                out["channel"] = str(meta["author_name"]).strip()
            if meta.get("author_url"):
                out["channel_url"] = str(meta["author_url"]).strip()
        elif partial.get("kind") == "web":
            url = partial["ref"]
            if _private_blocked(url):
                return out
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "ar,en;q=0.8"})
            with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT) as resp:
                ctype = resp.headers.get("Content-Type", "")
                if "html" not in ctype.lower() and ctype:
                    return out
                data = resp.read(FETCH_MAX_BYTES)
                charset = resp.headers.get_content_charset() or "utf-8"
            try:
                text = data.decode(charset, errors="replace")
            except LookupError:
                text = data.decode("utf-8", errors="replace")
            m = re.search(r"<title[^>]*>(.*?)</title>", text, re.IGNORECASE | re.DOTALL)
            if m:
                import html as _html
                title = " ".join(_html.unescape(m.group(1)).split())
                if title:
                    out["title"] = title[:300]
    except Exception as exc:  # يفشل بهدوء: العنوان يبقى فارغًا
        S.warn(f"تنبيه: تعذّر جلب بيانات المادة ({type(exc).__name__}).")
    return out


# ---------------------------------------------------------------- الإضافة

def _clean_meta(meta) -> dict:
    out = {}
    if isinstance(meta, dict):
        for k in META_FIELDS:
            v = meta.get(k)
            if isinstance(v, str):
                v = v.strip()
                if v:
                    out[k] = v
            elif isinstance(v, (int, float)) and not isinstance(v, bool) and k == "duration":
                out[k] = str(v)
    return out


def _prepare(value, as_text=False, data: bytes | None = None, name: str | None = None,
             as_youtube=False) -> tuple[dict, bytes | None, str | None]:
    """يعيد (العنصر الجزئي مع id، بايتات الملف إن وُجدت، اسم الملف).
    يرفض ملفات المفاتيح والجلسات (بالاسم، وبأجزاء المسار للملفات المأخوذة من القرص)."""
    if data is not None:
        if S.sensitive_name(name or ""):
            raise StoreError("bad_request", S.SENSITIVE_MSG)
        name = S.sanitize_name(name or "ملف")
        kind = "image" if Path(name).suffix.lower() in S.IMAGE_EXTS else "file"
        return {"kind": kind, "id": "f-" + S.sha10(data)}, data, name
    partial = S.classify(value, as_text=as_text, as_youtube=as_youtube)
    if "_src" in partial:
        src = Path(partial.pop("_src"))
        if S.sensitive_path(src) or S.sensitive_path(value):
            raise StoreError("bad_request", S.SENSITIVE_MSG)
        try:
            size = src.stat().st_size
        except OSError as exc:
            raise StoreError("io", f"تعذّرت قراءة الملف: {exc}")
        if size > S.MAX_FILE_BYTES:
            raise StoreError("too_large", f"الملف أكبر من {S.MAX_FILE_BYTES // (1024 * 1024)} ميغابايت.")
        try:
            blob = src.read_bytes()
        except OSError as exc:
            raise StoreError("io", f"تعذّرت قراءة الملف: {exc}")
        partial["id"] = "f-" + S.sha10(blob)
        return partial, blob, src.name
    if partial["kind"] == "text":
        partial["id"] = "t-" + S.sha10(partial["text"].encode("utf-8"))
        return partial, None, None
    partial["id"] = S.item_id(partial)
    return partial, None, None


def add_one(value=None, *, via="manual", note=None, cat=None, first=False, to=None, as_text=False,
            as_youtube=False, fetch=False, origin=None, candidate=False, meta=None, data=None, name=None,
            pick=None) -> dict:
    """يضيف قيمة واحدة. يعيد {id, created, status, kind, title, message}. يرفع StoreError عند الخطأ.
    pick: صندوق مختارات (x)؛ المادة فيه تُوجَّه افتراضًا إلى فرعه وفئته ما لم يُذكرا."""
    via = check_via(via)
    cat = check_cat(cat)
    hints = check_to(to)
    pick = check_pick(pick)
    meta = _clean_meta(meta)
    partial, blob, fname = _prepare(value, as_text=as_text, data=data, name=name, as_youtube=as_youtube)
    iid = partial["id"]
    by = "baidar" if candidate else "owner"

    existing = S.find(iid)
    fetched = {}
    if existing is None and fetch and not meta.get("title"):
        fetched = fetch_meta(partial)

    with S.lock():
        existing = S.find(iid)
        if existing is not None:
            status = existing.get("status")
            if candidate:
                return {"id": iid, "created": False, "status": status, "kind": existing.get("kind"),
                        "title": display_title(existing),
                        "message": f"موجودة من قبل ({label_status(status)})"}
            changes: dict = {}
            promoted = status in S.PROMOTABLE
            if promoted:
                changes["status"] = "pending"
            if first:
                changes["priority"] = 1
            if cat:
                changes["cat"] = None if cat == "none" else cat
            if hints is not None:
                changes["hints"] = hints
            if pick:
                changes["pick"] = None if pick == "none" else pick
                if pick != "none":
                    d_cat, d_hints = pick_defaults(pick, None if existing.get("cat") else cat,
                                                   None if existing.get("hints") else hints)
                    if d_cat and not existing.get("cat") and "cat" not in changes:
                        changes["cat"] = d_cat
                    if d_hints and not existing.get("hints") and "hints" not in changes:
                        changes["hints"] = d_hints
            for k, v in meta.items():
                if not existing.get(k):
                    changes[k] = v
            if changes:
                existing = S.update_item(iid, changes, by="owner")
            if note:
                S.add_comment(iid, note, by="owner", via=via)
            status = existing.get("status")
            msg = f"موجودة من قبل ({label_status(status)})"
            if promoted:
                msg += "، واعتُمدت الآن"
            return {"id": iid, "created": False, "status": status, "kind": existing.get("kind"),
                    "title": display_title(existing), "message": msg}

        if pick and pick != "none":
            cat, hints = pick_defaults(pick, None if cat == "none" else cat, hints)
        kind = partial["kind"]
        item: dict = {"id": iid, "kind": kind}
        if blob is not None:
            item["ref"] = S.store_bytes(blob, fname or "ملف")
            item["title"] = meta.get("title") or fname
        elif kind == "text":
            text = partial["text"]
            if len(text) > S.MAX_INLINE_TEXT:
                item["ref"] = S.store_bytes(text.encode("utf-8"), f"نص-{iid}.txt")
            else:
                item["ref"] = ""
                item["text"] = text
            item["title"] = meta.get("title") or text.splitlines()[0].strip()[:80]
        else:
            item["ref"] = partial["ref"]
            if kind == "youtube":
                item["video_id"] = partial["video_id"]
                item["format"] = partial["format"]
            item["title"] = meta.get("title") or fetched.get("title")
            if kind in ("web", "post"):
                item["site"] = meta.get("site") or partial.get("site")
        for k in ("title_shown", "duration", "channel", "channel_url", "watched"):
            v = meta.get(k) or fetched.get(k)
            if v:
                item[k] = v
        if kind not in ("web", "post") and meta.get("site"):
            item["site"] = meta["site"]
        item["cat"] = None if cat in (None, "none") else cat
        item["origin"] = origin or S.VIA_LABELS.get(via, via)
        item["via"] = via
        item["added"] = S.today()
        item["status"] = "candidate" if candidate else "pending"
        item["status_at"] = S.now_iso()
        item["status_by"] = by
        if first:
            item["priority"] = 1
        if hints:
            item["hints"] = hints
        if pick and pick != "none":
            item["pick"] = pick
        stored, created = S.add_item(item)
        if note:
            S.add_comment(iid, note, by=by, via=via)
    status = stored.get("status")
    return {"id": iid, "created": created, "status": status, "kind": stored.get("kind"),
            "title": display_title(stored),
            "message": ("أُضيفت" if created else "موجودة من قبل") + f" ({label_status(status)})"}


def add_many(entries: list[dict], *, via, fetch, candidate, origin=None) -> list[dict]:
    """كل مدخل: {value, note, cat, first, to, as, candidate, title...}. خطأ مدخل لا يوقف البقية."""
    results = []
    for e in entries:
        if not isinstance(e, dict):
            e = {"value": e}
        try:
            r = add_one(e.get("value"), via=via, note=e.get("note"), cat=e.get("cat"), first=bool(e.get("first")),
                        pick=e.get("pick"),
                        to=e.get("to"), as_text=(e.get("as") == "text"), as_youtube=(e.get("as") == "youtube"), fetch=fetch,
                        origin=e.get("origin") or origin,
                        candidate=bool(e.get("candidate", candidate)), meta=e)
        except StoreError as exc:
            if exc.code == "locked":
                raise
            r = {"value": e.get("value"), "created": False, "error": exc.message, "code": exc.code}
        results.append(r)
    return results


# ---------------------------------------------------------------- العرض

def comment_map() -> dict:
    out: dict = {}
    for c in S.comments():
        out.setdefault(c.get("id"), []).append(c)
    return out


def enrich(it: dict, cmap: dict) -> dict:
    pub = S.public(it)
    cs = cmap.get(pub["id"], [])
    pub["status_label"] = label_status(pub.get("status"))
    pub["kind_label"] = label_kind(pub.get("kind"))
    pub["cat_label"] = label_cat(pub.get("cat"))
    pub["pick_label"] = S.PICK_LABELS.get(pub.get("pick")) if pub.get("pick") else None
    pub["pick_type_label"] = S.PICK_TYPE_LABELS.get(pub.get("pick_type")) if pub.get("pick_type") else None
    pub["report"] = S.report_of(it)
    pub["comments_count"] = len(cs)
    pub["last_comment"] = cs[-1] if cs else None
    return pub


def sort_items(items: list[dict]) -> list[dict]:
    """الأولوية ثم ترتيب البيدر تنازليًا، ثم الأحدث إضافة، ثم ترتيب الملف والسطر."""
    out = list(items)
    out.sort(key=lambda it: str(it.get("added") or ""), reverse=True)
    out.sort(key=lambda it: (S.num(it.get("priority")), S.num(it.get("rank"))), reverse=True)
    return out


def list_items(status=None, via=None, kind=None, cat=None, q=None, since=None, all_=False,
               limit=None, offset=0, pick=None, pick_type=None) -> tuple[int, list[dict]]:
    statuses = as_list(status)
    pick = check_pick(pick)
    ptypes = as_list(pick_type)
    for pt in ptypes or []:
        check_pick_type(pt)
    for s in statuses or []:
        check_status(s)
    vias, kinds, cats = as_list(via), as_list(kind), as_list(cat)
    items = S.load_items()
    cmap = comment_map()
    out = []
    ql = (q or "").strip().casefold()
    for it in items:
        st = it.get("status")
        if statuses:
            if st not in statuses:
                continue
        elif not all_ and st in S.HIDDEN_BY_DEFAULT:
            continue
        if vias and (it.get("via") or "") not in vias:
            continue
        if kinds and it.get("kind") not in kinds:
            continue
        if cats and (it.get("cat") or "") not in cats:
            continue
        if pick == "none" and it.get("pick"):
            continue
        if pick and pick != "none" and it.get("pick") != pick:
            continue
        if ptypes and (it.get("pick_type") or "none") not in ptypes:
            continue
        if since and str(it.get("added") or "") < since:
            continue
        if ql:
            hay = " ".join(str(it.get(k) or "") for k in ("id", "title", "title_shown", "ref", "channel", "site", "text", "origin"))
            hay += " " + " ".join(str(c.get("text") or "") for c in cmap.get(it["id"], []))
            if ql not in hay.casefold():
                continue
        out.append(it)
    out = sort_items(out)
    total = len(out)
    offset = max(0, S.num(offset))
    if limit is not None:
        out = out[offset: offset + max(0, S.num(limit))]
    else:
        out = out[offset:]
    return total, [enrich(it, cmap) for it in out]


def show_item(key: str) -> tuple[dict, list[dict]]:
    it = S.find(key)
    if it is None:
        raise StoreError("not_found", f"لا توجد مادة بالمعرّف أو الرابط «{key}».")
    cmap = comment_map()
    return enrich(it, cmap), cmap.get(it["id"], [])


def stats() -> dict:
    items = S.load_items()
    cmap = comment_map()
    by_status: dict = {}
    by_via: dict = {}
    by_kind: dict = {}
    waiting = ready = waiting_reader = 0
    picks: dict = {}
    for it in items:
        if it.get("pick") and it.get("status") not in ("cancelled",):
            box = picks.setdefault(it["pick"], {"tweet": 0, "reply": 0, "none": 0})
            box[it.get("pick_type") if it.get("pick_type") in S.PICK_TYPES else "none"] += 1
        if it.get("status") == "pending":
            if it.get("kind") in ("file", "image", "text") or S.report_of(it):
                ready += 1
            elif it.get("kind") in ("youtube", "web", "post"):
                waiting_reader += 1
        by_status[it.get("status") or "none"] = by_status.get(it.get("status") or "none", 0) + 1
        by_via[it.get("via") or "none"] = by_via.get(it.get("via") or "none", 0) + 1
        by_kind[it.get("kind") or "none"] = by_kind.get(it.get("kind") or "none", 0) + 1
        cs = cmap.get(it["id"])
        if cs and cs[-1].get("by") == "owner":
            waiting += 1
    return {"total": len(items), "by_status": by_status, "by_via": by_via, "by_kind": by_kind,
            "comments_waiting": waiting, "ready": ready, "waiting_reader": waiting_reader, "picks": picks}


# ---------------------------------------------------------------- التحكم

def set_items(ids, status=None, first=None, rank=None, cat=None, to=None, note=None, title=None, by="owner",
              via=None, pick=None, pick_type=None) -> list[dict]:
    ids = as_list(ids) or []
    if not ids:
        raise StoreError("bad_request", "لم تذكر أي معرّف.")
    status = check_status(status)
    cat = check_cat(cat)
    hints = check_to(to)
    pick = check_pick(pick)
    pick_type = check_pick_type(pick_type)
    by = check_by(by, allow_system=True)
    if rank is not None:
        try:
            rank = int(rank)
        except (TypeError, ValueError):
            raise StoreError("bad_request", "الترتيب (rank) يجب أن يكون عددًا صحيحًا.")
    changes: dict = {}
    if status:
        changes["status"] = status
    if first is not None:
        changes["priority"] = 1 if first else 0
    if rank is not None:
        changes["rank"] = rank
    if cat:
        changes["cat"] = None if cat == "none" else cat
    if hints is not None:
        changes["hints"] = hints
    if pick:
        changes["pick"] = None if pick == "none" else pick
    if pick_type:
        changes["pick_type"] = None if pick_type == "none" else pick_type
    if title is not None and str(title).strip():
        changes["title"] = str(title).strip()
    note = (note or "").strip() or None
    if note and status:
        changes["note"] = note
    if not changes and not note:
        raise StoreError("bad_request", "لا تغيير مطلوب: اذكر حالة أو أولوية أو فئة أو غيرها.")
    with S.lock():
        items = S.load_items()
        found = []
        for i in ids:
            it = S.find(i, items)
            if it is None:
                raise StoreError("not_found", f"لا توجد مادة بالمعرّف «{i}».")
            found.append(it["id"])
        out = []
        for iid in found:
            it = S.update_item(iid, changes, by=by) if changes else S.find(iid)
            if note and not status:
                S.add_comment(iid, note, by="baidar" if by == "system" else by, via=via or "manual")
            out.append(it)
    cmap = comment_map()
    return [enrich(it, cmap) for it in out]


def comment(key, text, by="owner", via="manual") -> dict:
    by = check_by(by)
    return S.add_comment(key, text, by=by, via=via or "manual")


def meta() -> dict:
    names = S.program_names()
    return {
        "version": S.VERSION,
        "statuses": [{"id": s, "label": S.STATUS_LABELS[s]} for s in S.STATUSES],
        "kinds": [{"id": k, "label": S.KIND_LABELS[k]} for k in S.KINDS],
        "cats": [{"id": c, "label": S.CAT_LABELS[c]} for c in S.CATS],
        "vias": [{"id": v, "label": S.VIA_LABELS[v]} for v in S.VIAS],
        "picks": [{"id": p, "label": S.PICK_LABELS[p]} for p in S.PICKS],
        "pick_types": [{"id": t, "label": S.PICK_TYPE_LABELS[t]} for t in S.PICK_TYPES],
        "branches": [{"id": k, "name": v} for k, v in names.items()],
        "root": str(S.root()),
    }


def daily_status() -> dict:
    state = S.read_json(S.root() / "state" / "daily.json")
    lk = S.FileLock(S.root() / "state" / "daily-lock.json", 7200, 0)
    return {"daily": state, "running": lk.held_by_other()}


# ---------------------------------------------------------------- وضع api

def _api_bool(v):
    return None if v is None else bool(v)


def api_dispatch(req: dict) -> dict:
    op = req.get("op")
    if op == "add":
        items = req.get("items")
        if not isinstance(items, list) or not items:
            raise StoreError("bad_request", "add يحتاج قائمة items غير فارغة.")
        via = check_via(req.get("via") or "hub")
        results = add_many(items, via=via, fetch=bool(req.get("fetch")), candidate=bool(req.get("candidate")),
                           origin=req.get("origin"))
        return {"ok": True, "results": results}
    if op == "add_file":
        via = check_via(req.get("via") or "hub")
        common = dict(via=via, note=req.get("note"), cat=req.get("cat"), first=bool(req.get("first")),
                      to=req.get("to"), candidate=bool(req.get("candidate")), meta=req, origin=req.get("origin"),
                      pick=req.get("pick"))
        if req.get("content_base64") is not None:
            b64 = req.get("content_base64")
            if not isinstance(b64, str):
                raise StoreError("bad_request", "content_base64 يجب أن يكون نصًا.")
            if len(b64) * 3 // 4 > S.MAX_B64_BYTES + 3:
                raise StoreError("too_large", f"الملف أكبر من {S.MAX_B64_BYTES // (1024 * 1024)} ميغابايت.")
            try:
                data = base64.b64decode(re.sub(r"\s+", "", b64.split(",", 1)[-1] if b64.startswith("data:") else b64), validate=True)
            except (binascii.Error, ValueError):
                raise StoreError("bad_request", "content_base64 ليس base64 صالحًا.")
            if len(data) > S.MAX_B64_BYTES:
                raise StoreError("too_large", f"الملف أكبر من {S.MAX_B64_BYTES // (1024 * 1024)} ميغابايت.")
            if not data:
                raise StoreError("bad_request", "الملف فارغ.")
            r = add_one(None, data=data, name=req.get("name") or "ملف", **common)
        elif req.get("path"):
            if S.sensitive_path(str(req["path"])):
                raise StoreError("bad_request", S.SENSITIVE_MSG)
            p = Path(str(req["path"])).expanduser()
            if not p.is_file():
                raise StoreError("not_found", "الملف غير موجود في المسار المذكور.")
            r = add_one(str(p), **common)
        else:
            raise StoreError("bad_request", "add_file يحتاج content_base64 مع name، أو path.")
        return {"ok": True, "results": [r]}
    if op == "list":
        lim = req.get("limit", 100)
        total, items = list_items(status=req.get("status"), via=req.get("via"), kind=req.get("kind"),
                                  cat=req.get("cat"), q=req.get("q"), since=req.get("since"),
                                  all_=bool(req.get("all")), limit=100 if lim is None else lim,
                                  offset=req.get("offset") or 0, pick=req.get("pick"),
                                  pick_type=req.get("pick_type"))
        return {"ok": True, "total": total, "items": items}
    if op == "show":
        item, cs = show_item(req.get("id") or "")
        return {"ok": True, "item": item, "comments": cs}
    if op == "comment":
        c = comment(req.get("id") or "", req.get("text") or "", by=req.get("by") or "owner", via=req.get("via") or "hub")
        return {"ok": True, "comment": c}
    if op == "set":
        ids = req.get("ids") if req.get("ids") is not None else req.get("id")
        items = set_items(ids, status=req.get("status"), first=_api_bool(req.get("first")), rank=req.get("rank"),
                          cat=req.get("cat"), to=req.get("to"), note=req.get("note"), title=req.get("title"),
                          by=req.get("by") or "owner", via=req.get("via"), pick=req.get("pick"),
                          pick_type=req.get("pick_type"))
        return {"ok": True, "items": items}
    if op == "stats":
        return {"ok": True, **stats()}
    if op == "daily_status":
        return {"ok": True, **daily_status()}
    if op == "meta":
        return {"ok": True, **meta()}
    raise StoreError("bad_request", f"عملية غير معروفة «{op}».")


def run_api(stdin_bytes: bytes) -> tuple[dict, int]:
    """ينفّذ طلبًا واحدًا. لا يرفع استثناءً أبدًا."""
    try:
        try:
            text = stdin_bytes.decode("utf-8-sig")
            req = json.loads(text)
        except (UnicodeDecodeError, ValueError):
            raise StoreError("bad_request", "الطلب ليس JSON صالحًا.")
        if not isinstance(req, dict):
            raise StoreError("bad_request", "الطلب يجب أن يكون كائن JSON.")
        resp = api_dispatch(req)
        return resp, 0
    except StoreError as exc:
        return {"ok": False, "code": exc.code, "error": exc.message}, 1
    except Exception as exc:  # لا أثر تتبّع على الخرج أبدًا
        return {"ok": False, "code": "io", "error": f"خطأ غير متوقع ({type(exc).__name__}): {exc}"}, 1


def api_main() -> int:
    real_out = sys.stdout
    try:
        data = sys.stdin.buffer.read() if hasattr(sys.stdin, "buffer") else sys.stdin.read().encode("utf-8")
    except Exception:
        data = b""
    with contextlib.redirect_stdout(sys.stderr):
        resp, code = run_api(data)
    try:
        line = json.dumps(resp, ensure_ascii=False, default=str) + "\n"
    except Exception:
        line = json.dumps({"ok": False, "code": "io", "error": "تعذّر ترميز الرد."}, ensure_ascii=False) + "\n"
        code = 1
    buf = getattr(real_out, "buffer", None)
    if buf is not None:
        real_out.flush()
        buf.write(line.encode("utf-8"))
        buf.flush()
    else:
        real_out.write(line)
        real_out.flush()
    return code


# ---------------------------------------------------------------- الواجهة البشرية

class ArabicParser(argparse.ArgumentParser):
    def error(self, message):
        print(f"خطأ في الأمر: {message}", file=sys.stderr)
        raise SystemExit(1)


def print_json(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2, default=str))


def fmt_block(it: dict) -> str:
    where = it.get("channel") or it.get("site") or ""
    head = [f"[{it['id']}]", it["status_label"], it["kind_label"], str(it.get("added") or "")]
    if where:
        head.append(where)
    if S.num(it.get("priority")):
        head.append("أولوية")
    if it.get("cat_label"):
        head.append(it["cat_label"])
    if it.get("pick_label"):
        head.append(it["pick_label"] + (f": {it['pick_type_label']}" if it.get("pick_type_label") else ": غير مصنّفة"))
    lines = [" · ".join(head), f"    {display_title(it)}"]
    if it.get("hints"):
        lines.append(f"    موجّهة إلى: {', '.join(it['hints'])}")
    if it.get("comments_count"):
        lc = it["last_comment"] or {}
        who = S.BY_LABELS.get(lc.get("by"), lc.get("by") or "")
        lines.append(f"    تعليقات: {it['comments_count']}، آخرها ({who}): {lc.get('text', '')}")
    return "\n".join(lines)


def cmd_add(args) -> int:
    values = []
    for v in args.values:
        if v == "-":
            values += [ln.strip() for ln in sys.stdin.read().splitlines() if ln.strip()]
        else:
            values.append(v)
    if not values:
        print("لا قيم للإضافة.", file=sys.stderr)
        return 1
    if args.title and len(values) != 1:
        print("تنبيه: --title يُطبَّق فقط حين تُضاف قيمة واحدة؛ تُجوهل.", file=sys.stderr)
    meta_extra = {"title": args.title} if args.title and len(values) == 1 else {}
    entries = [dict(meta_extra, value=v, note=args.note, cat=args.cat, first=args.first, to=args.to, pick=args.pick,
                    **({"as": args.as_} if args.as_ else {})) for v in values]
    results = add_many(entries, via=check_via(args.via), fetch=args.fetch, candidate=args.candidate, origin=args.origin)
    if args.json:
        print_json({"ok": True, "results": results})
    else:
        for r in results:
            if r.get("error"):
                print(f"خطأ: «{r.get('value')}»: {r['error']}", file=sys.stderr)
            else:
                print(f"{r['message']}: {r['id']} | {label_kind(r['kind'])} | {r['title']}")
        made = sum(1 for r in results if r.get("created"))
        print(f"الخلاصة: أُضيف {made}، موجود من قبل {sum(1 for r in results if not r.get('created') and not r.get('error'))}، "
              f"أخطاء {sum(1 for r in results if r.get('error'))}.")
    return 1 if any(r.get("error") for r in results) else 0


def cmd_list(args) -> int:
    total, items = list_items(status=args.status, via=args.via, kind=args.kind, cat=args.cat, q=args.q,
                              since=args.since, all_=args.all, limit=args.limit, pick=args.pick,
                              pick_type=args.pick_type)
    if args.json:
        print_json({"ok": True, "total": total, "items": items})
        return 0
    if not items:
        print("لا مواد تطابق الطلب.")
        return 0
    for it in items:
        print(fmt_block(it))
        print()
    print(f"المعروض {len(items)} من {total}.")
    return 0


def cmd_show(args) -> int:
    item, cs = show_item(args.id)
    if args.json:
        print_json({"ok": True, "item": item, "comments": cs})
        return 0
    skip = {"status_label", "kind_label", "cat_label", "comments_count", "last_comment", "report",
            "pick_label", "pick_type_label"}
    for k, v in item.items():
        if k in skip or v in (None, "", []):
            continue
        if k == "status":
            v = f"{label_status(v)} ({v})"
        elif k == "kind":
            v = f"{label_kind(v)} ({v})"
        elif k == "cat":
            v = f"{label_cat(v)} ({v})"
        elif k == "pick":
            v = f"{S.PICK_LABELS.get(v, v)} ({v})"
        elif k == "pick_type":
            v = f"{S.PICK_TYPE_LABELS.get(v, v)} ({v})"
        elif k == "status_by":
            v = S.BY_LABELS.get(v, v)
        elif k == "via":
            v = S.VIA_LABELS.get(v, v)
        elif k == "priority":
            v = "أولى" if S.num(v) else "عادية"
        elif isinstance(v, list):
            v = "، ".join(str(x) for x in v)
        print(f"{FIELD_LABELS.get(k, k)}: {v}")
    print(f"التقرير: {item.get('report') or 'لم يُكتب بعد'}")
    if cs:
        print(f"\nالتعليقات ({len(cs)}):")
        for c in cs:
            print(f"  - {c.get('at')} | {S.BY_LABELS.get(c.get('by'), c.get('by'))} | {c.get('text')}")
    else:
        print("لا تعليقات.")
    return 0


def cmd_comment(args) -> int:
    c = comment(args.id, args.text, by=args.by, via=args.via)
    print(f"أُضيف التعليق على {c['id']}.")
    return 0


def _print_set(items) -> None:
    for it in items:
        print(f"عُدّلت: {it['id']} | {it['status_label']} | {display_title(it)}")


def cmd_set(args) -> int:
    first = True if args.first else (False if args.normal else None)
    items = set_items(args.ids, status=args.status, first=first, rank=args.rank, cat=args.cat, to=args.to,
                      note=args.note, title=args.title, by=args.by, via=args.via, pick=args.pick,
                      pick_type=args.pick_type)
    _print_set(items)
    return 0


SHORTCUTS = {"approve": "pending", "defer": "deferred", "cancel": "cancelled", "restore": "pending"}


def cmd_shortcut(args) -> int:
    items = set_items(args.ids, status=SHORTCUTS[args.command], note=args.note, by=args.by, via=args.via)
    _print_set(items)
    return 0


def cmd_stats(args) -> int:
    st = stats()
    if args.json:
        print_json({"ok": True, **st})
        return 0
    print(f"مجموع المواد: {st['total']}")
    print("حسب الحالة:")
    for s in S.STATUSES:
        if st["by_status"].get(s):
            print(f"  {S.STATUS_LABELS[s]}: {st['by_status'][s]}")
    for s, n in st["by_status"].items():
        if s not in S.STATUSES:
            print(f"  {s}: {n}")
    print("حسب طريق الوصول:")
    for v, n in sorted(st["by_via"].items(), key=lambda x: -x[1]):
        print(f"  {S.VIA_LABELS.get(v, 'غير محدد' if v == 'none' else v)}: {n}")
    print("حسب النوع:")
    for k, n in sorted(st["by_kind"].items(), key=lambda x: -x[1]):
        print(f"  {S.KIND_LABELS.get(k, k)}: {n}")
    print(f"جاهزة للحصاد: {st['ready']}")
    print(f"تنتظر القراءة: {st['waiting_reader']}")
    print(f"تعليقات تنتظر البيدر: {st['comments_waiting']}")
    return 0


def build_parser() -> ArabicParser:
    p = ArabicParser(prog="inbox.py", description="باب البيدر: إضافة المواد وعرضها والتحكم فيها.")
    p.add_argument("--root", help="جذر البيدر")
    sub = p.add_subparsers(dest="command", required=True, parser_class=ArabicParser)

    a = sub.add_parser("add", help="أضف رابطًا أو ملفًا أو نصًا")
    a.add_argument("values", nargs="+", help="روابط أو مسارات ملفات أو نصوص؛ «-» للقراءة من الدخل")
    a.add_argument("--note", help="تعليق يُحفظ أول تعليق على المادة")
    a.add_argument("--cat", help="الفئة: " + ", ".join(S.CATS))
    a.add_argument("--first", action="store_true", help="أولوية أولى")
    a.add_argument("--to", help="فروع موجّهة إليها، بينها فاصلة")
    a.add_argument("--via", default="manual", help="طريق الوصول: " + ", ".join(S.VIAS))
    a.add_argument("--origin", help="من أين جاءت المادة")
    a.add_argument("--as", dest="as_", choices=["text", "youtube"],
                   help="text: عامل القيمة نصًا؛ youtube: اقبل معرّف يوتيوب مجرّدًا من 11 حرفًا")
    a.add_argument("--fetch", action="store_true", help="اجلب العنوان من الشبكة (بمهلة 8 ثوانٍ)")
    a.add_argument("--candidate", action="store_true", help="أضفها مرشّحة من البيدر لا معتمدة")
    a.add_argument("--title", help="العنوان (لقيمة واحدة فقط)")
    a.add_argument("--pick", help="صندوق مختارات: " + ", ".join(S.PICKS))
    a.add_argument("--json", action="store_true", help="مخرجات JSON")

    lp = sub.add_parser("list", help="اعرض المواد")
    lp.add_argument("--status")
    lp.add_argument("--via")
    lp.add_argument("--kind")
    lp.add_argument("--cat")
    lp.add_argument("--since")
    lp.add_argument("--q")
    lp.add_argument("--pick", help="صندوق مختارات، أو none لما خارجها")
    lp.add_argument("--pick-type", dest="pick_type", help="tweet أو reply أو none، بينها فاصلة")
    lp.add_argument("--limit", type=int, default=50)
    lp.add_argument("--all", action="store_true", help="اعرض المتروكة والملغاة والمحصودة والمرفوضة أيضًا")
    lp.add_argument("--json", action="store_true")

    sp = sub.add_parser("show", help="اعرض مادة واحدة وتعليقاتها")
    sp.add_argument("id")
    sp.add_argument("--json", action="store_true")

    cp = sub.add_parser("comment", help="علّق على مادة")
    cp.add_argument("id")
    cp.add_argument("text")
    cp.add_argument("--by", default="owner", choices=["owner", "baidar"])
    cp.add_argument("--via", default="manual")

    st = sub.add_parser("set", help="عدّل مادة أو أكثر")
    st.add_argument("ids", nargs="+")
    st.add_argument("--status")
    g = st.add_mutually_exclusive_group()
    g.add_argument("--first", action="store_true")
    g.add_argument("--normal", action="store_true")
    st.add_argument("--rank", type=int)
    st.add_argument("--cat")
    st.add_argument("--to")
    st.add_argument("--note")
    st.add_argument("--title")
    st.add_argument("--pick", help="صندوق مختارات، أو none للإخراج منه")
    st.add_argument("--pick-type", dest="pick_type", help="tweet أو reply، أو none لإلغاء التصنيف")
    st.add_argument("--by", default="owner")
    st.add_argument("--via", default=None, help="طريق التعليق إن أُعطيت ملاحظة بلا تغيير حالة (الافتراضي manual)")

    for name, help_ in (("approve", "اعتمد"), ("defer", "أجّل"), ("cancel", "ألغِ (لا حذف)"), ("restore", "أعد إلى الاعتماد")):
        sc = sub.add_parser(name, help=help_)
        sc.add_argument("ids", nargs="+")
        sc.add_argument("--note")
        sc.add_argument("--by", default="owner")
        sc.add_argument("--via", default=None)

    ss = sub.add_parser("stats", help="إحصاءات الوارد")
    ss.add_argument("--json", action="store_true")

    sub.add_parser("api", help="طلب JSON واحد على الدخل ورد JSON واحد على الخرج")
    return p


def _api_root(argv) -> str | None:
    for i, a in enumerate(argv):
        if a == "--root" and i + 1 < len(argv):
            return argv[i + 1]
        if a.startswith("--root="):
            return a.split("=", 1)[1]
    return None


def main(argv=None) -> int:
    S.setup_console()
    argv = list(sys.argv[1:] if argv is None else argv)
    if "api" in argv and argv.index("api") == len(argv) - 1:
        # وضع api لا يمر على argparse حتى لا يُطبع على الخرج شيء غير رد JSON
        root = _api_root(argv)
        if root:
            S.set_root(root)
        return api_main()
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as e:
        return 0 if e.code in (0, None) else 1
    if args.root:
        S.set_root(args.root)
    handlers = {"add": cmd_add, "list": cmd_list, "show": cmd_show, "comment": cmd_comment, "set": cmd_set,
                "stats": cmd_stats, **{k: cmd_shortcut for k in SHORTCUTS}}
    if args.command == "api":
        return api_main()
    try:
        return handlers[args.command](args)
    except StoreError as exc:
        print(f"خطأ: {exc.message}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("أُوقف.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
