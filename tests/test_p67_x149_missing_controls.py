"""X149: a repair notice names controls whose reading stays missing after a
start for more than an hour; it goes away by itself once they are back.

The cycles are real: a coordinator refreshes against the synthetic cloud of
the discovery recovery tests, with a clock and a wall clock the tests move.
The registry entries are those a previous start left. Every value is
synthetic.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.diagnostics import (
    _gateway_diagnostics,
)
from custom_components.bosch_buderus_heating.discovery_inventory import (
    RECOVERY_SCHEDULE,
)
from custom_components.bosch_buderus_heating.missing_controls import (
    PAGE,
    MissingControlsNotice,
)
from tests.ha_test_helpers import MockConfigEntry
from tests.test_discovery_recovery import (
    GATEWAY,
    MODULATION,
    OUTDOOR,
    Clock,
    Cloud,
    _coordinator,
    _inventory,
    _known_before,
    clock,
    tree,
)

__all__ = ["clock"]

OUTDOOR_KEY = OUTDOOR.strip("/").replace("/", ":")


def _issues(hass: HomeAssistant) -> list[ir.IssueEntry]:
    return [
        issue
        for (domain, _issue_id), issue in ir.async_get(hass).issues.items()
        if domain == DOMAIN
        and issue.translation_key is not None
        and issue.translation_key.startswith("missing_controls")
    ]


def _register(hass: HomeAssistant, entry, platform: str, unique: str, **kwargs):
    return er.async_get(hass).async_get_or_create(
        platform,
        DOMAIN,
        f"{GATEWAY}:{unique}",
        config_entry=entry,
        original_name=kwargs.pop("name", None),
        **kwargs,
    )


async def _start_without_outdoor(hass: HomeAssistant):
    entry = MockConfigEntry(domain=DOMAIN, version=3)
    entry.add_to_hass(hass)
    inventory = _inventory(hass)
    await _known_before(hass, inventory, entry)
    control = _register(
        hass, entry, "number", f"{OUTDOOR_KEY}:control", name="Outdoor setting"
    )
    # A reading without a control and a disabled control are never named.
    _register(hass, entry, "sensor", OUTDOOR_KEY, name="Outdoor temperature")
    _register(
        hass,
        entry,
        "select",
        f"{OUTDOOR_KEY}:mode:control",
        name="Disabled mode",
        disabled_by=er.RegistryEntryDisabler.USER,
    )
    cloud = Cloud(tree())
    cloud.down[OUTDOOR] = 404
    coordinator = _coordinator(hass, cloud, inventory, entry)
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    return cloud, coordinator, control


def _step(clock: Clock, freezer: FrozenDateTimeFactory, seconds: float) -> None:
    clock.now += seconds
    freezer.tick(timedelta(seconds=seconds))


async def test_control_missing_for_an_hour_raises_and_clears_the_notice(
    hass: HomeAssistant, clock: Clock, freezer: FrozenDateTimeFactory
) -> None:
    started = datetime.now(UTC)
    cloud, coordinator, control = await _start_without_outdoor(hass)
    # The searches at 5 and 15 minutes find nothing; under an hour no notice.
    for seconds in (RECOVERY_SCHEDULE[0], RECOVERY_SCHEDULE[1] - RECOVERY_SCHEDULE[0]):
        _step(clock, freezer, seconds)
        await coordinator.async_refresh()
    _step(clock, freezer, RECOVERY_SCHEDULE[2] - RECOVERY_SCHEDULE[1] - 60)
    await coordinator.async_refresh()
    assert _issues(hass) == []

    _step(clock, freezer, 60)
    await coordinator.async_refresh()
    issues = _issues(hass)
    assert len(issues) == 1
    issue = issues[0]
    assert issue.translation_key == "missing_controls"
    assert not issue.is_fixable and issue.severity is ir.IssueSeverity.WARNING
    assert issue.data == {"entry_id": coordinator._config_entry.entry_id}
    placeholders = issue.translation_placeholders or {}
    assert placeholders["count"] == "1"
    assert placeholders["entities"].startswith(
        f"Outdoor setting ({control.entity_id}): "
    )
    assert placeholders["entities"].endswith(
        f"{dt_util.as_local(started):%Y-%m-%d %H:%M}"
    )
    assert "Disabled mode" not in placeholders["entities"]
    assert "Outdoor temperature" not in placeholders["entities"]
    assert coordinator.missing_controls_named == 1
    gateway = _gateway_diagnostics(1, coordinator)
    assert gateway["discovery_recovery"]["controls_in_notice"] == 1

    # Back with the next search: the notice goes by itself.
    del cloud.down[OUTDOOR]
    _step(clock, freezer, RECOVERY_SCHEDULE[3] - RECOVERY_SCHEDULE[2])
    await coordinator.async_refresh()
    assert coordinator.discovery_recovery.state == "recovered"
    assert _issues(hass) == []
    assert coordinator.missing_controls_named == 0


async def test_short_gap_raises_no_notice(
    hass: HomeAssistant, clock: Clock, freezer: FrozenDateTimeFactory
) -> None:
    cloud, coordinator, _control = await _start_without_outdoor(hass)
    del cloud.down[OUTDOOR]
    _step(clock, freezer, RECOVERY_SCHEDULE[0])
    await coordinator.async_refresh()
    assert coordinator.discovery_recovery.state == "recovered"
    for _ in range(90):
        _step(clock, freezer, 60)
        await coordinator.async_refresh()
    assert _issues(hass) == []


async def test_notice_ends_with_the_gateway(
    hass: HomeAssistant, clock: Clock, freezer: FrozenDateTimeFactory
) -> None:
    _cloud, coordinator, _control = await _start_without_outdoor(hass)
    _step(clock, freezer, RECOVERY_SCHEDULE[2])
    await coordinator.async_refresh()
    assert len(_issues(hass)) == 1
    await coordinator.async_shutdown()
    assert _issues(hass) == []


async def test_many_controls_come_in_parts(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(domain=DOMAIN, version=4)
    entry.add_to_hass(hass)
    notice = MissingControlsNotice(hass, entry, "connection", GATEWAY)
    since = datetime(2026, 12, 1, 17, 49, tzinfo=UTC)
    controls = [(f"Control {n}", f"select.control_{n}", since) for n in range(PAGE + 1)]
    notice.update(controls)
    issues = sorted(_issues(hass), key=lambda issue: issue.issue_id)
    assert len(issues) == 2
    assert {issue.translation_key for issue in issues} == {"missing_controls_pages"}
    pages = sorted((issue.translation_placeholders or {})["page"] for issue in issues)
    assert pages == ["1", "2"]
    assert all(
        (issue.translation_placeholders or {})["count"] == str(PAGE + 1)
        for issue in issues
    )
    # One control fewer: a single notice again, the second part goes.
    notice.update(controls[:PAGE])
    issues = _issues(hass)
    assert len(issues) == 1 and issues[0].translation_key == "missing_controls"
    assert notice.count == PAGE
    notice.update(())
    assert _issues(hass) == []


# --------------------------------------------- R111 (#111): settings not offered


async def _start_without_offered_outdoor(
    hass: HomeAssistant, answer: int = 404, missing: str = OUTDOOR
):
    """A previous start already lacked the setting: the inventory no longer
    expects it, only the registry entry of its control is left."""
    entry = MockConfigEntry(domain=DOMAIN, version=3)
    entry.add_to_hass(hass)
    inventory = _inventory(hass)
    before = Cloud(tree())
    before.down[missing] = answer
    first = _coordinator(hass, before, inventory, entry)
    await first.async_refresh()
    assert first.last_update_success
    assert OUTDOOR not in first.resources
    control = _register(
        hass, entry, "number", f"{OUTDOOR_KEY}:control", name="Outdoor setting"
    )
    cloud = Cloud(tree())
    cloud.down[missing] = answer
    coordinator = _coordinator(hass, cloud, inventory, entry)
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    # Nothing the inventory knew is missing: the search has nothing to do.
    assert coordinator.discovery_recovery.missing_since() == {}
    return cloud, coordinator, control


async def test_control_whose_setting_the_gateway_no_longer_offers_is_named(
    hass: HomeAssistant, clock: Clock, freezer: FrozenDateTimeFactory
) -> None:
    started = datetime.now(UTC)
    cloud, coordinator, control = await _start_without_offered_outdoor(hass)
    _step(clock, freezer, 3600 - 60)
    await coordinator.async_refresh()
    assert _issues(hass) == []

    _step(clock, freezer, 60)
    await coordinator.async_refresh()
    issues = _issues(hass)
    assert len(issues) == 1
    placeholders = issues[0].translation_placeholders or {}
    assert placeholders["count"] == "1"
    assert placeholders["entities"] == (
        f"Outdoor setting ({control.entity_id}): "
        f"{dt_util.as_local(started):%Y-%m-%d %H:%M}"
    )
    assert coordinator.missing_controls_named == 1

    # Offered again: a requested search brings it back, the notice goes.
    del cloud.down[OUTDOOR]
    assert coordinator.request_rescan() == "planned"
    await coordinator.async_refresh()
    await coordinator.async_refresh()
    assert OUTDOOR in coordinator.resources
    assert _issues(hass) == []
    assert coordinator.missing_controls_named == 0


async def test_control_below_a_part_the_gateway_no_longer_offers_is_named(
    hass: HomeAssistant, clock: Clock, freezer: FrozenDateTimeFactory
) -> None:
    _cloud, coordinator, control = await _start_without_offered_outdoor(
        hass, missing="/system/sensors/temperatures"
    )
    _step(clock, freezer, 3600)
    await coordinator.async_refresh()
    issues = _issues(hass)
    assert len(issues) == 1
    assert control.entity_id in (issues[0].translation_placeholders or {})["entities"]


async def test_setting_without_an_answer_is_not_named(
    hass: HomeAssistant, clock: Clock, freezer: FrozenDateTimeFactory
) -> None:
    # No answer in time says nothing about whether the gateway offers it.
    _cloud, coordinator, _control = await _start_without_offered_outdoor(
        hass, answer=503
    )
    for _ in range(3):
        _step(clock, freezer, 3600)
        await coordinator.async_refresh()
    assert _issues(hass) == []


async def test_control_still_provided_is_not_named(
    hass: HomeAssistant, clock: Clock, freezer: FrozenDateTimeFactory
) -> None:
    entry = MockConfigEntry(domain=DOMAIN, version=3)
    entry.add_to_hass(hass)
    modulation_key = MODULATION.strip("/").replace("/", ":")
    orphan = _register(
        hass, entry, "number", f"{OUTDOOR_KEY}:control", name="Outdoor setting"
    )
    provided = _register(
        hass, entry, "number", f"{modulation_key}:control", name="Modulation"
    )
    # Left by Home Assistant for an entry no entity claimed; the other control
    # comes from elsewhere and shows a state of its own.
    hass.states.async_set(orphan.entity_id, "unavailable", {"restored": True})
    hass.states.async_set(provided.entity_id, "40")
    cloud = Cloud(tree())
    cloud.down[OUTDOOR] = 404
    cloud.down[MODULATION] = 404
    coordinator = _coordinator(hass, cloud, _inventory(hass), entry)
    await coordinator.async_refresh()
    _step(clock, freezer, 3600)
    await coordinator.async_refresh()
    issues = _issues(hass)
    assert len(issues) == 1
    entities = (issues[0].translation_placeholders or {})["entities"]
    assert orphan.entity_id in entities
    assert provided.entity_id not in entities
