"""Diagnostic RESOLVER : reproduit la chaîne hors-prod pour voir où ça casse.

Usage: python3 scripts/debug_resolver.py
"""
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import requests

from weather_bot import (
    GAMMA_API,
    TEMPERATURE_TAG_ID,
    RESOLVER_HORIZON_H,
    extract_resolver_station,
    get_observed_max_temp_metar,
    get_observed_max_temp_mesonet,
    parse_weather_question,
)


def fetch_all_weather_markets():
    markets = []
    offset = 0
    PAGE_SIZE = 100
    while offset < 5000:
        resp = requests.get(f"{GAMMA_API}/events", params={
            "tag_id": TEMPERATURE_TAG_ID,
            "active": "true",
            "closed": "false",
            "limit": PAGE_SIZE,
            "offset": offset,
        }, timeout=15)
        resp.raise_for_status()
        events = resp.json()
        if not events:
            break
        for event in events:
            for m in event.get("markets", []):
                markets.append(m)
        if len(events) < PAGE_SIZE:
            break
        offset += PAGE_SIZE
    return markets


def compute_hours_to_res(market):
    end_iso = market.get("endDateIso") or market.get("endDate") or ""
    if not end_iso:
        return None, "no endDateIso"
    try:
        end_dt = datetime.fromisoformat(end_iso.replace("Z", "+00:00"))
        if end_dt.tzinfo is None:
            end_dt = end_dt.replace(tzinfo=timezone.utc)
        hours = (end_dt - datetime.now(timezone.utc)).total_seconds() / 3600
        return hours, end_iso
    except (ValueError, TypeError) as e:
        return None, f"parse error: {e}"


def short(s, n=100):
    s = (s or "").replace("\n", " ")
    return s[:n] + ("..." if len(s) > n else "")


def main():
    print("=" * 80)
    print("  DEBUG RESOLVER — trace offline")
    print(f"  now (UTC) = {datetime.now(timezone.utc).isoformat()}")
    print("=" * 80)

    print("\n[1] Fetching weather markets from Gamma API...")
    markets = fetch_all_weather_markets()
    print(f"    {len(markets)} marchés weather actifs trouvés")

    # Calculer hours_to_res pour chacun
    rows = []
    for m in markets:
        hours, info = compute_hours_to_res(m)
        rows.append((hours, info, m))

    # Stats globales
    with_hours = [r for r in rows if r[0] is not None]
    under_8h = [r for r in with_hours if 0 < r[0] < RESOLVER_HORIZON_H]
    negative = [r for r in with_hours if r[0] <= 0]

    print("\n[2] Distribution des heures jusqu'à résolution:")
    print(f"    Avec endDateIso parsable : {len(with_hours)}")
    print(f"    Déjà passés (<=0)        : {len(negative)}")
    print(f"    Dans fenêtre < 8h        : {len(under_8h)}   ← RESOLVER devrait tirer sur ceux-là")
    print(f"    8h-24h                   : {sum(1 for r in with_hours if 8 <= r[0] < 24)}")
    print(f"    24h-48h                  : {sum(1 for r in with_hours if 24 <= r[0] < 48)}")
    print(f"    > 48h                    : {sum(1 for r in with_hours if r[0] >= 48)}")

    if not under_8h:
        print("\n⚠️  AUCUN marché dans la fenêtre < 8h → RESOLVER ne peut pas tirer maintenant.")
        print("    Showing les 10 marchés les plus proches de la résolution pour inspection:")
        inspect = sorted(with_hours, key=lambda r: r[0])[:10]
    else:
        inspect = sorted(under_8h, key=lambda r: r[0])

    print("\n[3] Trace détaillée par marché:")
    print("-" * 80)

    stats = {"total": 0, "icao_ok": 0, "icao_none": 0, "metar_ok": 0, "metar_none": 0, "mesonet_ok": 0}
    parse_fail = 0

    for hours, info, m in inspect:
        question = m.get("question", "")
        stats["total"] += 1
        print(f"\n  ► {question}")
        print(f"    hours_to_res = {hours:.2f}h | endDate = {info}")

        parsed = parse_weather_question(question)
        if parsed is None:
            parse_fail += 1
            print("    parse_weather_question → None (skip bot)")
            continue
        print(f"    parsed: city={parsed['city']} qtype={parsed['qtype']} "
              f"threshold={parsed.get('temp_low')}-{parsed.get('temp_high')}{parsed['unit']}")

        # Étape clé 1 : extract_resolver_station
        icao, resolver_url = extract_resolver_station(m)
        res_src = m.get("resolutionSource") or ""
        descr = m.get("description") or ""

        if icao:
            stats["icao_ok"] += 1
            print(f"    ✓ ICAO extracted: {icao}  (url={short(resolver_url, 60)})")
        else:
            stats["icao_none"] += 1
            print(f"    ✗ ICAO = None")
            print(f"      resolutionSource raw: {short(res_src, 140)}")
            print(f"      description raw:      {short(descr, 140)}")
            continue

        # Étape clé 2 : METAR call
        t0 = time.time()
        metar = get_observed_max_temp_metar(icao, unit="C")
        dt_ms = (time.time() - t0) * 1000

        if metar is not None:
            stats["metar_ok"] += 1
            print(f"    ✓ METAR {icao}: {metar:.1f}°C  ({dt_ms:.0f}ms)")
        else:
            stats["metar_none"] += 1
            print(f"    ✗ METAR {icao}: None  ({dt_ms:.0f}ms)")
            # Tenter Mesonet pour voir
            date_str = (m.get("endDateIso") or "")[:10]
            if date_str:
                t0 = time.time()
                mes = get_observed_max_temp_mesonet(icao, date_str, tz="UTC", unit="C")
                dt_ms = (time.time() - t0) * 1000
                if mes is not None:
                    stats["mesonet_ok"] += 1
                    print(f"    ✓ Mesonet fallback {icao}: {mes:.1f}°C  ({dt_ms:.0f}ms)")
                else:
                    print(f"    ✗ Mesonet fallback {icao}: None  ({dt_ms:.0f}ms)")

    print("\n" + "=" * 80)
    print("  RÉSUMÉ")
    print("=" * 80)
    print(f"  Marchés inspectés      : {stats['total']}")
    print(f"    parse_fail           : {parse_fail}")
    print(f"    ICAO extrait OK      : {stats['icao_ok']}")
    print(f"    ICAO = None          : {stats['icao_none']}")
    print(f"    METAR observé OK     : {stats['metar_ok']}")
    print(f"    METAR no data        : {stats['metar_none']}")
    print(f"    Mesonet fallback OK  : {stats['mesonet_ok']}")

    print("\n  VERDICT:")
    if stats["total"] == 0:
        print("    ❌ Aucun marché à inspecter (aucun marché actif weather)")
    elif stats["icao_none"] == stats["total"]:
        print("    ❌ 100% ICAO=None → bug parser extract_resolver_station")
    elif stats["icao_none"] > stats["icao_ok"]:
        print(f"    ⚠️  {stats['icao_none']}/{stats['total']} marchés sans ICAO → patterns d'URL non couverts")
    elif stats["metar_none"] > 0 and stats["metar_ok"] == 0:
        print("    ❌ METAR répond toujours None → API aviationweather down ou format changé")
    elif not under_8h:
        print("    ⚠️  Aucun marché dans fenêtre < 8h pour l'instant — RESOLVER dormant, pas cassé.")
        print("       Refaire tourner ce script plus tard dans la journée.")
    else:
        print("    ✓ Chaîne RESOLVER fonctionne hors-prod.")
        print("      Si le bot n'active toujours pas → problème de flow dans le code principal.")


if __name__ == "__main__":
    main()
