#!/usr/bin/env python3
"""Keep a log of loads and expenses in one JSON file and print it as a PDF.

  loadlog.py add    log.json entries.json   add loads and expenses
  loadlog.py edit   log.json L3 change.json change some fields of one entry
  loadlog.py remove log.json L3             delete one entry by its number
  loadlog.py show   log.json                print entries and totals
  loadlog.py pdf    log.json report.pdf     write the PDF, for one month with --month 2026-12
"""
import argparse
import json
import os
import re
import shutil
import sys
from collections import defaultdict
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from xml.sax.saxutils import escape

T = {
    "tr": dict(
        title="Yük ve gider defteri", made="Hazırlandığı gün: {}", loads="Yükler", expenses="Giderler",
        summary="Toplam", count="Yük sayısı", income="Yüklerden gelen", spent="Gider",
        left="Gelir eksi gider", loaded="Yüklü {}", empty="Boş {}", per="Toplam {} başına ücret",
        fuel="Tahmini yakıt", after="Yakıttan sonra", others="Diğer giderler", pending="Ücreti yazılmamış yük",
        gap="Ücreti yazılmamış yüklerin gideri sayıldı, geliri sayılmadı.",
        est="Yakıt, {} mpg ve galonu {} {} ile tahmindir. Yol uzunlukları yaklaşıktır.", months="Aylara göre", month="Ay",
        bycat="Türüne göre gider", no="No", date="Tarih", origin="Nereden", dest="Nereye",
        broker="Broker / müşteri", pay="Ücret", category="Tür", note="Açıklama", amount="Tutar",
        none="Henüz kayıt yok.", unknown="Tarih yok",
        foot="Gelir eksi gider kasa hesabıdır, vergi hesabı değildir.",
        undated="Tarihi bilinmeyen {} {} bu aya katılmadı.",
        names="Oca Şub Mar Nis May Haz Tem Ağu Eyl Eki Kas Ara".split(),
        cats=dict(fuel="Yakıt", toll="Geçiş ücreti", repair="Tamir", maintenance="Bakım", insurance="Sigorta",
                  parking="Park", vehicle_payment="Araç taksiti", permits="İzin ve ruhsat", phone="Telefon",
                  food="Yemek", lodging="Konaklama", fees="Komisyon ve kesinti", other="Diğer")),
    "en": dict(
        title="Load and expense log", made="Prepared on {}", loads="Loads", expenses="Expenses",
        summary="Total", count="Number of loads", income="Income from loads", spent="Expenses",
        left="Income minus expenses", loaded="Loaded {}", empty="Empty {}", per="Pay per {}, loaded and empty",
        fuel="Estimated fuel", after="After fuel", others="Other expenses", pending="Loads with no pay entered",
        gap="Loads with no pay entered count as cost but not as income.",
        est="Fuel is an estimate at {} mpg and {} {} a gallon. Distances are approximate.", months="By month", month="Month",
        bycat="Expenses by category", no="No.", date="Date", origin="From", dest="To",
        broker="Broker / customer", pay="Pay", category="Category", note="Description", amount="Amount",
        none="No entries yet.", unknown="No date", foot="Income minus expenses is a cash figure, not a tax figure.",
        undated="{} {} with no date is not counted in this month.",
        names="Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(),
        cats=dict(fuel="Fuel", toll="Tolls", repair="Repair", maintenance="Maintenance", insurance="Insurance",
                  parking="Parking", vehicle_payment="Van payment", permits="Permits", phone="Phone",
                  food="Food", lodging="Lodging", fees="Fees", other="Other")),
}
FIELDS = {"loads": ["date", "from", "to", "pay", "miles", "empty_miles", "broker", "note"],
          "expenses": ["date", "category", "amount", "note"]}
AMOUNT = {"loads": "pay", "expenses": "amount"}
SETTINGS = {"language": "tr", "currency": "USD", "distance_unit": "mil", "fuel": "receipts", "mpg": "", "fuel_price": ""}


class LogError(Exception):
    """A problem to resolve with the user. Nothing has been saved."""


def number(value, name, places=2):
    try:
        result = Decimal(str(value)) if not isinstance(value, bool) else None
    except InvalidOperation:
        result = None
    if result is None or not result.is_finite() or result <= 0 or result != round(result, places):
        raise LogError(f"{name}: {value!r} must be a plain number above zero, such as 850 or 850.50.")
    return str(result)


def when(value, name):
    """A full date, a month when the day is unknown, or empty when neither is known."""
    if value in (None, ""):
        return ""
    try:
        if re.fullmatch(r"\d{4}-\d{2}", str(value)):
            date.fromisoformat(f"{value}-01")
            return value
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(value)):
            date.fromisoformat(value)
            return value
    except ValueError:
        pass
    raise LogError(f"{name}: write {value!r} as YYYY-MM-DD, or YYYY-MM if the day is unknown.")


def clean(kind, entry):
    if not isinstance(entry, dict):
        raise LogError(f"{kind}: each entry must be a JSON object.")
    unknown = set(entry) - set(FIELDS[kind])
    if unknown:
        raise LogError(f"{kind}: unknown field(s) {', '.join(sorted(unknown))}. Use {', '.join(FIELDS[kind])}.")
    result = {k: str(entry.get(k) or "").strip() for k in FIELDS[kind]}
    result["date"] = when(entry.get("date"), "date")
    # A load may wait for its pay, written as null, but leaving the field out is a mistake.
    if kind == "expenses" or entry.get("pay", "") is not None:
        result[AMOUNT[kind]] = number(entry.get(AMOUNT[kind]), AMOUNT[kind])
    for key in ("miles", "empty_miles"):
        if kind == "loads" and str(entry.get(key) or "") not in ("", "0"):
            result[key] = number(entry[key], key, 1)
    if kind == "expenses" and result["category"] not in T["en"]["cats"]:
        raise LogError(f"category: {result['category']!r} is not one of {', '.join(T['en']['cats'])}.")
    return result


def finish(log, kind, entry):
    """Fix the fuel estimate on the load, so a later change of price does not rewrite old trips."""
    if kind == "loads":
        far = sum(Decimal(entry[k] or 0) for k in ("miles", "empty_miles"))
        entry["fuel"] = ""
        if log["fuel"] == "estimate" and far:
            entry["fuel"] = str((far / Decimal(log["mpg"]) * Decimal(log["fuel_price"])).quantize(Decimal("0.01"), ROUND_HALF_UP))
    elif entry["category"] == "fuel" and any(e["fuel"] for e in log["loads"]):
        raise LogError("This log estimates fuel from the miles, so a fuel receipt would count it twice. "
                       "Ask the user which one to keep.")
    return entry


def read(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"), parse_float=Decimal)
    except (OSError, ValueError) as error:
        raise LogError(f"Cannot read {path}: {error}")


def open_log(path, new=False):
    if new and not Path(path).exists():
        return {**SETTINGS, "last": {"L": 0, "E": 0},
                "loads": [], "expenses": []}
    return read(path)


def save(path, log):
    path = Path(path)
    if path.exists():
        shutil.copy2(path, f"{path}.bak")
    tmp = Path(f"{path}.tmp")
    tmp.write_text(json.dumps(log, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def add(args):
    log, data = open_log(args.log, new=True), read(args.entries)
    if not isinstance(data, dict) or set(data) - {"loads", "expenses", *SETTINGS}:
        raise LogError(f"The entries file holds loads, expenses, {', '.join(SETTINGS)} only.")
    for key in ("mpg", "fuel_price"):
        if key in data:
            data[key] = number(data[key], key, 3)
    for key in SETTINGS:
        if data.get(key, log[key]) != log[key] and (log["loads"] or log["expenses"]) and key in ("currency", "distance_unit", "fuel"):
            raise LogError(f"{key}: this log already uses {log[key]}. Start another log for {data[key]}.")
        log[key] = data.get(key, log[key])
    if log["language"] not in T:
        raise LogError(f"language: use {' or '.join(T)}.")
    if log["fuel"] not in ("receipts", "estimate") or log["fuel"] == "estimate" and not (log["mpg"] and log["fuel_price"]):
        raise LogError("fuel: use receipts, or estimate together with mpg and fuel_price.")
    added = []
    for kind, letter in (("loads", "L"), ("expenses", "E")):
        for entry in data.get(kind, []):
            entry = clean(kind, entry)
            twin = next((o for o in log[kind] if all(o[k].casefold() == entry[k].casefold() for k in FIELDS[kind]
                                                      if k != "note")), None)
            if twin and not args.allow_duplicate:
                raise LogError(f"This looks the same as {twin['id']}: {entry}. Ask the user; "
                               "use --allow-duplicate if it is a separate one.")
            log["last"][letter] += 1
            entry = {"id": f"{letter}{log['last'][letter]}", **finish(log, kind, entry)}
            log[kind].append(entry)
            added.append(entry["id"])
    save(args.log, log)
    print("Added", ", ".join(added) or "nothing")
    show(args)


def pick(log, wanted):
    for kind in FIELDS:
        for entry in log[kind]:
            if entry["id"].casefold() == wanted.casefold():
                return kind, entry
    raise LogError(f"There is no entry {wanted}.")


def remove(args):
    log = open_log(args.log)
    kind, entry = pick(log, args.id)
    log[kind].remove(entry)
    save(args.log, log)
    print("Removed", entry)
    show(args)


def edit(args):
    log, change = open_log(args.log), read(args.change)
    kind, entry = pick(log, args.id)
    if not isinstance(change, dict):
        raise LogError("The change file holds one JSON object with the fields to change.")
    old = {k: entry[k] for k in FIELDS[kind]}
    if kind == "loads" and not old["pay"]:
        old["pay"] = None
    new = clean(kind, {**old, **change})
    if kind == "expenses" or {"miles", "empty_miles"} & set(change):
        new = finish(log, kind, new)
    entry.update(new)
    save(args.log, log)
    print("Changed", entry["id"])
    show(args)


def ordered(entries):
    return sorted(entries, key=lambda e: (e["date"] == "", e["date"], int(e["id"][1:])))


def totals(log):
    dec = lambda e, k: Decimal(e[k] or 0)
    loads, spends = log["loads"], log["expenses"]
    months = defaultdict(lambda: [0, Decimal(0), Decimal(0)])
    cats = defaultdict(lambda: Decimal(0))
    for e in loads:
        month = months[e["date"][:7]]
        month[0] += 1
        month[1] += dec(e, "pay")
        month[2] += dec(e, "fuel")
    for e in spends:
        months[e["date"][:7]][2] += dec(e, "amount")
        cats[e["category"]] += dec(e, "amount")
    s = {k: sum((dec(e, f) for e in loads), Decimal(0)) for k, f in
         (("income", "pay"), ("fuel", "fuel"), ("miles", "miles"), ("empty", "empty_miles"))}
    s["other"] = sum((dec(e, "amount") for e in spends), Decimal(0))
    s["left"] = s["income"] - s["fuel"] - s["other"]
    s["pending"] = sum(not e["pay"] for e in loads)
    known = [e for e in loads if e["pay"] and e["miles"]]
    far = sum((dec(e, "miles") + dec(e, "empty_miles") for e in known), Decimal(0))
    s["rate"] = sum(dec(e, "pay") for e in known) / far if far else None
    s["months"] = sorted(months.items(), key=lambda m: (m[0] == "", m[0]))
    s["cats"] = sorted(cats.items(), key=lambda c: -c[1])
    return s


def show(args):
    log = open_log(args.log)
    s = totals(log)
    for kind in FIELDS:
        for e in ordered(log[kind]):
            print("  ".join(str(v) for v in e.values() if v))
    print(f"{len(log['loads'])} loads ({s['pending']} without pay), {s['miles']:,} loaded + {s['empty']:,} empty "
          f"{log['distance_unit']}, income {s['income']:,.2f}, estimated fuel {s['fuel']:,.2f}, "
          f"expenses {s['other']:,.2f}, left {s['left']:,.2f} {log['currency']}")


def pdf(args):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, LETTER
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import CondPageBreak, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table

    log = open_log(args.log)
    w, undated = T[log["language"]], Decimal(0)
    if args.month:
        if len(when(args.month, "--month")) != 7:
            raise LogError("--month: write it as YYYY-MM.")
        undated = sum((Decimal(e[AMOUNT[k]] or 0) for k in FIELDS for e in log[k] if not e["date"]), Decimal(0))
        log = {**log, **{k: [e for e in log[k] if e["date"][:7] == args.month] for k in FIELDS}}
        if not any(log[k] for k in FIELDS):
            raise LogError(f"Nothing is recorded for {args.month}.")
    s = totals(log)
    # Vera ships with reportlab and, unlike Helvetica, has the Turkish letters.
    pdfmetrics.registerFont(TTFont("Vera", "Vera.ttf"))
    pdfmetrics.registerFont(TTFont("VeraBd", "VeraBd.ttf"))
    glyphs = pdfmetrics.getFont("Vera").face.charToGlyph
    base = dict(fontName="Vera", fontSize=8.5, leading=11.5)
    style = {(bold, right): ParagraphStyle(f"s{bold}{right}", **{**base, "fontName": "VeraBd" if bold else "Vera"},
                                           alignment=2 if right else 0) for bold in (0, 1) for right in (0, 1)}
    title = ParagraphStyle("title", fontName="VeraBd", fontSize=17, leading=22)
    head = ParagraphStyle("head", fontName="VeraBd", fontSize=11.5, leading=15, spaceBefore=16, spaceAfter=5)
    grey = ParagraphStyle("grey", **{**base, "fontSize": 8}, textColor=colors.HexColor("#555555"))

    def p(value, bold=0, right=0):
        value = str(value)
        missing = {c for c in value if ord(c) not in glyphs}
        if missing:
            raise LogError(f"The PDF font cannot print {' '.join(missing)} in {value!r}. Write it another way.")
        return Paragraph(escape(value), style[bold, right])

    def cash(value):
        return f"{Decimal(value):,.2f}"

    def pretty(value):
        if not value:
            return w["unknown"]
        parts = value.split("-")
        return " ".join(([str(int(parts[2]))] if len(parts) == 3 else []) + [w["names"][int(parts[1]) - 1], parts[0]])

    doc = SimpleDocTemplate(args.out, pagesize=A4 if args.paper == "A4" else LETTER, leftMargin=36, rightMargin=36,
                            topMargin=40, bottomMargin=40, title=w["title"])
    width = doc.width - 12

    def table(header, rows, shares, numeric, last=None):
        data = [[p(h, 1, i in numeric) for i, h in enumerate(header)]]
        data += [[p(c, 0, i in numeric) for i, c in enumerate(row)] for row in rows]
        look = [("VALIGN", (0, 0), (-1, -1), "TOP"), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#DCE6F1")),
                ("LINEBELOW", (0, 1), (-1, -1), .4, colors.HexColor("#CCCCCC")),
                ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4)]
        if last:
            data.append([p(c, 1, i in numeric) for i, c in enumerate(last)])
            look.append(("LINEABOVE", (0, -1), (-1, -1), 1, colors.HexColor("#1F3864")))
        return Table(data, colWidths=[width * x / sum(shares) for x in shares], repeatRows=1, style=look)

    def section(name):
        return [CondPageBreak(90), Paragraph(name, head)]

    cur, unit = log["currency"], log["distance_unit"]
    story = [Paragraph(f"{w['title']}: {pretty(args.month)}" if args.month else w["title"], title)]
    if args.label:
        story.append(p(args.label, 1))
    story += [Paragraph(w["made"].format(pretty(date.today().isoformat())), grey), Spacer(1, 12)]
    facts = [(w["count"], len(log["loads"]))]
    if s["pending"]:
        facts.append((w["pending"], s["pending"]))
    if s["miles"]:
        facts += [(w["loaded"].format(unit), f"{s['miles']:,}"), (w["empty"].format(unit), f"{s['empty']:,}")]
    if s["rate"]:
        facts.append((w["per"].format(unit), f"{s['rate']:,.2f}"))
    facts.append((w["income"], cash(s["income"])))
    if s["fuel"]:
        facts.append((w["fuel"], cash(s["fuel"])))
    facts.append((w["others"] if s["fuel"] else w["spent"], cash(s["other"])))
    story.append(table([w["summary"], cur], facts, (3, 2), {1}, [w["left"], cash(s["left"])]))
    story += [Spacer(1, 4), Paragraph(w["foot"], grey)]
    if s["pending"]:
        story.append(Paragraph(w["gap"], grey))
    if s["fuel"]:
        story.append(Paragraph(w["est"].format(log["mpg"], cur, log["fuel_price"]), grey))
    if undated:
        story.append(Paragraph(w["undated"].format(cash(undated), cur), grey))
    if s["months"] and not args.month:
        story += section(w["months"])
        story.append(table([w["month"], w["count"], w["income"], w["spent"], w["left"]],
                           [[pretty(m), n, cash(i), cash(x), cash(i - x)] for m, (n, i, x) in s["months"]],
                           (2, 2, 2.4, 2, 2.4), {1, 2, 3, 4}))
    story += section(w["loads"])
    if log["loads"]:
        dist = lambda v: f"{Decimal(v):,}" if v else ""
        rows = [[e["id"], pretty(e["date"]), e["from"], e["to"], e["broker"], e["note"], dist(e["miles"]),
                 dist(e["empty_miles"]), cash(e["pay"]) if e["pay"] else "?", cash(e["fuel"]) if e["fuel"] else "",
                 cash(Decimal(e["pay"]) - Decimal(e["fuel"])) if e["pay"] and e["fuel"] else ""]
                for e in ordered(log["loads"])]
        header = [w["no"], w["date"], w["origin"], w["dest"], w["broker"], w["note"], w["loaded"].format(unit),
                  w["empty"].format(unit), w["pay"], w["cats"]["fuel"], w["after"]]
        last = [""] * 6 + [f"{s['miles']:,}", f"{s['empty']:,}", cash(s["income"]), cash(s["fuel"]), ""]
        shares = [.8, 1.9, 2.1, 2.1, 2, 2.1, 1.6, 1.3, 1.6, 1.5, 1.6]
        optional = (4, 5, 6, 7, 9, 10)
        keep = [i for i in range(11) if i not in optional or any(r[i] for r in rows)]  # drop unused columns
        story.append(table([header[i] for i in keep], [[r[i] for i in keep] for r in rows], [shares[i] for i in keep],
                           {n for n, i in enumerate(keep) if i > 5}, [last[i] for i in keep]))
    else:
        story.append(p(w["none"]))
    story += section(w["expenses"])
    if log["expenses"]:
        story.append(table([w["no"], w["date"], w["category"], w["note"], f"{w['amount']} ({cur})"],
                           [[e["id"], pretty(e["date"]), w["cats"][e["category"]], e["note"], cash(e["amount"])]
                            for e in ordered(log["expenses"])], (.8, 1.8, 2.4, 5, 2), {4},
                           ["", "", "", "", cash(s["other"])]))
        story.append(KeepTogether([Paragraph(w["bycat"], head), table(
            [w["category"], f"{w['amount']} ({cur})"], [[w["cats"][c], cash(a)] for c, a in s["cats"]], (3, 2), {1})]))
    else:
        story.append(p(w["none"]))

    def page(canvas, d):
        canvas.setFont("Vera", 8)
        canvas.drawRightString(d.pagesize[0] - 42, 24, str(d.page))
    doc.build(story, onFirstPage=page, onLaterPages=page)
    print(f"Saved {args.out}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(required=True)
    for name, func, extra in (("add", add, "entries"), ("edit", edit, "id"), ("remove", remove, "id"), ("show", show, None), ("pdf", pdf, "out")):
        cmd = sub.add_parser(name)
        cmd.add_argument("log")
        if extra:
            cmd.add_argument(extra)
        if name == "edit":
            cmd.add_argument("change")
        if name == "add":
            cmd.add_argument("--allow-duplicate", action="store_true")
        if name == "pdf":
            cmd.add_argument("--paper", choices=["LETTER", "A4"], default="LETTER")
            cmd.add_argument("--month", help="only this month, YYYY-MM")
            cmd.add_argument("--label", help="a line under the title")
        cmd.set_defaults(func=func)
    args = parser.parse_args()
    try:
        args.func(args)
    except LogError as error:
        sys.exit(f"Stopped: {error}")


if __name__ == "__main__":
    main()
