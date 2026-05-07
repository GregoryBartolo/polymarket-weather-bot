"""Tests de compute_hours_to_resolution.

Vérrouille le fix 2026-04-23 : `endDate` (datetime ISO) doit être priorisé sur
`endDateIso` (date seule, parse en minuit UTC → décalage 12h).
Voir docs/STATUS.md session 2026-04-23 pour le diagnostic complet.
"""
from datetime import datetime, timezone
from unittest.mock import patch

from weather_bot import compute_hours_to_resolution


FAKE_NOW = datetime(2026, 4, 22, 6, 0, 0, tzinfo=timezone.utc)  # 22 avril 06:00 UTC


def _with_now(fn):
    with patch("weather_bot.datetime") as dt_mock:
        dt_mock.now.return_value = FAKE_NOW
        dt_mock.fromisoformat = datetime.fromisoformat
        dt_mock.strptime = datetime.strptime
        return fn()


def test_prefers_endDate_over_endDateIso():
    """endDate (12h UTC) doit primer sur endDateIso (00h UTC)."""
    market = {
        "endDate": "2026-04-22T12:00:00Z",
        "endDateIso": "2026-04-22",
    }
    hours = _with_now(lambda: compute_hours_to_resolution(market))
    # FAKE_NOW = 22-04 06h → résolution à 22-04 12h → 6h restantes
    assert abs(hours - 6.0) < 0.01, f"expected ~6h, got {hours}"


def test_endDateIso_only_is_parsed_as_midnight():
    """Si seul endDateIso est présent (edge case), date seule → minuit UTC."""
    market = {"endDateIso": "2026-04-23"}
    hours = _with_now(lambda: compute_hours_to_resolution(market))
    # 23-04 00h − 22-04 06h = 18h
    assert abs(hours - 18.0) < 0.01


def test_no_timestamps_returns_sentinel():
    """Sans timestamp, retourne 999 pour désactiver RESOLVER safely."""
    market = {}
    hours = _with_now(lambda: compute_hours_to_resolution(market))
    assert hours == 999


def test_invalid_endDate_returns_sentinel():
    market = {"endDate": "not-a-date"}
    hours = _with_now(lambda: compute_hours_to_resolution(market))
    assert hours == 999


def test_resolver_window_opens_at_correct_time():
    """Sanity check du bug de production : avec le mauvais champ, la fenêtre
    < 8h s'ouvrait à 21-04 16h au lieu de 22-04 04h (décalage 12h)."""
    market = {
        "endDate": "2026-04-22T12:00:00Z",
        "endDateIso": "2026-04-22",
    }
    # À 22-04 10h UTC : avec endDate on est à 2h de la résolution → dans fenêtre
    fake_now_in_window = datetime(2026, 4, 22, 10, 0, 0, tzinfo=timezone.utc)
    with patch("weather_bot.datetime") as dt_mock:
        dt_mock.now.return_value = fake_now_in_window
        dt_mock.fromisoformat = datetime.fromisoformat
        dt_mock.strptime = datetime.strptime
        hours = compute_hours_to_resolution(market)
    assert 0 < hours < 8, f"expected in RESOLVER window (0-8h), got {hours}"
