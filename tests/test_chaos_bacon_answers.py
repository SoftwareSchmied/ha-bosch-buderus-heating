"""Chaos: any message of the Bacon broker and any answer of its HTTP services.

Random topics, cut-off or wrong JSON, wrong types and huge values reach a
set-up entry only as a refused message: the entities keep a state, the log
shows no traceback, and no incoming message ever sends a change. The device
list, the energy history and the energy totals answer a read with a result
or a Bacon error.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, date, datetime
from pathlib import Path
from unittest.mock import patch

import aiohttp
import pytest
from aiohttp import web
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from custom_components.bosch_buderus_heating.bacon import history, rac_energy
from custom_components.bosch_buderus_heating.bacon.client import BaconClient
from custom_components.bosch_buderus_heating.bacon.models import (
    BaconError,
    object_payload,
    topic,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from tests.helpers.chaos_external import (
    JSON,
    SECRET,
    Answer,
    answer_server,
    answers,
    captured_logs,
    json_text,
    mutated,
    nested,
    tracebacks,
)
from tests.test_bacon_contracts import provider
from tests.test_bacon_dhw import responding
from tests.test_bacon_ha import entry
from tests.test_bacon_history import (
    RAC,
    body,
    device_account,
    importer,
    rac_item,
    run,
)
from tests.test_bacon_session import emit, environment
from tests.test_pointt_transport_and_client import serve

pytestmark = pytest.mark.chaos

ROOT = "custom_components.bosch_buderus_heating"
FIXTURES = Path(__file__).parent / "fixtures" / "contracts"
PROFILES = {
    path.stem: json.loads(path.read_text(encoding="utf-8"))
    for path in sorted(FIXTURES.glob("bacon-*/*.json"))
}
CHANNELS = {
    "topics/info": "info",
    "topics/meta": "metadata",
    "topics/sensor": "sensor",
    "shadows/state/get/accepted": "shadow",
    "shadows/state/update/accepted": "shadow",
}
SUFFIXES = st.sampled_from(
    [
        *CHANNELS,
        "shadows/state/get/rejected",
        "shadows/state/update/rejected",
        "shadows/state/update",
        "topics/other",
        "",
    ]
) | st.text(max_size=12)


@st.composite
def messages(draw: st.DrawFn, profile: dict) -> tuple[str, str, bytes, bool]:
    """One message: (serial, suffix, payload, retained) for a profile."""
    suffix = draw(SUFFIXES)
    key = CHANNELS.get(suffix)
    document = draw(mutated(profile[key]) | JSON) if key in profile else draw(JSON)
    payload = draw(
        st.just(json_text(document))
        | st.binary(max_size=64)
        | st.sampled_from(
            [
                nested(40),
                nested(200_000, closed=False),
                b'{"timestamp": 1' + b"0" * 400 + b"}",
            ]
        )
    )
    serial = draw(st.sampled_from(["serial-A", "serial-A", "serial-B", "../x"]))
    return serial, suffix, payload, draw(st.booleans())


def _ingest(account, serial: str, suffix: str, payload: bytes, retained: bool) -> None:
    """Deliver a message as the receiving loop does: a refused one is counted."""
    try:
        name = topic("account-A", serial, suffix)
    except BaconError:
        name = f"users/account-A/devices/{serial}/{suffix}"
    try:
        account.ingest(name, payload, "account-A", retained=retained)
    except BaconError:
        account.invalid_messages += 1


@pytest.mark.usefixtures("enable_custom_integrations", "legacy_platform_runtime")
@settings(
    # Each example sets up the entry and unloads it again; between examples
    # Home Assistant holds only the unloaded entry and its registry entries.
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(data=st.data())
async def test_any_broker_message_leaves_states_and_never_writes(hass, data) -> None:
    name = data.draw(st.sampled_from(sorted(PROFILES)), label="profile")
    profile = PROFILES[name]
    batch = data.draw(st.lists(messages(profile), min_size=1, max_size=8))
    account = environment()
    for suffix, key in CHANNELS.items():
        if key in profile and suffix != "shadows/state/update/accepted":
            emit(account, suffix, profile[key])
    writes = responding(account, profile)
    # One entry for all examples: set up and unloaded again in each.
    config = next(iter(hass.config_entries.async_entries(DOMAIN)), None) or entry(hass)

    async def wait() -> None:
        await asyncio.Event().wait()

    with (
        captured_logs() as records,
        patch(ROOT + ".BaconAccount", return_value=account),
        patch.object(account, "run", side_effect=wait),
    ):
        assert await hass.config_entries.async_setup(config.entry_id)
        await hass.async_block_till_done()
        own = {
            state.entity_id
            for state in hass.states.async_all()
            if state.attributes.get("friendly_name") is not None
        }
        for message in batch:
            _ingest(account, *message)
            await hass.async_block_till_done()
        states = {entity_id: hass.states.get(entity_id) for entity_id in own}
        diagnostics = json.dumps(account.diagnostics(), default=str)
        assert await hass.config_entries.async_unload(config.entry_id)
        await hass.async_block_till_done()
    assert writes == []
    assert all(state is not None for state in states.values())
    assert SECRET not in diagnostics
    assert tracebacks(records) == []
    assert not [r for r in records if SECRET in r.getMessage()]


@pytest.mark.parametrize(
    "number", [b"1e400", b"NaN", b"1" + b"0" * 400, b"-1" + b"0" * 400, b"9" * 5000]
)
def test_a_message_with_a_number_beyond_a_float_is_refused(number: bytes) -> None:
    """A number too large for a float counts like a non-finite one."""
    with pytest.raises(BaconError, match="invalid_payload"):
        object_payload(b'{"items": [{"timestamp": 1, "value": ' + number + b"}]}")
    assert object_payload(b'{"value": 1' + b"0" * 300 + b"}")["value"] == 10**300


# --- HTTP services -------------------------------------------------------------

READS = {
    "devices": lambda client: client.get_devices(),
    "records": lambda client: client.get_devices(),
    "history": lambda client: history.fetch_page(client, "serial-A", RAC.daily, {}),
    "totals": lambda client: rac_energy.fetch_totals(client, "serial-A"),
}


def _client(http: aiohttp.ClientSession, url: str, call: str) -> BaconClient:
    """A client of the local server; "records" asks the record list first."""
    return BaconClient(
        http,
        provider(),
        url=url + "/devices",
        v2_url=url + "/v2/devices" if call == "records" else None,
    )


@pytest.mark.usefixtures("socket_enabled")
@given(call=st.sampled_from(sorted(READS)), answer=answers())
@example(call="devices", answer=Answer(body=nested(131_000, closed=False)))
@example(call="records", answer=Answer(body=nested(131_000, closed=False)))
@example(call="history", answer=Answer(body=nested(131_000, closed=False)))
@example(call="totals", answer=Answer(body=nested(131_000, closed=False)))
async def test_any_answer_of_a_bacon_service_is_a_result_or_a_bacon_error(
    call: str, answer: Answer
) -> None:
    with captured_logs() as records:
        async with answer_server() as server, aiohttp.ClientSession() as http:
            server.answer = answer
            client = _client(http, server.url, call)
            try:
                await READS[call](client)
            except BaconError as err:
                assert SECRET not in f"{err} {err!r}"
    assert all(method in ("GET", "POST") for method, _path in server.requests)
    assert all(
        method == "GET" or path == "/graphql" for method, path in server.requests
    )
    assert not [r for r in records if SECRET in r.getMessage()]


@pytest.mark.usefixtures("socket_enabled")
@pytest.mark.parametrize("call", sorted(READS))
async def test_an_open_deep_nesting_is_an_invalid_bacon_answer(call: str) -> None:
    """Python's reader runs out of stack on it; that is no answer either."""
    async with answer_server() as server, aiohttp.ClientSession() as http:
        server.answer = Answer(body=nested(131_000, closed=False))
        client = _client(http, server.url, call)
        with pytest.raises(BaconError, match="invalid"):
            await READS[call](client)


@pytest.mark.usefixtures("socket_enabled")
async def test_a_history_day_beyond_the_float_range_is_left_out(hass, freezer) -> None:
    """One unusable day of the energy history leaves the other days."""
    freezer.move_to(datetime(2026, 11, 26, 7, 0, tzinfo=UTC))
    added: list = []
    good = rac_item(date(2026, 11, 24), heat=1.0, cool=0, dry=0, fan=0)
    broken = {**good, "timestamp": 10**400}
    huge = rac_item(date(2026, 11, 25), heat=10**400, cool=0, dry=0, fan=0)

    async def graphql(request):
        payload = await request.json()
        alias = (
            "monthlyExtendedConsumptions"
            if "Monthly" in payload["operationName"]
            else "dailyExtendedConsumptions"
        )
        return web.Response(
            body=json_text(body([good, broken, huge], None, alias)),
            content_type="application/json",
        )

    account = device_account("cl_7000i")
    with patch(
        "homeassistant.components.recorder.statistics.async_add_external_statistics",
        side_effect=lambda hass, meta, rows: added.append((meta, rows)),
    ):
        async with (
            serve([("POST", "/graphql", graphql)]) as url,
            aiohttp.ClientSession() as http,
        ):
            imported = await importer(hass, http, url, account, recent=True)
            await run(imported)
            imported.stop()
    assert imported.stopped is None
    assert [meta["statistic_id"].rsplit("_", 3)[-3:] for meta, _ in added] == [
        ["rac", "electricity", "heating"]
    ]
    assert len(added[0][1]) == 1
