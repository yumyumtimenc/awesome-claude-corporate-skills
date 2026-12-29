---
name: load-log
description: "Keep a running log of cargo van loads, what each one paid, and general expenses, and turn it into a clean PDF. Use when a driver or owner-operator lists loads or costs in chat, such as 'I ran Newark to Boston for 600', 'add 80 for fuel', 'how much did I make this month' or 'send me the PDF', in any language (Turkish: 'şu yükü yaptım', 'yakıta 80 verdim', 'bu ay ne kazandım', 'çizelgeyi gönder'). It does not write invoices. For sorting a folder of receipts, use invoice-organizer."
---

# Load Log

The user tells you their loads and expenses in plain words. You record them in one JSON file and give back a PDF with every load, every expense and the totals. Reply in the user's language, in short plain sentences.

`scripts/loadlog.py` does the arithmetic and the PDF. Never add up totals yourself. Set up once with `pip install -r requirements.txt`.

## Workflow

1. **Find the log.** Look for an existing log before starting one, and keep one log per user. Keep it somewhere that outlasts the conversation.
2. **Turn the message into entries.** Write them to a JSON file shaped like `examples/entries.json`:
   - Load: `pay` is required. Add `date`, `from`, `to`, `miles`, `broker` and `note` when the user gives them.
   - Expense: `category` and `amount` are required, with `date` and `note` when given. Categories: `fuel`, `toll`, `repair`, `maintenance`, `insurance`, `parking`, `vehicle_payment`, `permits`, `phone`, `food`, `lodging`, `fees`, `other`.
   - Dates are `YYYY-MM-DD`. Use `YYYY-MM` if only the month is known, and leave the date out if neither is. Work out "yesterday" or "last Friday" from today's date in the user's time zone.
3. **Add them:** `python scripts/loadlog.py add log.json entries.json`
4. **Read back what you recorded** in one or two lines with the new totals, so the user can catch a mistake.
5. **Make the PDF** when they ask or after a batch: `python scripts/loadlog.py pdf log.json report.pdf`. Add `--paper A4` outside North America. Open it and check it before sending.

## Rules

- Record what the user said. Do not fill in a missing place, distance, date or price with a likely one. Ask only when an amount is missing or unclear, and ask for everything missing in one message.
- Take messy lists as they come. The user does not need a form or a special format.
- Pay is what the user received for the load. If they mention a broker or factoring fee taken out, ask whether the figure is before or after it. If before, record the fee as a `fees` expense.
- A new log uses Turkish, USD and miles. If the user works in another language, currency or unit, set `language` (`tr` or `en`), `currency` and `distance_unit` in the first entries file. One log holds one currency.
- "Income minus expenses" is cash, not taxable profit. Do not say an expense is deductible.

## Corrections

- Wrong entry: `remove log.json L3`, then add it again. Numbers are not reused.
- `Stopped: ...` means nothing was saved. If an entry looks the same as an earlier one, ask the user. Use `--allow-duplicate` only when they say it is a separate one.
- The previous version is kept as `log.json.bak`.

## Example

`examples/entries.json` is made up. It gives 4 loads, 3,215.50 income, 816.78 expenses and 2,398.72 left. Never mix it into a real log.
