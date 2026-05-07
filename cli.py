#!/usr/bin/env python3
"""
Polymarket Bot CLI — Dashboard rapide pour check status, positions, logs, PnL.
Usage: python3 cli.py <commande>

Commandes:
  status      Dashboard complet (balance + positions + bot process)
  balance     Balance rapide (bankroll, investi, equity)
  positions   Positions ouvertes detaillees
  resolved    Positions resolues (historique)
  trades      Derniers trades du CSV
  logs [N]    Dernieres N lignes de log pertinentes (defaut 30)
  errors [N]  Dernieres erreurs dans les logs (defaut 20)
  pnl         Analyse P&L (win rate, profit, calibration)
  process     Verifie si le bot tourne
"""

import json
import sys
import os
import subprocess
import csv
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

# Load .env for PROXY_WALLET
_env_path = Path(__file__).parent / ".env"
if _env_path.exists():
    for line in _env_path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())

BASE = Path(__file__).parent
CLOB_API = "https://clob.polymarket.com"
DATA_API = "https://data-api.polymarket.com"
PROXY_WALLET = os.environ.get("PROXY_WALLET", "")

# ─── Helpers ──────────────────────────────────────────────

def load_state(name="weather"):
    """Load a state JSON file."""
    path = BASE / f"{name}_state.json"
    if not path.exists():
        print(f"  [!] {path.name} introuvable")
        return None
    with open(path) as f:
        return json.load(f)


def fmt_dollar(v):
    return f"${v:.2f}" if v >= 0 else f"-${abs(v):.2f}"


def fetch_live_positions():
    """Fetch real positions from Polymarket data API — source de vérité."""
    if not PROXY_WALLET:
        print("  [!] PROXY_WALLET manquant dans .env")
        return []
    try:
        url = f"{DATA_API}/positions?user={PROXY_WALLET}&sizeThreshold=0.1"
        req = urllib.request.Request(url, headers={"User-Agent": "polybot-cli"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read())
        # Filter weather only
        weather = []
        for p in data:
            tl = p.get("title", "").lower()
            if any(kw in tl for kw in ["temperature", "°f", "°c"]):
                weather.append(p)
        return weather
    except Exception as e:
        print(f"  [!] API positions error: {e}")
        return []


def check_process(keyword="weather_bot"):
    """Check if a process matching keyword is running."""
    try:
        result = subprocess.run(
            ["pgrep", "-f", keyword], capture_output=True, text=True
        )
        pids = result.stdout.strip().split("\n")
        pids = [p for p in pids if p]
        return pids
    except Exception:
        return []


# ─── Commands ─────────────────────────────────────────────

def cmd_status():
    """Dashboard complet — positions from API, stats from local state."""
    print("=" * 60)
    print("  POLYMARKET BOT — DASHBOARD")
    print("=" * 60)

    # Process check
    pids = check_process("weather_bot")
    if pids:
        print(f"\n  Bot Weather: EN COURS (PID {', '.join(pids)})")
    else:
        print("\n  Bot Weather: ARRETE")

    # Positions from API (source de vérité)
    api_positions = fetch_live_positions()
    invested = sum(float(p.get("initialValue", 0)) for p in api_positions)
    current_value = sum(float(p.get("currentValue", 0)) for p in api_positions)
    unrealized_pnl = current_value - invested

    # Stats from local state
    ws = load_state("weather")
    profit = ws.get("total_profit", 0) if ws else 0
    wins = ws.get("wins", 0) if ws else 0
    losses = ws.get("losses", 0) if ws else 0
    total = wins + losses

    print(f"\n  {'─' * 40}")
    print(f"  Investi:     {fmt_dollar(invested)} ({len(api_positions)} positions)")
    print(f"  Valeur:      {fmt_dollar(current_value)}")
    print(f"  P&L ouvert:  {fmt_dollar(unrealized_pnl)}")
    print(f"  Profit réalisé: {fmt_dollar(profit)}")
    if total > 0:
        print(f"  Win rate:    {wins}/{total} ({wins/total*100:.0f}%)")
    if ws:
        print(f"  Trades today: {ws.get('daily_trades', 0)}")

    # Quick positions summary
    if api_positions:
        print(f"\n  {'─' * 40}")
        print("  POSITIONS OUVERTES")
        print(f"  {'Marche':<40} {'Side':<5} {'Avg':<6} {'Now':<6} {'P&L':<8}")
        print(f"  {'─' * 40}")
        for p in api_positions:
            title = p.get("title", "?")
            title = title.replace("Will the highest temperature in ", "").replace("Will the lowest temperature in ", "")
            if len(title) > 38:
                title = title[:35] + "..."
            outcome = p.get("outcome", "?")
            avg = float(p.get("avgPrice", 0))
            cur = float(p.get("curPrice", 0))
            pnl = float(p.get("cashPnl", 0))
            print(f"  {title:<40} {outcome:<5} {avg:<6.2f} {cur:<6.2f} {fmt_dollar(pnl):<8}")

    # Recent errors
    log_path = BASE / "weather.log"
    if log_path.exists():
        errors = _get_recent_errors(log_path, 3)
        if errors:
            print(f"\n  {'─' * 40}")
            print("  ERREURS RECENTES")
            for e in errors:
                print(f"  {e[:80]}")

    print(f"\n{'=' * 60}")


def cmd_balance():
    """Balance rapide — from API."""
    api_positions = fetch_live_positions()
    invested = sum(float(p.get("initialValue", 0)) for p in api_positions)
    current_value = sum(float(p.get("currentValue", 0)) for p in api_positions)
    ws = load_state("weather")
    profit = ws.get("total_profit", 0) if ws else 0

    print(f"Investi:   {fmt_dollar(invested)} ({len(api_positions)} pos)")
    print(f"Valeur:    {fmt_dollar(current_value)}")
    print(f"P&L:       {fmt_dollar(current_value - invested)}")
    print(f"Profit réalisé: {fmt_dollar(profit)}")


def cmd_positions():
    """Positions detaillees — from API."""
    api_positions = fetch_live_positions()
    if not api_positions:
        print("Aucune position ouverte.")
        return

    print(f"\n{'POSITIONS OUVERTES (API)':^70}")
    print("─" * 70)
    print(f"  {'#':<3} {'Ville':<12} {'Side':<4} {'Investi':>8} {'Avg':>6} {'Now':>6} {'Valeur':>8} {'P&L':>8}")
    print("  " + "─" * 66)

    total_invested = 0
    total_value = 0
    total_pnl = 0

    for i, p in enumerate(api_positions, 1):
        outcome = p.get("outcome", "?")
        avg_price = float(p.get("avgPrice", 0))
        cur_price = float(p.get("curPrice", 0))
        init_val = float(p.get("initialValue", 0))
        cur_val = float(p.get("currentValue", 0))
        pnl = float(p.get("cashPnl", 0))
        title = p.get("title", "?")
        # Extract city from title
        city = title.replace("Will the highest temperature in ", "").replace("Will the lowest temperature in ", "").split(" be ")[0][:12]

        emoji = "🟢" if pnl >= 0 else "🔴"
        total_invested += init_val
        total_value += cur_val
        total_pnl += pnl

        print(f"  {emoji}{i:<2} {city:<12} {outcome:<4} {fmt_dollar(init_val):>8} ${avg_price:.2f}  ${cur_price:.2f}  {fmt_dollar(cur_val):>8} ${pnl:>+.2f}")

    print("  " + "─" * 66)
    print(f"  {'TOTAL':<20} {fmt_dollar(total_invested):>8} {'':>6} {'':>6} {fmt_dollar(total_value):>8} ${total_pnl:>+.2f}")
    print()

    print("  Details:")
    for i, p in enumerate(api_positions, 1):
        print(f"  [{i}] {p.get('title', '?')}")


def cmd_resolved():
    """Historique des positions resolues."""
    csv_path = BASE / "weather_trades.csv"

    print("POSITIONS RESOLUES")
    print("─" * 50)

    if not csv_path.exists():
        print("  weather_trades.csv introuvable")
        return

    wins, losses, profit = [], [], []
    with open(csv_path) as f:
        reader = csv.DictReader(f)
        for row in reader:
            action = row.get("action", "")
            if action == "WIN_CLOSED":
                wins.append(row)
                try:
                    profit.append(float(row.get("trade_size") or 0))
                except (ValueError, TypeError):
                    pass
            elif action == "LOSS_CLOSED":
                losses.append(row)
                try:
                    profit.append(float(row.get("trade_size") or 0))
                except (ValueError, TypeError):
                    pass

    total_profit = sum(profit)
    print(f"  Wins: {len(wins)} | Losses: {len(losses)} | Profit total: {fmt_dollar(total_profit)}")

    all_resolved = sorted(wins + losses, key=lambda r: r.get("timestamp", ""))
    if all_resolved:
        print(f"\n  {'Heure':<12} {'Résultat':<12} {'Ville':<14} {'P&L':<8} Question")
        print("  " + "─" * 70)
        for row in all_resolved:
            ts = row.get("timestamp", "")[:16]
            action = row.get("action", "?")
            label = "WIN ✓" if action == "WIN_CLOSED" else "LOSS ✗"
            city = row.get("city", "?")[:13]
            pnl = row.get("trade_size", "?")
            try:
                pnl_fmt = fmt_dollar(float(pnl))
            except (ValueError, TypeError):
                pnl_fmt = str(pnl)
            q = row.get("question", "?")[:45]
            print(f"  {ts:<12} {label:<12} {city:<14} {pnl_fmt:<8} {q}")


def cmd_trades(n=15):
    """Derniers trades du CSV."""
    csv_path = BASE / "weather_trades.csv"
    if not csv_path.exists():
        print("weather_trades.csv introuvable")
        return

    with open(csv_path) as f:
        reader = csv.DictReader(f)
        all_trades = list(reader)

    recent = all_trades[-n:]
    print(f"DERNIERS {len(recent)} TRADES (sur {len(all_trades)} total)")
    print("─" * 80)
    print(f"  {'Heure':<10} {'Action':<13} {'Ville':<12} {'Prix':<6} {'p_true':<7} {'Edge':<7} {'Taille':<8}")
    print("─" * 80)

    for row in recent:
        ts = row.get("timestamp", "")
        if "T" in ts:
            ts = ts.split("T")[1][:8]
        action = row.get("action", "?")
        city = row.get("city", "?")[:11]
        price = row.get("mkt_price", "")
        p_true = row.get("p_true", "")
        edge = row.get("edge", "")
        size = row.get("trade_size", "")
        reason = row.get("reason", "")

        marker = {"FILL": " ✓", "EXPIRE": " ✗", "WIN_CLOSED": " $$", "LOSS_CLOSED": " !!"}.get(action, "")

        # Format size
        if size:
            try:
                size = f"${float(size):.2f}"
            except ValueError:
                pass

        print(f"  {ts:<10} {action:<13} {city:<12} {price:<6} {p_true:<7} {edge:<7} {size:<8}{reason}{marker}")


def _get_recent_errors(log_path, n=20):
    """Get last N error lines from log."""
    errors = []
    try:
        # Read last 500 lines efficiently
        result = subprocess.run(
            ["tail", "-500", str(log_path)], capture_output=True, text=True
        )
        for line in result.stdout.splitlines():
            ll = line.lower()
            if "error" in ll or "exception" in ll or "traceback" in ll or "fail" in ll:
                errors.append(line.strip())
        return errors[-n:]
    except Exception:
        return []


def cmd_logs(n=30):
    """Dernieres lignes de log pertinentes (filtre le bruit)."""
    log_path = BASE / "weather.log"
    if not log_path.exists():
        print("weather.log introuvable")
        return

    result = subprocess.run(
        ["tail", "-300", str(log_path)], capture_output=True, text=True
    )
    lines = result.stdout.splitlines()

    # Filter: keep interesting lines, skip repetitive scan noise
    interesting = []
    skip_keywords = ["Scanning", "Checking market", "Skip:", "Already traded"]
    for line in lines:
        if any(kw in line for kw in skip_keywords):
            continue
        interesting.append(line)

    for line in interesting[-n:]:
        print(line)


def cmd_errors(n=20):
    """Erreurs recentes dans les logs."""
    log_path = BASE / "weather.log"
    if not log_path.exists():
        print("weather.log introuvable")
        return

    errors = _get_recent_errors(log_path, n)
    if not errors:
        print("Aucune erreur recente.")
        return

    print(f"ERREURS RECENTES ({len(errors)} trouvees)")
    print("─" * 60)
    for e in errors:
        print(f"  {e[:120]}")


def cmd_pnl():
    """Analyse P&L — positions from API, stats from local."""
    ws = load_state("weather")
    csv_path = BASE / "weather_trades.csv"
    api_positions = fetch_live_positions()

    invested = sum(float(p.get("initialValue", 0)) for p in api_positions)
    current_value = sum(float(p.get("currentValue", 0)) for p in api_positions)

    wins = ws.get("wins", 0) if ws else 0
    losses = ws.get("losses", 0) if ws else 0
    total = wins + losses
    profit = ws.get("total_profit", 0) if ws else 0

    print("P&L ANALYSIS")
    print("─" * 50)
    print(f"  Profit réalisé:  {fmt_dollar(profit)}")
    print(f"  P&L ouvert:      {fmt_dollar(current_value - invested)}")
    print(f"  Win rate:        {wins}/{total} ({wins/total*100:.0f}%)" if total > 0 else "  Win rate:        N/A")
    print(f"  Capital investi: {fmt_dollar(invested)}")
    print(f"  Valeur actuelle: {fmt_dollar(current_value)}")

    if csv_path.exists():
        with open(csv_path) as f:
            reader = csv.DictReader(f)
            fills = []
            for row in reader:
                if row.get("action") == "FILL":
                    fills.append(row)

        if fills:
            print(f"\n  Fills total: {len(fills)}")
            total_size = sum(float(r.get("trade_size", 0) or 0) for r in fills)
            avg_edge = sum(float(r.get("edge", 0) or 0) for r in fills) / len(fills) if fills else 0
            avg_price = sum(float(r.get("mkt_price", 0) or 0) for r in fills) / len(fills) if fills else 0
            print(f"  Volume total:    {fmt_dollar(total_size)}")
            print(f"  Edge moyen:      {avg_edge:.1%}")
            print(f"  Prix moyen:      {avg_price:.2f}")

    # Trades CSV stats
    if csv_path.exists():
        with open(csv_path) as f:
            reader = csv.DictReader(f)
            actions = {}
            for row in reader:
                a = row.get("action", "?")
                actions[a] = actions.get(a, 0) + 1

        print(f"\n  Actions breakdown:")
        for a, c in sorted(actions.items()):
            print(f"    {a}: {c}")


def cmd_process():
    """Check si le bot tourne."""
    for name, keyword in [("Weather Bot", "weather_bot"), ("Radar", "radar.py"), ("Sniper", "sniper")]:
        pids = check_process(keyword)
        if pids:
            print(f"  {name}: EN COURS (PID {', '.join(pids)})")
        else:
            print(f"  {name}: ARRETE")


# ─── Main ─────────────────────────────────────────────────

COMMANDS = {
    "status": cmd_status,
    "balance": cmd_balance,
    "positions": cmd_positions,
    "pos": cmd_positions,
    "resolved": cmd_resolved,
    "trades": cmd_trades,
    "logs": cmd_logs,
    "errors": cmd_errors,
    "pnl": cmd_pnl,
    "process": cmd_process,
    "ps": cmd_process,
}

def main():
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help", "help"):
        print(__doc__)
        return

    cmd = sys.argv[1].lower()
    if cmd not in COMMANDS:
        print(f"Commande inconnue: {cmd}")
        print(f"Commandes dispo: {', '.join(COMMANDS.keys())}")
        return

    # Optional numeric arg (for logs, errors, trades)
    n_arg = None
    if len(sys.argv) > 2:
        try:
            n_arg = int(sys.argv[2])
        except ValueError:
            pass

    func = COMMANDS[cmd]
    if n_arg and cmd in ("logs", "errors", "trades"):
        func(n_arg)
    else:
        func()


if __name__ == "__main__":
    main()
