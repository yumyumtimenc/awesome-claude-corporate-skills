#!/usr/bin/env python3
"""
Cargo Van Load Evaluator
Calculates profit, rate per mile, verdict and counter-offer for one load.
Standard library only.
"""

import argparse
import json
import sys
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal, InvalidOperation

# Starting assumptions, valid only for USD and miles. Change them here, or
# override them per run with the matching command line option.
DEFAULTS = {
    "running_cost": Decimal("0.30"),       # non-fuel van cost per mile
    "floor_profit": Decimal("0.25"),       # lowest acceptable profit per mile
    "target_profit": Decimal("0.50"),      # wanted profit per mile
    "min_floor_profit": Decimal("75"),     # lowest acceptable profit per load
    "min_target_profit": Decimal("150"),   # wanted profit per load
}
FUEL_ECONOMY = Decimal("17")   # miles per gallon, gas van
FEE_PERCENT = Decimal("0")     # dispatcher or factoring fee, % of pay
MAX_RAISE_PERCENT = Decimal("25")  # biggest raise worth asking for
ROUND_TO = Decimal("5")        # round counter-offers up to this step

CENT = Decimal("0.01")


def cents(value):
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def round_up(value, step):
    return cents((cents(value) / step).to_integral_value(ROUND_CEILING) * step)


def number(text):
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise argparse.ArgumentTypeError(f"not a number: {text}")
    if not value.is_finite() or value < 0:
        raise argparse.ArgumentTypeError(f"must be zero or more: {text}")
    return value


def evaluate(loaded, empty, fuel, tolls, offer, running_cost, floor_profit,
             target_profit, min_floor_profit, min_target_profit, other=Decimal(0),
             fee_percent=FEE_PERCENT, max_raise_percent=MAX_RAISE_PERCENT,
             round_to=ROUND_TO, empty_home=None):
    """Evaluate a load.

    Pass offer=None to get a price to quote. For a load back, pass empty_home:
    the distance the van would drive home empty without this load.
    """
    total = loaded + empty
    keep = 1 - fee_percent / 100
    van_cost = running_cost * total
    costs = fuel + tolls + other + van_cost

    walk_away = round_up(
        (costs + max(floor_profit * total, min_floor_profit)) / keep, round_to)
    target_pay = round_up(
        (costs + max(target_profit * total, min_target_profit)) / keep, round_to)

    result = {
        "total_distance": total,
        "van_cost": cents(van_cost),
        "total_cost_before_fee": cents(costs),
        "walk_away_pay": walk_away,
        "target_pay": target_pay,
    }
    if offer is None:
        result.update(verdict="QUOTE", counter_offer=target_pay)
        return result

    fee = offer * fee_percent / 100
    profit = offer - fee - costs
    if offer >= target_pay:
        verdict, counter = "TAKE", None
    elif walk_away > offer * (1 + max_raise_percent / 100):
        verdict, counter = "REFUSE", target_pay
    else:
        verdict, counter = "NEGOTIATE", target_pay
    result.update(
        fee=cents(fee),
        profit=cents(profit),
        profit_per_total_distance=cents(profit / total),
        rate_per_loaded_distance=cents(offer / loaded),
        rate_per_total_distance=cents(offer / total),
        verdict=verdict,
        counter_offer=counter,
    )
    if empty_home is not None:
        avoided = (fuel / total + running_cost) * empty_home
        result["gain_over_driving_home_empty"] = cents(profit + avoided)
    return result


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="Judge a cargo van load.")
    p.add_argument("--loaded", type=number, required=True, help="loaded distance")
    p.add_argument("--empty", type=number, required=True, help="empty distance: to the pickup and back home after delivery")
    p.add_argument("--offer", type=number, help="offered pay; omit to get a quote")
    p.add_argument("--fuel", type=number, help="total fuel cost for all distance")
    p.add_argument("--fuel-price", type=number, help="price per gallon or litre")
    p.add_argument("--fuel-economy", type=number,
                   help="distance per gallon or litre, for example mpg or km/l; "
                   f"default {FUEL_ECONOMY} mpg for USD and miles")
    p.add_argument("--empty-home", type=number,
                   help="for a load back: distance home if driven empty instead")
    p.add_argument("--tolls", type=number, required=True)
    p.add_argument("--other", type=number, default=Decimal(0),
                   help="other trip costs: parking, hotel, helper")
    p.add_argument("--fee-percent", type=number, default=FEE_PERCENT)
    p.add_argument("--max-raise-percent", type=number, default=MAX_RAISE_PERCENT)
    p.add_argument("--round-to", type=number, default=ROUND_TO)
    p.add_argument("--currency", default="USD")
    p.add_argument("--distance-unit", choices=["mi", "km"], default="mi")
    for name in DEFAULTS:
        p.add_argument("--" + name.replace("_", "-"), type=number)
    a = p.parse_args(argv)

    if a.loaded == 0:
        p.error("--loaded must be more than zero")
    if a.offer == 0:
        p.error("--offer must be more than zero; omit it to get a quote")
    if a.round_to == 0:
        p.error("--round-to must be more than zero")
    if a.fee_percent >= 100:
        p.error("--fee-percent must be below 100")
    us_units = a.currency.upper() == "USD" and a.distance_unit == "mi"
    economy_assumed = False
    if a.fuel is None:
        if a.fuel_price is not None and a.fuel_economy is None and us_units:
            a.fuel_economy = FUEL_ECONOMY
            economy_assumed = True
        if a.fuel_price is None or not a.fuel_economy:
            p.error("give --fuel, or both --fuel-price and --fuel-economy")
        a.fuel = (a.loaded + a.empty) / a.fuel_economy * a.fuel_price
    elif a.fuel_price is not None or a.fuel_economy is not None:
        p.error("give --fuel or the fuel price and economy, not both")

    a.assumed = [n for n in DEFAULTS if getattr(a, n) is None]
    if a.assumed and not us_units:
        p.error("the built-in assumptions are in USD and miles; also give "
                + ", ".join("--" + n.replace("_", "-") for n in a.assumed))
    for n in a.assumed:
        setattr(a, n, DEFAULTS[n])
    if economy_assumed:
        a.assumed.append("fuel_economy")
    if a.floor_profit > a.target_profit or a.min_floor_profit > a.min_target_profit:
        p.error("the lowest acceptable profit is above the wanted profit")
    return a


def main():
    a = parse_args()
    result = evaluate(
        a.loaded, a.empty, a.fuel, a.tolls, a.offer, a.running_cost,
        a.floor_profit, a.target_profit, a.min_floor_profit, a.min_target_profit,
        a.other, a.fee_percent, a.max_raise_percent, a.round_to,
        a.empty_home)
    result["fuel_cost"] = cents(a.fuel)
    result["currency"] = a.currency.upper()
    result["distance_unit"] = a.distance_unit
    result["assumed"] = {n: getattr(a, n) for n in a.assumed}
    json.dump(result, sys.stdout, indent=2, default=str)
    print()


if __name__ == "__main__":
    main()
