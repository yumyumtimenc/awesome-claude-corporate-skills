#!/usr/bin/env python3
"""Invoice delivered loads, track what is unpaid, and record van expenses.

One Excel workbook is the source of truth. Every command reads it, changes it,
and keeps a .bak copy of the previous version. Run with --help for the commands.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from xml.sax.saxutils import escape

from openpyxl import Workbook, load_workbook
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

LAST_ROW = 5000  # summary formulas read down to this row
CENT = Decimal("0.01")
CATEGORIES = ["fuel", "toll", "repair", "maintenance", "insurance", "parking",
              "vehicle_payment", "permits", "phone", "fees", "other"]

# key, English header, Turkish header, kind, width. Kind "f" cells are formulas.
INVOICE_COLS = [
    ("number", "Invoice no.", "Fatura no", "t", 13),
    ("date", "Invoice date", "Fatura tarihi", "d", 13),
    ("due", "Due date", "Son ödeme tarihi", "f", 16),
    ("customer", "Customer", "Müşteri", "t", 26),
    ("load_ref", "Load no.", "Yük no", "t", 14),
    ("total", "Total", "Toplam", "f", 13),
    ("paid", "Paid", "Ödenen", "f", 13),
    ("balance", "Balance", "Kalan", "f", 13),
    ("status", "Status", "Durum", "f", 13),
    ("days_late", "Days late", "Geciken gün", "f", 12),
    ("linehaul", "Linehaul", "Taşıma ücreti", "m", 14),
    ("fuel_surcharge", "Fuel surcharge", "Yakıt ek ücreti", "m", 15),
    ("detention", "Detention", "Bekleme ücreti", "m", 15),
    ("other", "Other charge", "Diğer ücret", "m", 13),
    ("other_note", "Other charge for", "Diğer ücret açıklaması", "t", 24),
    ("subtotal", "Subtotal", "Ara toplam", "f", 13),
    ("tax_rate", "Tax rate", "Vergi oranı", "p", 11),
    ("tax", "Tax", "Vergi", "f", 12),
    ("terms_days", "Terms (days)", "Vade (gün)", "i", 12),
    ("bill_to", "Bill-to address", "Fatura adresi", "t", 34),
    ("pickup", "Pickup", "Yükleme yeri", "t", 22),
    ("pickup_date", "Pickup date", "Yükleme tarihi", "d", 14),
    ("delivery", "Delivery", "Teslim yeri", "t", 22),
    ("delivery_date", "Delivery date", "Teslim tarihi", "d", 14),
    ("documents", "Documents sent", "Eklenen belgeler", "t", 26),
    ("void", "Void (x)", "İptal (x)", "t", 10),
]
PAYMENT_COLS = [
    ("date", "Date received", "Ödeme tarihi", "d", 14),
    ("number", "Invoice no.", "Fatura no", "t", 13),
    ("amount", "Amount", "Tutar", "m", 13),
    ("method", "Method", "Ödeme şekli", "t", 16),
    ("note", "Note", "Not", "t", 34),
]
EXPENSE_COLS = [
    ("date", "Date", "Tarih", "d", 13),
    ("category", "Category", "Tür", "t", 18),
    ("vendor", "Vendor", "Satıcı", "t", 24),
    ("description", "Description", "Açıklama", "t", 32),
    ("amount", "Amount paid", "Ödenen tutar", "m", 14),
    ("load_ref", "Load no.", "Yük no", "t", 14),
    ("odometer", "Odometer", "Araç sayacı", "n", 16),
    ("quantity", "Fuel quantity", "Yakıt miktarı", "n", 14),
    ("unit", "Fuel unit", "Yakıt birimi", "t", 13),
    ("receipt", "Receipt file", "Fiş dosyası", "t", 30),
]
SETTINGS = [
    ("language", "Workbook language", "Tablo dili"),
    ("invoice_language", "Invoice language", "Fatura dili"),
    ("currency", "Currency code", "Para birimi kodu"),
    ("tax_rate", "Default tax rate", "Varsayılan vergi oranı"),
    ("tax_name", "Tax name on invoice", "Faturadaki vergi adı"),
    ("terms_days", "Default payment terms (days)", "Varsayılan vade (gün)"),
    ("invoice_prefix", "Invoice number prefix", "Fatura no öneki"),
    ("next_number", "First invoice number", "İlk fatura numarası"),
    ("business_name", "Business name", "İşletme adı"),
    ("business_address", "Business address", "İşletme adresi"),
    ("business_contact", "Phone / email", "Telefon / e-posta"),
    ("business_ids", "Registration numbers", "Kayıt numaraları"),
    ("payment_details", "How to pay", "Ödeme bilgisi"),
    ("report_year", "Year in monthly table", "Aylık tablonun yılı"),
    ("as_of", "Overdue as of", "Gecikme hesabı tarihi"),
]
T = {
    "en": dict(
        sheets=["Summary", "Invoices", "Payments", "Expenses", "Settings"],
        paid="Paid", overdue="Overdue", partial="Part paid", open="Open", void="Void",
        cats=dict(fuel="Fuel", toll="Tolls", repair="Repair", maintenance="Maintenance",
                  insurance="Insurance", parking="Parking", vehicle_payment="Van payment",
                  permits="Permits", phone="Phone", fees="Fees", other="Other"),
        title="Van business summary", all_time="All records", amount="Amount", invoiced="Invoiced",
        received="Received", unpaid="Unpaid", overdue_amt="Of which overdue", expenses="Expenses",
        cash="Received minus expenses", aging="Unpaid by age", not_due="Not due yet",
        d1="1-30 days late", d2="31-60 days late", d3="61-90 days late", d4="Over 90 days late",
        by_cat="Expenses by category", month="Month", total="Total", currency="Currency",
        note="Received minus expenses is a cash figure, not taxable profit.",
        INVOICE="INVOICE", number="Invoice no.", date="Invoice date", due="Due date",
        load="Load no.", bill_to="Bill to", pickup="Pickup", delivery="Delivery",
        desc="Description", linehaul="Linehaul", fuel_surcharge="Fuel surcharge",
        detention="Detention", other="Other", subtotal="Subtotal", tax="Tax",
        due_total="Amount due", pay="How to pay", docs="Documents sent",
        terms="Payment terms: {} days from the invoice date."),
    "tr": dict(
        sheets=["Özet", "Faturalar", "Ödemeler", "Giderler", "Ayarlar"],
        paid="Ödendi", overdue="Gecikti", partial="Kısmi ödendi", open="Bekliyor", void="İptal",
        cats=dict(fuel="Yakıt", toll="Geçiş ücreti", repair="Tamir", maintenance="Bakım",
                  insurance="Sigorta", parking="Park", vehicle_payment="Araç taksiti",
                  permits="İzin ve ruhsat", phone="Telefon", fees="Komisyon ve kesinti", other="Diğer"),
        title="Van işi özeti", all_time="Tüm kayıtlar", amount="Tutar", invoiced="Kesilen fatura",
        received="Gelen ödeme", unpaid="Ödenmemiş", overdue_amt="Bunun gecikeni", expenses="Gider",
        cash="Gelen ödeme eksi gider", aging="Ödenmemiş tutarın yaşı", not_due="Vadesi gelmedi",
        d1="1-30 gün gecikti", d2="31-60 gün gecikti", d3="61-90 gün gecikti",
        d4="90 günden fazla gecikti", by_cat="Türüne göre gider", month="Ay", total="Toplam",
        currency="Para birimi",
        note="Gelen ödeme eksi gider kasa hesabıdır, vergiye esas kâr değildir.",
        INVOICE="FATURA", number="Fatura no", date="Fatura tarihi", due="Son ödeme tarihi",
        load="Yük no", bill_to="Alıcı", pickup="Yükleme", delivery="Teslim",
        desc="Açıklama", linehaul="Taşıma ücreti", fuel_surcharge="Yakıt ek ücreti",
        detention="Bekleme ücreti", other="Diğer", subtotal="Ara toplam", tax="Vergi",
        due_total="Ödenecek tutar", pay="Ödeme bilgisi", docs="Eklenen belgeler",
        terms="Vade: fatura tarihinden itibaren {} gün."),
}
MONEY_FMT = "#,##0.00"
FORMATS = {"m": MONEY_FMT, "d": "yyyy-mm-dd", "p": "0.00%", "n": "#,##0.##", "i": "0", "t": "@"}


class BookError(Exception):
    """A problem the user has to resolve. Nothing has been saved."""


# ---------- values ----------

def number(value, name, minimum=None):
    if isinstance(value, bool) or value is None or value == "":
        raise BookError(f"{name}: a number is required.")
    try:
        result = Decimal(str(value))
    except InvalidOperation:
        result = None
    if result is None or not result.is_finite():
        raise BookError(f"{name}: {value!r} is not a plain number (write 1250.50, no symbols or commas).")
    if minimum is not None and result < minimum:
        raise BookError(f"{name}: {value} is below {minimum}.")
    return result


def money(value, name, minimum=None):
    result = number(value, name, minimum)
    if result != result.quantize(CENT):
        raise BookError(f"{name}: {value} has more than two decimals.")
    return result.quantize(CENT)


def whole(value, name, minimum=0):
    result = number(value, name, minimum)
    if result != result.to_integral_value():
        raise BookError(f"{name}: {value} must be a whole number.")
    return int(result)


def rate(value, name="tax_rate"):
    result = number(value, name, 0)
    if result >= 1:
        raise BookError(f"{name}: write 20% as 0.20, not {value}.")
    return result


def day(value, name):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(value or "")):
        raise BookError(f"{name}: {value!r} must be written YYYY-MM-DD.")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise BookError(f"{name}: {value} is not a real date.")


def text(value, name=None):
    result = "" if value is None else str(value).strip()
    if name and not result:
        raise BookError(f"{name}: this is required.")
    return result


def cents(value):
    return value.quantize(CENT, ROUND_HALF_UP)


def same(a, b):
    return text(a).casefold() == text(b).casefold()


def check_keys(data, allowed, what):
    if not isinstance(data, dict):
        raise BookError(f"{what}: expected a JSON object.")
    unknown = sorted(set(data) - set(allowed))
    if unknown:
        raise BookError(f"{what}: unknown field(s) {', '.join(unknown)}. Allowed: {', '.join(allowed)}.")


# ---------- workbook ----------

class Book:
    def __init__(self, path, wb):
        self.path, self.wb = Path(path), wb
        for lang, words in T.items():
            if all(s in wb.sheetnames for s in words["sheets"]):
                self.lang, self.words = lang, words
                break
        else:
            raise BookError(f"{path} was not made by this skill, or a sheet was renamed.")
        names = self.words["sheets"]
        self.summary, self.inv, self.pay, self.exp, self.set = (wb[n] for n in names)
        for ws, cols in ((self.inv, INVOICE_COLS), (self.pay, PAYMENT_COLS), (self.exp, EXPENSE_COLS)):
            expected = [c[1 if self.lang == "en" else 2] for c in cols]
            if [c.value for c in ws[1]][:len(cols)] != expected:
                raise BookError(f"Sheet {ws.title}: the columns were moved or renamed. Put them back first.")
        self.settings = {k: self.set.cell(i, 2).value for i, (k, *_) in enumerate(SETTINGS, 2)}

    @classmethod
    def open(cls, path):
        if not Path(path).exists():
            raise BookError(f"{path} does not exist. Create it with init.")
        return cls(path, load_workbook(path))

    @staticmethod
    def rows(ws, cols):
        """Yield (row number, {key: value}) for each row that has any input."""
        inputs = [i for i, c in enumerate(cols) if c[3] != "f"]
        for r, values in enumerate(ws.iter_rows(min_row=2, max_col=len(cols), values_only=True), 2):
            if any(values[i] not in (None, "") for i in inputs):
                yield r, {c[0]: values[i] for i, c in enumerate(cols)}

    def append(self, ws, cols, record):
        used = [r for r, _ in self.rows(ws, cols)]
        r = (max(used) if used else 1) + 1
        if r > LAST_ROW:
            raise BookError(f"Sheet {ws.title} is full ({LAST_ROW} rows). Start a new workbook.")
        for c, (key, _, _, kind, _) in enumerate(cols, 1):
            if kind != "f":
                put(ws.cell(r, c), record.get(key), kind)

    def payments(self):
        paid = defaultdict(lambda: Decimal(0))
        for r, p in self.rows(self.pay, PAYMENT_COLS):
            where = f"{self.pay.title} row {r}"
            day(p["date"], f"{where} date")
            paid[text(p["number"], f"{where} invoice no.")] += money(p["amount"], f"{where} amount")
        return paid

    def invoices(self):
        """Every invoice with its amounts worked out here, independent of Excel's formulas."""
        paid, result = self.payments(), []
        for r, v in self.rows(self.inv, INVOICE_COLS):
            where = f"{self.inv.title} row {r}"
            v["number"] = text(v["number"], f"{where} invoice no.")
            if any(i["number"] == v["number"] for i in result):
                raise BookError(f"{where}: invoice no. {v['number']} is used twice.")
            for key in ("date", "pickup_date", "delivery_date"):
                v[key] = day(v[key], f"{where} {key}")
            for key in ("linehaul", "fuel_surcharge", "detention", "other"):
                v[key] = money(v[key] or 0, f"{where} {key}")
            v["terms_days"] = whole(v["terms_days"], f"{where} terms")
            v["tax_rate"] = rate(v["tax_rate"], f"{where} tax rate")
            v["due"] = v["date"] + timedelta(days=v["terms_days"])
            v["is_void"] = bool(text(v["void"]))
            v["subtotal"] = v["linehaul"] + v["fuel_surcharge"] + v["detention"] + v["other"]
            v["tax"] = cents(v["subtotal"] * v["tax_rate"])
            v["total"] = Decimal(0) if v["is_void"] else v["subtotal"] + v["tax"]
            v["paid"] = paid[v["number"]]
            v["balance"] = v["total"] - v["paid"]
            result.append(v)
        orphans = set(paid) - {i["number"] for i in result}
        if orphans:
            raise BookError(f"{self.pay.title}: no invoice exists for {', '.join(sorted(orphans))}.")
        return result

    def expenses(self):
        result = []
        for r, e in self.rows(self.exp, EXPENSE_COLS):
            where = f"{self.exp.title} row {r}"
            e["date"] = day(e["date"], f"{where} date")
            e["amount"] = money(e["amount"], f"{where} amount")
            found = [k for k, label in self.words["cats"].items() if same(e["category"], label)]
            if not found:
                raise BookError(f"{where}: unknown category {e['category']!r}. "
                                f"Use one of: {', '.join(self.words['cats'].values())}.")
            e["category"] = found[0]
            result.append(e)
        return result

    def save(self):
        """Refresh formulas and save through a temporary file, so a failure leaves the old book intact."""
        self.invoices(), self.expenses()  # refuse to save unreadable rows
        write_formulas(self)
        write_summary(self)
        with tempfile.TemporaryDirectory(dir=self.path.parent) as tmp:
            new = Path(tmp) / "book.xlsx"
            self.wb.save(new)
            calculated = recalculate(new, Path(tmp))
            if self.path.exists():
                shutil.copy2(self.path, f"{self.path}.bak")
            try:
                os.replace(new, self.path)
            except PermissionError:
                raise BookError(f"{self.path} is open in Excel. Close it and run the command again.")
        if not calculated:
            print("Note: LibreOffice was not found, so totals appear once the file is opened in Excel. "
                  "File previews may show them blank until then.")


def put(cell, value, kind):
    cell.number_format = FORMATS[kind]
    if value in (None, ""):
        cell.value = None
    elif kind == "t":
        cell.value = str(value)
        cell.data_type = "s"  # text starting with "=" must never become a formula
        cell.alignment = Alignment(wrap_text="\n" in str(value), vertical="top", indent=1, horizontal="left")
    else:
        cell.value = float(value) if isinstance(value, Decimal) else value
        cell.alignment = Alignment(vertical="top", horizontal="left" if kind == "d" else "right")
    cell.font = Font(name="Arial", size=10, color="0000FF" if kind in "mpni" else "000000")


def recalculate(path, tmp):
    """Store calculated values with LibreOffice, if present, so previews show the totals."""
    office = shutil.which("soffice") or shutil.which("libreoffice")
    if not office:
        return False
    out = tmp / "out"
    try:
        subprocess.run([office, f"-env:UserInstallation={(tmp / 'profile').resolve().as_uri()}",
                        "--headless", "--convert-to", "xlsx", "--outdir", str(out), str(path)],
                       check=True, capture_output=True, timeout=120)
        values = load_workbook(out / path.name, data_only=True)
    except (subprocess.SubprocessError, OSError):
        return False
    errors = [f"{ws.title}!{c.coordinate} {c.value}" for ws in values for row in ws.iter_rows()
              for c in row if c.data_type == "e"]
    if errors:
        raise BookError("Formula errors, nothing saved: " + ", ".join(errors[:10]))
    os.replace(out / path.name, path)
    return True


def col(cols, key, row=None):
    letter = get_column_letter([c[0] for c in cols].index(key) + 1)
    return f"${letter}{row}" if row else f"${letter}$2:${letter}${LAST_ROW}"


def write_formulas(book):
    ws, w = book.inv, book.words
    settings = f"'{book.set.title}'!"
    as_of = f"{settings}$B${[s[0] for s in SETTINGS].index('as_of') + 2}"
    pay = f"'{book.pay.title}'!"
    for r, _ in book.rows(ws, INVOICE_COLS):
        c = lambda key: col(INVOICE_COLS, key, r)
        formulas = {
            "due": f"={c('date')}+{c('terms_days')}",
            "subtotal": f"={c('linehaul')}+{c('fuel_surcharge')}+{c('detention')}+{c('other')}",
            "tax": f"=ROUND({c('subtotal')}*{c('tax_rate')},2)",
            "total": f"=IF({c('void')}<>\"\",0,ROUND({c('subtotal')}+{c('tax')},2))",
            "paid": f"=SUMIF({pay}{col(PAYMENT_COLS, 'number')},{c('number')},{pay}{col(PAYMENT_COLS, 'amount')})",
            "balance": f"=ROUND({c('total')}-{c('paid')},2)",
            "status": f"=IF({c('void')}<>\"\",\"{w['void']}\",IF({c('balance')}<=0,\"{w['paid']}\","
                      f"IF({as_of}>{c('due')},\"{w['overdue']}\",IF({c('paid')}>0,\"{w['partial']}\",\"{w['open']}\"))))",
            "days_late": f"=IF({c('balance')}>0,MAX(0,{as_of}-{c('due')}),0)",
        }
        for i, (key, *_) in enumerate(INVOICE_COLS, 1):
            if key in formulas:
                cell = ws.cell(r, i, formulas[key])
                cell.number_format = {"due": "yyyy-mm-dd", "days_late": "0", "status": "General"}.get(key, MONEY_FMT)
                cell.font = Font(name="Arial", size=10, bold=key == "balance")
                cell.alignment = Alignment(vertical="top", indent=int(key == "status"),
                                           horizontal="left" if key in ("due", "status") else "right")


def write_summary(book):
    ws, w = book.summary, book.words
    if ws.max_row:
        ws.delete_rows(1, ws.max_row)
    inv, pay, exp = (f"'{s.title}'!" for s in (book.inv, book.pay, book.exp))
    I = lambda k: inv + col(INVOICE_COLS, k)
    P = lambda k: pay + col(PAYMENT_COLS, k)
    E = lambda k: exp + col(EXPENSE_COLS, k)
    row_of = {s[0]: i for i, s in enumerate(SETTINGS, 2)}
    ref = lambda k: f"'{book.set.title}'!$B${row_of[k]}"
    bold, normal = Font(name="Arial", size=10, bold=True), Font(name="Arial", size=10)
    band = PatternFill("solid", fgColor="DCE6F1")

    def line(r, values, font=normal, fill=None):
        for c, value in enumerate(values, 1):
            cell = ws.cell(r, c, value)
            cell.font = font
            if fill:
                cell.fill = fill
            if c > 1:
                cell.number_format = MONEY_FMT
                cell.alignment = Alignment(horizontal="right")

    ws.cell(1, 1, w["title"]).font = Font(name="Arial", size=14, bold=True)
    line(2, [w["currency"], f"={ref('currency')}"])
    line(4, [w["all_time"], w["amount"]], bold, band)
    late = f"{I('days_late')},\">0\""
    line(5, [w["invoiced"], f"=SUM({I('total')})"])
    line(6, [w["received"], f"=SUM({P('amount')})"])
    line(7, [w["unpaid"], f"=SUMIF({I('balance')},\">0\")"], bold)
    line(8, [w["overdue_amt"], f"=SUMIFS({I('balance')},{late})"])
    line(9, [w["expenses"], f"=SUM({E('amount')})"])
    line(10, [w["cash"], "=B6-B9"], bold)
    ws.cell(11, 1, w["note"]).font = Font(name="Arial", size=9, italic=True, color="595959")

    line(13, [w["aging"], w["amount"]], bold, band)
    line(14, [w["not_due"], f"=SUMIFS({I('balance')},{I('balance')},\">0\",{I('days_late')},0)"])
    for r, (label, low, high) in enumerate(((w["d1"], 1, 30), (w["d2"], 31, 60), (w["d3"], 61, 90)), 15):
        line(r, [label, f"=SUMIFS({I('balance')},{I('days_late')},\">={low}\",{I('days_late')},\"<={high}\")"])
    line(18, [w["d4"], f"=SUMIFS({I('balance')},{I('days_late')},\">90\")"])
    line(19, [w["total"], "=SUM(B14:B18)"], bold)

    line(21, [w["by_cat"], w["amount"]], bold, band)
    for r, label in enumerate(w["cats"].values(), 22):
        line(r, [label, f"=SUMIF({E('category')},A{r},{E('amount')})"])
    end = 21 + len(w["cats"])
    line(end + 1, [w["total"], f"=SUM(B22:B{end})"], bold)

    top = end + 3
    line(top, [w["month"], w["invoiced"], w["received"], w["expenses"], w["cash"]], bold, band)
    for m in range(1, 13):
        r = top + m
        start, stop = f"DATE({ref('report_year')},{m},1)", f"DATE({ref('report_year')},{m + 1},1)"
        between = lambda total, dates: f"=SUMIFS({total},{dates},\">=\"&{start},{dates},\"<\"&{stop})"
        line(r, [f"={start}", between(I("total"), I("date")), between(P("amount"), P("date")),
                 between(E("amount"), E("date")), f"=C{r}-D{r}"])
        ws.cell(r, 1).number_format = "yyyy-mm"
        ws.cell(r, 1).alignment = Alignment(horizontal="left")
    line(top + 13, [w["total"]] + [f"=SUM({c}{top + 1}:{c}{top + 12})" for c in "BCDE"], bold)
    ws.column_dimensions["A"].width = 32
    for c in "BCDE":
        ws.column_dimensions[c].width = 25 if c == "E" else 17
    ws.sheet_view.showGridLines = False


def new_book(path, settings):
    lang, words, wb = settings["language"], T[settings["language"]], Workbook()
    wb.remove(wb.active)
    summary, inv, pay, exp, conf = (wb.create_sheet(n) for n in words["sheets"])
    for ws, cols in ((inv, INVOICE_COLS), (pay, PAYMENT_COLS), (exp, EXPENSE_COLS)):
        for c, (key, en, tr, kind, width) in enumerate(cols, 1):
            is_text = kind == "t" or key == "status"
            left = is_text or kind == "d" or key == "due"
            header(ws.cell(1, c), tr if lang == "tr" else en, "left" if left else "right", int(is_text))
            ws.column_dimensions[get_column_letter(c)].width = width
        ws.freeze_panes = "B2" if ws is not inv else "E2"
        ws.auto_filter.ref = f"A1:{get_column_letter(len(cols))}1"
    status = "$I2"
    area = f"A2:{get_column_letter(len(INVOICE_COLS))}{LAST_ROW}"
    for label, color in ((words["overdue"], "F8CBAD"), (words["paid"], "E2EFDA"), (words["void"], "D9D9D9")):
        inv.conditional_formatting.add(area, FormulaRule(
            formula=[f'{status}="{label}"'], fill=PatternFill("solid", bgColor=color)))
    header(conf.cell(1, 1), "Ayar" if lang == "tr" else "Setting")
    header(conf.cell(1, 2), "Değer" if lang == "tr" else "Value")
    kinds = {"tax_rate": "p", "terms_days": "i", "next_number": "i", "report_year": "i", "as_of": "d"}
    for r, (key, en, tr) in enumerate(SETTINGS, 2):
        conf.cell(r, 1, tr if lang == "tr" else en).font = Font(name="Arial", size=10)
        conf.cell(r, 1).alignment = Alignment(vertical="top")
        cell = conf.cell(r, 2)
        if key == "as_of" and not settings.get(key):
            cell.value, cell.number_format = "=TODAY()", FORMATS["d"]
            cell.font = Font(name="Arial", size=10)
        else:
            put(cell, settings.get(key), kinds.get(key, "t"))
        cell.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
    conf.column_dimensions["A"].width, conf.column_dimensions["B"].width = 32, 50
    return Book(path, wb)


def header(cell, value, horizontal="left", indent=0):
    cell.value = value
    cell.font = Font(name="Arial", size=10, bold=True, color="FFFFFF")
    cell.fill = PatternFill("solid", fgColor="1F3864")
    cell.alignment = Alignment(horizontal=horizontal, vertical="center", indent=indent, wrap_text=True)


# ---------- invoice PDF ----------

def fmt(value, currency):
    return f"{currency} {value:,.2f}"


def write_pdf(path, invoice, settings):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, LETTER
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    # Vera ships with reportlab and, unlike Helvetica, has the Turkish letters.
    pdfmetrics.registerFont(TTFont("Vera", "Vera.ttf"))
    pdfmetrics.registerFont(TTFont("VeraBd", "VeraBd.ttf"))
    known = pdfmetrics.getFont("Vera").face.charToGlyph
    w, cur, v = T[settings["invoice_language"]], settings["currency"], invoice
    base = ParagraphStyle("base", fontName="Vera", fontSize=9, leading=13)
    styles = {
        "base": base,
        "bold": ParagraphStyle("bold", base, fontName="VeraBd"),
        "small": ParagraphStyle("small", base, fontSize=8, leading=11, textColor=colors.HexColor("#555555")),
        "right": ParagraphStyle("right", base, alignment=2),
        "rightbold": ParagraphStyle("rightbold", base, fontName="VeraBd", alignment=2),
        "title": ParagraphStyle("title", base, fontName="VeraBd", fontSize=20, leading=24, alignment=2),
        "name": ParagraphStyle("name", base, fontName="VeraBd", fontSize=13, leading=17),
    }

    def p(value, style="base"):
        value = text(value)
        missing = sorted({ch for ch in value if ch not in "\r\n" and ord(ch) not in known})
        if missing:
            raise BookError(f"The invoice font cannot print {' '.join(missing)} in {value!r}. Write it another way.")
        return Paragraph(escape(value).replace("\n", "<br/>"), styles[style])

    size = A4 if settings.get("paper") == "A4" else LETTER
    doc = SimpleDocTemplate(str(path), pagesize=size, leftMargin=50, rightMargin=50, topMargin=48,
                            bottomMargin=48, title=f"{w['INVOICE']} {v['number']}", author=settings["business_name"])
    width, top = doc.width - 12, ("VALIGN", (0, 0), (-1, -1), "TOP")
    flush = [("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0)]
    sender = [p(settings["business_name"], "name")]
    sender += [p(settings[k]) for k in ("business_address", "business_contact", "business_ids") if text(settings[k])]
    facts = Table([[p(w[k], "bold"), p(value, "right")] for k, value in (
        ("number", v["number"]), ("date", v["date"].isoformat()), ("due", v["due"].isoformat()),
        ("load", v["load_ref"]))], colWidths=[width * .23, width * .22], style=[top, *flush,
        ("BOTTOMPADDING", (0, 0), (-1, -1), 1)])
    story = [
        Table([[sender, [p(w["INVOICE"], "title"), Spacer(1, 8), facts]]],
              colWidths=[width * .55, width * .45], style=[top, *flush]),
        Spacer(1, 22), p(w["bill_to"], "bold"), p(v["customer"]), p(v["bill_to"]), Spacer(1, 16),
        Table([[[p(w["pickup"], "bold"), p(v["pickup"]), p(v["pickup_date"].isoformat())],
                [p(w["delivery"], "bold"), p(v["delivery"]), p(v["delivery_date"].isoformat())]]],
              colWidths=[width / 2] * 2, style=[top, *flush]),
        Spacer(1, 18)]
    head = colors.HexColor("#1F3864")
    lines = [[p(w["desc"], "bold"), p(cur, "rightbold")]]
    for key in ("linehaul", "fuel_surcharge", "detention", "other"):
        if v[key]:
            lines.append([p(v["other_note"] if key == "other" else w[key]), p(f"{v[key]:,.2f}", "right")])
    marks = len(lines)
    lines.append([p(w["subtotal"], "right"), p(f"{v['subtotal']:,.2f}", "right")])
    if v["tax_rate"]:
        percent = f"{(v['tax_rate'] * 100).normalize():f}"
        lines.append([p(f"{text(settings['tax_name']) or w['tax']} ({percent}%)", "right"), p(f"{v['tax']:,.2f}", "right")])
    lines.append([p(w["due_total"], "rightbold"), p(fmt(v["subtotal"] + v["tax"], cur), "rightbold")])
    story.append(Table(lines, colWidths=[width * .7, width * .3], repeatRows=1, style=TableStyle([
        top, ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#DCE6F1")),
        ("LINEBELOW", (0, 1), (-1, marks - 1), .5, colors.HexColor("#CCCCCC")),
        ("LINEABOVE", (0, -1), (-1, -1), 1, head), ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6)])))
    story += [Spacer(1, 20), p(w["terms"].format(v["terms_days"]))]
    if text(settings["payment_details"]):
        story += [Spacer(1, 10), p(w["pay"], "bold"), p(settings["payment_details"])]
    if text(v["documents"]):
        story += [Spacer(1, 10), p(f"{w['docs']}: {v['documents']}", "small")]
    doc.build(story)


# ---------- commands ----------

def read_json(path):
    try:
        # Decimal keeps 12.10 exactly as written
        return json.loads(Path(path).read_text(encoding="utf-8"), parse_float=Decimal)
    except (OSError, ValueError) as error:
        raise BookError(f"Cannot read {path}: {error}")


def cmd_init(args):
    if Path(args.book).exists():
        raise BookError(f"{args.book} already exists. Nothing was changed.")
    s = read_json(args.data)
    check_keys(s, [k for k, *_ in SETTINGS], "Settings")
    # No default for these: a guess would put a wrong figure on a real invoice.
    for key in ("currency", "tax_rate", "terms_days", "business_name"):
        if s.get(key) in (None, ""):
            raise BookError(f"{key}: ask the user, there is no safe default.")
    s.setdefault("language", "en")
    s.setdefault("invoice_language", s["language"])
    for key in ("language", "invoice_language"):
        if s[key] not in T:
            raise BookError(f"{key}: use one of {', '.join(T)}.")
    if not re.fullmatch(r"[A-Z]{3}", str(s["currency"])):
        raise BookError("currency: use the three-letter code, such as USD, CAD, EUR or TRY.")
    s["tax_rate"], s["terms_days"] = rate(s["tax_rate"]), whole(s["terms_days"], "terms_days")
    s["next_number"] = whole(s.get("next_number", 1), "next_number", 1)
    s["report_year"] = whole(s.get("report_year", date.today().year), "report_year", 2000)
    s["invoice_prefix"] = text(s.get("invoice_prefix", "INV-"))
    if s.get("as_of"):
        s["as_of"] = day(s["as_of"], "as_of")
    new_book(args.book, s).save()
    print(f"Created {args.book}")


def invoice_number(book, invoices):
    prefix = text(book.settings["invoice_prefix"])
    used = [int(i["number"][len(prefix):]) for i in invoices
            if i["number"].startswith(prefix) and i["number"][len(prefix):].isdigit()]
    first = whole(book.settings["next_number"], "First invoice number", 1)
    return f"{prefix}{max([first] + [n + 1 for n in used]):04d}"


def cmd_invoice(args):
    for load in as_list(read_json(args.data)):
        invoice_load(args, load)


def invoice_load(args, load):
    book = Book.open(args.book)
    allowed = [c[0] for c in INVOICE_COLS if c[3] != "f" and c[0] not in ("number", "void")]
    check_keys(load, allowed, "Load")
    invoices = book.invoices()
    v = {k: text(load.get(k), k) for k in ("customer", "load_ref", "bill_to", "pickup", "delivery")}
    v["documents"], v["other_note"] = text(load.get("documents")), text(load.get("other_note"))
    for key in ("date", "pickup_date", "delivery_date"):
        v[key] = day(load.get(key), key)
    if not v["pickup_date"] <= v["delivery_date"] <= v["date"]:
        raise BookError("Dates must run pickup, delivery, invoice. An undelivered load is not invoiced.")
    v["linehaul"] = money(load.get("linehaul"), "linehaul", 0)
    for key in ("fuel_surcharge", "detention"):
        v[key] = money(load.get(key, 0), key, 0)
    v["other"] = money(load.get("other", 0), "other")  # may be negative, for an agreed deduction
    if v["other"] and not v["other_note"]:
        raise BookError("other_note: say what the other charge is for.")
    if v["linehaul"] + v["fuel_surcharge"] + v["detention"] + v["other"] <= 0:
        raise BookError("The invoice total must be above zero.")
    v["tax_rate"] = rate(load.get("tax_rate", book.settings["tax_rate"]))
    v["terms_days"] = whole(load.get("terms_days", book.settings["terms_days"]), "terms_days")
    for i in invoices:
        if same(i["load_ref"], v["load_ref"]) and same(i["customer"], v["customer"]) and not i["is_void"]:
            raise BookError(f"Load {v['load_ref']} for {v['customer']} is already on invoice {i['number']}.")
    v["number"] = invoice_number(book, invoices)
    book.append(book.inv, INVOICE_COLS, v)
    make_pdf(book, v["number"], args, save=True)


def make_pdf(book, number_, args, save):
    invoice = find(book.invoices(), number_)
    if invoice["is_void"]:
        raise BookError(f"{number_} is void.")
    folder = Path(args.out or book.path.parent)
    safe = re.sub(r"[^\w-]+", "-", number_)
    target = folder / f"{safe}.pdf"
    if target.exists() and not args.replace:
        raise BookError(f"{target} already exists. Use --replace to write it again.")
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        draft = Path(tmp) / "invoice.pdf"
        write_pdf(draft, invoice, {**book.settings, "paper": args.paper})
        if save:
            book.save()  # after the PDF worked, so a failed PDF records nothing
        os.replace(draft, target)
    print(f"Invoice {number_}: {fmt(invoice['total'], book.settings['currency'])}, "
          f"due {invoice['due']}\nSaved {target}")


def cmd_pdf(args):
    make_pdf(Book.open(args.book), args.number, args, save=False)


def find(invoices, number_):
    for i in invoices:
        if same(i["number"], number_):
            return i
    raise BookError(f"There is no invoice {number_}.")


def as_list(data):
    return data if isinstance(data, list) else [data]


def cmd_payment(args):
    book = Book.open(args.book)
    for p in as_list(read_json(args.data)):
        check_keys(p, [c[0] for c in PAYMENT_COLS], "Payment")
        i = find(book.invoices(), text(p.get("number"), "number"))
        amount, when = money(p.get("amount"), "amount", CENT), day(p.get("date"), "date")
        if i["is_void"]:
            raise BookError(f"{i['number']} is void.")
        if when < i["date"]:
            raise BookError(f"{i['number']}: payment date {when} is before the invoice date {i['date']}.")
        if amount > i["balance"]:
            raise BookError(f"{i['number']}: {amount} is more than the {i['balance']} still owed. "
                            "Check for a payment that covers several invoices or was entered twice.")
        book.append(book.pay, PAYMENT_COLS, {**p, "number": i["number"], "amount": amount, "date": when})
        print(f"{i['number']}: received {amount}, still owed {i['balance'] - amount}")
    book.save()


def cmd_expense(args):
    book, count = Book.open(args.book), 0
    for e in as_list(read_json(args.data)):
        check_keys(e, [c[0] for c in EXPENSE_COLS], "Expense")
        e = {**e, "date": day(e.get("date"), "date"), "amount": money(e.get("amount"), "amount", CENT),
             "vendor": text(e.get("vendor"), "vendor")}
        if e.get("category") not in CATEGORIES:
            raise BookError(f"category: {e.get('category')!r} is not one of {', '.join(CATEGORIES)}.")
        for key in ("odometer", "quantity"):
            if e.get(key) not in (None, ""):
                e[key] = number(e[key], key, 0)
        if text(e.get("quantity")) and not text(e.get("unit")):
            raise BookError("unit: say whether the fuel quantity is in gallons or litres.")
        for old in book.expenses():
            if (old["date"], old["amount"]) == (e["date"], e["amount"]) and same(old["vendor"], e["vendor"]) \
                    and not args.allow_duplicate:
                raise BookError(f"{e['vendor']} {e['amount']} on {e['date']} is already recorded. "
                                "If it is a second purchase, use --allow-duplicate.")
        e["category"] = book.words["cats"][e["category"]]
        book.append(book.exp, EXPENSE_COLS, e)
        count += 1
    book.save()
    print(f"Recorded {count} expense(s).")


def cmd_void(args):
    book = Book.open(args.book)
    i = find(book.invoices(), args.number)
    if i["paid"]:
        raise BookError(f"{i['number']} has payments recorded, so it cannot be voided.")
    column = [c[0] for c in INVOICE_COLS].index("void") + 1
    for r, v in book.rows(book.inv, INVOICE_COLS):
        if same(v["number"], i["number"]):
            put(book.inv.cell(r, column), "x", "t")
    book.save()
    print(f"{i['number']} is void. Its number will not be used again. "
          "The PDF made earlier is still in its folder; do not send it.")


def cmd_refresh(args):
    Book.open(args.book).save()
    print("Rows checked and totals refreshed.")


def cmd_report(args):
    book = Book.open(args.book)
    today = day(args.as_of, "--as-of") if args.as_of else date.today()
    invoices, expenses, cur = book.invoices(), book.expenses(), book.settings["currency"]
    unpaid = sorted((i for i in invoices if i["balance"] > 0), key=lambda i: i["due"])
    late = [i for i in unpaid if i["due"] < today]
    received, spent = sum(book.payments().values(), Decimal(0)), sum((e["amount"] for e in expenses), Decimal(0))
    print(f"As of {today}, {cur}")
    for name, value in (("Invoiced", sum(i["total"] for i in invoices)), ("Received", received),
                        ("Unpaid", sum(i["balance"] for i in unpaid)),
                        ("Overdue", sum(i["balance"] for i in late)), ("Expenses", spent),
                        ("Received minus expenses", received - spent)):
        print(f"{name:<24}{value:>14,.2f}")
    print("\nUnpaid invoices, oldest due date first")
    for i in unpaid:
        days = (today - i["due"]).days
        state = f"{days} days late" if days > 0 else f"due in {-days} days"
        print(f"{i['number']:<12}{i['customer']:<28}{i['balance']:>12,.2f}  due {i['due']}  {state}")
    print("\nExpenses by category")
    totals = defaultdict(lambda: Decimal(0))
    for e in expenses:
        totals[e["category"]] += e["amount"]
    for key, value in sorted(totals.items(), key=lambda t: -t[1]):
        print(f"{book.words['cats'][key]:<24}{value:>14,.2f}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    def add(name, func, help_, data=False, num=False, pdf=False):
        cmd = sub.add_parser(name, help=help_)
        cmd.add_argument("book", help="the .xlsx workbook")
        if data:
            cmd.add_argument("data", help="JSON file, see examples/")
        if num:
            cmd.add_argument("number", help="invoice number")
        if pdf:
            cmd.add_argument("--out", help="folder for the PDF (default: beside the workbook)")
            cmd.add_argument("--paper", choices=["LETTER", "A4"], default="LETTER")
            cmd.add_argument("--replace", action="store_true", help="overwrite an existing PDF")
        cmd.set_defaults(func=func)
        return cmd

    add("init", cmd_init, "create a workbook from settings", data=True)
    add("invoice", cmd_invoice, "invoice one delivered load or a list", data=True, pdf=True)
    add("pdf", cmd_pdf, "write an existing invoice's PDF again", num=True, pdf=True)
    add("payment", cmd_payment, "record one payment or a list", data=True)
    add("expense", cmd_expense, "record one expense or a list", data=True).add_argument(
        "--allow-duplicate", action="store_true", help="accept same vendor, date and amount")
    add("void", cmd_void, "cancel an unpaid invoice", num=True)
    add("refresh", cmd_refresh, "check rows after the workbook was edited by hand")
    add("report", cmd_report, "print unpaid invoices and totals").add_argument("--as-of", help="YYYY-MM-DD")
    args = parser.parse_args()
    try:
        args.func(args)
    except BookError as error:
        sys.exit(f"Stopped: {error}")


if __name__ == "__main__":
    main()
