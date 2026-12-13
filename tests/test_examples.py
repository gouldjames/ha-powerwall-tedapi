"""The ready-made configs for other systems and the dashboard examples call
the integration's actions with data its schemas accept."""
from __future__ import annotations

from pathlib import Path
import re
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from homeassistant.util.yaml import load_yaml
import pytest
from pytest_homeassistant_custom_component.common import async_mock_service
import yaml

from custom_components.tesla_tedapi import (
    DELAY_CALIBRATION_SCHEMA,
    DISPATCH_SCHEMA,
    FREEZE_SCHEMA,
    MOVE_TO_SCHEMA,
    RESUME_SCHEMA,
    START_MAX_BACKUP_SCHEMA,
)
from custom_components.tesla_tedapi.const import DOMAIN

EXAMPLES = Path(__file__).parent.parent / "examples"
DASHBOARDS_DOC = Path(__file__).parent.parent / "docs" / "dashboards.md"
# The actions the dashboard buttons call, with the schema each must pass.
BUTTON_SCHEMAS = {
    "charge_to": MOVE_TO_SCHEMA,
    "discharge_to": MOVE_TO_SCHEMA,
    "freeze_battery": FREEZE_SCHEMA,
    "start_max_backup": START_MAX_BACKUP_SCHEMA,
    "delay_battery_calibration": DELAY_CALIBRATION_SCHEMA,
}


async def test_evcc_scripts(hass: HomeAssistant) -> None:
    scripts = load_yaml(EXAMPLES / "evcc_scripts.yaml")
    assert set(scripts) == {"powerwall_evcc_normal", "powerwall_evcc_hold", "powerwall_evcc_charge",
                            "powerwall_evcc_hold_charge", "powerwall_evcc_discharge"}
    dispatch = async_mock_service(hass, DOMAIN, "dispatch_battery_power", schema=DISPATCH_SCHEMA)
    freeze = async_mock_service(hass, DOMAIN, "freeze_battery", schema=FREEZE_SCHEMA)
    resume = async_mock_service(hass, DOMAIN, "resume_battery_operation", schema=RESUME_SCHEMA)
    assert await async_setup_component(hass, "script", {"script": scripts})
    for name in scripts:
        await hass.services.async_call("script", name, blocking=True)
    assert [c.data["power_watts"] for c in dispatch] == [0, -5000, 5000]
    assert all(c.data["duration_seconds"] == 86400 for c in dispatch)
    assert dispatch[1].data["max_soc"] == 100
    # Hold charge: cover the house, never charge.
    assert [(c.data["direction"], c.data["duration_seconds"]) for c in freeze] == [("discharge_only", 86400)]
    assert len(resume) == 1


@pytest.mark.parametrize(("hook", "power"), [("charge_start_service", -5000.0),
                                             ("discharge_start_service", 5000.0)])
def test_predbat_dispatch_hooks(hook: str, power: float) -> None:
    """Predbat drops `service` and `repeat`, fills in {power} and sends the
    rest as the action's data."""
    config = load_yaml(EXAMPLES / "predbat_apps.yaml")["pred_bat"]
    (template,) = config[hook]
    assert template["service"] == f"{DOMAIN}.dispatch_battery_power" and template["repeat"] is True
    data = {k: str(v).replace("{power}", "5000") for k, v in template.items() if k not in ("service", "repeat")}
    assert DISPATCH_SCHEMA(data)["power_watts"] == power


@pytest.mark.parametrize(("hook", "direction"), [("charge_freeze_service", "charge_only"),
                                                 ("discharge_freeze_service", "discharge_only")])
def test_predbat_freeze_hooks(hook: str, direction: str) -> None:
    config = load_yaml(EXAMPLES / "predbat_apps.yaml")["pred_bat"]
    (template,) = config[hook]
    assert template["service"] == f"{DOMAIN}.freeze_battery" and template["repeat"] is True
    data = {k: str(v) for k, v in template.items() if k not in ("service", "repeat")}
    assert FREEZE_SCHEMA(data) == {"direction": direction, "duration_seconds": 600}


def test_predbat_stop_hooks() -> None:
    config = load_yaml(EXAMPLES / "predbat_apps.yaml")["pred_bat"]
    for hook in ("charge_stop_service", "discharge_stop_service"):
        assert config[hook] == [{"service": f"{DOMAIN}.resume_battery_operation"}]


def _doc_yaml() -> list[Any]:
    """The YAML blocks of the dashboards page."""
    return [yaml.safe_load(block) for block in re.findall(r"```yaml\n(.*?)```", DASHBOARDS_DOC.read_text(), re.S)]


def _tap_actions(node: Any) -> list[dict[str, Any]]:
    """Every tap_action in a card config, however deep."""
    found: list[dict[str, Any]] = []
    if isinstance(node, dict):
        if isinstance(node.get("tap_action"), dict):
            found.append(node["tap_action"])
        for value in node.values():
            found += _tap_actions(value)
    elif isinstance(node, list):
        for value in node:
            found += _tap_actions(value)
    return found


@pytest.mark.parametrize("source", ["example", "docs"])
def test_dashboard_buttons(source: str) -> None:
    """A button that changes something asks first, and what it sends passes
    the action's schema."""
    config = load_yaml(EXAMPLES / "dashboard.yaml") if source == "example" else _doc_yaml()
    taps = _tap_actions(config)
    called = set()
    for tap in taps:
        assert tap["action"] == "perform-action" and tap["confirmation"]["text"]
        domain, _, name = tap["perform_action"].partition(".")
        if domain == DOMAIN:
            BUTTON_SCHEMAS[name](tap["data"])
            called.add(name)
        elif domain == "button":
            assert name == "press" and tap["target"]["entity_id"].startswith("button.powerwall_tedapi_")
        else:
            assert domain == "script" and source == "docs"
    assert called == set(BUTTON_SCHEMAS)


async def test_dashboard_slider_scripts(hass: HomeAssistant) -> None:
    """The scripts behind the slider buttons pass the helpers' values on."""
    (scripts,) = [block for block in _doc_yaml() if "powerwall_charge_to_level" in block]
    assert set(scripts) == {"powerwall_charge_to_level", "powerwall_export_to_level"}
    charge = async_mock_service(hass, DOMAIN, "charge_to", schema=MOVE_TO_SCHEMA)
    export = async_mock_service(hass, DOMAIN, "discharge_to", schema=MOVE_TO_SCHEMA)
    hass.states.async_set("input_number.powerwall_button_level", "60.0")
    hass.states.async_set("input_number.powerwall_button_power", "4000.0")
    assert await async_setup_component(hass, "script", {"script": scripts})
    for name in scripts:
        await hass.services.async_call("script", name, blocking=True)
    assert [(c.data["target_soc"], c.data["power_watts"], c.data["max_minutes"]) for c in charge] == [(60, 4000, 180)]
    assert [(c.data["target_soc"], c.data["power_watts"], c.data["max_minutes"]) for c in export] == [(60, 4000, 120)]
    # The buttons on the page call exactly these scripts.
    used = {tap["perform_action"] for tap in _tap_actions(_doc_yaml()) if tap["perform_action"].startswith("script.")}
    assert used == {f"script.{name}" for name in scripts}


def test_own_use_chart_uses_the_built_in_sensor() -> None:
    """2.10.0: the template sensor the page used to give is built in."""
    assert not [block for block in _doc_yaml() if "template" in block]
    (chart,) = [block for block in _doc_yaml() if block.get("title") == "Powerwall own use"]
    assert chart["entities"] == ["sensor.powerwall_tedapi_own_use_energy"]
