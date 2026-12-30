"""ON-2 no. 28 (AENDERUNGEN 0f, RECORDINGS_NEW of the table of OA-ON): the
recordings sensors the Open Web API makes once the local access goes are no
duplicates of older sensors under another unique ID. Every source of a plant
(local access, app, Open Web API) makes them through the one recordings
manager of its gateway with the unique ID ``<gateway>:recordings:<key>``
(recordings/sensor.py), so a sensor the local access made before keeps its
entry and its entity ID; the local test plant answers no recordings series,
so in the test they are new (no E16 hand-over is needed)."""

from __future__ import annotations

import re

import pytest
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating.const import DOMAIN
from tests.helpers.mode_harness import mode_harness

pytestmark = pytest.mark.usefixtures("socket_enabled")

# OA-T-08 (AL -> O) and OA-T-12 (OL -> O) with the source of the Open Web API
# switched on (the rows RECORDINGS_NEW names).
WAYS = {
    "AL-O": ("AL", ("cloud_change_to_open_web_api", "remove_local")),
    "OL-O": ("OL", ("remove_local",)),
}
RECORDING = re.compile(r"^(?P<gateway>[^:]+):recordings:(?P<key>[^:]+(:[^:]+)*)$")


def _entries(hass) -> dict[str, er.RegistryEntry]:
    registry = er.async_get(hass)
    return {
        entry.unique_id: entry
        for entry in registry.entities.values()
        if entry.platform == DOMAIN
    }


@pytest.mark.parametrize("way", list(WAYS))
async def test_oa_on_2_s16_the_recordings_of_the_open_web_api_are_no_duplicates(
    hass, enable_custom_integrations, hass_storage, tmp_path, way
) -> None:
    """OA-ON-2-S16 (no. 28): the recordings sensors that are new after the
    local access went carry the unique ID of their gateway and series, the
    gateway of the entities the plant had before, and none of them repeats
    an older sensor of the plant (the same name on the same device, or its
    entity ID with a number added)."""
    start, steps = WAYS[way]
    async with mode_harness(
        hass, start, hass_storage=hass_storage, tmp_path=tmp_path, source_on=True
    ) as harness:
        await harness.advance(300, step=60)
        before = _entries(hass)
        evidence = await harness.change(steps, restart=False)
        assert evidence.mode == "O"
        after = _entries(hass)
    new = {uid: entry for uid, entry in after.items() if uid not in before}
    recordings = {uid: entry for uid, entry in new.items() if ":recordings:" in uid}
    assert recordings, sorted(new)
    gateways = {uid.split(":", 1)[0] for uid in before}
    wrong = sorted(
        uid
        for uid in recordings
        if (match := RECORDING.match(uid)) is None or match["gateway"] not in gateways
    )
    assert not wrong, (wrong, sorted(gateways))
    older_names = {
        (entry.device_id, entry.original_name)
        for entry in before.values()
        if entry.original_name
    }
    older_ids = {entry.entity_id for entry in before.values()}
    repeated = sorted(
        entry.entity_id
        for entry in recordings.values()
        if (entry.device_id, entry.original_name) in older_names
        or re.sub(r"_\d+$", "", entry.entity_id) in older_ids
    )
    assert not repeated, repeated
