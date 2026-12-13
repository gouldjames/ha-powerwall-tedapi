"""Tests for individual Powerwall 2 electrical diagnostics."""
import pytest

from custom_components.tesla_tedapi.coordinator import _extract_packs, _pw2_electrical
from custom_components.tesla_tedapi.sensor import _pack_electrical_sensors

PART = "3012170-05-C"
SERIAL = "TEST1234"


@pytest.mark.parametrize(("power", "net", "charge", "discharge"), [
    (2.5, 2500, 0, 2500),
    (-2.5, -2500, 2500, 0),
    (0, 0, 0, 0),
    (None, None, None, None),
    (True, None, None, None),
    (float("nan"), None, None, None),
    (float("inf"), None, None, None),
    ("bad", None, None, None),
])
def test_power(power, net, charge, discharge):
    vitals = {f"TEPINV--{PART}--{SERIAL}": {"PINV_Pout": power}}
    data = _pw2_electrical(vitals, PART, SERIAL)
    assert data["inverter_power"] == net
    assert data["inverter_charge_power"] == charge
    assert data["inverter_discharge_power"] == discharge


def test_pack_mapping():
    vitals = {
        f"TEPOD--{PART}--{SERIAL}": {
            "POD_available_charge_power": 5000,
            "POD_available_dischg_power": 8000,
        },
        f"TEPINV--{PART}--{SERIAL}": {
            "PINV_Pout": 1.2,
            "PINV_VSplit1": 120,
            "PINV_VSplit2": 121,
            "PINV_Vout": 241,
            "PINV_Fout": 60,
            "PINV_Pnom": 5800,
            "PINV_PowerLimiter": "PWRLIM_No_Power_Limit",
        },
        f"TEPINV--{PART}--OTHER": {"PINV_Pout": 4},
    }
    pack = _extract_packs(vitals)[SERIAL]
    descriptions = _pack_electrical_sensors(SERIAL, "Battery 1234")
    assert len(descriptions) == 11
    expected = [1200, 0, 1200, 120, 121, 241, 60, 5800, 5000, 8000, "PWRLIM_No_Power_Limit"]
    assert [d.value_fn({"packs": {SERIAL: pack}}) for d in descriptions] == expected
    assert all(d.value_fn({"packs": {}}) is None for d in descriptions)


def test_missing_and_other_hardware():
    assert _pw2_electrical({}, "1707000-00-A", SERIAL) == {}
    data = _pw2_electrical({
        f"TEPINV--{PART}--{SERIAL}": [],
        f"TEPOD--{PART}--{SERIAL}": [],
    }, PART, SERIAL)
    assert all(value is None for value in data.values())
