#!/usr/bin/env python3
"""Keep a log of loads and expenses in one JSON file and print it as a PDF.

  loadlog.py add    log.json entries.json   add loads and expenses
  loadlog.py remove log.json L3             delete one entry by its number
  loadlog.py show   log.json                print entries and totals
  loadlog.py pdf    log.json report.pdf     write the PDF
"""
import argparse
import json
import os
import re
import shutil
import sys
from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from xml.sax.saxutils import escape

T = {
    "tr": dict(
        title="Yük ve gider defteri", made="Hazırlandığı gün: {}", loads="Yükler", expenses="Giderler",
        summary="Toplam", count="Yük sayısı", income="Yüklerden gelen", spent="Gider",
        left="Gelir eksi gider", miles="Yol", per="{} başına ücret (yolu yazılı yükler)", months="Aylara göre", month="Ay",
        bycat="Türüne göre gider", no="No", date="Tarih", origin="Nereden", dest="Nereye",
        broker="Broker / müşteri", pay="Ücret", category="Tür", note="Açıklama", amount="Tutar",
        none="Henüz kayıt yok.", unknown="Tarih yok",
        foot="Gelir eksi gider kasa hesabıdır, vergi hesabı değildir.",
        names="Oca Şub Mar Nis May Haz Tem Ağu Eyl Eki Kas Ara".split(),
        cats=dict(fuel="Yakıt", toll="Geçiş ücreti", repair="Tamir", maintenance="Bakım", insurance="Sigorta",
                  parking="Park", vehicle_payment="Araç taksiti", permits="İzin ve ruhsat", phone="Telefon",
                  food="Yemek", lodging="Konaklama", fees="Komisyon ve kesinti", other="Diğer")),
    "en": dict(
        title="Load and expense log", made="Prepared on {}", loads="Loads", expenses="Expenses",
        summary="Total", count="Number of loads", income="Income from loads", spent="Expenses",
        left="Income minus expenses", miles="Distance", per="Pay per {} (loads with a distance)", months="By month", month="Month",
        bycat="Expenses by category", no="No.", date="Date", origin="From", dest="To",
        broker="Broker / customer", pay="Pay", category="Category", note="Description", amount="Amount",
        none="No entries yet.", unknown="No date", foot="Income minus expenses is a cash figure, not a tax figure.",
        names="Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(),
        cats=dict(fuel="Fuel", toll="Tolls", repair="Repair", maintenance="Maintenance", insurance="Insurance",
                  parking="Parking", vehicle_payment="Van payment", permits="Permits", phone="Phone",
                  food="Food", lodging="Lodging", fees="Fees", other="Other")),
}
FIELDS = {"loads": ["date", "from", "to", "pay", "miles", "broker", "note"],
          "expenses": ["date", "category", "amount", "note"]}
AMOUNT = {"loads": "pay", "expenses": "amount"}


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
    result[AMOUNT[kind]] = number(entry.get(AMOUNT[kind]), AMOUNT[kind])
    if kind == "loads" and result["miles"]:
        result["miles"] = number(entry["miles"], "miles", 1)
    if kind == "expenses" and result["category"] not in T["en"]["cats"]:
        raise LogError(f"category: {result['category']!r} is not one of {', '.join(T['en']['cats'])}.")
    return result


def read(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"), parse_float=Decimal)
    except (OSError, ValueError) as error:
        raise LogError(f"Cannot read {path}: {error}")


def open_log(path, new=False):
    if new and not Path(path).exists():
        return {"language": "tr", "currency": "USD", "distance_unit": "mil", "last": {"L": 0, "E": 0},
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
    settings = ("language", "currency", "distance_unit")
    if not isinstance(data, dict) or set(data) - {"loads", "expenses", *settings}:
        raise LogError("The entries file holds loads, expenses, language, currency and distance_unit only.")
    for key in settings:
        if data.get(key, log[key]) != log[key] and (log["loads"] or log["expenses"]) and key != "language":
            raise LogError(f"{key}: this log already uses {log[key]}. Start another log for {data[key]}.")
        log[key] = data.get(key, log[key])
    if log["language"] not in T:
        raise LogError(f"language: use {' or '.join(T)}.")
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
            entry = {"id": f"{letter}{log['last'][letter]}", **entry}
            log[kind].append(entry)
            added.append(entry["id"])
    save(args.log, log)
    print("Added", ", ".join(added) or "nothing")
    show(args)


def remove(args):
    log = open_log(args.log)
    for kind in FIELDS:
        for entry in log[kind]:
            if entry["id"].casefold() == args.id.casefold():
                log[kind].remove(entry)
                save(args.log, log)
                print("Removed", entry)
                return show(args)
    raise LogError(f"There is no entry {args.id}.")


def ordered(entries):
    return sorted(entries, key=lambda e: (e["date"] == "", e["date"], int(e["id"][1:])))


def totals(log):
    total = {k: sum((Decimal(e[AMOUNT[k]]) for e in log[k]), Decimal(0)) for k in FIELDS}
    months = defaultdict(lambda: [0, Decimal(0), Decimal(0)])
    cats = defaultdict(lambda: Decimal(0))
    for e in log["loads"]:
        months[e["date"][:7]][0] += 1
        months[e["date"][:7]][1] += Decimal(e["pay"])
    for e in log["expenses"]:
        months[e["date"][:7]][2] += Decimal(e["amount"])
        cats[e["category"]] += Decimal(e["amount"])
    driven = [e for e in log["loads"] if e["miles"]]
    miles = sum((Decimal(e["miles"]) for e in driven), Decimal(0))
    return {"income": total["loads"], "spent": total["expenses"], "miles": miles,
            "rate": sum(Decimal(e["pay"]) for e in driven) / miles if miles else None,
            "months": sorted(months.items(), key=lambda m: (m[0] == "", m[0])),
            "cats": sorted(cats.items(), key=lambda c: -c[1])}


def show(args):
    log = open_log(args.log)
    s = totals(log)
    for kind in FIELDS:
        for e in ordered(log[kind]):
            print("  ".join(str(v) for v in e.values() if v))
    print(f"{len(log['loads'])} loads, income {s['income']:,.2f}, expenses {s['spent']:,.2f}, "
          f"left {s['income'] - s['spent']:,.2f} {log['currency']}")


def pdf(args):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, LETTER
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import CondPageBreak, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table

    log = open_log(args.log)
    w, s = T[log["language"]], totals(log)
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
    story = [Paragraph(w["title"], title)]
    if args.label:
        story.append(p(args.label, 1))
    story += [Paragraph(w["made"].format(pretty(date.today().isoformat())), grey), Spacer(1, 12)]
    facts = [(w["count"], len(log["loads"])), (w["income"], cash(s["income"])), (w["spent"], cash(s["spent"]))]
    if s["miles"]:
        facts += [(w["miles"], f"{s['miles']:,} {unit}"), (w["per"].format(unit).capitalize(), f"{s['rate']:,.2f}")]
    story.append(table([w["summary"], cur], facts, (3, 2), {1}, [w["left"], cash(s["income"] - s["spent"])]))
    story += [Spacer(1, 4), Paragraph(w["foot"], grey)]
    if s["months"]:
        story += section(w["months"])
        story.append(table([w["month"], w["count"], w["income"], w["spent"], w["left"]],
                           [[pretty(m), n, cash(i), cash(x), cash(i - x)] for m, (n, i, x) in s["months"]],
                           (2, 2, 2.4, 2, 2.4), {1, 2, 3, 4}))
    story += section(w["loads"])
    if log["loads"]:
        rows = [[e["id"], pretty(e["date"]), e["from"], e["to"], e["broker"], e["note"],
                 f"{Decimal(e['miles']):,}" if e["miles"] else "", cash(e["pay"])] for e in ordered(log["loads"])]
        header = [w["no"], w["date"], w["origin"], w["dest"], w["broker"], w["note"], unit.capitalize(),
                  f"{w['pay']} ({cur})"]
        last = [""] * 6 + [f"{s['miles']:,}" if s["miles"] else "", cash(s["income"])]
        shares = [.8, 1.8, 2.2, 2.2, 2.2, 2.2, 1, 1.7]
        keep = [i for i in range(8) if i not in (4, 5, 6) or any(r[i] for r in rows)]  # drop unused columns
        story.append(table([header[i] for i in keep], [[r[i] for i in keep] for r in rows], [shares[i] for i in keep],
                           {n for n, i in enumerate(keep) if i > 5}, [last[i] for i in keep]))
    else:
        story.append(p(w["none"]))
    story += section(w["expenses"])
    if log["expenses"]:
        story.append(table([w["no"], w["date"], w["category"], w["note"], f"{w['amount']} ({cur})"],
                           [[e["id"], pretty(e["date"]), w["cats"][e["category"]], e["note"], cash(e["amount"])]
                            for e in ordered(log["expenses"])], (.8, 1.8, 2.4, 5, 2), {4},
                           ["", "", "", "", cash(s["spent"])]))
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
    for name, func, extra in (("add", add, "entries"), ("remove", remove, "id"), ("show", show, None), ("pdf", pdf, "out")):
        cmd = sub.add_parser(name)
        cmd.add_argument("log")
        if extra:
            cmd.add_argument(extra)
        if name == "add":
            cmd.add_argument("--allow-duplicate", action="store_true")
        if name == "pdf":
            cmd.add_argument("--paper", choices=["LETTER", "A4"], default="LETTER")
            cmd.add_argument("--label", help="a line under the title")
        cmd.set_defaults(func=func)
    args = parser.parse_args()
    try:
        args.func(args)
    except LogError as error:
        sys.exit(f"Stopped: {error}")


if __name__ == "__main__":
    main()
