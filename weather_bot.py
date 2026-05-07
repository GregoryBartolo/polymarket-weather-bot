#!/usr/bin/env python3
"""
Polymarket Weather Bot v6 — New Market Sniper
Détecte les nouveaux marchés weather en temps réel (WebSocket + polling 30s).
Logique: percentile p10 (below) / p90 (above) de l'ensemble GFS+ECMWF,
         MIN_DISTANCE 2°C par défaut (3°C Istanbul), MAX_PRICE 0.75,
         RESOLVER METAR/ASOS si résolution < 8h, filtre lowest-temp.
"""

import os, sys, time, json, re, csv, logging, asyncio, threading
import numpy as np
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse, parse_qs

import requests
from dotenv import load_dotenv
from py_clob_client_v2.client import ClobClient
from py_clob_client_v2.clob_types import OrderArgs, PartialCreateOrderOptions

load_dotenv()

# ═══════════════════════════════════════════════════════════════════════════
#  CONFIG
# ═══════════════════════════════════════════════════════════════════════════

CLOB_HOST = "https://clob.polymarket.com"
GAMMA_API = "https://gamma-api.polymarket.com"
DATA_API  = "https://data-api.polymarket.com"
CHAIN_ID  = 137

PRIVATE_KEY    = os.getenv("PRIVATE_KEY")
WALLET_ADDRESS = os.getenv("WALLET_ADDRESS")
PROXY_WALLET   = os.getenv("PROXY_WALLET", WALLET_ADDRESS)

# ── Detection ──
WS_URL           = "wss://ws-subscriptions-clob.polymarket.com/ws/market"
POLL_INTERVAL     = 30        # secondes entre chaque poll Gamma
FORECAST_REFRESH  = 3600      # 1h refresh forecasts (réduit pression rate limit Open-Meteo free tier)
FORECAST_FAIL_TTL = 300       # 5 min avant de retenter une coord qui a échoué (panne transitoire OpenMeteo)
SYNC_INTERVAL     = 60        # 60s entre chaque sync positions

# ── Risk ──
INITIAL_BANKROLL   = 181.0
KILL_SWITCH_PCT    = 0.40
ORDER_SIZE         = 2.0      # $2 fixe par outcome
MAX_ORDERS_MARKET  = 20       # max 20 ordres par ville/date (plusieurs bands)
DAILY_SPEND_CAP    = 30.0     # max $30/jour (mode observation)
MAX_OPEN_POSITIONS = 15
MAX_PENDING        = 15
ORDER_TTL          = 600      # 10 min
PRICE_PREMIUM      = 0.02     # 2c au-dessus du mid
MIN_PRICE          = 0.05
MAX_PRICE          = 0.75
RESOLVER_MAX_PRICE = 0.92       # plafond relevé pour signaux RESOLVER (METAR observé, confiance 95%)
MAX_HORIZON_DAYS   = 2          # ne trader que D+0 à D+2 (forecast fiable)
MIN_DISTANCE       = 2.0        # was 1.0 — tous les trades 1.0–1.9°C sont perdants
CITY_MIN_DISTANCE  = {
    "istanbul": 3.0,            # ECMWF biais systématique — 2 trades, 2 pertes
    "seoul":    3.0,            # zone marginale 2.0-2.7°C : 0W/3L actées + 1 quasi-actée (2026-05-02)
}
RESOLVER_HORIZON_H = 8          # basculer vers observation METAR si résolution < 8h
RESOLVER_RESCAN_INTERVAL = 900  # re-scan des marchés proches de résolution toutes les 15 min
RESOLVER_RESCAN_WINDOW_H = 12   # marge au-dessus de RESOLVER_HORIZON_H pour attraper les entrées

# ── Open-Meteo ──
ENSEMBLE_API = "https://ensemble-api.open-meteo.com/v1/ensemble"

# ── Files ──
STATE_FILE = "weather_state.json"
LOG_FILE   = "weather.log"

# ── Logging (rotation 5 MB, 3 fichiers max) ──
log = logging.getLogger("weather")
log.setLevel(logging.INFO)
from logging.handlers import RotatingFileHandler
_fmt = logging.Formatter("%(asctime)s %(message)s", datefmt="%H:%M:%S")
_fh = RotatingFileHandler(LOG_FILE, maxBytes=5*1024*1024, backupCount=3)
_fh.setFormatter(_fmt)
_sh = logging.StreamHandler(sys.stdout)
_sh.setFormatter(_fmt)
log.addHandler(_fh)
log.addHandler(_sh)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("urllib3").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)


# ═══════════════════════════════════════════════════════════════════════════
#  CITIES
# ═══════════════════════════════════════════════════════════════════════════

CITIES = {
    "new york city": (40.71, -74.01), "nyc": (40.71, -74.01),
    "new york": (40.71, -74.01),
    "chicago": (41.88, -87.63), "dallas": (32.78, -96.80),
    "houston": (29.76, -95.37), "miami": (25.76, -80.19),
    "austin": (30.27, -97.74), "seattle": (47.61, -122.33),
    "san francisco": (37.77, -122.42), "los angeles": (34.05, -118.24),
    "atlanta": (33.75, -84.39), "denver": (39.74, -104.99),
    "toronto": (43.65, -79.38),
    "london": (51.51, -0.13), "paris": (48.86, 2.35),
    "munich": (48.14, 11.58), "warsaw": (52.23, 21.01),
    "milan": (45.46, 9.19), "madrid": (40.42, -3.70),
    "istanbul": (41.01, 28.98), "tel aviv": (32.09, 34.78),
    "tokyo": (35.68, 139.69), "seoul": (37.57, 126.98),
    "beijing": (39.90, 116.40), "shanghai": (31.23, 121.47),
    "shenzhen": (22.54, 114.06), "singapore": (1.35, 103.82),
    "qingdao": (36.07, 120.38),
    "hong kong": (22.32, 114.17), "taipei": (25.03, 121.57),
    "wellington": (-41.29, 174.78),
    "buenos aires": (-34.60, -58.38),
    "são paulo": (-23.55, -46.63), "sao paulo": (-23.55, -46.63),
    "ankara": (39.93, 32.86), "wuhan": (30.59, 114.31),
    "chongqing": (29.56, 106.55), "chengdu": (30.57, 104.07),
    "lucknow": (26.85, 80.95),
    "amsterdam": (52.37, 4.89),
    "helsinki": (60.17, 24.94),
    "moscow": (55.75, 37.62),
    "mexico city": (19.43, -99.13),
    "busan": (35.10, 129.04),
    "cape town": (-33.93, 18.42),
    "jakarta": (-6.21, 106.85),
    "kuala lumpur": (3.14, 101.69),
    "manila": (14.60, 120.98),
    "lagos": (6.45, 3.39),
    "karachi": (24.86, 67.01),
    "jeddah": (21.49, 39.19),
    "guangzhou": (23.13, 113.26),
    "panama city": (8.99, -79.52),
}

MONTH_MAP = {
    "january": 1, "february": 2, "march": 3, "april": 4,
    "may": 5, "june": 6, "july": 7, "august": 8,
    "september": 9, "october": 10, "november": 11, "december": 12,
}


# ═══════════════════════════════════════════════════════════════════════════
#  API — SOURCE DE VÉRITÉ
# ═══════════════════════════════════════════════════════════════════════════

def fetch_api_positions():
    """Fetch ALL real positions from Polymarket data API — source de vérité."""
    try:
        resp = requests.get(
            f"{DATA_API}/positions",
            params={"user": PROXY_WALLET, "sizeThreshold": "0.1"},
            timeout=15,
        )
        resp.raise_for_status()
        return resp.json()
    except Exception as e:
        log.warning(f"  Fetch positions API error: {e}")
        return None


def extract_city_from_title(title):
    tl = title.lower()
    for name in sorted(CITIES.keys(), key=len, reverse=True):
        if name in tl:
            return name
    return "unknown"


def is_weather_title(title):
    tl = title.lower()
    return any(kw in tl for kw in ["temperature", "°f", "°c"])


# ═══════════════════════════════════════════════════════════════════════════
#  QUESTION PARSER
# ═══════════════════════════════════════════════════════════════════════════

def parse_weather_question(question):
    """
    Parse: "Will the highest temperature in Dallas be between 60-61°F on March 28?"
    → {city, lat, lon, date, temp_low, temp_high, unit, qtype}
    """
    question = question.replace("º", "°").replace("˚", "°")
    q = question.lower()

    if "precipitation" in q or "mm of" in q:
        return None
    if "global temperature" in q:
        return None
    if "lowest temperature" in q or "lowest temp" in q:
        return None
    if "temperature" not in q and "°" not in question:
        return None

    city = None
    for name in sorted(CITIES.keys(), key=len, reverse=True):
        if name in q:
            city = name
            break
    if not city:
        return None

    lat, lon = CITIES[city]

    date_match = re.search(r'\bon (\w+) (\d+)', q)
    if not date_match:
        return None

    month = MONTH_MAP.get(date_match.group(1))
    if not month:
        return None
    day = int(date_match.group(2))
    year = datetime.now().year
    try:
        date_str = datetime(year, month, day).strftime("%Y-%m-%d")
    except ValueError:
        return None

    # 1. "between 60-61°F"
    m = re.search(r'between (\d+)-(\d+)\s*°\s*([cfCF])', question)
    if m:
        return {"city": city, "lat": lat, "lon": lon, "date": date_str,
                "temp_low": float(m.group(1)), "temp_high": float(m.group(2)),
                "unit": m.group(3).upper(), "qtype": "range"}

    # 2. "8°C or below"
    m = re.search(r'(\d+)\s*°\s*([cfCF])\s*or below', question, re.I)
    if m:
        return {"city": city, "lat": lat, "lon": lon, "date": date_str,
                "temp_low": -100, "temp_high": float(m.group(1)),
                "unit": m.group(2).upper(), "qtype": "below"}

    # 3. "86°F or higher"
    m = re.search(r'(\d+)\s*°\s*([cfCF])\s*or higher', question, re.I)
    if m:
        return {"city": city, "lat": lat, "lon": lon, "date": date_str,
                "temp_low": float(m.group(1)), "temp_high": 200,
                "unit": m.group(2).upper(), "qtype": "above"}

    # 4. "be 22°C" (exact)
    m = re.search(r'be (\d+)\s*°\s*([cfCF])', question, re.I)
    if m:
        temp = float(m.group(1))
        return {"city": city, "lat": lat, "lon": lon, "date": date_str,
                "temp_low": temp, "temp_high": temp,
                "unit": m.group(2).upper(), "qtype": "exact"}

    return None


# ═══════════════════════════════════════════════════════════════════════════
#  ENSEMBLE FORECAST
# ═══════════════════════════════════════════════════════════════════════════

_forecast_cache = {}


def fetch_ensemble(lat, lon):
    """Fetch multi-model ensemble: GFS (31) + ECMWF IFS (51) = ~82 members."""
    key = (round(lat, 2), round(lon, 2))
    cached = _forecast_cache.get(key)
    if cached:
        age = time.time() - cached["ts"]
        if cached["data"] is None and age < FORECAST_FAIL_TTL:
            return None
        if cached["data"] is not None and age < FORECAST_REFRESH:
            return cached["data"]

    result = {}
    models_ok = []

    for model, n_members in [("gfs_seamless", 30), ("ecmwf_ifs025", 50)]:
        try:
            resp = requests.get(ENSEMBLE_API, params={
                "latitude": lat, "longitude": lon,
                "daily": "temperature_2m_max",
                "models": model,
                "forecast_days": 7,
                "timezone": "auto",
            }, timeout=15)
            resp.raise_for_status()
            data = resp.json()
        except Exception as e:
            log.warning(f"  Forecast {model} ({lat},{lon}): {type(e).__name__}: {str(e)[:120]}")
            continue

        daily = data.get("daily", {})
        dates = daily.get("time", [])

        for i, date in enumerate(dates):
            if date not in result:
                result[date] = []
            base = daily.get("temperature_2m_max", [])
            if i < len(base) and base[i] is not None:
                result[date].append(base[i])
            for m_idx in range(1, n_members + 1):
                vals = daily.get(f"temperature_2m_max_member{m_idx:02d}", [])
                if i < len(vals) and vals[i] is not None:
                    result[date].append(vals[i])

        models_ok.append(model)

    if not result:
        prev = _forecast_cache.get(key)
        _forecast_cache[key] = {"data": None, "ts": time.time()}
        # Log une seule fois par cycle de fail TTL, pas à chaque retry bloqué
        if prev is None or prev.get("data") is not None:
            log.error(f"  Forecast error ({lat},{lon}): aucun modele disponible — throttle {FORECAST_FAIL_TTL}s")
        return None

    _forecast_cache[key] = {"data": result, "ts": time.time()}
    sample = list(result.values())[0]
    log.debug(f"  Forecast {lat},{lon}: {len(result)} days, "
              f"{len(sample)} members ({'+'.join(models_ok)})")
    return result


def c_to_f(c):
    return c * 9 / 5 + 32


def f_to_c(f):
    return (f - 32) * 5 / 9


def calculate_p_true(ensemble_temps_c, temp_low, temp_high, unit, qtype):
    """P(temperature in range) from ensemble members."""
    if not ensemble_temps_c:
        return None

    if unit == "F":
        temps = [c_to_f(t) for t in ensemble_temps_c]
    else:
        temps = list(ensemble_temps_c)

    n = len(temps)

    if qtype == "exact":
        count = sum(1 for t in temps if round(t) == temp_low)
    elif qtype == "range":
        count = sum(1 for t in temps if temp_low <= round(t) <= temp_high)
    elif qtype == "below":
        count = sum(1 for t in temps if round(t) <= temp_high)
    elif qtype == "above":
        count = sum(1 for t in temps if round(t) >= temp_low)
    else:
        return None

    return count / n


def get_forecast_mean_max(ensemble_temps_c):
    """Retourne la température max moyenne de l'ensemble (en °C)."""
    if not ensemble_temps_c:
        return None
    return sum(ensemble_temps_c) / len(ensemble_temps_c)


def preload_all_forecasts():
    """Précharge les forecasts pour toutes les villes connues."""
    unique_coords = set()
    loaded = 0
    for name, (lat, lon) in CITIES.items():
        key = (round(lat, 2), round(lon, 2))
        if key not in unique_coords:
            unique_coords.add(key)
            if fetch_ensemble(lat, lon) is not None:
                loaded += 1
    log.info(f"Forecasts prechargés: {loaded}/{len(unique_coords)} localisations")


def format_temp_range(p):
    u = p["unit"]
    qtype = p.get("qtype", "exact")
    if qtype == "exact":
        return f"{p['temp_low']:.0f}°{u}"
    elif qtype == "range":
        return f"{p['temp_low']:.0f}-{p['temp_high']:.0f}°{u}"
    elif qtype == "below":
        return f"<={p['temp_high']:.0f}°{u}"
    elif qtype == "above":
        return f">={p['temp_low']:.0f}°{u}"
    return f"{p['temp_low']}-{p['temp_high']}°{u}"


def compute_edge(parsed, ensemble):
    """Seuil (p10 below / p90 above) et distance au marche. Retourne dict ou None."""
    qtype = parsed["qtype"]
    unit = parsed["unit"]

    if qtype == "above":
        mkt = parsed["temp_low"]
    elif qtype == "exact":
        mkt = parsed["temp_low"]
    elif qtype in ("below", "range"):
        mkt = parsed["temp_high"]
    else:
        return None

    if unit == "F":
        mkt = f_to_c(mkt)

    if qtype == "above":
        threshold = float(np.percentile(ensemble, 90))
        distance = mkt - threshold
        label = "p90"
    else:
        threshold = float(np.percentile(ensemble, 10))
        distance = threshold - mkt
        label = "p10"

    return {"market_temp_c": mkt, "threshold": threshold,
            "distance": distance, "label": label}


# ═══════════════════════════════════════════════════════════════════════════
#  RESOLVER ALIGNMENT — METAR / ASOS observation
# ═══════════════════════════════════════════════════════════════════════════

def compute_hours_to_resolution(market, date_str_fallback=""):
    """Heures jusqu'à la fin de résolution du marché.

    Priorise `endDate` (datetime ISO complet) sur `endDateIso` (date seule,
    parse en minuit UTC → décalage 12h par rapport à la vraie fin).
    Retourne 999 si parse impossible (désactive RESOLVER safely).
    """
    end_str = market.get("endDate") or market.get("endDateIso") or ""
    try:
        if end_str:
            end_dt = datetime.fromisoformat(end_str.replace("Z", "+00:00"))
            if end_dt.tzinfo is None:
                end_dt = end_dt.replace(tzinfo=timezone.utc)
        elif date_str_fallback:
            end_dt = (datetime.strptime(date_str_fallback, "%Y-%m-%d")
                      .replace(tzinfo=timezone.utc) + timedelta(hours=23))
        else:
            return 999
        return (end_dt - datetime.now(timezone.utc)).total_seconds() / 3600
    except (ValueError, TypeError):
        return 999


def extract_resolver_station(market):
    """Extrait le code ICAO de la resolutionSource du marché."""
    text = (market.get("resolutionSource") or "") + " " + (market.get("description") or "")
    urls = re.findall(r'https?://[^\s\)]+', text)
    resolver_url = urls[0] if urls else None
    for url in urls:
        parsed_url = urlparse(url)
        params = parse_qs(parsed_url.query)
        if "site" in params:
            return params["site"][0], resolver_url
        segments = [s for s in parsed_url.path.split("/") if s]
        for seg in reversed(segments):
            if re.fullmatch(r'[A-Z]{4}', seg):
                return seg, resolver_url
    return None, resolver_url


def get_observed_max_temp_metar(station, unit="C"):
    """Température max observée sur 24h via aviationweather.gov (retourne °C ou °F)."""
    try:
        r = requests.get("https://aviationweather.gov/api/data/metar",
                         params={"ids": station, "format": "json", "hours": 24},
                         timeout=10)
        data = r.json()
        temps_c = [obs["temp"] for obs in data if obs.get("temp") is not None]
        if not temps_c:
            return None
        max_c = max(temps_c)
        return max_c if unit == "C" else max_c * 9 / 5 + 32
    except Exception as e:
        log.debug(f"  METAR error {station}: {e}")
        return None


def get_observed_max_temp_mesonet(station, date_local, tz, unit="C"):
    """Fallback Iowa State Mesonet — US + partiel international."""
    data_field = "tmpc" if unit == "C" else "tmpf"
    y, m, d = date_local.split("-")
    try:
        r = requests.get("https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py",
                         params={"station": station, "data": data_field,
                                 "year1": y, "month1": m, "day1": d,
                                 "year2": y, "month2": m, "day2": d,
                                 "tz": tz, "format": "onlycomma", "latlon": "no",
                                 "missing": "M", "trace": "T", "direct": "no", "report_type": 1},
                         timeout=10)
        temps = []
        for line in r.text.strip().split("\n")[1:]:
            parts = line.split(",")
            if len(parts) >= 3 and parts[2] not in ("M", "T", ""):
                try:
                    temps.append(float(parts[2]))
                except ValueError:
                    pass
        return max(temps) if temps else None
    except Exception as e:
        log.debug(f"  Mesonet error {station}: {e}")
        return None


def get_observed_max_temp(station, date_local, tz="UTC", unit="C"):
    """METAR en priorité, Mesonet en fallback. Retourne max temp en °C (ou °F si unit='F')."""
    return get_observed_max_temp_metar(station, unit) or \
           get_observed_max_temp_mesonet(station, date_local, tz, unit)


# ═══════════════════════════════════════════════════════════════════════════
#  STATE
# ═══════════════════════════════════════════════════════════════════════════

def load_state():
    defaults = {
        "daily_trades": 0, "daily_date": "",
        "daily_spend": 0.0,
        "pending_orders": [],
        "position_metadata": {},
        "total_profit": 0.0, "total_trades": 0,
        "wins": 0, "losses": 0,
        "snipe_counts": {},
        "closed_token_ids": [],
        "above_resolutions": 0,
        "equity_watermark": 0.0,
    }
    try:
        with open(STATE_FILE) as f:
            data = json.load(f)
        if "open_positions" in data and "position_metadata" not in data:
            meta = {}
            for p in data.get("open_positions", []):
                tid = p.get("token_id", "")
                if tid:
                    meta[tid] = {
                        "city": p.get("city", ""),
                        "date": p.get("date", ""),
                        "p_true": p.get("p_true", 0),
                        "buy_price": p.get("buy_price", 0),
                        "end_date": p.get("end_date", ""),
                    }
            data["position_metadata"] = meta
        data.pop("open_positions", None)
        data.pop("bankroll", None)
        for k, v in defaults.items():
            data.setdefault(k, v)
        data["open_positions"] = []
        data["bankroll"] = 0
        return data
    except (FileNotFoundError, json.JSONDecodeError):
        return {**defaults, "open_positions": [], "bankroll": 0}


def save_state(state):
    to_save = {
        "daily_trades": state.get("daily_trades", 0),
        "daily_date": state.get("daily_date", ""),
        "daily_spend": state.get("daily_spend", 0.0),
        "total_profit": state.get("total_profit", 0.0),
        "total_trades": state.get("total_trades", 0),
        "wins": state.get("wins", 0),
        "losses": state.get("losses", 0),
        "pending_orders": state.get("pending_orders", []),
        "position_metadata": state.get("position_metadata", {}),
        "snipe_counts": state.get("snipe_counts", {}),
        "closed_token_ids": list(state.get("closed_token_ids", [])),
        "above_resolutions": state.get("above_resolutions", 0),
        "equity_watermark": state.get("equity_watermark", 0.0),
    }
    with open(STATE_FILE, "w") as f:
        json.dump(to_save, f, indent=2, default=str)


def compute_equity(state):
    """Equity = cash bankroll + valeur actuelle des positions (fallback trade_size)."""
    bankroll = float(state.get("bankroll") or INITIAL_BANKROLL)
    pos_value = 0.0
    for p in state.get("open_positions", []):
        shares = float(p.get("shares", 0) or 0)
        cur_price = p.get("cur_price")
        if cur_price is not None and cur_price > 0:
            pos_value += shares * float(cur_price)
        else:
            pos_value += float(p.get("trade_size", 0) or 0)
    return bankroll + pos_value


def reset_daily(state):
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if state.get("daily_date") != today:
        state["daily_trades"] = 0
        state["daily_spend"] = 0.0
        state["daily_date"] = today
        state["snipe_counts"] = {}


def sync_from_api(client, state):
    """Sync bankroll + positions depuis l'API Polymarket — source de vérité."""
    from py_clob_client_v2.clob_types import BalanceAllowanceParams, AssetType

    # 1. Bankroll
    try:
        resp = client.get_balance_allowance(
            BalanceAllowanceParams(asset_type=AssetType.COLLATERAL)
        )
        if isinstance(resp, dict):
            balance = float(resp.get("balance", 0)) / 1e6
            old = state.get("bankroll", 0)
            if abs(balance - old) > 0.01:
                log.info(f"  Bankroll sync: ${old:.2f} -> ${balance:.2f}")
            state["bankroll"] = balance
    except Exception as e:
        log.warning(f"  Sync bankroll echoue: {e}")

    # 2. Positions from data API
    api_positions = fetch_api_positions()
    if api_positions is not None:
        meta = state.get("position_metadata", {})
        new_positions = []
        to_resolve = []

        for ap in api_positions:
            token_id = ap.get("asset", "")
            title = ap.get("title", "")
            size = float(ap.get("size", 0))

            if size < 0.1:
                continue
            if not is_weather_title(title):
                continue

            local = meta.get(token_id, {})
            city = local.get("city") or extract_city_from_title(title)
            avg_price = float(ap.get("avgPrice", 0))
            buy_price = local.get("buy_price") or avg_price
            outcome = ap.get("outcome", "Yes")
            side = "YES" if outcome == "Yes" else "NO"
            cur_price = float(ap.get("curPrice", 0))

            pos = {
                "token_id": token_id,
                "question": title,
                "side": side,
                "city": city,
                "date": local.get("date", ap.get("endDate", "")),
                "buy_price": buy_price,
                "shares": size,
                "trade_size": float(ap.get("initialValue", size * buy_price)),
                "p_true": local.get("p_true", 0),
                "end_date": local.get("end_date", ap.get("endDate", "")),
                "cur_price": cur_price,
                "current_value": float(ap.get("currentValue", 0)),
                "qtype": local.get("qtype"),
            }

            # Position résolue mais non encore redeemée: déclencher
            # check_resolutions une seule fois (skip si déjà actée).
            already_closed = set(state.get("closed_token_ids", []))
            if ap.get("redeemable") and (cur_price <= 0.05 or cur_price >= 0.95):
                if token_id not in already_closed:
                    to_resolve.append(pos)
                # Sinon: position redeemable déjà actée comme WIN/LOSS,
                # on l'exclut de open_positions pour ne plus la voir.
            else:
                new_positions.append(pos)

        old_count = len(state.get("open_positions", []))
        if len(new_positions) != old_count:
            log.info(f"  Positions sync: {old_count} -> {len(new_positions)} (API)")
        state["open_positions"] = new_positions

        if to_resolve:
            log.info(f"  {len(to_resolve)} positions redeemable detectees -> check_resolutions")
            check_resolutions(to_resolve, state)

        # Update equity watermark (high-water mark pour le kill switch)
        eq = compute_equity(state)
        prev_wm = float(state.get("equity_watermark", 0) or 0)
        if eq > prev_wm:
            state["equity_watermark"] = eq

    # 3. Pending orders — verify fills
    try:
        open_orders = client.get_open_orders()
        if isinstance(open_orders, list):
            active_ids = {o.get("id", "") or o.get("orderID", "")
                          for o in open_orders if isinstance(o, dict)}
            api_tids = {p["token_id"] for p in state.get("open_positions", [])}

            still_pending = []
            for order in state.get("pending_orders", []):
                oid = order.get("order_id", "")
                tid = order.get("token_id", "")
                age = time.time() - order.get("ts", 0)

                if oid and oid in active_ids:
                    # Ordre toujours actif → reset compteur absence
                    order["missing_ticks"] = 0
                    still_pending.append(order)
                elif tid in api_tids:
                    log.info(f"  Fill confirme (API): {order.get('city','?')}")
                    state.setdefault("position_metadata", {})[tid] = {
                        "city": order.get("city", ""),
                        "date": order.get("date", ""),
                        "p_true": order.get("p_true", 0),
                        "buy_price": order.get("price", 0),
                        "end_date": order.get("end_date", ""),
                        "qtype": order.get("qtype"),
                    }
                    state["total_trades"] = state.get("total_trades", 0) + 1
                    log_trade_csv("FILL", order.get("city", "?"), order.get("date"),
                                  order.get("question", ""), order.get("p_true"),
                                  order.get("price"), order.get("edge"), None,
                                  order.get("trade_size"),
                                  p10=order.get("p10"), distance=order.get("distance"),
                                  qtype=order.get("qtype"))
                else:
                    # Ni dans les ordres actifs, ni dans les positions.
                    # On attend 2 ticks consécutifs avant d'expirer pour
                    # laisser le temps à data-api de refléter un fill tardif.
                    missing = order.get("missing_ticks", 0) + 1
                    order["missing_ticks"] = missing
                    if age >= ORDER_TTL and missing >= 2:
                        refund = order.get("trade_size", 0)
                        state["daily_spend"] = max(0, state.get("daily_spend", 0) - refund)
                        state["daily_trades"] = max(0, state.get("daily_trades", 0) - 1)
                        log.info(f"  EXPIRE refund: {order.get('city','?')} -${refund:.1f} -> spend ${state['daily_spend']:.1f}")
                        log_trade_csv("EXPIRE", order.get("city", "?"), order.get("date"),
                                      order.get("question", ""), order.get("p_true"),
                                      order.get("price"), order.get("edge"), None, None,
                                      qtype=order.get("qtype"))
                    else:
                        still_pending.append(order)

            state["pending_orders"] = still_pending
    except Exception as e:
        log.warning(f"  Sync ordres echoue: {e}")


def check_resolutions(disappeared, state):
    """Check Gamma API for disappeared positions to record WIN/LOSS."""
    already_closed = set(state.get("closed_token_ids", []))
    for pos in disappeared:
        token_id = pos["token_id"]
        if token_id in already_closed:
            continue
        city = pos.get("city", "?")
        date = pos.get("date", "?")
        shares = pos.get("shares", 0)
        trade_size = pos.get("trade_size", 0)

        try:
            r = requests.get(f"{GAMMA_API}/markets",
                             params={"clob_token_ids": token_id}, timeout=10)
            data = r.json()
            if not data:
                # Gamma ne retourne rien pour les marchés déjà résolus → fallback sur cur_price
                cur_price = pos.get("cur_price", -1)
                if cur_price >= 0.95:
                    our_price = cur_price
                    log.info(f"  Gamma vide, fallback cur_price={cur_price:.2f}: {city} → WIN")
                elif cur_price <= 0.05:
                    our_price = cur_price
                    log.info(f"  Gamma vide, fallback cur_price={cur_price:.2f}: {city} → LOSS")
                else:
                    log.info(f"  Position disparue sans resolution Gamma (cur_price={cur_price:.2f}): {city}")
                    continue
            else:
                mkt = data[0]
                tokens = json.loads(mkt.get("clobTokenIds", "[]"))
                prices = json.loads(mkt.get("outcomePrices", "[]"))

                if token_id in tokens and prices:
                    idx = tokens.index(token_id)
                    our_price = float(prices[idx]) if idx < len(prices) else 0.5
                else:
                    our_price = 0.5

            pos_qtype = pos.get("qtype") or state.get("position_metadata", {}).get(token_id, {}).get("qtype")

            if our_price >= 0.95:
                profit = shares - trade_size
                state["total_profit"] = state.get("total_profit", 0) + profit
                state["wins"] = state.get("wins", 0) + 1
                log.info(f"  WIN: {city} {date} | +${profit:.2f} ({shares:.1f}sh)")
                log_trade_csv("WIN_CLOSED", city, date, pos.get("question", ""),
                              pos.get("p_true"), pos.get("buy_price"),
                              None, None, profit, qtype=pos_qtype)
            elif our_price <= 0.05:
                state["total_profit"] = state.get("total_profit", 0) - trade_size
                state["losses"] = state.get("losses", 0) + 1
                log.info(f"  LOSS: {city} {date} | -${trade_size:.2f}")
                log_trade_csv("LOSS_CLOSED", city, date, pos.get("question", ""),
                              pos.get("p_true"), pos.get("buy_price"),
                              None, None, -trade_size, qtype=pos_qtype)
            else:
                log.info(f"  Position disparue mais pas resolue ({our_price:.2f}): {city} {date} — ignoree")
                continue

            if pos_qtype == "above":
                state["above_resolutions"] = state.get("above_resolutions", 0) + 1

            state.get("position_metadata", {}).pop(token_id, None)
            state.setdefault("closed_token_ids", []).append(token_id)

        except Exception as e:
            log.debug(f"  Resolution check error {city}: {e}")


# ═══════════════════════════════════════════════════════════════════════════
#  TRADE LOG (CSV)
# ═══════════════════════════════════════════════════════════════════════════

TRADE_LOG = "weather_trades.csv"

def log_trade_csv(action, city, date, question, p_true, mkt_price,
                  edge, ev, trade_size, reason="", p10=None, distance=None,
                  qtype=None):
    import csv
    exists = os.path.exists(TRADE_LOG)
    with open(TRADE_LOG, "a", newline="") as f:
        w = csv.writer(f)
        if not exists:
            w.writerow(["timestamp", "action", "city", "date", "question",
                        "p_true", "mkt_price", "edge", "ev",
                        "trade_size", "reason", "p10", "distance", "qtype"])
        w.writerow([
            datetime.now().isoformat(timespec="seconds"),
            action, city, date, question[:80] if question else "",
            f"{p_true:.3f}" if p_true is not None else "",
            f"{mkt_price:.3f}" if mkt_price is not None else "",
            f"{edge:.3f}" if edge is not None else "",
            f"{ev:.3f}" if ev is not None else "",
            f"{trade_size:.2f}" if trade_size else "",
            reason,
            f"{p10:.1f}" if p10 is not None else "",
            f"{distance:.1f}" if distance is not None else "",
            qtype or "",
        ])


def migrate_trade_csv():
    """Ajoute la colonne qtype au CSV si absente. Lignes historiques marquees 'below'."""
    import csv
    if not os.path.exists(TRADE_LOG):
        return
    with open(TRADE_LOG, newline="") as f:
        rows = list(csv.reader(f))
    if not rows:
        return
    header = rows[0]
    if "qtype" in header:
        return
    new_header = header + ["qtype"]
    new_rows = [new_header] + [r + ["below"] for r in rows[1:]]
    with open(TRADE_LOG, "w", newline="") as f:
        csv.writer(f).writerows(new_rows)
    log.info(f"CSV migre: colonne qtype ajoutee ({len(rows)-1} lignes historiques = 'below')")


# ═══════════════════════════════════════════════════════════════════════════
#  CALIBRATION LOGGING (Action 2 wiki — MAE par ville)
# ═══════════════════════════════════════════════════════════════════════════
#
# Enregistre pour chaque marché évalué : forecast au scan + observation à la
# résolution. Permet de calculer la MAE par ville en 2-3 semaines au lieu de
# 5 mois (la MAE est par marché résolu, pas par trade pris).
#
# Architecture : dict en mémoire (idempotent par token_id) + flush périodique
# vers CSV. Catch-up post-resolution toutes les 30 min via METAR.

CALIBRATION_CSV = "weather_calibration.csv"
CALIBRATION_HEADERS = [
    "timestamp_scan", "token_id", "city", "market_date",
    "market_threshold", "market_qtype",
    "forecast_mean", "forecast_p10", "forecast_p90", "forecast_source",
    "icao", "traded",
    "observed_max", "observed_timestamp", "error",
]
_calibration_log = {}              # token_id -> row dict
_calibration_lock = threading.Lock()
_calibration_dirty = False         # True si flush nécessaire
_calibration_stats = {             # compteurs cumulés (loggés au flush)
    "scans": 0,                    # appels log_calibration_scan réussis
    "scans_skipped": 0,            # qtype non géré, missing token_id, etc.
    "trades_marked": 0,            # mark_calibration_traded réussis
    "catchup_fetched": 0,          # observations remplies au total
    "catchup_failed": 0,           # METAR fetch returned None
    "catchup_no_icao": 0,          # marché résolu sans ICAO (skip silencieux)
}


def load_calibration_log():
    """Charge le CSV calibration en mémoire au démarrage. Tolère absence/corruption."""
    global _calibration_dirty
    if not os.path.exists(CALIBRATION_CSV):
        return
    try:
        with open(CALIBRATION_CSV, newline="") as f:
            reader = csv.DictReader(f)
            for row in reader:
                tid = row.get("token_id", "")
                if tid:
                    _calibration_log[tid] = row
        log.info(f"Calibration log charge: {len(_calibration_log)} marches")
    except Exception as e:
        log.warning(f"load_calibration_log echec: {e}")


def flush_calibration_log():
    """Réécrit le CSV calibration depuis _calibration_log (atomique via tmp file)."""
    global _calibration_dirty
    with _calibration_lock:
        if not _calibration_dirty:
            return
        n_total = len(_calibration_log)
        n_traded = sum(1 for r in _calibration_log.values() if r.get("traded") == "True")
        n_observed = sum(1 for r in _calibration_log.values() if r.get("observed_max"))
        try:
            tmp = CALIBRATION_CSV + ".tmp"
            with open(tmp, "w", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=CALIBRATION_HEADERS)
                writer.writeheader()
                for row in _calibration_log.values():
                    writer.writerow({k: row.get(k, "") for k in CALIBRATION_HEADERS})
            os.replace(tmp, CALIBRATION_CSV)
            _calibration_dirty = False
            log.info(f"[CALIB] flush: {n_total} marches | traded={n_traded} | observed={n_observed} | "
                     f"scans+={_calibration_stats['scans']} catchup+={_calibration_stats['catchup_fetched']}")
        except Exception as e:
            log.warning(f"flush_calibration_log echec: {e}")


def log_calibration_scan(market, parsed, ensemble, source="ecmwf_ensemble"):
    """Enregistre/met à jour une ligne calibration au scan d'un marché.

    Idempotent par token_id : même marché rescanné → ligne mise à jour
    avec le forecast le plus récent. N'écrase pas observed_max/error/traded
    si déjà remplis.
    """
    global _calibration_dirty
    try:
        token_id = market.get("conditionId") or market.get("id") or ""
        if not token_id:
            _calibration_stats["scans_skipped"] += 1
            log.debug(f"  [CALIB-SKIP] no token_id (city={parsed.get('city')})")
            return

        qtype = parsed["qtype"]
        if qtype in ("above", "exact"):
            thresh = parsed["temp_low"]
        elif qtype in ("below", "range"):
            thresh = parsed["temp_high"]
        else:
            _calibration_stats["scans_skipped"] += 1
            log.debug(f"  [CALIB-SKIP] qtype={qtype} non gere (city={parsed.get('city')})")
            return
        if parsed["unit"] == "F":
            thresh = f_to_c(thresh)

        icao, _ = extract_resolver_station(market)

        with _calibration_lock:
            existing = _calibration_log.get(token_id, {})
            is_new = token_id not in _calibration_log
            row = {
                "timestamp_scan": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "token_id": token_id,
                "city": parsed["city"],
                "market_date": parsed["date"],
                "market_threshold": f"{thresh:.2f}",
                "market_qtype": qtype,
                "forecast_mean": f"{float(np.mean(ensemble)):.2f}",
                "forecast_p10": f"{float(np.percentile(ensemble, 10)):.2f}",
                "forecast_p90": f"{float(np.percentile(ensemble, 90)):.2f}",
                "forecast_source": source,
                "icao": icao or existing.get("icao", ""),
                "traded": existing.get("traded", "False"),
                "observed_max": existing.get("observed_max", ""),
                "observed_timestamp": existing.get("observed_timestamp", ""),
                "error": existing.get("error", ""),
            }
            _calibration_log[token_id] = row
            _calibration_dirty = True
            _calibration_stats["scans"] += 1
            if is_new:
                log.debug(f"  [CALIB] +new {parsed['city']} {parsed['date']} thresh={thresh:.1f}C "
                          f"mean={row['forecast_mean']} src={source}")
            else:
                log.debug(f"  [CALIB] update {parsed['city']} {parsed['date']} mean={row['forecast_mean']}")
    except Exception as e:
        log.warning(f"log_calibration_scan echec: {e}")


def mark_calibration_traded(token_id):
    """Marque un marché comme tradé (appelé après place_sniper_order succès)."""
    global _calibration_dirty
    if not token_id:
        log.warning(f"  [CALIB] mark_traded sans token_id")
        return
    with _calibration_lock:
        if token_id in _calibration_log:
            _calibration_log[token_id]["traded"] = "True"
            _calibration_dirty = True
            _calibration_stats["trades_marked"] += 1
            log.info(f"  [CALIB] marked traded: {_calibration_log[token_id]['city']} "
                     f"{_calibration_log[token_id]['market_date']} "
                     f"thresh={_calibration_log[token_id]['market_threshold']}C")
        else:
            log.warning(f"  [CALIB] mark_traded: token_id absent du log (race condition?) {token_id[:20]}")


# ═══════════════════════════════════════════════════════════════════════════
#  NEW MARKET DETECTION
# ═══════════════════════════════════════════════════════════════════════════

known_market_ids = set()


def load_known_market_ids():
    """Charge tous les IDs marchés actifs depuis Gamma API."""
    global known_market_ids
    all_ids = set()
    for offset in range(0, 2000, 100):
        try:
            resp = requests.get(f"{GAMMA_API}/markets", params={
                "active": "true", "closed": "false",
                "limit": 100, "offset": offset,
            }, timeout=15)
            resp.raise_for_status()
            batch = resp.json()
            if not batch:
                break
            for m in batch:
                cid = m.get("conditionId") or m.get("id", "")
                if cid:
                    all_ids.add(cid)
        except Exception as e:
            log.error(f"Load known IDs error: {e}")
            break
    known_market_ids = all_ids
    log.info(f"Marches connus charges: {len(known_market_ids)}")


TEMPERATURE_TAG_ID = "103040"   # tag "Daily Temperature" sur Gamma API


def score_market(market, state):
    """Évalue un marché et retourne (distance, market, parsed) ou None si non tradeable."""
    question = market.get("question", "")
    ql = question.lower()
    if not any(w in ql for w in ["temperature", "°c", "°f"]):
        return None

    parsed = parse_weather_question(question)
    if not parsed:
        return None

    city = parsed["city"]
    date_str = parsed["date"]

    now_dt = datetime.now(timezone.utc)
    today_str = now_dt.strftime("%Y-%m-%d")
    if date_str < today_str:
        return None
    # Cutoff 14h UTC : fin de journée pour Amériques, pas de trade trop tardif
    if date_str == today_str and now_dt.hour >= 14:
        return None

    # Filtre horizon : ne trader que les marchés D+0 à D+MAX_HORIZON_DAYS
    try:
        res_dt = datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        days_to_res = (res_dt - now_dt.replace(hour=0, minute=0, second=0, microsecond=0)).days
        if days_to_res > MAX_HORIZON_DAYS:
            return None
    except ValueError:
        return None

    snipe_key = f"{city}|{date_str}"
    snipe_counts = state.get("snipe_counts", {})
    if snipe_counts.get(snipe_key, 0) >= MAX_ORDERS_MARKET:
        return None

    fk = (round(parsed["lat"], 2), round(parsed["lon"], 2))
    ensemble = (_forecast_cache.get(fk, {}).get("data") or {}).get(date_str, [])
    if len(ensemble) < 10:
        fetch_ensemble(parsed["lat"], parsed["lon"])
        ensemble = (_forecast_cache.get(fk, {}).get("data") or {}).get(date_str, [])
        if len(ensemble) < 10:
            return None

    edge = compute_edge(parsed, ensemble)
    if edge is None:
        return None
    log_calibration_scan(market, parsed, ensemble)
    min_dist = CITY_MIN_DISTANCE.get(city, MIN_DISTANCE)
    if edge["distance"] < min_dist:
        return None
    return (edge["distance"], market, parsed)


async def scan_existing_weather_markets(client, state):
    """Récupère tous les marchés Temperature actifs, les score, et trade les meilleurs en premier."""
    weather_markets = []
    offset = 0
    PAGE_SIZE = 100
    SAFETY_LIMIT = 5000  # garde-fou boucle infinie si l'API ne retourne jamais []
    while offset < SAFETY_LIMIT:
        try:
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
                    weather_markets.append(m)
            if len(events) < PAGE_SIZE:
                break  # dernière page
            offset += PAGE_SIZE
        except Exception as e:
            log.error(f"Scan existing error: {e}")
            break

    log.info(f"Scan demarrage: {len(weather_markets)} marches temperature actifs trouves")

    # Phase 1 : scorer tous les marchés
    candidates = []
    for market in weather_markets:
        result = score_market(market, state)
        if result:
            candidates.append(result)

    # Phase 2 : trier par distance décroissante (meilleurs d'abord)
    candidates.sort(key=lambda x: x[0], reverse=True)
    log.info(f"Scan: {len(candidates)} candidats tradeables (tries par distance)")

    # Phase 3 : trader dans l'ordre
    for distance, market, parsed in candidates:
        handle_new_market(client, market, state)
        await asyncio.sleep(0)


def poll_for_new_markets():
    """Poll Gamma API pour les marchés Temperature récemment créés.

    Pagine tant qu'une page contient au moins un ID inconnu — ça suit le rythme
    de création sans charger inutilement si rien ne bouge.
    """
    new_markets = []
    offset = 0
    PAGE_SIZE = 100
    MAX_PAGES = 5  # plafond défensif : 500 events max par tick
    try:
        for _ in range(MAX_PAGES):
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

            page_had_new = False
            for event in events:
                for m in event.get("markets", []):
                    cid = m.get("conditionId") or m.get("id", "")
                    if cid and cid not in known_market_ids:
                        known_market_ids.add(cid)
                        new_markets.append(m)
                        page_had_new = True

            if len(events) < PAGE_SIZE:
                break
            offset += PAGE_SIZE
    except Exception as e:
        log.error(f"Poll error: {e}")

    return new_markets


def fetch_markets_in_resolver_window(window_h):
    """Récupère tous les marchés weather actifs avec 0 < hours_to_res < window_h.

    Utilisé par la boucle de re-scan pour activer RESOLVER sur des marchés
    existants (déjà vus à la création), qui ne passent jamais par poll_for_new_markets.
    """
    result = []
    offset = 0
    PAGE_SIZE = 100
    SAFETY_LIMIT = 5000
    while offset < SAFETY_LIMIT:
        try:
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
                    hours = compute_hours_to_resolution(m)
                    if 0 < hours < window_h:
                        result.append(m)
            if len(events) < PAGE_SIZE:
                break
            offset += PAGE_SIZE
        except Exception as e:
            log.error(f"Rescan fetch error: {e}")
            break
    return result


# ═══════════════════════════════════════════════════════════════════════════
#  DECISION ENGINE — NEW MARKET HANDLER
# ═══════════════════════════════════════════════════════════════════════════

def handle_new_market(client, market, state):
    """Évalue et potentiellement trade un marché nouvellement détecté."""
    question = market.get("question", "")

    # 1. Filter: only weather
    ql = question.lower()
    if not any(w in ql for w in ["temperature", "°c", "°f"]):
        log.info(f"  SKIP non-weather: {question[:60]}")
        return

    if "lowest temperature" in ql or "lowest temp" in ql:
        log.info(f"  SKIP lowest-temp (hors strategie): {question[:60]}")
        return

    # 2. Parse
    parsed = parse_weather_question(question)
    if not parsed:
        log.info(f"  SKIP parse-fail: {question[:60]}")
        return

    city = parsed["city"]
    date_str = parsed["date"]

    # Skip stale dates (tout en UTC)
    now_dt = datetime.now(timezone.utc)
    today_str = now_dt.strftime("%Y-%m-%d")
    if date_str < today_str:
        log.info(f"  SKIP {city}: date passee ({date_str})")
        return
    if date_str == today_str and now_dt.hour >= 14:
        log.info(f"  SKIP {city}: cutoff 14h UTC depasse")
        return

    # Filtre horizon : ne trader que les marchés D+0 à D+MAX_HORIZON_DAYS
    try:
        res_dt = datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        days_to_res = (res_dt - now_dt.replace(hour=0, minute=0, second=0, microsecond=0)).days
        if days_to_res > MAX_HORIZON_DAYS:
            log.info(f"  SKIP {city}: horizon D+{days_to_res} > D+{MAX_HORIZON_DAYS}")
            return
    except ValueError:
        log.info(f"  SKIP {city}: date invalide ({date_str})")
        return

    log.info(f"  NEW MARKET: {city} {date_str} | {question[:60]}")

    # 3. Check snipe count for this city/date
    snipe_key = f"{city}|{date_str}"
    snipe_counts = state.get("snipe_counts", {})
    if snipe_counts.get(snipe_key, 0) >= MAX_ORDERS_MARKET:
        log.info(f"  SKIP {city}: max ordres/ville ({MAX_ORDERS_MARKET})")
        return

    # 4. Get cached forecast
    fk = (round(parsed["lat"], 2), round(parsed["lon"], 2))
    ensemble = (_forecast_cache.get(fk, {}).get("data") or {}).get(date_str, [])

    if len(ensemble) < 10:
        fetch_ensemble(parsed["lat"], parsed["lon"])
        ensemble = (_forecast_cache.get(fk, {}).get("data") or {}).get(date_str, [])
        if len(ensemble) < 10:
            log.info(f"  SKIP {city}: pas assez de donnees ensemble")
            return

    # 5. Stratégie threshold -2°C
    qtype = parsed["qtype"]
    edge = compute_edge(parsed, ensemble)
    if edge is None:
        log.info(f"  SKIP {city}: qtype={qtype} non gere")
        return

    mkt = edge["market_temp_c"]
    threshold = edge["threshold"]
    distance = edge["distance"]
    label = edge["label"]

    log_calibration_scan(market, parsed, ensemble)

    if distance < 0:
        cmp = "<" if qtype == "above" else ">"
        log.info(f"  SKIP {city}: {mkt:.0f}C {cmp} {label}={threshold:.1f}C")
        return

    min_dist = CITY_MIN_DISTANCE.get(city, MIN_DISTANCE)
    if distance < min_dist:
        log.info(f"  SKIP {city}: distance {distance:.1f}C trop faible (< {min_dist}C)")
        return

    side = "NO"
    token_idx = 1

    # Calculer le vrai p_no depuis l'ensemble
    p_true = calculate_p_true(ensemble, parsed["temp_low"], parsed["temp_high"],
                              parsed["unit"], qtype)
    if p_true is None:
        log.info(f"  SKIP {city}: p_true indefini (qtype={qtype})")
        return
    p_no = 1.0 - p_true

    # RESOLVER ALIGNMENT: observation METAR si marché proche de résolution.
    # endDate = datetime ISO complet (vraie fin de résolution, ex: 2026-04-22T12:00:00Z).
    # endDateIso = DATE seule (ex: "2026-04-22") — à éviter car parse en minuit UTC → décalage 12h.
    hours_to_res = compute_hours_to_resolution(market, date_str)
    resolver_signal = False

    if 0 < hours_to_res < RESOLVER_HORIZON_H:
        icao, _ = extract_resolver_station(market)
        if icao:
            unit_char = "F" if parsed["unit"] == "F" else "C"
            observed_max = get_observed_max_temp(icao, date_str, unit=unit_char)
            if observed_max is not None:
                # Tout comparer en Celsius : convertir observed si METAR a renvoyé des °F
                observed_c = f_to_c(observed_max) if unit_char == "F" else observed_max
                if qtype == "below":
                    thresh_c = f_to_c(parsed["temp_high"]) if unit_char == "F" else parsed["temp_high"]
                    if observed_c >= thresh_c:
                        p_no = 0.95
                        resolver_signal = True
                        log.info(f"  RESOLVER {city}: observed={observed_c:.1f}C >= {thresh_c:.1f}C → p_no=0.95 (METAR)")
                        log_calibration_scan(market, parsed, ensemble, source="asos_observed")
                elif qtype == "above":
                    thresh_c = f_to_c(parsed["temp_low"]) if unit_char == "F" else parsed["temp_low"]
                    gap = thresh_c - observed_c
                    if gap > 2.0:
                        p_no = 0.95
                        resolver_signal = True
                        log.info(f"  RESOLVER {city}: gap={gap:.1f}C → {thresh_c:.1f}C → p_no=0.95 (METAR)")
                        log_calibration_scan(market, parsed, ensemble, source="asos_observed")
            else:
                log.info(f"  RESOLVER {city}: ICAO={icao} no data (METAR+Mesonet échoués)")
        else:
            log.info(f"  RESOLVER {city}: no ICAO in resolutionSource")

    cmp_signal = ">=" if qtype == "above" else "<="
    log.info(f"  SIGNAL NO: {city} | market={mkt:.0f}C {cmp_signal} {label}={threshold:.1f}C | p_no={p_no:.0%} dist={distance:.1f}C")

    # 6. Place order
    if place_sniper_order(client, market, parsed, p_no, state, side, token_idx,
                          distance=distance, threshold=threshold,
                          resolver_signal=resolver_signal):
        snipe_counts[snipe_key] = snipe_counts.get(snipe_key, 0) + 1
        state["snipe_counts"] = snipe_counts


def place_sniper_order(client, market, parsed, p_confident, state, side, token_idx, distance=None, threshold=None, resolver_signal=False):
    """Place un ordre avec sizing dynamique basé sur la distance au threshold."""

    bankroll = state.get("bankroll", INITIAL_BANKROLL)
    positions = state.get("open_positions", [])
    equity = compute_equity(state)
    watermark = max(float(state.get("equity_watermark", 0) or 0), INITIAL_BANKROLL)
    kill_level = watermark * (1 - KILL_SWITCH_PCT)

    # Risk gates
    if equity < kill_level:
        log.warning(f"  KILL SWITCH: equity ${equity:.1f} < ${kill_level:.1f} (watermark ${watermark:.1f})")
        return False
    if state.get("daily_spend", 0) >= DAILY_SPEND_CAP:
        log.info(f"  SKIP: daily spend cap (${state.get('daily_spend', 0):.0f}/${DAILY_SPEND_CAP:.0f})")
        return False
    if len(positions) >= MAX_OPEN_POSITIONS:
        log.info(f"  SKIP: max positions ({MAX_OPEN_POSITIONS})")
        return False

    now = time.time()
    active_pending = [o for o in state.get("pending_orders", [])
                      if now - o["ts"] < ORDER_TTL]
    if len(active_pending) >= MAX_PENDING:
        return False

    tokens_list = json.loads(market["clobTokenIds"])
    token_id = tokens_list[token_idx]
    city = parsed.get("city", "?")

    # Dedup token
    if any(o["token_id"] == token_id for o in active_pending):
        return False
    if any(p["token_id"] == token_id for p in positions):
        return False

    # Order book
    try:
        book = client.get_order_book(token_id)
    except Exception as e:
        log.debug(f"  Book error {city}: {e}")
        return False

    asks = book.get("asks") if isinstance(book, dict) else book.asks
    if asks:
        best_ask = min(float(a["price"] if isinstance(a, dict) else a.price) for a in asks)
        limit_price = best_ask  # Acheter au prix vendeur → fill immédiat
    else:
        log.info(f"  SKIP {city}: pas de asks dans le book")
        return False

    # Cap limit_price to 0.999 max
    limit_price = min(limit_price, 0.999)

    max_price = RESOLVER_MAX_PRICE if resolver_signal else MAX_PRICE
    if not (MIN_PRICE <= limit_price <= max_price):
        log.info(f"  SKIP {city}: prix {limit_price} hors range [{MIN_PRICE}-{max_price}]")
        return False

    # Sizing dynamique selon distance au threshold
    if distance is not None and distance >= 5.0:
        trade_size = ORDER_SIZE * 1.5
    elif distance is not None and distance >= 3.0:
        trade_size = ORDER_SIZE
    else:
        trade_size = ORDER_SIZE * 0.5
    # Reduction 50% pour qtype=above tant que < 10 resolutions (prudence)
    if parsed["qtype"] == "above" and state.get("above_resolutions", 0) < 10:
        trade_size *= 0.5
    if trade_size > bankroll:
        log.info(f"  SKIP {city}: bankroll insuffisant (${bankroll:.2f})")
        return False

    shares = round(trade_size / limit_price, 2)
    if shares < 5:
        shares = 5
        trade_size = round(shares * limit_price, 2)
        if trade_size > bankroll:
            log.info(f"  SKIP {city}: bankroll insuffisant pour 5 shares (${trade_size:.2f})")
            return False

    # Place
    try:
        tick_size = client.get_tick_size(token_id)
        neg_risk = client.get_neg_risk(token_id)

        order = client.create_and_post_order(
            OrderArgs(token_id=token_id, price=limit_price,
                      size=shares, side="BUY"),
            PartialCreateOrderOptions(tick_size=tick_size, neg_risk=neg_risk),
        )

        order_id = ""
        if isinstance(order, dict):
            order_id = order.get("orderID", order.get("id", ""))

        edge = p_confident - limit_price
        dist_str = f" dist={distance:.1f}C" if distance is not None else ""
        log.info(f"  >>> SNIPE {city} {side} @{limit_price:.2f} | "
                 f"p={p_confident:.0%} edge={edge:.0%} | ${trade_size:.1f} ({shares}sh){dist_str}")

        state["pending_orders"].append({
            "order_id": order_id, "token_id": token_id,
            "question": market["question"], "side": side,
            "city": parsed["city"], "date": parsed["date"],
            "price": limit_price, "shares": shares,
            "trade_size": trade_size, "p_true": round(p_confident, 3),
            "edge": round(edge, 3), "ts": now,
            "end_date": market.get("endDateIso", ""),
            "p10": threshold, "distance": distance,
            "qtype": parsed["qtype"],
        })
        state.setdefault("position_metadata", {})[token_id] = {
            "city": parsed["city"], "date": parsed["date"],
            "p_true": round(p_confident, 3), "buy_price": limit_price,
            "end_date": market.get("endDateIso", ""),
            "qtype": parsed["qtype"],
        }
        state["daily_trades"] = state.get("daily_trades", 0) + 1
        state["daily_spend"] = state.get("daily_spend", 0) + trade_size
        log_trade_csv("SNIPE", parsed["city"], parsed["date"],
                      market["question"], p_confident, limit_price,
                      edge, None, trade_size, p10=threshold, distance=distance,
                      qtype=parsed["qtype"])
        cid = market.get("conditionId") or market.get("id") or ""
        mark_calibration_traded(cid)
        save_state(state)
        return True

    except Exception as e:
        log.error(f"  Snipe error {city}: {e}")
        return False


# ═══════════════════════════════════════════════════════════════════════════
#  ASYNC LOOPS
# ═══════════════════════════════════════════════════════════════════════════

async def poll_loop(client, state):
    """Poll Gamma API toutes les POLL_INTERVAL secondes pour nouveaux marchés."""
    while True:
        try:
            new_markets = await asyncio.to_thread(poll_for_new_markets)
            if new_markets:
                log.info(f"[POLL] {len(new_markets)} nouveaux marches temperature")
                for m in new_markets:
                    await asyncio.to_thread(handle_new_market, client, m, state)
        except Exception as e:
            log.error(f"Poll loop error: {e}")
        await asyncio.sleep(POLL_INTERVAL)


async def resolver_rescan_loop(client, state):
    """Re-scan des marchés existants proches de résolution pour activer RESOLVER.

    handle_new_market n'est appelé que sur les NOUVEAUX marchés (via poll_loop
    et ws_loop). Un marché déjà connu (vu il y a 2-3 jours à sa création) n'est
    jamais re-évalué quand il entre dans la fenêtre < 8h où RESOLVER devrait tirer.
    Cette boucle ferme ce gap.
    """
    await asyncio.sleep(60)  # laisser le scan initial terminer
    while True:
        try:
            markets = await asyncio.to_thread(
                fetch_markets_in_resolver_window, RESOLVER_RESCAN_WINDOW_H)
            log.info(f"[RESCAN] {len(markets)} marches < {RESOLVER_RESCAN_WINDOW_H}h dans la fenetre")
            for m in markets:
                await asyncio.to_thread(handle_new_market, client, m, state)
        except Exception as e:
            log.error(f"Rescan loop error: {e}")
        await asyncio.sleep(RESOLVER_RESCAN_INTERVAL)


async def calibration_flush_loop():
    """Flush périodique du calibration log vers CSV (toutes les 5 min)."""
    while True:
        await asyncio.sleep(300)
        await asyncio.to_thread(flush_calibration_log)


async def calibration_catchup_loop():
    """Phase B Action 2 : remplit observed_max pour les marchés résolus.

    Scanne le calibration log toutes les 30 min, identifie les lignes
    sans observation dont le marché est résolu (market_date < today),
    et fetche observed_max via METAR. Cap 50 fetches/cycle (~16 min/jour
    de fetches METAR maximum, soutenable).
    """
    await asyncio.sleep(300)  # laisser le démarrage se stabiliser
    while True:
        try:
            today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            with _calibration_lock:
                pending = [(tid, dict(row)) for tid, row in _calibration_log.items()
                           if not row.get("observed_max")
                           and row.get("market_date", "") < today
                           and row.get("icao", "")]
                resolved_no_icao = sum(1 for r in _calibration_log.values()
                                       if not r.get("observed_max")
                                       and r.get("market_date", "") < today
                                       and not r.get("icao", ""))

            log.info(f"[CALIB] catchup start: {len(pending)} marches en attente "
                     f"(+ {resolved_no_icao} resolus sans ICAO, skip)")
            if resolved_no_icao:
                _calibration_stats["catchup_no_icao"] = resolved_no_icao

            updated = 0
            failed = 0
            for tid, row in pending[:50]:
                icao = row["icao"]
                obs_c = await asyncio.to_thread(get_observed_max_temp_metar, icao, "C")
                if obs_c is None:
                    failed += 1
                    log.debug(f"  [CALIB] METAR fetch fail icao={icao} city={row.get('city')}")
                    continue
                with _calibration_lock:
                    cur = _calibration_log.get(tid)
                    if cur is None or cur.get("observed_max"):
                        continue
                    cur["observed_max"] = f"{obs_c:.2f}"
                    cur["observed_timestamp"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
                    try:
                        forecast_mean = float(cur.get("forecast_mean", "nan"))
                        cur["error"] = f"{forecast_mean - obs_c:.2f}"
                        log.info(f"  [CALIB] obs {cur['city']} {cur['market_date']} "
                                 f"forecast={forecast_mean:.1f}C obs={obs_c:.1f}C "
                                 f"err={cur['error']}C traded={cur.get('traded')}")
                    except ValueError:
                        log.warning(f"  [CALIB] forecast_mean invalide pour {tid[:20]}")
                    global _calibration_dirty
                    _calibration_dirty = True
                updated += 1

            _calibration_stats["catchup_fetched"] += updated
            _calibration_stats["catchup_failed"] += failed

            if updated or failed:
                if updated:
                    await asyncio.to_thread(flush_calibration_log)
                log.info(f"[CALIB] catchup done: {updated} remplies, {failed} echecs METAR "
                         f"(cumul: fetched={_calibration_stats['catchup_fetched']} "
                         f"failed={_calibration_stats['catchup_failed']})")
            else:
                log.info(f"[CALIB] catchup done: rien a remplir")
        except Exception as e:
            log.error(f"calibration_catchup_loop: {e}")
        await asyncio.sleep(1800)  # 30 min


async def ws_loop(client, state):
    """WebSocket listener pour new_market events (best effort)."""
    try:
        import websockets
    except ImportError:
        log.warning("[WS] websockets non installe — polling uniquement")
        log.warning("[WS] Installer avec: pip install websockets")
        return

    _ws_debug_count = 0

    while True:
        try:
            async with websockets.connect(WS_URL, ping_interval=10,
                                          ping_timeout=5) as ws:
                sub_msg = json.dumps({
                    "type": "market",
                    "custom_feature_enabled": True,
                })
                await ws.send(sub_msg)
                log.info("[WS] Connecte — ecoute new_market events")

                async for raw_msg in ws:
                    try:
                        data = json.loads(raw_msg)

                        # Debug: log les 3 premiers messages pour comprendre le format
                        if _ws_debug_count < 3:
                            _ws_debug_count += 1
                            msg_preview = str(raw_msg)[:200]
                            log.info(f"[WS] msg #{_ws_debug_count}: {msg_preview}")

                        # Handle list or dict
                        events = data if isinstance(data, list) else [data]

                        for event in events:
                            if not isinstance(event, dict):
                                continue

                            event_type = str(
                                event.get("event_type") or
                                event.get("type") or ""
                            ).lower()

                            if event_type != "new_market":
                                continue

                            market_data = event.get("market", event)

                            # Si market est un string (condition_id), fetch depuis Gamma
                            if isinstance(market_data, str):
                                try:
                                    resp = requests.get(
                                        f"{GAMMA_API}/markets",
                                        params={"id": market_data},
                                        timeout=10)
                                    markets = resp.json()
                                    if markets and isinstance(markets, list):
                                        market_data = markets[0]
                                    else:
                                        continue
                                except Exception:
                                    continue

                            if isinstance(market_data, dict):
                                q = market_data.get("question", "?")[:50]
                                log.info(f"[WS] new_market: {q}")
                                await asyncio.to_thread(
                                    handle_new_market, client, market_data, state)

                    except json.JSONDecodeError:
                        pass

        except ImportError:
            return
        except Exception as e:
            log.warning(f"[WS] Deconnecte: {e} — reconnexion dans 5s")
            await asyncio.sleep(5)


async def forecast_loop():
    """Refresh forecasts toutes les FORECAST_REFRESH secondes."""
    while True:
        await asyncio.sleep(FORECAST_REFRESH)
        try:
            _forecast_cache.clear()
            await asyncio.to_thread(preload_all_forecasts)
            log.info("[FORECAST] Refresh complete")
        except Exception as e:
            log.error(f"Forecast refresh error: {e}")


async def sync_loop(client, state):
    """Sync positions + detect resolutions toutes les SYNC_INTERVAL secondes.

    Le sync lui-meme (API, resolutions, save state) reste a chaque tick.
    Le dashboard [SYNC] n'est log qu'une fois toutes les DASHBOARD_LOG_EVERY ticks
    (5 = ~5 min si SYNC_INTERVAL=60) ou apres une resolution detectee.
    """
    DASHBOARD_LOG_EVERY = 5
    tick = 0
    while True:
        await asyncio.sleep(SYNC_INTERVAL)
        try:
            prev_positions = {p["token_id"]: p
                              for p in state.get("open_positions", [])}

            await asyncio.to_thread(sync_from_api, client, state)

            # Detect resolutions
            cur_tids = {p["token_id"] for p in state.get("open_positions", [])}
            disappeared = [p for tid, p in prev_positions.items()
                           if tid not in cur_tids]
            had_resolution = bool(disappeared)
            if disappeared:
                await asyncio.to_thread(check_resolutions, disappeared, state)

            reset_daily(state)
            save_state(state)

            # Dashboard compact — affiche toutes les DASHBOARD_LOG_EVERY ticks
            # ou immediatement apres une resolution (pour tracer le win/loss)
            tick += 1
            if tick % DASHBOARD_LOG_EVERY == 0 or had_resolution:
                bankroll = state.get("bankroll", 0)
                positions = state.get("open_positions", [])
                invested = sum(p.get("trade_size", 0) for p in positions)
                w, l = state.get("wins", 0), state.get("losses", 0)
                spend = state.get("daily_spend", 0)
                pending = len([o for o in state.get("pending_orders", [])
                               if time.time() - o.get("ts", 0) < ORDER_TTL])
                log.info(f"[SYNC] ${bankroll:.0f} dispo | {len(positions)} pos | "
                         f"{pending} pending | spend ${spend:.0f}/{DAILY_SPEND_CAP:.0f} | "
                         f"{w}W/{l}L")

                for p in positions:
                    cur = p.get("cur_price")
                    city = p.get("city", "?")[:10]
                    shares = p.get("shares", 0)
                    size = p.get("trade_size", 0)
                    if cur is not None and cur > 0:
                        pnl = shares * cur - size
                        log.info(f"  {'+'if pnl>=0 else ''}{pnl:.1f}$ {city} "
                                 f"{p.get('side','?')} {shares:.0f}sh @{cur:.2f}")

        except Exception as e:
            log.error(f"Sync error: {e}")


# ═══════════════════════════════════════════════════════════════════════════
#  MAIN
# ═══════════════════════════════════════════════════════════════════════════

async def async_main():
    if not PRIVATE_KEY:
        log.error("PRIVATE_KEY manquant dans .env")
        sys.exit(1)

    client = ClobClient(
        host=CLOB_HOST, key=PRIVATE_KEY,
        chain_id=CHAIN_ID, signature_type=2,
        funder=PROXY_WALLET,
    )
    client.set_api_creds(client.create_or_derive_api_key())
    log.info("API credentials OK")

    state = load_state()
    reset_daily(state)

    log.info(f"Bot v6 | ${ORDER_SIZE}/trade (dynamic) | "
             f"cap ${DAILY_SPEND_CAP}/j | max_price {MAX_PRICE} (resolver {RESOLVER_MAX_PRICE}) | min_dist {MIN_DISTANCE}C")

    # Initial sync
    sync_from_api(client, state)
    save_state(state)

    # Preload forecasts for all cities
    log.info("Prechargement forecasts...")
    preload_all_forecasts()

    # Load known market IDs (snapshot of existing markets)
    log.info("Chargement marches connus...")
    load_known_market_ids()

    # Load calibration log (Action 2 — MAE par ville)
    load_calibration_log()

    log.info("Scan marches weather existants...")
    await scan_existing_weather_markets(client, state)
    save_state(state)
    flush_calibration_log()  # premier flush après scan initial

    log.info("Demarrage boucles async (poll + ws + forecast + sync + calibration)...")

    try:
        await asyncio.gather(
            poll_loop(client, state),
            ws_loop(client, state),
            forecast_loop(),
            sync_loop(client, state),
            resolver_rescan_loop(client, state),
            calibration_flush_loop(),
            calibration_catchup_loop(),
        )
    except KeyboardInterrupt:
        log.info("Arret.")
        save_state(state)


PID_FILE = "weather.pid"


def acquire_pid_lock():
    """Empêche deux instances simultanées du bot.

    Si weather.pid existe ET que le PID dedans est encore vivant -> abort.
    Sinon, écrit le PID courant.
    """
    if os.path.exists(PID_FILE):
        try:
            with open(PID_FILE) as f:
                old_pid = int(f.read().strip())
            os.kill(old_pid, 0)  # signal 0 = check existence sans tuer
            log.error(f"Une autre instance tourne deja (PID {old_pid}). Abort.")
            log.error(f"Pour la stopper: kill {old_pid} && rm {PID_FILE}")
            sys.exit(1)
        except (ValueError, ProcessLookupError, PermissionError):
            log.warning(f"PID file stale (PID mort) -> overwrite")
        except OSError:
            pass

    with open(PID_FILE, "w") as f:
        f.write(str(os.getpid()))
    log.info(f"PID lock acquis: {os.getpid()}")


def release_pid_lock():
    try:
        if os.path.exists(PID_FILE):
            with open(PID_FILE) as f:
                if int(f.read().strip()) == os.getpid():
                    os.remove(PID_FILE)
    except Exception:
        pass


def main():
    acquire_pid_lock()
    try:
        migrate_trade_csv()
        asyncio.run(async_main())
    except KeyboardInterrupt:
        log.info("Arret.")
    finally:
        release_pid_lock()


if __name__ == "__main__":
    main()
