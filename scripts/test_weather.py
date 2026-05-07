#!/usr/bin/env python3
"""Quick test of weather bot components."""
from weather_bot import parse_weather_question, fetch_ensemble, calculate_p_true, fetch_weather_markets
import json

print("=== TEST 1: Parser sur vrais marches Polymarket ===\n")
markets = fetch_weather_markets()
print(f"Found {len(markets)} weather markets\n")

parsed_count = 0
for m in markets:
    p = parse_weather_question(m["question"])
    if p:
        parsed_count += 1
        prices = json.loads(m.get("outcomePrices", "[]"))
        mkt_price = float(prices[0]) if prices else 0
        print(f"  {p['city']:>15} {p['date']} {p['temp_low']}-{p['temp_high']}{p['unit']} "
              f"({p['qtype']:>5}) mkt={mkt_price:.2f}")
    else:
        print(f"  SKIP: {m['question'][:60]}")

print(f"\nParsed: {parsed_count}/{len(markets)}\n")

print("=== TEST 2: Ensemble forecast NYC ===\n")
fc = fetch_ensemble(40.71, -74.01)
if fc:
    for date, temps in list(fc.items())[:3]:
        mean = sum(temps)/len(temps)
        print(f"  {date}: {len(temps)} members, mean={mean:.1f}C "
              f"[{min(temps):.1f}, {max(temps):.1f}]")

print("\n=== TEST 3: Probabilites pour marches actifs ===\n")
if fc:
    for m in markets[:10]:
        p = parse_weather_question(m["question"])
        if not p:
            continue

        fk = (round(p["lat"], 2), round(p["lon"], 2))
        fc2 = fetch_ensemble(p["lat"], p["lon"])
        if not fc2:
            continue
        ensemble = fc2.get(p["date"], [])
        if not ensemble:
            continue

        p_true = calculate_p_true(ensemble, p["temp_low"], p["temp_high"],
                                   p["unit"], p["qtype"])
        if p_true is None:
            continue

        prices = json.loads(m.get("outcomePrices", "[]"))
        mkt_price = float(prices[0]) if prices else 0
        edge = p_true - mkt_price

        print(f"  {p['city']:>12} {p['date']} | "
              f"p_true={p_true:.0%} vs mkt={mkt_price:.2f} | "
              f"edge={edge:+.0%} {'<-- TRADE' if edge >= 0.08 else ''}")

print("\nDone!")
