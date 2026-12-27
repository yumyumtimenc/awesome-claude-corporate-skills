---
name: cargo-van-load-evaluator
description: "Judge a cargo van or Sprinter load offer: profit, rate per mile, a take, negotiate or refuse verdict, and a counter-offer. Use when someone shares a load, broker offer or load board post, or asks whether a load is worth it, what to quote, or how much they would make. Turkish triggers: 'bu yük kaç para bırakır', 'bu yükü alayım mı', 'ne fiyat vereyim'."
---

# Cargo Van Load Evaluator

## Overview

Decide whether one cargo van load is worth hauling. The result counts the empty miles and the wear on the van, which a broker's "rate per loaded mile" leaves out.

Reply in the user's language. In Turkish, call the verdicts **AL** (take), **PAZARLIK ET** (negotiate) and **ALMA** (refuse).

## Workflow

### 1. Collect the load details

| Input | Note |
|-------|------|
| Loaded miles | Pickup to delivery |
| Empty miles | To the pickup, plus any empty drive after delivery that the user wants to count |
| Fuel cost | Total for loaded **and** empty miles, or fuel price and mpg |
| Tolls | Total for the trip |
| Offered pay | Total pay, including any fuel surcharge |

Read what you can from the pasted offer, then ask for everything missing in **one** message. Never treat a missing input as zero. If empty miles are unknown, ask where the van is now. If there is no offer yet, leave the pay out and give a price to quote.

If the offer is a rate per mile, multiply it by the miles it applies to, normally loaded miles, and say so.

### 2. Set the assumptions

These are starting guesses for a US van, not the user's real numbers. Show the ones you used in every answer, and replace them as soon as the user gives their own.

| Assumption | Start value | Option | Basis |
|------------|-------------|--------|-------|
| Currency, distance | USD, miles | `--currency`, `--distance-unit` | Assumed US |
| Van cost without fuel | $0.30/mile | `--running-cost` | Repairs, tires, insurance, van payment and permits, from [Truxx's 2026 estimate](https://truxx.ai/tools/cost-per-mile-calculator/cargo-van) at 7,000 miles/month |
| Lowest profit | $0.25/mile | `--floor-profit` | Guess |
| Target profit | $0.50/mile | `--target-profit` | Guess |
| Lowest profit per load | $75 | `--min-floor-profit` | Guess, protects short loads |
| Target profit per load | $150 | `--min-target-profit` | Guess, protects short loads |
| Dispatcher or factoring fee | 0% | `--fee-percent` | Ask if they use one |
| Biggest raise worth asking for | 25% | `--max-raise-percent` | Guess |
| Counter-offer rounding | Up to next $5 | `--round-to` | Convenience |

All per-mile values apply to **total** miles. Profit here is what is left for the driver's own pay and income tax. The van cost is higher for someone who drives fewer miles, because insurance and van payments are spread over less distance.

For another currency or kilometers, ask for the user's own van cost and profit goals. Never reuse the dollar-per-mile numbers.

### 3. Calculate

Run the script from this skill's folder:

```bash
python3 scripts/evaluate_load.py --loaded 400 --empty 100 --fuel 90 --tolls 25 --offer 450
```

Replace `--fuel` with `--fuel-price 3.60 --fuel-economy 20` when the user knows the price and mpg only. Use `--other` for parking, a hotel or a helper. Leave out `--offer` to get a quote.

If you can't run scripts, use the same formulas:

```
Total miles   = loaded + empty
Total cost    = fuel + tolls + other + (van cost per mile × total miles)
Profit        = pay − fee − total cost
Rate per mile = pay ÷ loaded miles, and pay ÷ total miles
Lowest pay    = (total cost + larger of [lowest profit × total miles, lowest per load]) ÷ (1 − fee)
Target pay    = (total cost + larger of [target profit × total miles, target per load]) ÷ (1 − fee)
Round lowest pay and target pay up to the next $5.
```

### 4. Give the verdict

| Verdict | Rule | Counter-offer |
|---------|------|---------------|
| **TAKE** | Pay is at or above target pay | None needed |
| **NEGOTIATE** | Pay is below target, and the lowest pay is within a 25% raise | Ask target pay; don't go below lowest pay |
| **REFUSE** | Even the lowest pay needs a raise of more than 25% | Give target pay as the only price that would change the answer |

In the NEGOTIATE zone, if the offer is already at or above the lowest pay, say that taking it is still acceptable when the broker won't move.

### 5. Check what the numbers miss

Mention only what applies:

- **Fit**: Weight and size against the van's real payload and cargo space. An overweight load is a refusal at any price.
- **Time**: Waiting, overnight stops, or a late delivery that costs the next load.
- **Next load**: A weak area at delivery means more empty miles. Add them and run it again.
- **Payment**: Slow or unknown broker. Get the agreed price and detention pay in the written rate confirmation.

## Templates

### Answer

```
**[TAKE / NEGOTIATE / REFUSE]**: [one-sentence reason]

| | |
|---|---|
| Profit | $X ($X per total mile) |
| Rate per loaded mile | $X |
| Rate per total mile | $X |
| Total cost | $X (fuel $X, tolls $X, van $X, fee $X) |
| Counter-offer | $X |
| Lowest acceptable pay | $X |

Assumed: [each start value used]. Tell me your real numbers and I'll run it again.
```

### Message to the broker

Write it in the broker's language, usually English in the US. Never reveal the lowest acceptable pay, and never send it without the user's approval.

```
Hi [name], I can cover [origin] to [destination], pickup [time], with a cargo van.
With [X] total miles and tolls, I need $[counter-offer] all in. Can you do that?
```

## Worked Example

400 loaded miles, 100 empty miles, $90 fuel, $25 tolls, $450 offered, start values:

```
Total miles   = 400 + 100 = 500
Total cost    = 90 + 25 + (0.30 × 500) = $265
Profit        = 450 − 265 = $185, or $0.37 per total mile
Rate per mile = 450 ÷ 400 = $1.13 loaded; 450 ÷ 500 = $0.90 total
Lowest pay    = 265 + larger of (0.25 × 500 = 125, 75) = $390
Target pay    = 265 + larger of (0.50 × 500 = 250, 150) = $515
Verdict       = NEGOTIATE: ask $515, don't go below $390
```

At the same costs, an offer of $515 is TAKE and an offer of $300 is REFUSE, because $390 would need a 30% raise.

## Comparing Loads in a Spreadsheet

For two or three loads, a table in the reply is enough. When the user wants a file, follow the formula, color and formatting rules in the [xlsx skill](../../13-document-processing/xlsx/SKILL.md). Its `scripts/recalc.py` helper is not in this repository, so recalculate with LibreOffice directly:

```bash
soffice --headless --convert-to xlsx --outdir recalculated loads.xlsx
```

Put the assumptions on a sheet named `Assumptions`, with values in column B: `B1` van cost per mile, `B2` lowest profit per mile, `B3` target profit per mile, `B4` lowest profit per load, `B5` target profit per load, `B6` fee (as a percentage), `B7` biggest raise (as a percentage), `B8` rounding step.

On a `Loads` sheet, use one row per load, with headers in row 1 and inputs in A to G: load name, loaded miles, empty miles, fuel, tolls, other costs, offered pay. Fill the formulas down from row 2:

| Column | Header | Formula |
|--------|--------|---------|
| H | Total miles | `=B2+C2` |
| I | Total cost | `=D2+E2+F2+Assumptions!$B$1*H2` |
| J | Profit | `=G2*(1-Assumptions!$B$6)-I2` |
| K | Rate per loaded mile | `=IF(B2>0,G2/B2,0)` |
| L | Rate per total mile | `=IF(H2>0,G2/H2,0)` |
| M | Lowest pay | `=CEILING(ROUND((I2+MAX(Assumptions!$B$2*H2,Assumptions!$B$4))/(1-Assumptions!$B$6),2),Assumptions!$B$8)` |
| N | Target pay | `=CEILING(ROUND((I2+MAX(Assumptions!$B$3*H2,Assumptions!$B$5))/(1-Assumptions!$B$6),2),Assumptions!$B$8)` |
| O | Verdict | `=IF(G2>=N2,"TAKE",IF(M2>G2*(1+Assumptions!$B$7),"REFUSE","NEGOTIATE"))` |

Show rates with two decimals. Check one row against the script before delivering the file.

## Best Practices

- Compare loads by profit, not by rate per loaded mile. A high rate with a long empty drive can lose money.
- Don't quote a "market rate" from memory. Look it up, or say that you don't know it.
- A negative profit means the user pays to haul the load. Say that plainly.
- When the user gives a real van cost or profit goal, use it for every later load in the conversation.
