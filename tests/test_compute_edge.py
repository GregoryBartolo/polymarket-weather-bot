"""Tests de compute_edge et calculate_p_true.

Les deux fonctions sont pures : ensemble + paramètres parsés → résultat.
Aucun réseau, aucun mock nécessaire.
"""
import pytest
from weather_bot import compute_edge, calculate_p_true, f_to_c, c_to_f


# ─── compute_edge ─────────────────────────────────────────────────────────

def test_below_distance_positive():
    """Market 'be 15°C or below' avec ensemble centré à 20°C → NO edge 5°C."""
    ensemble = [20.0] * 100
    parsed = {"qtype": "below", "unit": "C", "temp_low": -100, "temp_high": 15}
    edge = compute_edge(parsed, ensemble)
    assert edge is not None
    assert edge["label"] == "p10"
    assert edge["market_temp_c"] == 15
    assert edge["distance"] == pytest.approx(5.0, abs=0.01)


def test_below_distance_negative():
    """Market 'be 25°C or below' avec ensemble à 20°C → pas d'edge (p10 < market)."""
    ensemble = [20.0] * 100
    parsed = {"qtype": "below", "unit": "C", "temp_low": -100, "temp_high": 25}
    edge = compute_edge(parsed, ensemble)
    assert edge is not None
    assert edge["distance"] < 0


def test_above_distance_positive():
    """Market 'be 25°C or higher' avec ensemble à 20°C → NO edge 5°C (symétrique)."""
    ensemble = [20.0] * 100
    parsed = {"qtype": "above", "unit": "C", "temp_low": 25, "temp_high": 200}
    edge = compute_edge(parsed, ensemble)
    assert edge is not None
    assert edge["label"] == "p90"
    assert edge["market_temp_c"] == 25
    assert edge["distance"] == pytest.approx(5.0, abs=0.01)


def test_fahrenheit_conversion():
    """Les marchés °F doivent être comparés en °C avec l'ensemble."""
    ensemble = [20.0] * 100  # 20°C = 68°F
    parsed = {"qtype": "below", "unit": "F", "temp_low": -100, "temp_high": 59}
    # 59°F = 15°C, ensemble à 20°C → distance = 5°C
    edge = compute_edge(parsed, ensemble)
    assert edge is not None
    assert edge["distance"] == pytest.approx(5.0, abs=0.01)


def test_unknown_qtype_returns_none():
    ensemble = [20.0] * 100
    parsed = {"qtype": "mystery", "unit": "C", "temp_low": 10, "temp_high": 15}
    assert compute_edge(parsed, ensemble) is None


def test_p10_p90_asymmetry():
    """Sur un ensemble bruyant, p10 et p90 doivent être distincts."""
    ensemble = list(range(10, 31))  # 10..30, médiane 20
    p10_edge = compute_edge(
        {"qtype": "below", "unit": "C", "temp_low": -100, "temp_high": 5},
        ensemble,
    )
    p90_edge = compute_edge(
        {"qtype": "above", "unit": "C", "temp_low": 35, "temp_high": 200},
        ensemble,
    )
    assert p10_edge["threshold"] < 20
    assert p90_edge["threshold"] > 20


# ─── calculate_p_true ─────────────────────────────────────────────────────

def test_p_true_below_all_out():
    """Marché 'be 5°C or below', ensemble tout à 20°C → p_true = 0."""
    ensemble = [20.0] * 100
    p = calculate_p_true(ensemble, -100, 5, "C", "below")
    assert p == 0


def test_p_true_below_all_in():
    """Marché 'be 25°C or below', ensemble tout à 20°C → p_true = 1."""
    ensemble = [20.0] * 100
    p = calculate_p_true(ensemble, -100, 25, "C", "below")
    assert p == 1


def test_p_true_range_half():
    """Ensemble 50/50 dans la range → p_true = 0.5."""
    ensemble = [15.0] * 50 + [25.0] * 50
    p = calculate_p_true(ensemble, 14, 16, "C", "range")
    assert p == pytest.approx(0.5, abs=0.01)


def test_p_true_empty_ensemble():
    assert calculate_p_true([], 10, 15, "C", "below") is None


def test_p_true_unknown_qtype():
    ensemble = [20.0] * 100
    assert calculate_p_true(ensemble, 10, 15, "C", "mystery") is None


def test_p_true_above_fahrenheit():
    """Ensemble à 20°C = 68°F. Marché 'be 80°F or higher' → p_true = 0."""
    ensemble = [20.0] * 100
    p = calculate_p_true(ensemble, 80, 200, "F", "above")
    assert p == 0


# ─── Helpers F/C ──────────────────────────────────────────────────────────

def test_f_to_c_freezing():
    assert f_to_c(32) == pytest.approx(0)


def test_c_to_f_boiling():
    assert c_to_f(100) == pytest.approx(212)


def test_round_trip():
    assert f_to_c(c_to_f(20)) == pytest.approx(20)
