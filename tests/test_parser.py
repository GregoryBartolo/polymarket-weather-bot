"""Tests du parser de questions weather.

Gold set issu de marchés réels Polymarket observés dans weather.log.
Couvre les 4 qtypes (range, below, above, exact) + cas à rejeter.
"""
import pytest
from weather_bot import parse_weather_question


# ─── CAS QUI DOIVENT PARSER ───────────────────────────────────────────────

def test_range_fahrenheit():
    p = parse_weather_question(
        "Will the highest temperature in Dallas be between 60-61°F on March 28?"
    )
    assert p is not None
    assert p["city"] == "dallas"
    assert p["qtype"] == "range"
    assert p["temp_low"] == 60
    assert p["temp_high"] == 61
    assert p["unit"] == "F"


def test_range_celsius():
    p = parse_weather_question(
        "Will the highest temperature in Tokyo be between 20-22°C on April 22?"
    )
    assert p is not None
    assert p["city"] == "tokyo"
    assert p["qtype"] == "range"
    assert p["temp_low"] == 20
    assert p["temp_high"] == 22
    assert p["unit"] == "C"


def test_below_celsius():
    p = parse_weather_question(
        "Will the highest temperature in London be 8°C or below on April 22?"
    )
    assert p is not None
    assert p["city"] == "london"
    assert p["qtype"] == "below"
    assert p["temp_high"] == 8
    assert p["unit"] == "C"


def test_above_fahrenheit():
    p = parse_weather_question(
        "Will the highest temperature in Los Angeles be 86°F or higher on April 22?"
    )
    assert p is not None
    assert p["city"] == "los angeles"
    assert p["qtype"] == "above"
    assert p["temp_low"] == 86
    assert p["unit"] == "F"


def test_exact_celsius():
    p = parse_weather_question(
        "Will the highest temperature in Seoul be 22°C on April 22?"
    )
    assert p is not None
    assert p["city"] == "seoul"
    assert p["qtype"] == "exact"
    assert p["temp_low"] == 22
    assert p["temp_high"] == 22


def test_city_multiword():
    p = parse_weather_question(
        "Will the highest temperature in New York City be 50°F on April 22?"
    )
    assert p is not None
    assert p["city"] == "new york city"


def test_unicode_degree_variants():
    """Les variantes º et ˚ doivent être normalisées en °."""
    p = parse_weather_question(
        "Will the highest temperature in Dallas be 60ºF on March 28?"
    )
    assert p is not None
    assert p["temp_low"] == 60


# ─── CAS QUI DOIVENT ÊTRE REJETÉS ─────────────────────────────────────────

def test_reject_lowest_temperature():
    """Bug du 22-04 : les marchés 'lowest temperature' ne doivent PAS parser —
    notre ensemble modélise T_max, pas T_min.
    """
    assert parse_weather_question(
        "Will the lowest temperature in Tokyo be 14°C on April 22?"
    ) is None
    assert parse_weather_question(
        "Will the lowest temp in London be 7°C on April 22?"
    ) is None


def test_reject_precipitation():
    assert parse_weather_question(
        "Will precipitation in Miami exceed 10mm on April 22?"
    ) is None
    assert parse_weather_question(
        "Will there be 5mm of rain in Paris on April 22?"
    ) is None


def test_reject_global_temperature():
    assert parse_weather_question(
        "Will global temperature anomaly exceed 1.5°C in 2026?"
    ) is None


def test_reject_unknown_city():
    assert parse_weather_question(
        "Will the highest temperature in Atlantis be 25°C on April 22?"
    ) is None


def test_reject_no_date():
    """Sans clause 'on <month> <day>', le parser ne peut pas situer le marché."""
    assert parse_weather_question(
        "Will the highest temperature in Tokyo be 20°C?"
    ) is None


def test_reject_non_weather():
    assert parse_weather_question(
        "Will Bitcoin reach $100,000 by end of year?"
    ) is None
