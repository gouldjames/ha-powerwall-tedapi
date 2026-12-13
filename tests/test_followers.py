"""2.6.4: several Powerwall 3s. On the signed connection pypowerwall reads a
follower Powerwall 3 over the Wi-Fi fallback only; a repair says so."""
from __future__ import annotations

from unittest.mock import patch

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er, issue_registry as ir

from custom_components.tesla_tedapi.const import DOMAIN
from custom_components.tesla_tedapi.coordinator import (
    FOLLOWER_MISSING_POLLS,
    _battery_units,
    _extract_fans,
    _extract_follower_inverter_temps,
    _extract_packs,
    _extract_pinv_value,
    _extract_strings,
    _follower_stubs,
    _missing_powerwalls,
    _pack_count,
    battery_inventory,
    name_units,
)
from custom_components.tesla_tedapi.diagnostics import async_get_config_entry_diagnostics

from .conftest import DIN, FakePowerwall, local
from .test_storm import V1R, WIFI, _refresh, _setup

FOLLOWER = "1707000-11-J--TG9876543210ZZ"
BLOCKS = [{"vin": DIN, "type": "Powerwall3"}, {"vin": FOLLOWER, "type": "Powerwall3"}]
FOLLOWER_VITALS = {f"TEPINV--{FOLLOWER}": {"PINV_Fout": 50.0}}
LEADER_SERIAL = DIN.rsplit("--", 1)[-1]
FOLLOWER_SERIAL = FOLLOWER.rsplit("--", 1)[-1]
EXPANSION = "1807000-20-B--TG4444444444XP"
EXPANSION_SERIAL = EXPANSION.rsplit("--", 1)[-1]
WITH_EXPANSION = [{**BLOCKS[0], "battery_expansions": [{"din": EXPANSION}]}, BLOCKS[1]]


def _inventory(blocks: list):
    return battery_inventory({"battery_blocks": blocks}, DIN)


def test_missing_powerwalls() -> None:
    vitals = {f"TEPINV--{DIN}": {}}
    assert _missing_powerwalls(None, vitals) is None
    assert _missing_powerwalls(battery_inventory({}, DIN), vitals) is None
    assert _missing_powerwalls(_inventory(BLOCKS[:1]), vitals) is None  # one Powerwall 3
    assert _missing_powerwalls(_inventory([*BLOCKS, {"vin": "x--Y", "type": "Powerwall2"}]),
                               vitals) == ["TG9876543210ZZ"]
    assert _missing_powerwalls(_inventory(BLOCKS), {**vitals, **FOLLOWER_VITALS}) == []
    assert _missing_powerwalls(_inventory([*BLOCKS, "junk", {"type": "Powerwall3"}]),
                               vitals) == ["TG9876543210ZZ"]
    # The vitals read failed (no Powerwall 3 in it at all): not a missing follower.
    assert _missing_powerwalls(_inventory(BLOCKS), {}) is None
    assert _missing_powerwalls(_inventory(BLOCKS), {"TEPOD--x--y": {}}) is None


def test_pack_count() -> None:
    assert _pack_count(None) is None and _pack_count(battery_inventory({}, DIN)) is None
    assert _pack_count(_inventory(["junk"])) is None
    blocks = [{"vin": DIN, "type": "Powerwall3", "battery_expansions": [{"din": "1807000-20-B--X1"}, "junk"]},
              {"vin": FOLLOWER, "type": "Powerwall3", "battery_expansions": None}, "junk"]
    assert _pack_count(_inventory(blocks)) == 3  # leader, its expansion pack, follower


def test_battery_inventory_gives_each_pack_its_role() -> None:
    """2.10.0: the gateway's config says what each pack is, and which
    Powerwall an expansion pack is part of."""
    assert battery_inventory(None, DIN) is None and _battery_units(None, {}) is None
    assert battery_inventory({"battery_blocks": 5}, DIN) is None
    inventory = _inventory(WITH_EXPANSION)
    packs = _extract_packs({f"TEPOD--{DIN}": {}, f"TEPOD--{EXPANSION}": {}, f"TEPOD--{FOLLOWER}": {},
                            "TEPOD--1807000-20-B--NEW": {}}, inventory)
    assert {serial: pack["role"] for serial, pack in packs.items()} == {
        LEADER_SERIAL: "leader", EXPANSION_SERIAL: "expansion", FOLLOWER_SERIAL: "follower",
        "NEW": None}  # a pack the config doesn't list (yet)
    assert packs[EXPANSION_SERIAL]["powerwall"] == LEADER_SERIAL
    assert packs[LEADER_SERIAL]["powerwall"] is None and packs["NEW"]["powerwall"] is None
    # Without the config: the packs as before, their role not known.
    assert _extract_packs({f"TEPOD--{DIN}": {}})[LEADER_SERIAL]["role"] is None
    # A separate gateway: none of the Powerwalls leads.
    separate = _inventory([{"vin": "2012170-25-E--TG1", "type": "ACPW"}])
    assert _extract_packs({"TEPOD--2012170-25-E--TG1": {}}, separate)["TG1"]["role"] == "powerwall"
    # For the diagnostics: every unit of the config, without serial numbers.
    assert _battery_units(inventory, {LEADER_SERIAL: {}}) == [
        {"role": "leader", "model": "Powerwall3", "part_number": "1707000-11-J", "read": True},
        {"role": "expansion", "model": None, "part_number": "1807000-20-B", "read": False},
        {"role": "follower", "model": "Powerwall3", "part_number": "1707000-11-J", "read": False}]


def test_followers_are_named_before_they_are_read() -> None:
    """2.10.0: the followers of the gateway's config, and their expansion
    packs, are listed while the signed connection can't read them."""
    assert _follower_stubs(None) == {} and _follower_stubs(_inventory(BLOCKS[:1])) == {}
    second = "1807000-20-B--TG5555555555XP"
    blocks = [WITH_EXPANSION[0], {**BLOCKS[1], "battery_expansions": [{"din": second}]}, {"type": "Powerwall3"}]
    followers = _follower_stubs(_inventory(blocks))
    assert followers == {
        FOLLOWER_SERIAL: {"name": "Powerwall 3", "part_number": "1707000-11-J", "role": "follower",
                          "powerwall": None},
        "TG5555555555XP": {"name": "Expansion Pack", "part_number": "1807000-20-B", "role": "expansion",
                           "powerwall": FOLLOWER_SERIAL}}
    leader_read = {f"TEPINV--{DIN}": {}, f"TEPOD--{DIN}": {}, f"TEPOD--{EXPANSION}": {}}

    # The leader isn't named yet and isn't in this reading: a follower mustn't take its name.
    names: dict[str, str] = {}
    assert name_units({}, followers, {}, names, din=DIN, count=4) == {} and names == {}

    packs = _extract_packs(leader_read)
    units = name_units(packs, followers, leader_read, names, din=DIN, count=4)
    assert names == {LEADER_SERIAL: "Powerwall 3", EXPANSION_SERIAL: "Expansion Pack",
                     FOLLOWER_SERIAL: "Powerwall 3 (2)", "TG5555555555XP": "Expansion Pack (2)"}
    assert packs[LEADER_SERIAL]["name"] == "Powerwall 3" and set(packs) == {LEADER_SERIAL, EXPANSION_SERIAL}
    assert units[FOLLOWER_SERIAL] == {"name": "Powerwall 3 (2)", "part_number": "1707000-11-J",
                                      "role": "follower", "powerwall": None, "read": False}
    assert units["TG5555555555XP"]["name"] == "Expansion Pack (2)" and units["TG5555555555XP"]["read"] is False

    # Read over the Wi-Fi fallback: they keep their names. The expansion pack isn't reporting yet.
    both = {**leader_read, f"TEPINV--{FOLLOWER}": {}, f"TEPOD--{FOLLOWER}": {}}
    packs = _extract_packs(both)
    units = name_units(packs, followers, both, names, din=DIN, count=4)
    assert packs[FOLLOWER_SERIAL]["name"] == "Powerwall 3 (2)"
    assert units[FOLLOWER_SERIAL]["read"] is True and units["TG5555555555XP"]["read"] is False

    # The vitals read failed: that says nothing about the followers.
    units = name_units({}, followers, {}, names, din=DIN, count=4)
    assert {unit["read"] for unit in units.values()} == {None}
    assert units[FOLLOWER_SERIAL]["name"] == "Powerwall 3 (2)"


async def test_unread_follower_has_a_readings_sensor(hass: HomeAssistant, fake_powerwall) -> None:
    FakePowerwall.battery_blocks = BLOCKS
    entry = await _setup(hass, V1R)
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id("sensor", DOMAIN, f"{DIN}_pack_{FOLLOWER_SERIAL}_readings")
    state = hass.states.get(entity_id)
    assert state.state == "not_read"
    assert state.attributes["friendly_name"] == "Powerwall TEDAPI Powerwall 3 (2) readings"
    assert state.attributes["role"] == "follower" and state.attributes["options"] == ["read", "not_read"]
    # The leader has none: it is read whenever the gateway is.
    assert registry.async_get_entity_id("sensor", DOMAIN, f"{DIN}_pack_{LEADER_SERIAL}_readings") is None
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["data"]["follower_units"] == [
        {"name": "Powerwall 3 (2)", "part_number": "1707000-11-J", "role": "follower", "powerwall": None,
         "read": False}]
    assert FOLLOWER_SERIAL not in str(diagnostics)

    FakePowerwall.extra_packs = FOLLOWER_VITALS  # read over the Wi-Fi fallback now
    await _refresh(hass, entry)
    assert hass.states.get(entity_id).state == "read"


async def test_pack_sensors_say_their_role(hass: HomeAssistant, fake_powerwall) -> None:
    FakePowerwall.battery_blocks = WITH_EXPANSION
    FakePowerwall.extra_packs = {f"TEPOD--{EXPANSION}": {"POD_nom_full_pack_energy": 13600,
                                                         "POD_nom_energy_remaining": 6500}}
    entry = await _setup(hass, V1R)

    def capacity(serial: str):
        registry = er.async_get(hass)
        return hass.states.get(registry.async_get_entity_id("sensor", DOMAIN, f"{DIN}_pack_{serial}_capacity"))

    leader, expansion = capacity(LEADER_SERIAL), capacity(EXPANSION_SERIAL)
    assert leader.attributes["role"] == "leader" and "powerwall" not in leader.attributes
    assert expansion.attributes["role"] == "expansion" and expansion.attributes["powerwall"] == "Powerwall 3"
    assert expansion.attributes["part_number"] == "1807000-20-B"
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["data"]["battery_units"] == [
        {"role": "leader", "model": "Powerwall3", "part_number": "1707000-11-J", "read": True},
        {"role": "expansion", "model": None, "part_number": "1807000-20-B", "read": True},
        {"role": "follower", "model": "Powerwall3", "part_number": "1707000-11-J", "read": False}]
    for serial in (LEADER_SERIAL, EXPANSION_SERIAL, FOLLOWER_SERIAL):
        assert serial not in str(diagnostics)


def test_the_leader_comes_first() -> None:
    """The follower's serial sorts before the leader's: the unnumbered fans,
    solar inputs and grid readings are still the leader's, with the follower
    in the readings or not."""
    leader, follower = "1707000-11-J--TG5", "1707000-11-J--TG1"
    vitals = {f"TEPINV--{follower}": {"PCH_FanSpeed_A": 1200, "PINV_Vout": 239.0},
              f"TEPINV--{leader}": {"PCH_FanSpeed_A": 1395, "PINV_Vout": 241.0},
              f"PVAC--{follower}": {"PVAC_PVMeasuredPower_A": 10.0},
              f"PVAC--{leader}": {"PVAC_PVMeasuredPower_A": 2000.0}}
    fans = _extract_fans(vitals, leader)
    assert fans["A"]["rpm"] == 1395.0 and fans["2A"]["rpm"] == 1200.0
    assert _extract_pinv_value(vitals, "PINV_Vout", din=leader) == 241.0
    strings = _extract_strings(vitals, leader)
    assert strings["A"]["power"] == 2000.0 and strings["2A"]["power"] == 10.0
    alone = {name: block for name, block in vitals.items() if name.endswith(leader)}
    assert _extract_fans(alone, leader)["A"]["rpm"] == 1395.0
    assert _extract_strings(alone, leader)["A"]["power"] == 2000.0
    # Without the gateway's DIN: by serial number, as before.
    assert _extract_fans(vitals)["A"]["rpm"] == 1200.0
    assert _extract_pinv_value(vitals, "PINV_Vout") == 239.0


def test_follower_inverter_temperatures() -> None:
    """2.8.0 (#26): each further Powerwall 3 inverter's temperatures, numbered
    like its fans; the leader's stay on the unnumbered sensors."""
    leader, follower, third = "1707000-11-J--TG5", "1707000-11-J--TG1", "1707000-11-J--TG9"
    vitals = {f"TEPINV--{follower}": {"PCH_AmbientTemp": 27.5, "PCH_heatsinkTemp": 33.0},
              f"TEPINV--{leader}": {"PCH_AmbientTemp": 25.0, "PCH_heatsinkTemp": 30.0},
              f"TEPINV--{third}": {"PINV_Fout": 50.0},  # no temperatures: no sensors
              f"PVAC--{follower}": {"PCH_AmbientTemp": 99.0},  # not an inverter block
              "TEPINV--x--broken": "junk"}
    assert _extract_follower_inverter_temps(vitals, leader) == {"2": {"ambient": 27.5, "heatsink": 33.0}}
    assert _extract_pinv_value(vitals, "PCH_AmbientTemp", din=leader) == 25.0
    alone = {f"TEPINV--{leader}": vitals[f"TEPINV--{leader}"]}
    assert _extract_follower_inverter_temps(alone, leader) == {}
    assert _extract_follower_inverter_temps({}, leader) == {}
    assert _extract_follower_inverter_temps({f"TEPINV--{follower}": {"PCH_heatsinkTemp": True}}, None) == {}


async def test_follower_inverter_temperature_sensors(hass: HomeAssistant, fake_powerwall) -> None:
    FakePowerwall.battery_blocks = BLOCKS
    entry = await _setup(hass, V1R)
    assert hass.states.get("sensor.powerwall_tedapi_inverter_2_ambient_temperature") is None
    # The follower shows up later (read over the Wi-Fi fallback): its sensors are added then.
    FakePowerwall.extra_packs = {f"TEPINV--{FOLLOWER}": {"PCH_AmbientTemp": 27.5, "PCH_heatsinkTemp": 33.0}}
    await _refresh(hass, entry)
    await hass.async_block_till_done()
    ambient = hass.states.get("sensor.powerwall_tedapi_inverter_2_ambient_temperature")
    heatsink = hass.states.get("sensor.powerwall_tedapi_inverter_2_heatsink_temperature")
    assert ambient.state == "27.5" and heatsink.state == "33.0"
    assert ambient.attributes["friendly_name"] == "Powerwall TEDAPI Inverter 2 ambient temperature"
    # The leader's sensors keep their names and values.
    assert hass.states.get("sensor.powerwall_tedapi_inverter_ambient_temperature").state == "25.0"


async def _poll(hass: HomeAssistant, entry, times: int) -> None:
    for _ in range(times):
        await _refresh(hass, entry)


def _issue(hass: HomeAssistant, entry):
    return ir.async_get(hass).async_get_issue(DOMAIN, f"powerwall_follower_hidden_{entry.entry_id}")


async def test_hidden_follower_raises_a_repair_then_clears(hass: HomeAssistant, fake_powerwall) -> None:
    FakePowerwall.battery_blocks = BLOCKS
    entry = await _setup(hass, V1R)
    await _poll(hass, entry, FOLLOWER_MISSING_POLLS - 2)
    assert _issue(hass, entry) is None  # a Wi-Fi hiccup skips a follower now and then
    await _poll(hass, entry, 2)
    issue = _issue(hass, entry)
    assert issue is not None and issue.translation_key == "powerwall_follower_hidden"
    assert issue.translation_placeholders["count"] == "1"
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["data"]["missing_powerwalls"] == 1  # a count, not the serial
    assert "TG9876543210ZZ" not in str(diagnostics)

    FakePowerwall.extra_packs = FOLLOWER_VITALS  # read over the Wi-Fi fallback now
    await _refresh(hass, entry)
    assert _issue(hass, entry) is None
    assert entry.runtime_data.coordinator.data["missing_powerwalls"] == []


async def test_follower_repair_with_wifi_fallback_set(hass: HomeAssistant, fake_powerwall) -> None:
    FakePowerwall.battery_blocks = BLOCKS
    entry = await _setup(hass, {**V1R, "wifi_host": "192.168.91.1"})
    await _poll(hass, entry, FOLLOWER_MISSING_POLLS)
    issue = _issue(hass, entry)
    assert issue.translation_key == "powerwall_follower_wifi"
    assert issue.translation_placeholders["wifi_host"] == "192.168.91.1"


async def test_follower_repair_on_the_wifi_password_connection(hass: HomeAssistant, fake_powerwall) -> None:
    FakePowerwall.battery_blocks = BLOCKS
    entry = await _setup(hass, WIFI)
    await _poll(hass, entry, FOLLOWER_MISSING_POLLS)
    assert _issue(hass, entry).translation_key == "powerwall_follower_missing"
    await hass.config_entries.async_unload(entry.entry_id)
    assert _issue(hass, entry) is None


async def test_single_powerwall_never_raises_it(hass: HomeAssistant, fake_powerwall) -> None:
    entry = await _setup(hass, V1R)
    await _poll(hass, entry, FOLLOWER_MISSING_POLLS + 1)
    assert _issue(hass, entry) is None
    assert entry.runtime_data.coordinator.data["missing_powerwalls"] is None
    assert entry.runtime_data.coordinator.data["follower_units"] == {}


async def test_signed_on_the_hotspot_reads_followers_over_it(hass: HomeAssistant, fake_powerwall) -> None:
    """The signed connection uses the Powerwall's own Wi-Fi: the client gets
    that address as wifi_host too (it reads followers through it only), with
    no failover, and the repair doesn't ask for a fallback address."""
    FakePowerwall.battery_blocks = BLOCKS
    entry = await _setup(hass, {**V1R, "host": "192.168.91.1"})
    kwargs = local(fake_powerwall).kwargs
    assert kwargs["wifi_host"] == "192.168.91.1"
    assert "wifi_v1r_fallback" not in kwargs
    await _poll(hass, entry, FOLLOWER_MISSING_POLLS)
    issue = _issue(hass, entry)
    assert issue.translation_key == "powerwall_follower_hotspot"
    assert issue.translation_placeholders["wifi_host"] == "192.168.91.1"


async def test_home_network_address_alone_sets_no_wifi_host(hass: HomeAssistant, fake_powerwall) -> None:
    await _setup(hass, V1R)
    assert "wifi_host" not in local(fake_powerwall).kwargs


async def test_failed_vitals_read_is_not_a_missing_follower(hass: HomeAssistant, fake_powerwall) -> None:
    FakePowerwall.battery_blocks = BLOCKS
    entry = await _setup(hass, V1R)
    with patch.object(FakePowerwall, "vitals", side_effect=ConnectionError("gateway hiccup")):
        await _poll(hass, entry, FOLLOWER_MISSING_POLLS + 1)
        assert entry.runtime_data.coordinator.data["missing_powerwalls"] is None
    assert _issue(hass, entry) is None


# ---- 2.8.2: an unreachable Wi-Fi fallback address ----


def _fallback_issue(hass: HomeAssistant, entry):
    return ir.async_get(hass).async_get_issue(DOMAIN, f"wifi_fallback_unreachable_{entry.entry_id}")


async def test_unreachable_wifi_fallback_raises_a_repair_then_clears(hass: HomeAssistant, fake_powerwall,
                                                                     fake_gateway) -> None:
    from custom_components.tesla_tedapi.coordinator import WIFI_FALLBACK_DOWN_SECONDS  # noqa: PLC0415

    fake_gateway.answers = False
    entry = await _setup(hass, {**V1R, "wifi_host": "192.168.91.1"})
    await hass.async_block_till_done(wait_background_tasks=True)
    coordinator = entry.runtime_data.coordinator
    # Checked once in the background at setup: not answering, no repair yet.
    assert coordinator._fallback_ok is False and _fallback_issue(hass, entry) is None
    # It has answered before (an address in use, now unreachable).
    coordinator._fallback_answered = "192.168.91.1"
    health = coordinator.data["health"]
    assert health["state"] == "ok"  # not a health problem
    await _refresh(hass, entry)
    assert coordinator.data["health"]["wifi_fallback_reachable"] is False
    # Still not answering an hour later: a repair.
    assert coordinator._fallback_down_since is not None
    # A whole number: down + an hour - down is exactly an hour (with a small
    # monotonic clock, as on a fresh CI runner, float rounding can make it less).
    down = coordinator._fallback_down_since = 10_000.0
    coordinator._sync_fallback_issue(False, down + WIFI_FALLBACK_DOWN_SECONDS - 1)
    assert _fallback_issue(hass, entry) is None
    coordinator._sync_fallback_issue(False, down + WIFI_FALLBACK_DOWN_SECONDS)
    issue = _fallback_issue(hass, entry)
    assert issue.translation_key == "wifi_fallback_unreachable"
    assert issue.translation_placeholders == {"wifi_host": "192.168.91.1"}
    coordinator._sync_fallback_issue(False, down + 2 * WIFI_FALLBACK_DOWN_SECONDS)  # raised once
    # It answers again: gone.
    coordinator._sync_fallback_issue(True, down + 3 * WIFI_FALLBACK_DOWN_SECONDS)
    assert _fallback_issue(hass, entry) is None and coordinator._fallback_down_since is None
    # Unloading clears a raised one too.
    coordinator._sync_fallback_issue(False, 0)
    coordinator._sync_fallback_issue(False, WIFI_FALLBACK_DOWN_SECONDS)
    assert _fallback_issue(hass, entry) is not None
    await hass.config_entries.async_unload(entry.entry_id)
    assert _fallback_issue(hass, entry) is None


async def test_fallback_that_never_answered_raises_no_repair(hass: HomeAssistant, fake_powerwall,
                                                            fake_gateway, hass_storage) -> None:
    """2.8.1 and earlier filled in 192.168.91.1 at setup: an address that has
    never answered isn't news, so no repair however long it stays silent."""
    from custom_components.tesla_tedapi.coordinator import WIFI_FALLBACK_DOWN_SECONDS  # noqa: PLC0415

    fake_gateway.answers = False
    entry = await _setup(hass, {**V1R, "wifi_host": "192.168.91.1"})
    await hass.async_block_till_done(wait_background_tasks=True)
    coordinator = entry.runtime_data.coordinator
    assert coordinator._fallback_down_since is not None
    # A whole number: down + an hour - down is exactly an hour (with a small
    # monotonic clock, as on a fresh CI runner, float rounding can make it less).
    down = coordinator._fallback_down_since = 10_000.0
    coordinator._sync_fallback_issue(False, down + 10 * WIFI_FALLBACK_DOWN_SECONDS)
    assert _fallback_issue(hass, entry) is None
    assert coordinator._state_to_save()["wifi_fallback_answered"] is None
    # Once it answers, that's remembered and saved...
    coordinator._sync_fallback_issue(True, down + 11 * WIFI_FALLBACK_DOWN_SECONDS)
    assert coordinator._state_to_save()["wifi_fallback_answered"] == "192.168.91.1"
    # ...so after a restart, going silent for an hour raises the repair.
    await hass.config_entries.async_unload(entry.entry_id)
    hass_storage[f"{DOMAIN}.{entry.entry_id}"] = {
        "version": 1, "minor_version": 1, "key": f"{DOMAIN}.{entry.entry_id}",
        "data": {"wifi_fallback_answered": "192.168.91.1"}}
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    coordinator = entry.runtime_data.coordinator
    assert coordinator._fallback_answered == "192.168.91.1"
    assert coordinator._fallback_down_since is not None
    # A whole number: down + an hour - down is exactly an hour (with a small
    # monotonic clock, as on a fresh CI runner, float rounding can make it less).
    down = coordinator._fallback_down_since = 10_000.0
    coordinator._sync_fallback_issue(False, down + WIFI_FALLBACK_DOWN_SECONDS)
    assert _fallback_issue(hass, entry) is not None
    # A different address that answered before doesn't count for this one.
    coordinator._fallback_answered = "192.168.91.2"
    coordinator._write_issues.discard(f"wifi_fallback_unreachable_{entry.entry_id}")
    ir.async_delete_issue(hass, DOMAIN, f"wifi_fallback_unreachable_{entry.entry_id}")
    coordinator._sync_fallback_issue(False, down + 2 * WIFI_FALLBACK_DOWN_SECONDS)
    assert _fallback_issue(hass, entry) is None
    await hass.config_entries.async_unload(entry.entry_id)


async def test_fallback_checked_rarely_and_only_when_set(hass: HomeAssistant, fake_powerwall, fake_gateway) -> None:
    calls = []
    fake_gateway.answers = True
    with patch("custom_components.tesla_tedapi.gateway.answers", side_effect=lambda host: calls.append(host) or True):
        entry = await _setup(hass, {**V1R, "wifi_host": "192.168.91.1"})
        await hass.async_block_till_done(wait_background_tasks=True)
        await _poll(hass, entry, 3)
        await hass.async_block_till_done(wait_background_tasks=True)
    assert calls == ["192.168.91.1"]  # once per WIFI_FALLBACK_CHECK_SECONDS, not per poll
    assert entry.runtime_data.coordinator.data["health"]["wifi_fallback_reachable"] is True
    await hass.config_entries.async_unload(entry.entry_id)

    calls.clear()
    with patch("custom_components.tesla_tedapi.gateway.answers", side_effect=lambda host: calls.append(host) or True):
        entry = await _setup(hass, V1R)  # no fallback address
        await hass.async_block_till_done(wait_background_tasks=True)
    assert calls == []
    assert entry.runtime_data.coordinator.data["health"]["wifi_fallback_reachable"] is None
