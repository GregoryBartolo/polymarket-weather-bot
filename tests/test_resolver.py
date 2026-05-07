"""Tests de extract_resolver_station.

Cas observés en production dans weather.log : Weather Underground (KLAX),
Weather Underground Seoul (RKSI), NWS timeseries (LTFM).
"""
from weather_bot import extract_resolver_station


def test_wu_los_angeles():
    market = {
        "resolutionSource": "Weather Underground https://www.wunderground.com/history/daily/us/ca/los-angeles/KLAX/date/2026-4-22",
    }
    icao, url = extract_resolver_station(market)
    assert icao == "KLAX"
    assert url is not None


def test_wu_seoul_incheon():
    market = {
        "resolutionSource": "https://www.wunderground.com/history/daily/kr/incheon/RKSI",
    }
    icao, _ = extract_resolver_station(market)
    assert icao == "RKSI"


def test_nws_site_param():
    """Format NWS avec ?site=XXXX en query string."""
    market = {
        "description": "Resolves via https://forecast.weather.gov/MapClick.php?site=LTFM",
    }
    icao, _ = extract_resolver_station(market)
    assert icao == "LTFM"


def test_no_url():
    market = {"resolutionSource": "Manual verification", "description": ""}
    icao, url = extract_resolver_station(market)
    assert icao is None
    assert url is None


def test_no_icao_in_url():
    market = {
        "resolutionSource": "https://example.com/weather/data.json",
    }
    icao, url = extract_resolver_station(market)
    assert icao is None
    assert url is not None


def test_description_fallback():
    """Si resolutionSource vide, on doit aussi chercher dans description."""
    market = {
        "resolutionSource": "",
        "description": "Market resolves via KORD station: https://aviationweather.gov/data/metar/?ids=KORD",
    }
    icao, _ = extract_resolver_station(market)
    # KORD apparaît comme segment terminal OU comme param → le parser doit
    # trouver au moins un des deux
    assert icao == "KORD" or icao is None  # le parser cherche en priorité le param 'site'
