"""ساعي الحصاد في البيدر: يوزّع وحدات المكتبة المشتركة على الفروع.

الأوامر:
  check   يفحص بطاقات البرامج والمكتبة والسجل، ويذكر كل خلل في سطر.
  plan    يعرض لكل فرع قائم أو مقترح الوحدات التي يقبلها ولم يُسجَّل لها قرار.
  apply   يسجّل قرارات الحَكَم من ملف JSON: يكتب الحزم والسجل ثم المكتبة.
  sheets  يولّد دفتر مهارات لكل فرع وفهرسًا عامًّا من المكتبة.

الاستعمال: python scripts/distribute.py [--root PATH] <command> [options]
"""

import argparse
import json
import os
import re
import sys
from pathlib import Path

CRAFTS = ["writing", "video", "image", "publishing"]
AXES = ["hook", "structure", "pacing", "tone", "visual", "explain", "suspense", "sound",
        "ending", "character", "publishing", "packaging", "image_design", "post"]
FORMS = ["any", "short", "long"]
MATURITIES = ["candidate", "repeated", "tried", "proven"]
DEST_STATUSES = ["pending", "delivered", "accepted", "rejected", "held"]
CARD_STATUSES = ["active", "proposed", "pending_definition"]
FORMATS = ["harvest_packet", "units-json"]
ACTIVE_DEST = ("pending", "delivered", "accepted")
EXCLUDED_DEST = ("rejected", "held")
REQUIRED_KEYS = ["id", "rule", "evidence", "craft", "axis", "generality", "strength",
                 "maturity", "sources", "destinations"]

CRAFT_LABELS = {"writing": "الكتابة", "video": "الفيديو", "image": "الصور", "publishing": "النشر"}
AXIS_LABELS = {"hook": "الافتتاح", "structure": "البنية", "pacing": "الإيقاع", "tone": "النبرة",
               "visual": "الصورة", "explain": "الشرح", "suspense": "التشويق", "sound": "الصوت",
               "ending": "الخاتمة", "character": "الشخصية", "publishing": "النشر",
               "packaging": "التغليف", "image_design": "تصميم الصورة", "post": "المنشور"}
FORM_LABELS = {"any": "كل قالب", "short": "قصير", "long": "طويل"}
MATURITY_LABELS = {"candidate": "مرشّحة", "repeated": "مكرَّرة", "tried": "مجرَّبة", "proven": "مثبتة"}
DEST_LABELS = {"pending": "تنتظر الأمين", "delivered": "سُلّمت", "accepted": "اعتُمدت",
               "rejected": "مرفوضة", "held": "معلّقة"}
CARD_LABELS = {"active": "قائم", "proposed": "مقترح", "pending_definition": "ينتظر التعريف"}
MATURITY_ORDER = ["proven", "tried", "repeated", "candidate"]

LIBRARY = "library/units.jsonl"
SHEET_NOTE = "هذا الملف يولّده السكربت من المكتبة المشتركة، فلا يُعدَّل باليد. القرار في مهارات الفرع لأمينه."
PREVIEW_NOTE = "**معاينة:** الفرع مقترح ولم يُعتمد، فلم يُرسل إليه شيء. هذه الوحدات التي تقبلها بطاقته."
NOTE_HARVEST = ("حزمة من ساعي الحصاد: تزويد من المكتبة المشتركة. القرار لأمين المكتبة: "
                "إضافة أو تعديل أو استحداث. لا تُسلَّم إلا بإذن صاحب المنظومة.")
NOTE_HARVEST_SOURCE = ("حزمة من ساعي الحصاد. القرار لأمين المكتبة: إضافة أو تعديل أو استحداث. "
                       "لا تُسلَّم إلا بإذن صاحب المنظومة.")
NOTE_UNITS = "حزمة من ساعي الحصاد. القرار لأمين الفرع: إضافة أو تعديل أو استحداث. البيدر لا يكتب في مهارات الفرع."


# ---------- قراءة البيانات ----------

def read_text(path):
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def write_text(path, text, mode="w"):
    with open(path, mode, encoding="utf-8", newline="\n") as f:
        f.write(text)


def dumps(obj):
    return json.dumps(obj, ensure_ascii=False)


def load(root):
    """يقرأ البطاقات والوحدات. يعيد (cards, units, lines, errors) حيث lines أسطر المكتبة الخام."""
    cards, units, lines, errors = {}, [], [], []
    pdir = root / "programs"
    for path in sorted(pdir.glob("*.json")) if pdir.is_dir() else []:
        try:
            card = json.loads(read_text(path))
        except (ValueError, OSError) as e:
            errors.append(f"بطاقة {path.name}: ليست JSON صالحًا ({e}).")
            continue
        if not isinstance(card, dict):
            errors.append(f"بطاقة {path.name}: ليست كائن JSON.")
            continue
        cards[path.stem] = card
    lib = root / LIBRARY
    if lib.is_file():
        for n, line in enumerate(read_text(lib).splitlines(), 1):
            lines.append(line)
            if not line.strip():
                continue
            try:
                unit = json.loads(line)
            except ValueError as e:
                errors.append(f"المكتبة سطر {n}: ليس JSON صالحًا ({e}).")
                continue
            if not isinstance(unit, dict):
                errors.append(f"المكتبة سطر {n}: ليس كائن JSON.")
                continue
            unit["_line"] = len(lines) - 1
            units.append(unit)
    # تثبيت جديد بلا مكتبة: تُعدّ فارغة، وأول apply ينشئها.
    return cards, units, lines, errors


def clean(unit):
    return {k: v for k, v in unit.items() if k != "_line"}


# ---------- قاعدة القبول ----------

def is_branch(card):
    return isinstance(card.get("accepts"), dict) and "crafts" in card["accepts"]


def status_of(card):
    return card.get("status") or "active"


def name_of(card, cid):
    return card.get("name") or cid


def accepts(card, unit):
    if not is_branch(card):
        return False
    acc = card["accepts"]
    crafts = acc["crafts"]
    craft = unit.get("craft")
    if isinstance(crafts, dict):
        if craft not in crafts:
            return False
        entry = crafts[craft] if isinstance(crafts[craft], dict) else {}
    elif isinstance(crafts, list):
        if craft not in crafts:
            return False
        entry = {}
    else:
        return False
    axes = entry.get("axes") or acc.get("axes") or []
    if axes and unit.get("axis") not in axes:
        return False
    form = unit.get("form") or "any"
    forms = entry.get("forms") or []
    if form != "any" and forms and form not in forms:
        return False
    gen = unit.get("generality")
    if gen == "general":
        return True
    if isinstance(gen, str) and gen.startswith("topic:"):
        return gen[6:] in (acc.get("domains") or [])
    return False


def dest_for(unit, cid):
    for d in unit.get("destinations") or []:
        if isinstance(d, dict) and d.get("program") == cid:
            return d
    return None


def candidates(card, cid, units):
    return sorted((u for u in units if accepts(card, u) and dest_for(u, cid) is None),
                  key=lambda u: str(u.get("id")))


# ---------- check ----------

def check_card(cid, card):
    p = []
    if card.get("id") != cid:
        p.append(f"بطاقة {cid}: المعرّف «{card.get('id')}» لا يطابق اسم الملف.")
    if "status" in card and card["status"] not in CARD_STATUSES:
        p.append(f"بطاقة {cid}: حالة غير معروفة «{card['status']}».")
    if "accepts" in card and not isinstance(card["accepts"], dict):
        p.append(f"بطاقة {cid}: accepts ليس كائنًا.")
    if not is_branch(card):
        return p
    acc, crafts = card["accepts"], card["accepts"]["crafts"]
    if isinstance(crafts, dict):
        for craft, entry in crafts.items():
            if craft not in CRAFTS:
                p.append(f"بطاقة {cid}: حرفة غير معروفة «{craft}».")
            if not isinstance(entry, dict):
                p.append(f"بطاقة {cid}: مدخل الحرفة «{craft}» ليس كائنًا.")
                continue
            p += bad_list(cid, entry.get("axes"), AXES, "محور")
            p += bad_list(cid, entry.get("forms"), FORMS, "قالب")
    elif isinstance(crafts, list):
        p += bad_list(cid, crafts, CRAFTS, "حرفة")
    else:
        p.append(f"بطاقة {cid}: crafts ليس قائمة ولا كائنًا.")
    p += bad_list(cid, acc.get("axes"), AXES, "محور")
    if acc.get("domains") is not None and not isinstance(acc["domains"], list):
        p.append(f"بطاقة {cid}: domains ليس قائمة.")
    if card.get("format", "units-json") not in FORMATS:
        p.append(f"بطاقة {cid}: صيغة غير معروفة «{card.get('format')}».")
    return p


def bad_list(cid, values, allowed, what):
    if values is None:
        return []
    if not isinstance(values, list):
        return [f"بطاقة {cid}: قائمة {what} ليست قائمة."]
    return [f"بطاقة {cid}: {what} غير معروف «{v}»." for v in values if v not in allowed]


def check_unit(u, cards, seen):
    uid = u.get("id")
    tag = f"وحدة {uid}" if uid else f"وحدة في السطر {u['_line'] + 1}"
    p = [f"{tag}: ينقصها المفتاح «{k}»." for k in REQUIRED_KEYS if k not in u]
    if isinstance(uid, str):
        if uid in seen:
            p.append(f"{tag}: المعرّف مكرَّر.")
        seen.add(uid)
    rule = u.get("rule")
    if "rule" in u:
        if not isinstance(rule, str) or not rule.strip():
            p.append(f"{tag}: القاعدة فارغة.")
        elif any(ch.isdigit() for ch in rule):
            p.append(f"{tag}: في القاعدة رقم.")
    if "evidence" in u and (not isinstance(u["evidence"], str) or not u["evidence"].strip()):
        p.append(f"{tag}: الشاهد فارغ.")
    for key, allowed in (("craft", CRAFTS), ("axis", AXES), ("maturity", MATURITIES)):
        if key in u and u[key] not in allowed:
            p.append(f"{tag}: قيمة {key} غير معروفة «{u[key]}».")
    if "form" in u and u["form"] not in FORMS:
        p.append(f"{tag}: قيمة form غير معروفة «{u['form']}».")
    gen = u.get("generality")
    if "generality" in u and not (gen in ("general", "rare") or
                                  (isinstance(gen, str) and gen.startswith("topic:") and gen[6:])):
        p.append(f"{tag}: قيمة generality غير معروفة «{gen}».")
    s = u.get("strength")
    if "strength" in u and (isinstance(s, bool) or s not in (1, 2)):
        p.append(f"{tag}: القوة يجب أن تكون 1 أو 2.")
    src = u.get("sources")
    if "sources" in u:
        if not isinstance(src, list) or not src:
            p.append(f"{tag}: المصادر فارغة.")
        elif any(not isinstance(x, dict) or not x.get("ref") for x in src):
            p.append(f"{tag}: مصدر بلا ref.")
    dests = u.get("destinations")
    if "destinations" in u:
        if not isinstance(dests, list):
            p.append(f"{tag}: destinations ليس قائمة.")
            return p
        progs = set()
        for d in dests:
            if not isinstance(d, dict):
                p.append(f"{tag}: وجهة ليست كائنًا.")
                continue
            prog = d.get("program")
            if not isinstance(prog, str) or prog not in cards:
                p.append(f"{tag}: وجهة إلى برنامج غير معروف «{prog}».")
            if d.get("status") not in DEST_STATUSES:
                p.append(f"{tag}: حالة وجهة غير معروفة «{d.get('status')}».")
            if str(prog) in progs:
                p.append(f"{tag}: وجهتان للبرنامج «{prog}».")
            progs.add(str(prog))
    return p


def cmd_check(root, args):
    cards, units, _, problems = load(root)
    for cid, card in cards.items():
        problems += check_card(cid, card)
    seen = set()
    for u in units:
        problems += check_unit(u, cards, seen)
    ledger = root / "ledger.jsonl"
    if ledger.is_file():
        for n, line in enumerate(read_text(ledger).splitlines(), 1):
            if not line.strip():
                continue
            try:
                ok = isinstance(json.loads(line), dict)
            except ValueError:
                ok = False
            if not ok:
                problems.append(f"السجل سطر {n}: ليس كائن JSON صالحًا.")
    for msg in problems:
        print(msg)
    if problems:
        print(f"وُجد {len(problems)} خلل.")
        return 1
    print(f"سليم: {len(units)} وحدة، {len(cards)} بطاقة برنامج.")
    return 0


# ---------- plan ----------

def tag_of(u):
    form = u.get("form") or "any"
    return (f"[{CRAFT_LABELS.get(u.get('craft'), u.get('craft'))}، "
            f"{AXIS_LABELS.get(u.get('axis'), u.get('axis'))}، {FORM_LABELS.get(form, form)}]")


def cmd_plan(root, args):
    cards, units, _, errors = load(root)
    if errors:
        return fail(errors)
    out = []
    for cid in sorted(cards):
        card = cards[cid]
        if not is_branch(card) or status_of(card) not in ("active", "proposed"):
            continue
        cands = candidates(card, cid, units)
        if cands:
            out.append((cid, card, cands))
    if args.json:
        doc = {"programs": [{
            "program": cid, "name": name_of(card, cid), "status": status_of(card),
            "candidates": [{"unit": u.get("id"), "rule": u.get("rule"), "craft": u.get("craft"),
                            "axis": u.get("axis"), "form": u.get("form") or "any",
                            "generality": u.get("generality"), "strength": u.get("strength"),
                            "maturity": u.get("maturity")} for u in cands]}
            for cid, card, cands in out]}
        print(json.dumps(doc, ensure_ascii=False, indent=2))
        return 0
    if not out:
        print("لا جديد: كل وحدة مقبولة لها قرار مسجَّل.")
    for cid, card, cands in out:
        print(f"{name_of(card, cid)} ({cid}) — {CARD_LABELS[status_of(card)]}: {len(cands)} وحدة مرشّحة")
        for u in cands:
            print(f"  {u.get('id')}  {tag_of(u)}  {u.get('rule')}")
    return 0


# ---------- apply ----------

def fail(errors):
    for e in errors:
        print(e)
    print(f"لم يُكتب شيء: {len(errors)} خطأ.")
    return 1


def inbox_of(card, cid):
    inbox = (card.get("inbox") or f"outbox/{cid}/").replace("\\", "/")
    return inbox if inbox.endswith("/") else inbox + "/"


def packet_unit(u):
    return {"id": u["id"], "rule": u.get("rule"), "evidence": u.get("evidence"),
            "craft": u.get("craft"), "axis": u.get("axis"), "generality": u.get("generality"),
            "form": u.get("form") or "any", "strength": u.get("strength"),
            "maturity": u.get("maturity"),
            "sources": [s.get("ref") for s in u.get("sources") or [] if isinstance(s, dict)]}


def validate_decisions(doc, cards, by_id):
    errs = []
    if not isinstance(doc, dict):
        return ["ملف القرارات ليس كائن JSON."]
    date, slug, title = doc.get("date"), doc.get("slug"), doc.get("title")
    if not isinstance(date, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
        errs.append("التاريخ يجب أن يكون بالصيغة YYYY-MM-DD.")
    if not isinstance(slug, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", slug):
        errs.append("الوسم slug غير صالح.")
    if not isinstance(title, str) or not title.strip():
        errs.append("العنوان فارغ.")
    decisions = doc.get("decisions")
    if not isinstance(decisions, list) or not decisions:
        errs.append("قائمة القرارات فارغة.")
        return errs
    pairs = set()
    for i, d in enumerate(decisions, 1):
        if not isinstance(d, dict):
            errs.append(f"القرار {i}: ليس كائنًا.")
            continue
        uid, cid, kind = d.get("unit"), d.get("program"), d.get("decision")
        tag = f"القرار {i} ({uid} ← {cid})"
        reason = d.get("reason")
        has_reason = isinstance(reason, str) and bool(reason.strip())
        if (str(uid), str(cid)) in pairs:
            errs.append(f"{tag}: الزوج مكرَّر في الملف.")
        pairs.add((str(uid), str(cid)))
        unit = by_id.get(uid) if isinstance(uid, str) else None
        card = cards.get(cid) if isinstance(cid, str) else None
        if unit is None:
            errs.append(f"{tag}: الوحدة غير موجودة.")
        if card is None:
            errs.append(f"{tag}: البرنامج غير موجود.")
        elif not is_branch(card):
            errs.append(f"{tag}: البرنامج ليس فرعًا.")
            card = None
        if kind not in ("send", "reject", "hold"):
            errs.append(f"{tag}: القرار يجب أن يكون send أو reject أو hold.")
            continue
        if not has_reason and (kind in ("reject", "hold") or (kind == "send" and d.get("override"))):
            errs.append(f"{tag}: السبب مطلوب.")
        if kind == "send" and card is not None:
            if status_of(card) != "active":
                errs.append(f"{tag}: لا إرسال إلى فرع غير قائم.")
            elif unit is not None and not d.get("override") and not accepts(card, unit):
                errs.append(f"{tag}: الفرع لا يقبل الوحدة، ولا override.")
        if unit is not None and card is not None:
            old = dest_for(unit, cid)
            if old is not None and not (old.get("status") == "pending" and kind == "reject"):
                errs.append(f"{tag}: للوحدة قرار سابق بحالة «{old.get('status')}».")
    return errs


def nonempty(v):
    return isinstance(v, str) and bool(v.strip())


def validate_source_extras(doc, cards, by_id):
    """يفحص المفتاحين الاختياريين source وextras في ملف القرارات."""
    errs = []
    if "source" in doc:
        src = doc["source"]
        if not isinstance(src, dict) or not nonempty(src.get("kind")) or not nonempty(src.get("ref")):
            errs.append("المصدر source يحتاج kind وref غير فارغين.")
        else:
            for k in ("title", "eye_report"):
                if k in src and not isinstance(src[k], str):
                    errs.append(f"المصدر: {k} يجب أن يكون نصًّا.")
    extras = doc.get("extras", {})
    if not isinstance(extras, dict):
        return errs + ["الإضافات extras ليست كائنًا."]
    for cid, ex in extras.items():
        card = cards.get(cid)
        if card is None or not is_branch(card):
            errs.append(f"إضافات {cid}: البرنامج ليس فرعًا معروفًا.")
        elif status_of(card) != "active":
            errs.append(f"إضافات {cid}: الفرع غير قائم.")
        if not isinstance(ex, dict):
            errs.append(f"إضافات {cid}: ليست كائنًا.")
            continue
        ideas = ex.get("ideas", [])
        if not isinstance(ideas, list) or not all(nonempty(i) for i in ideas):
            errs.append(f"إضافات {cid}: ideas يجب أن تكون قائمة نصوص غير فارغة.")
        ups = ex.get("library_updates", [])
        if not isinstance(ups, list):
            errs.append(f"إضافات {cid}: library_updates ليست قائمة.")
            continue
        for up in ups:
            if not isinstance(up, dict):
                errs.append(f"إضافات {cid}: تحديث ليس كائنًا.")
                continue
            uid = up.get("unit")
            if not isinstance(uid, str) or uid not in by_id:
                errs.append(f"إضافات {cid}: تحديث لوحدة غير موجودة «{uid}».")
            if not nonempty(up.get("added_source")):
                errs.append(f"إضافات {cid}: تحديث بلا added_source.")
    return errs


def cmd_apply(root, args):
    cards, units, lines, errors = load(root)
    if errors:
        return fail(errors)
    try:
        doc = json.loads(read_text(Path(args.decisions)))
    except (OSError, ValueError) as e:
        return fail([f"تعذّرت قراءة ملف القرارات ({e})."])
    by_id = {u.get("id"): u for u in units if isinstance(u.get("id"), str)}
    errs = validate_decisions(doc, cards, by_id)
    if isinstance(doc, dict):
        errs += validate_source_extras(doc, cards, by_id)
    if errs:
        return fail(errs)
    date, slug, title = doc["date"], doc["slug"], doc["title"]
    groups = {}  # cid -> {"send": [...], "reject": [...], "hold": [...]}
    for d in doc["decisions"]:
        groups.setdefault(d["program"], {"send": [], "reject": [], "hold": []})[d["decision"]].append(d)
    src = doc.get("source")
    ledger_src = src["ref"] if src else LIBRARY
    extras = {}
    for cid, ex in (doc.get("extras") or {}).items():
        ideas, ups = ex.get("ideas") or [], ex.get("library_updates") or []
        if ideas or ups:
            extras[cid] = {"ideas": ideas, "library_updates": ups}
            groups.setdefault(cid, {"send": [], "reject": [], "hold": []})
    packets = {}
    for cid, g in groups.items():
        if g["send"] or cid in extras:
            rel = inbox_of(cards[cid], cid) + f"{date}-{slug}.json"
            if (root / rel).exists():
                errs.append(f"الحزمة {rel} موجودة من قبل، ولا تُكتب فوقها.")
            packets[cid] = rel
    if errs:
        return fail(errs)

    changed = {}  # line index -> unit
    for d in doc["decisions"]:
        unit, cid, kind = by_id[d["unit"]], d["program"], d["decision"]
        status = {"send": "pending", "reject": "rejected", "hold": "held"}[kind]
        entry = {"program": cid, "status": status, "date": date}
        if d.get("reason"):
            entry["reason"] = d["reason"]
        dests = unit.setdefault("destinations", [])
        old = dest_for(unit, cid)
        if old is not None:
            dests[dests.index(old)] = entry
        else:
            dests.append(entry)
        changed[unit["_line"]] = unit

    ledger = []
    for cid in sorted(groups):
        g, card = groups[cid], cards[cid]
        ids = lambda ds: sorted(x["unit"] for x in ds)
        reasons = lambda ds: "؛ ".join(dict.fromkeys(x["reason"] for x in ds))
        base = {"date": date, "source": ledger_src}
        if cid in packets:
            entry = {**base, "units": ids(g["send"])}
            ups = extras.get(cid, {}).get("library_updates")
            if ups:
                entry["updates"] = sorted({u["unit"] for u in ups})
            entry.update({"program": cid, "status": "pending",
                          "reason": f"حزمة في {packets[cid]}. تنتظر أمين الفرع."})
            ledger.append(entry)
        if g["reject"]:
            ledger.append({**base, "units": ids(g["reject"]), "program": cid, "status": "rejected",
                           "reason": reasons(g["reject"])})
        if g["hold"]:
            ledger.append({**base, "units": ids(g["hold"]), "program": cid, "status": "pending",
                           "reason": "معلّقة في المكتبة: " + reasons(g["hold"])})

    prefix = "[تجربة] " if args.dry_run else ""
    for cid in sorted(groups):
        g = groups[cid]
        line = (f"{prefix}{name_of(cards[cid], cid)} ({cid}): أُرسلت {len(g['send'])}، "
                f"رُفضت {len(g['reject'])}، عُلّقت {len(g['hold'])}.")
        if cid in extras:
            line += (f" أفكار {len(extras[cid]['ideas'])}، "
                     f"تحديثات {len(extras[cid]['library_updates'])}.")
        if cid in packets:
            line += f" الحزمة: {packets[cid]}"
        print(line)
    if args.dry_run:
        print("[تجربة] لم يُكتب شيء.")
        return 0

    for cid, rel in packets.items():
        sent = sorted((by_id[x["unit"]] for x in groups[cid]["send"]), key=lambda u: u["id"])
        punits = [packet_unit(u) for u in sent]
        ex = extras.get(cid, {"ideas": [], "library_updates": []})
        ptitle = (src.get("title") or title) if src else title
        if cards[cid].get("format", "units-json") == "harvest_packet":
            psrc = {"kind": "harvest_packet", "material_kind": src["kind"] if src else "library",
                    "ref": ledger_src, "title": ptitle, "date": date}
            if src and "eye_report" in src:
                psrc["eye_report"] = src["eye_report"]
            packet = {"source": psrc, "units": punits, "library_updates": ex["library_updates"],
                      "ideas": ex["ideas"], "note": NOTE_HARVEST_SOURCE if src else NOTE_HARVEST}
        else:
            psrc = {"kind": src["kind"] if src else "library", "ref": ledger_src, "title": ptitle, "date": date}
            packet = {"source": psrc, "format": "units-json", "program": cid, "units": punits}
            for key in ("library_updates", "ideas"):
                if ex[key]:
                    packet[key] = ex[key]
            packet["note"] = NOTE_UNITS
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        write_text(path, json.dumps(packet, ensure_ascii=False, indent=2) + "\n", mode="x")
    write_text(root / "ledger.jsonl", "".join(dumps(e) + "\n" for e in ledger), mode="a")
    for idx, unit in changed.items():
        lines[idx] = dumps(clean(unit))
    write_text(root / LIBRARY, "".join(line + "\n" for line in lines))
    print(f"سُجّلت {len(doc['decisions'])} قرارًا.")
    return 0


# ---------- sheets ----------

def short_id(uid):
    return str(uid).rsplit("-", 1)[-1]


def unit_sort_key(u):
    m = u.get("maturity")
    mi = MATURITY_ORDER.index(m) if m in MATURITY_ORDER else len(MATURITY_ORDER)
    s = u.get("strength") if isinstance(u.get("strength"), int) else 0
    return (mi, -s, str(u.get("id")))


def grouped_lines(units, line_of):
    out = []
    for craft in CRAFTS:
        in_craft = [u for u in units if u.get("craft") == craft]
        if not in_craft:
            continue
        out += ["", f"## {CRAFT_LABELS[craft]}"]
        for axis in AXES:
            group = sorted((u for u in in_craft if u.get("axis") == axis), key=unit_sort_key)
            if group:
                out += ["", f"### {AXIS_LABELS[axis]}"] + [line_of(u) for u in group]
    return out


def unit_head(u):
    form = u.get("form") or "any"
    return (f"- {u.get('rule')} — {MATURITY_LABELS.get(u.get('maturity'), u.get('maturity'))}، "
            f"قوة {u.get('strength')}، {FORM_LABELS.get(form, form)}")


def build_sheet(cid, card, units):
    status = status_of(card)
    head = [f"# دفتر مهارات: {name_of(card, cid)}", "", f"- الفرع: {cid}",
            f"- حالته: {CARD_LABELS.get(status, status)}"]
    if status == "proposed":
        acc = sorted((u for u in units if accepts(card, u)), key=lambda u: str(u.get("id")))
        lines = head + ["- آخر قرار: لا شيء بعد", f"- الوحدات: {len(acc)} مرشّحة.", "",
                        SHEET_NOTE, "", PREVIEW_NOTE]
        if not acc:
            return lines + ["", "لا وحدات بعد."], (0, 0, len(acc))
        lines += grouped_lines(acc, lambda u: f"{unit_head(u)}. ({short_id(u.get('id'))})")
        return lines, (0, 0, len(acc))
    active, excluded, dates = [], [], []
    for u in units:
        d = dest_for(u, cid)
        if d is None:
            continue
        if d.get("date"):
            dates.append(str(d["date"]))
        (active if d.get("status") in ACTIVE_DEST else excluded).append((u, d))
    cand = len(candidates(card, cid, units))
    lines = head + [f"- آخر قرار: {max(dates) if dates else 'لا شيء بعد'}",
                    f"- الوحدات: {len(active)} فاعلة، {len(excluded)} مستبعدة.", "", SHEET_NOTE]
    if not active and not excluded:
        return lines + ["", "لا وحدات بعد."], (0, 0, cand)
    dmap = {id(u): d for u, d in active}
    lines += grouped_lines([u for u, _ in active], lambda u: (
        f"{unit_head(u)}، {DEST_LABELS.get(dmap[id(u)].get('status'))}. ({short_id(u.get('id'))})"))
    if excluded:
        lines += ["", "## مستبعدة"]
        for u, d in sorted(excluded, key=lambda x: str(x[0].get("id"))):
            label = DEST_LABELS.get(d.get("status"))
            reason = f"{label}: {d['reason']}" if d.get("reason") else label
            lines.append(f"- {u.get('rule')} — {reason}. ({short_id(u.get('id'))})")
    return lines, (len(active), len(excluded), cand)


def cmd_sheets(root, args):
    cards, units, _, errors = load(root)
    if errors:
        return fail(errors)
    rows = ["# فهرس دفاتر الفروع", "",
            "| الفرع | المعرّف | الحالة | فاعلة | مستبعدة | مرشّحة بلا قرار |",
            "| --- | --- | --- | --- | --- | --- |"]
    for cid in sorted(cards):
        card = cards[cid]
        if not is_branch(card):
            continue
        lines, (a, b, c) = build_sheet(cid, card, units)
        rel = f"branches/{cid}/دفتر المهارات.md"
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        write_text(root / rel, "\n".join(lines) + "\n")
        print(f"كُتب {rel}")
        status = status_of(card)
        rows.append(f"| {name_of(card, cid)} | {cid} | {CARD_LABELS.get(status, status)} | {a} | {b} | {c} |")
    (root / "branches").mkdir(parents=True, exist_ok=True)
    write_text(root / "branches/الفهرس.md", "\n".join(rows) + "\n")
    print("كُتب branches/الفهرس.md")
    return 0


# ---------- main ----------

class ArabicParser(argparse.ArgumentParser):
    def error(self, message):
        print(f"خطأ في الأمر: {message}", file=sys.stderr)
        raise SystemExit(1)


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError, OSError):
            pass
    parser = ArabicParser(prog="distribute.py", description="ساعي الحصاد في البيدر.")
    parser.add_argument("--root", help="جذر البيدر")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help="افحص البيانات")
    p = sub.add_parser("plan", help="اعرض المرشّحات")
    p.add_argument("--json", action="store_true", help="مخرجات JSON")
    p = sub.add_parser("apply", help="سجّل القرارات")
    p.add_argument("decisions", help="ملف القرارات JSON")
    p.add_argument("--dry-run", action="store_true", help="تجربة بلا كتابة")
    sub.add_parser("sheets", help="ولّد دفاتر المهارات")
    try:
        args = parser.parse_args(argv)
    except SystemExit as e:
        return 0 if e.code in (0, None) else 1
    root = Path(args.root or os.environ.get("BAIDAR_ROOT") or Path(__file__).resolve().parent.parent)
    if not root.is_dir():
        print(f"الجذر غير موجود: {root}")
        return 1
    handler = {"check": cmd_check, "plan": cmd_plan, "apply": cmd_apply, "sheets": cmd_sheets}
    return handler[args.command](root, args)


if __name__ == "__main__":
    sys.exit(main())
