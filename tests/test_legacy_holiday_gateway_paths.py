"""A KM200-like iCom gateway: new holidays and deleting without a delete resource.

Synthetic data only. The simulated gateway follows what was reported for a
KM200 with iCom in pull request #149: a slot without dates answers a circuit
list with HTTP 204 but keeps no circuit; once its dates are set it fills in
circuits by itself; its slots have no readable delete resource (HTTP 403
during discovery); setting the dates of a slot to the empty value of a free
slot clears the holiday and its circuits. Every request is recorded, so a
request sent twice shows.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.components.calendar.const import CalendarEntityFeature
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store

from custom_components.bosch_buderus_heating import coordinator as coordinator_module
from custom_components.bosch_buderus_heating import holiday_writes
from custom_components.bosch_buderus_heating.calendar import BoschBuderusHolidayCalendar
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.coordinator import (
    BoschBuderusDataUpdateCoordinator,
    Freshness,
)
from custom_components.bosch_buderus_heating.diagnostics import _gateway_diagnostics
from custom_components.bosch_buderus_heating.holiday_writes import (
    holiday_resources_from_snapshots,
)
from custom_components.bosch_buderus_heating.holidays import (
    icom_write_values,
    parse_holiday_state,
    parse_holiday_write_configuration,
)
from custom_components.bosch_buderus_heating.legacy_holiday_writes import (
    IcomHolidayWriteService,
)
from custom_components.bosch_buderus_heating.pointt import (
    AuthenticationError,
    Gateway,
    RateLimited,
    RequestTimeout,
    Resource,
    ResourceError,
    ResourceForbidden,
    ResourceNotFound,
    ServiceUnavailable,
    WriteNotConfirmed,
    WriteRefused,
    WriteValidationError,
)
from custom_components.bosch_buderus_heating.pointt.models import BatchItemResult
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.runtime import BoschBuderusRuntimeData
from tests.ha_test_helpers import MockConfigEntry
from tests.helpers.options_menu import outcome
from tests.test_config_flow import (
    _holiday_form_input,
    _reconfigure_entry,
    _start_holiday_options,
)

ROOT = "/system/holidayModes"
MARKER = "2009-01-01/2009-01-01"
EMPTY = ("2009-01-01/2009-01-01", "2016-01-01/2016-01-01", "2017-01-01/2017-01-01")
ALLOWED = ["hc1", "hc2", "dhw1"]
# The circuits the simulated gateway sets by itself once a slot has dates.
AUTOMATIC = ["hc1", "dhw1"]
DATES = "2030-11-01/2030-11-03"


def _slot(number: int) -> str:
    return f"{ROOT}/hm{number}"


class Km200:
    """The holiday slots of a simulated KM200 behind the cloud.

    ``delete``: "refused" (no delete resource; a PUT is refused with HTTP
    403), "accepted" (no delete resource, yet a PUT deletes) or "present" (a
    writable delete resource, as on other gateways).
    """

    def __init__(
        self,
        *,
        holidays: dict[int, tuple[str, list[str]]] | None = None,
        slots: int = 5,
        delete: str = "refused",
        marker: str = MARKER,
    ) -> None:
        self.delete = delete
        self.marker = marker
        self.dates = dict.fromkeys(range(1, slots + 1), marker)
        self.circuits: dict[int, list[str]] = {n: [] for n in self.dates}
        self.modes = {n: {"hcMode": "ECO", "dhwMode": "OFF"} for n in self.dates}
        for number, (dates, circuits) in (holidays or {}).items():
            self.dates[number] = dates
            self.circuits[number] = list(circuits)
        self.allowed = list(ALLOWED)
        # The answer of a slot's delete resource while it is missing.
        self.delete_status = 403
        # Answers given instead of the gateway's own.
        self.override: dict[str, object] = {}
        self.sent: list[tuple[str, object]] = []
        self.reads: list[str] = []
        # Which slots keep a circuit list sent to them (the KM200: only a
        # slot with dates).
        self.keeps_circuits = lambda number: self.dates[number] not in EMPTY
        self.fills_circuits = True
        # path -> HTTP status of a refused PUT, or an exception to raise.
        self.refuse: dict[str, int | Exception] = {}
        # PUTs answered without any effect.
        self.ignored: set[str] = set()
        # Called before every read: lets the app change a slot meanwhile.
        self.before_read = lambda path: None

    # -- resources ---------------------------------------------------------

    def resource(self, path: str):
        if path == "/system":
            return parse_resource(
                {"id": path, "type": "refEnum", "references": [{"id": ROOT}]}
            )
        if path == ROOT:
            return parse_resource(
                {
                    "id": path,
                    "type": "refEnum",
                    "references": [{"id": _slot(n)} for n in self.dates],
                }
            )
        slot, _, field = path.rpartition("/")
        number = int(slot.rsplit("hm", 1)[-1]) if slot.startswith(ROOT + "/hm") else 0
        if path.startswith(ROOT + "/hm") and "/" not in path[len(ROOT) + 1 :]:
            return parse_resource(
                {
                    "id": path,
                    "type": "refEnum",
                    "references": [
                        {"id": f"{path}/{leaf}"}
                        for leaf in (
                            "startStop",
                            "assignedTo",
                            "hcMode",
                            "dhwMode",
                            "delete",
                        )
                    ],
                }
            )
        if number not in self.dates:
            return 404
        if field == "startStop":
            return parse_resource(
                {
                    "id": path,
                    "type": "stringValue",
                    "value": self.dates[number],
                    "writeable": True,
                }
            )
        if field == "assignedTo":
            return parse_resource(
                {
                    "id": path,
                    "type": "arrayData",
                    "values": list(self.circuits[number]),
                    "allowedValues": list(self.allowed),
                    "writeable": True,
                }
            )
        if field in ("hcMode", "dhwMode"):
            return parse_resource(
                {
                    "id": path,
                    "type": "stringValue",
                    "value": self.modes[number][field],
                    "writeable": True,
                    "allowedValues": ["OFF", "ECO", "AUTO_SAT"]
                    if field == "hcMode"
                    else ["OFF", "LOW"],
                }
            )
        if field == "delete":
            if self.delete != "present":
                return self.delete_status
            return parse_resource(
                {
                    "id": path,
                    "type": "stringValue",
                    "value": "FALSE",
                    "writeable": True,
                    "allowedValues": ["TRUE", "FALSE"],
                }
            )
        return 404

    # -- the cloud ----------------------------------------------------------

    def wire(self, client: AsyncMock) -> None:
        client.get_resources_bulk.side_effect = self.bulk
        client.get_resource.side_effect = self.get
        client.put_resource_value.side_effect = self.put
        client.put_icom_holiday_assignments.side_effect = self.assign

    def bulk(self, gateway, chunk, **_kwargs):
        results = []
        for path in chunk:
            item = self.resource(path)
            if isinstance(item, int):
                results.append(
                    BatchItemResult(
                        gateway, path, item, error=ResourceError(path, item)
                    )
                )
            else:
                results.append(BatchItemResult(gateway, path, 200, item))
        return tuple(results)

    async def get(self, gateway, path, **_kwargs):
        self.before_read(path)
        self.reads.append(path)
        item = self.override.get(path) or self.resource(path)
        if item == 403:
            raise ResourceForbidden(path, 403)
        if isinstance(item, int):
            raise ResourceNotFound(path, item)
        return item

    def _refused(self, path: str) -> None:
        failure = self.refuse.get(path)
        if isinstance(failure, Exception):
            raise failure
        if failure is not None:
            raise ResourceError(path, failure)

    async def put(self, gateway, path, value):
        self.sent.append((path, value))
        slot, _, field = path.rpartition("/")
        number = int(slot.rsplit("hm", 1)[-1])
        if field == "delete" and self.delete == "refused":
            raise ResourceForbidden(path, 403)
        self._refused(path)
        if path in self.ignored:
            return
        if field == "delete":
            self.dates[number] = self.marker
            self.circuits[number] = []
        elif field == "startStop":
            if value in EMPTY:
                self.circuits[number] = []
            elif self.fills_circuits and not self.circuits[number]:
                self.circuits[number] = list(AUTOMATIC)
            self.dates[number] = value
        else:
            self.modes[number][field] = value

    async def assign(self, gateway, slot, values):
        path = f"{_slot(slot)}/assignedTo"
        self.sent.append((path, list(values)))
        self._refused(path)
        if path in self.ignored or not self.keeps_circuits(slot):
            return  # answered with HTTP 204, nothing kept
        self.circuits[slot] = list(values)

    def sent_fields(self) -> list[str]:
        return [path.rsplit("/", 1)[-1] for path, _value in self.sent]


def _coordinator(hass, gateway: Km200, *, device_type="icom", entry=None):
    if entry is None:
        entry = MockConfigEntry(
            domain=DOMAIN, data={"brand": "buderus", "gateway_ids": ["gateway"]}
        )
        entry.add_to_hass(hass)
    client = AsyncMock()
    gateway.wire(client)
    coordinator = BoschBuderusDataUpdateCoordinator(
        hass, client, Gateway("gateway", device_type=device_type), entry
    )
    coordinator.update_interval = None
    coordinator._icom_holiday_write_service = IcomHolidayWriteService(
        client, sleep=AsyncMock(), read_back_delays=(1.0, 2.0, 3.0, 4.0)
    )
    entry.runtime_data = BoschBuderusRuntimeData(
        client, AsyncMock(), (coordinator.gateway,), (coordinator,)
    )
    return coordinator


async def _discovered(hass, gateway: Km200, **kwargs):
    coordinator = _coordinator(hass, gateway, **kwargs)
    coordinator.data = await coordinator._async_discover_data()
    coordinator.last_update_success = True
    gateway.sent.clear()
    gateway.reads.clear()
    return coordinator


def _resources(coordinator):
    return holiday_resources_from_snapshots(coordinator.data or {})


def _new_values(coordinator, *, circuits=("hc1", "hc2"), dates=DATES):
    resources = _resources(coordinator)
    configuration = parse_holiday_write_configuration(
        resources, today=coordinator.holiday_today()
    )
    assert configuration is not None
    start, end = dates.split("/")
    return replace(
        icom_write_values(resources, configuration.source_path),
        start_date=start,
        end_date=end,
        assigned_to=tuple(circuits),
        heating_mode="AUTO_SAT",
        dhw_mode="OFF",
    )


def _stored(coordinator, number: int):
    return icom_write_values(_resources(coordinator), _slot(number))


async def _delete(coordinator, number: int):
    await coordinator.async_delete_holiday(
        number, expected=_stored(coordinator, number)
    )


# -- a new holiday: the circuits after the dates --------------------------------


async def test_a_new_holiday_gets_its_circuits_once_the_gateway_has_its_dates(
    hass, enable_custom_integrations
):
    gateway = Km200()
    coordinator = await _discovered(hass, gateway)
    values = _new_values(coordinator)
    await coordinator.async_create_holiday(values)
    # Modes first; the circuits sent before the dates are not kept, so the
    # dates follow and then the circuits once more, each request once.
    assert gateway.sent == [
        (f"{_slot(1)}/hcMode", "AUTO_SAT"),
        (f"{_slot(1)}/assignedTo", ["hc1", "hc2"]),
        (f"{_slot(1)}/startStop", DATES),
        (f"{_slot(1)}/assignedTo", ["hc1", "hc2"]),
    ]
    assert gateway.dates[1] == DATES and gateway.circuits[1] == ["hc1", "hc2"]
    assert _stored(coordinator, 1) == values


async def test_circuits_the_gateway_sets_as_wished_are_not_sent_again(
    hass, enable_custom_integrations
):
    gateway = Km200()
    coordinator = await _discovered(hass, gateway)
    await coordinator.async_create_holiday(_new_values(coordinator, circuits=AUTOMATIC))
    assert gateway.sent_fields() == ["hcMode", "assignedTo", "startStop"]
    assert gateway.circuits[1] == AUTOMATIC


async def test_the_next_new_holiday_sets_the_dates_before_the_circuits(
    hass, enable_custom_integrations
):
    gateway = Km200()
    coordinator = await _discovered(hass, gateway)
    await coordinator.async_create_holiday(_new_values(coordinator))
    gateway.sent.clear()
    await coordinator.async_create_holiday(
        _new_values(coordinator, dates="2030-12-01/2030-12-03")
    )
    # The gateway showed it keeps circuits only with dates: this time no
    # circuit list goes out before the dates.
    assert gateway.sent == [
        (f"{_slot(2)}/hcMode", "AUTO_SAT"),
        (f"{_slot(2)}/startStop", "2030-12-01/2030-12-03"),
        (f"{_slot(2)}/assignedTo", ["hc1", "hc2"]),
    ]
    assert gateway.circuits[2] == ["hc1", "hc2"]


async def test_a_gateway_that_keeps_the_circuits_keeps_the_order(
    hass, enable_custom_integrations
):
    gateway = Km200()
    gateway.keeps_circuits = lambda _number: True
    coordinator = await _discovered(hass, gateway)
    await coordinator.async_create_holiday(_new_values(coordinator))
    await coordinator.async_create_holiday(
        _new_values(coordinator, dates="2030-12-01/2030-12-03")
    )
    assert gateway.sent_fields() == [
        "hcMode",
        "assignedTo",
        "startStop",
        "hcMode",
        "assignedTo",
        "startStop",
    ]


async def test_an_ended_slot_whose_circuits_were_emptied_is_reused_the_same_way(
    hass, enable_custom_integrations
):
    """P08.1: a slot whose holiday has ended is free again; circuits the
    gateway sets by itself with the new dates are no conflict there either."""
    gateway = Km200(
        holidays={n: ("2030-11-10/2030-11-12", ["hc2"]) for n in range(2, 6)}
        | {1: ("2025-01-01/2025-01-03", [])}
    )
    # The ended slot keeps no circuits either until it has its new dates.
    gateway.keeps_circuits = lambda number: gateway.dates[number] == DATES
    coordinator = await _discovered(hass, gateway)
    await coordinator.async_create_holiday(_new_values(coordinator))
    assert gateway.sent_fields() == ["hcMode", "assignedTo", "startStop", "assignedTo"]
    assert gateway.dates[1] == DATES and gateway.circuits[1] == ["hc1", "hc2"]


async def test_an_ended_slot_that_keeps_its_old_circuits_gets_no_dates(
    hass, enable_custom_integrations
):
    """Only circuits read back empty lead to the dates first: a slot that
    still shows its old circuits ends unconfirmed, without its dates."""
    gateway = Km200(
        holidays={n: ("2030-11-10/2030-11-12", ["hc2"]) for n in range(2, 6)}
        | {1: ("2025-01-01/2025-01-03", ["hc2"])}
    )
    gateway.keeps_circuits = lambda _number: False
    coordinator = await _discovered(hass, gateway)
    with pytest.raises(WriteNotConfirmed):
        await coordinator.async_create_holiday(_new_values(coordinator))
    assert gateway.sent_fields() == ["hcMode", "assignedTo"]
    assert gateway.dates[1] == "2025-01-01/2025-01-03"


@pytest.mark.parametrize(
    "failure",
    [RequestTimeout("no answer"), ServiceUnavailable(503)],
    ids=["timeout", "server_error"],
)
async def test_circuits_without_a_clear_answer_never_lead_to_the_dates(
    hass, enable_custom_integrations, failure
):
    gateway = Km200()
    gateway.refuse[f"{_slot(1)}/assignedTo"] = failure
    coordinator = await _discovered(hass, gateway)
    with pytest.raises(WriteNotConfirmed):
        await coordinator.async_create_holiday(_new_values(coordinator))
    assert gateway.sent_fields() == ["hcMode", "assignedTo"]
    assert gateway.dates[1] == MARKER


async def test_other_circuits_read_back_never_lead_to_the_dates(
    hass, enable_custom_integrations
):
    gateway = Km200()
    original = gateway.assign

    async def assign(gw, slot, values):
        await original(gw, slot, values)
        gateway.circuits[slot] = ["dhw1"]  # kept, but not the ones sent

    gateway.assign = assign
    coordinator = await _discovered(hass, gateway)
    coordinator.client.put_icom_holiday_assignments.side_effect = assign
    with pytest.raises(WriteNotConfirmed):
        await coordinator.async_create_holiday(_new_values(coordinator))
    assert gateway.sent_fields() == ["hcMode", "assignedTo"]


async def test_an_app_change_while_the_circuits_are_read_back_stops(
    hass, enable_custom_integrations
):
    gateway = Km200()
    coordinator = await _discovered(hass, gateway)
    values = _new_values(coordinator)

    def app(path):
        if ("assignedTo" in gateway.sent_fields()) and path.endswith("/dhwMode"):
            gateway.modes[1]["dhwMode"] = "LOW"

    gateway.before_read = app
    with pytest.raises(WriteNotConfirmed):
        await coordinator.async_create_holiday(values)
    assert gateway.sent_fields() == ["hcMode", "assignedTo"]
    # The stop leaves nothing behind: the next new holiday goes its way.
    gateway.before_read = lambda path: None
    gateway.sent.clear()
    coordinator.data = await coordinator._async_discover_data()
    await coordinator.async_create_holiday(_new_values(coordinator))
    assert gateway.sent_fields() == ["dhwMode", "assignedTo", "startStop", "assignedTo"]


async def test_changing_a_holiday_never_sets_its_dates_before_its_circuits(
    hass, enable_custom_integrations
):
    gateway = Km200(holidays={1: ("2030-11-10/2030-11-12", ["hc2"])})
    gateway.keeps_circuits = lambda _number: False
    coordinator = await _discovered(hass, gateway)
    stored = _stored(coordinator, 1)
    with pytest.raises(WriteNotConfirmed):
        await coordinator.async_update_holiday(
            1,
            replace(stored, assigned_to=("hc1",), start_date="2030-11-11"),
            expected=stored,
        )
    assert gateway.sent_fields() == ["assignedTo"]


async def test_changing_an_ended_holiday_never_sets_its_dates_first(
    hass, enable_custom_integrations
):
    """An ended holiday's slot counts as free for a new one (P08.1); a change
    of that holiday itself still never gets its dates before its circuits."""
    gateway = Km200(holidays={1: ("2025-01-01/2025-01-03", [])})
    gateway.keeps_circuits = lambda _number: False
    coordinator = await _discovered(hass, gateway)
    stored = _stored(coordinator, 1)
    with pytest.raises(WriteNotConfirmed):
        await coordinator.async_update_holiday(
            1, replace(stored, assigned_to=("hc1",)), expected=stored
        )
    assert gateway.sent_fields() == ["assignedTo"]
    assert gateway.dates[1] == "2025-01-01/2025-01-03"


@pytest.mark.parametrize(
    "automatic",
    [["hc1", "vent1"], ["hc1", "hc1"]],
    ids=["unknown_circuit", "twice"],
)
async def test_odd_circuits_set_with_the_dates_are_a_conflict(
    hass, enable_custom_integrations, automatic
):
    gateway = Km200()
    coordinator = await _discovered(hass, gateway)
    original = gateway.put

    async def put(gw, path, value):
        await original(gw, path, value)
        if path.endswith("/startStop"):
            gateway.circuits[1] = list(automatic)

    coordinator.client.put_resource_value.side_effect = put
    with pytest.raises(WriteNotConfirmed) as caught:
        await coordinator.async_create_holiday(_new_values(coordinator))
    assert gateway.sent_fields() == ["hcMode", "assignedTo", "startStop"]
    # The dates are there: the holiday exists, its circuits are open.
    assert isinstance(caught.value, holiday_writes.HolidayCircuitsNotConfirmed)
    assert coordinator.icom_holiday_write_diagnostics()["circuits_not_confirmed"] == 1


async def test_another_field_changed_with_the_dates_is_a_conflict(
    hass, enable_custom_integrations
):
    gateway = Km200()
    coordinator = await _discovered(hass, gateway)
    original = gateway.put

    async def put(gw, path, value):
        await original(gw, path, value)
        if path.endswith("/startStop"):
            gateway.modes[1]["dhwMode"] = "LOW"

    coordinator.client.put_resource_value.side_effect = put
    with pytest.raises(holiday_writes.HolidayCircuitsNotConfirmed):
        await coordinator.async_create_holiday(_new_values(coordinator))
    assert gateway.sent_fields() == ["hcMode", "assignedTo", "startStop"]


# -- stopped between the dates and the circuits ---------------------------------


@pytest.mark.parametrize(
    "failure",
    [
        400,
        RateLimited(60),
        AuthenticationError("signed out"),
        "ignored",
        RequestTimeout("no answer"),
    ],
    ids=["refused", "rate_limited", "signed_out", "not_kept", "timeout"],
)
async def test_circuits_not_confirmed_after_the_dates_leave_the_holiday_to_check(
    hass, enable_custom_integrations, failure
):
    gateway = Km200()
    coordinator = await _discovered(hass, gateway)
    values = _new_values(coordinator)
    original = gateway.assign
    calls = 0

    async def assign(gw, slot, circuits):
        nonlocal calls
        calls += 1
        if calls == 2:
            gateway.sent.append((f"{_slot(slot)}/assignedTo", list(circuits)))
            if failure == "ignored" or isinstance(failure, RequestTimeout):
                if isinstance(failure, RequestTimeout):
                    raise failure
                return
            if isinstance(failure, Exception):
                raise failure
            raise ResourceError(f"{_slot(slot)}/assignedTo", failure)
        await original(gw, slot, circuits)

    coordinator.client.put_icom_holiday_assignments.side_effect = assign
    with (
        patch.object(coordinator, "_request_reauthentication") as reauth,
        pytest.raises(holiday_writes.HolidayCircuitsNotConfirmed),
    ):
        await coordinator.async_create_holiday(values)
    assert reauth.call_count == int(isinstance(failure, AuthenticationError))
    # Nothing is rolled back or sent again: the holiday stays with the
    # circuits the gateway chose.
    assert gateway.sent_fields() == ["hcMode", "assignedTo", "startStop", "assignedTo"]
    assert gateway.dates[1] == DATES and gateway.circuits[1] == AUTOMATIC
    assert coordinator.icom_holiday_write_diagnostics()["circuits_not_confirmed"] == 1
    periods = parse_holiday_state(_resources(coordinator)).periods
    assert [period.source_path for period in periods] == [_slot(1)]
    if isinstance(failure, RateLimited):
        with pytest.raises(RateLimited):
            await coordinator.async_create_holiday(
                _new_values(coordinator, dates="2030-12-01/2030-12-03")
            )
        assert len(gateway.sent) == 4


async def test_the_dialog_asks_to_check_the_circuits(hass, enable_custom_integrations):
    gateway = Km200()
    coordinator = await _discovered(hass, gateway)
    gateway.refuse[f"{_slot(1)}/assignedTo"] = 400
    original = gateway.assign
    first = True

    async def assign(gw, slot, circuits):
        nonlocal first
        if first:
            first = False
            gateway.sent.append((f"{_slot(slot)}/assignedTo", list(circuits)))
            return
        await original(gw, slot, circuits)

    coordinator.client.put_icom_holiday_assignments.side_effect = assign
    entry = _dialog_entry(hass, coordinator)
    result = await _open(hass, entry, creating=True)
    draft = _holiday_form_input(result)
    draft.update(
        holiday_start="2030-11-01",
        holiday_end="2030-11-03",
        holiday_assigned_to=["hc1", "hc2"],
    )
    result = await hass.config_entries.options.async_configure(result["flow_id"], draft)
    assert await outcome(hass, result) == "holiday_circuits_unconfirmed"
    assert gateway.dates[1] == DATES


async def test_the_calendar_asks_to_check_the_circuits(
    hass, enable_custom_integrations
):
    gateway = Km200()
    coordinator = await _discovered(hass, gateway)
    gateway.refuse[f"{_slot(1)}/assignedTo"] = 400
    original = gateway.assign
    first = True

    async def assign(gw, slot, circuits):
        nonlocal first
        if first:
            first = False
            gateway.sent.append((f"{_slot(slot)}/assignedTo", list(circuits)))
            return
        await original(gw, slot, circuits)

    coordinator.client.put_icom_holiday_assignments.side_effect = assign
    calendar = BoschBuderusHolidayCalendar(coordinator)
    calendar.hass = hass
    with pytest.raises(HomeAssistantError) as caught:
        await calendar.async_create_event(
            dtstart=date(2030, 11, 1), dtend=date(2030, 11, 4), summary="Away"
        )
    assert caught.value.translation_key == "holiday_circuits_unconfirmed"


# -- deleting without a delete resource -----------------------------------------


async def test_a_slot_without_a_delete_resource_takes_the_delete_command(
    hass, enable_custom_integrations
):
    gateway = Km200(holidays={1: (DATES, ["hc1"])}, delete="accepted")
    coordinator = await _discovered(hass, gateway)
    await _delete(coordinator, 1)
    assert gateway.sent == [(f"{_slot(1)}/delete", "TRUE")]
    assert gateway.dates[1] == MARKER
    assert not parse_holiday_state(_resources(coordinator)).periods


async def test_a_refused_delete_command_clears_the_dates_with_the_empty_value(
    hass, enable_custom_integrations
):
    gateway = Km200(
        holidays={1: (DATES, ["hc1"]), 2: ("2030-12-01/2030-12-03", ["hc2"])},
        marker="2016-01-01/2016-01-01",
    )
    coordinator = await _discovered(hass, gateway)
    await _delete(coordinator, 1)
    assert gateway.sent == [
        (f"{_slot(1)}/delete", "TRUE"),
        (f"{_slot(1)}/startStop", "2016-01-01/2016-01-01"),
    ]
    # The empty value is read fresh from the first free slot of the same
    # gateway; a taken slot is not asked.
    assert f"{_slot(3)}/startStop" in gateway.reads
    assert f"{_slot(2)}/startStop" not in gateway.reads
    assert gateway.circuits[1] == []
    periods = parse_holiday_state(_resources(coordinator)).periods
    assert [period.source_path for period in periods] == [_slot(2)]


async def test_the_next_deletion_does_not_send_the_refused_command_again(
    hass, enable_custom_integrations
):
    gateway = Km200(holidays={1: (DATES, ["hc1"]), 2: ("2030-12-01/2030-12-03", [])})
    coordinator = await _discovered(hass, gateway)
    await _delete(coordinator, 1)
    gateway.sent.clear()
    await _delete(coordinator, 2)
    assert gateway.sent == [(f"{_slot(2)}/startStop", MARKER)]


async def test_a_deletion_is_confirmed_only_with_empty_dates_and_circuits(
    hass, enable_custom_integrations
):
    gateway = Km200(holidays={1: (DATES, ["hc1"])})
    coordinator = await _discovered(hass, gateway)
    original = gateway.put

    async def put(gw, path, value):
        await original(gw, path, value)
        if path.endswith("/startStop"):
            gateway.circuits[1] = ["hc1"]  # the circuits stay

    coordinator.client.put_resource_value.side_effect = put
    with pytest.raises(WriteNotConfirmed):
        await _delete(coordinator, 1)
    assert gateway.sent_fields() == ["delete", "startStop"]


async def test_a_deletion_without_answer_is_not_sent_another_way(
    hass, enable_custom_integrations
):
    gateway = Km200(holidays={1: (DATES, ["hc1"])}, delete="accepted")
    gateway.refuse[f"{_slot(1)}/delete"] = RequestTimeout("no answer")
    coordinator = await _discovered(hass, gateway)
    with pytest.raises(WriteNotConfirmed):
        await _delete(coordinator, 1)
    assert gateway.sent_fields() == ["delete"]


async def test_a_full_calendar_uses_the_empty_value_seen_before(
    hass, enable_custom_integrations, hass_storage
):
    gateway = Km200(holidays={1: (DATES, ["hc1"])}, marker="2017-01-01/2017-01-01")
    coordinator = await _discovered(hass, gateway)
    await coordinator._async_note_icom_holiday_marker(coordinator.data)
    # Every slot is taken meanwhile (in the app).
    for number in range(2, 6):
        gateway.dates[number] = f"2031-0{number}-01/2031-0{number}-02"
    coordinator.data = await coordinator._async_discover_data()
    gateway.sent.clear()
    await _delete(coordinator, 1)
    assert gateway.sent == [
        (f"{_slot(1)}/delete", "TRUE"),
        (f"{_slot(1)}/startStop", "2017-01-01/2017-01-01"),
    ]
    assert gateway.dates[1] == "2017-01-01/2017-01-01"


async def test_the_empty_value_seen_before_also_holds_after_a_restart(
    hass, enable_custom_integrations, hass_storage
):
    gateway = Km200(holidays={1: (DATES, ["hc1"])}, marker="2017-01-01/2017-01-01")
    coordinator = await _discovered(hass, gateway)
    await coordinator._async_note_icom_holiday_marker(coordinator.data)
    entry = coordinator.config_entry
    for number in range(2, 6):
        gateway.dates[number] = f"2031-0{number}-01/2031-0{number}-02"
    restarted = _coordinator(hass, gateway, entry=entry)
    restarted.data = await restarted._async_discover_data()
    gateway.sent.clear()
    with patch(
        "homeassistant.helpers.storage.Store.async_load",
        autospec=True,
        side_effect=Store.async_load,
    ) as load:
        await _delete(restarted, 1)
        gateway.dates[1] = "2031-01-01/2031-01-02"
        restarted.data = await restarted._async_discover_data()
        await _delete(restarted, 1)
    assert load.await_count == 1  # the file is read once
    assert gateway.sent_fields() == ["delete", "startStop", "startStop"]
    assert gateway.dates[1] == "2017-01-01/2017-01-01"
    report = restarted.icom_holiday_write_diagnostics()
    assert report["empty_value_known"] is True


async def test_without_a_known_empty_value_a_full_calendar_explains_instead(
    hass, enable_custom_integrations, hass_storage
):
    gateway = Km200(
        holidays={n: (f"2031-0{n}-01/2031-0{n}-02", ["hc1"]) for n in range(1, 6)}
    )
    coordinator = await _discovered(hass, gateway)
    with pytest.raises(holiday_writes.HolidayDeleteNeedsFreeSlot):
        await _delete(coordinator, 1)
    assert gateway.sent_fields() == ["delete"]
    gateway.sent.clear()
    with pytest.raises(holiday_writes.HolidayDeleteNeedsFreeSlot):
        await _delete(coordinator, 1)
    assert gateway.sent == []
    assert gateway.dates[1] == "2031-01-01/2031-01-02"


async def test_only_a_known_empty_value_is_written(hass, enable_custom_integrations):
    """A free slot that holds dates again by the time it is read is no
    source; nothing else is guessed."""
    gateway = Km200(holidays={n: (DATES, ["hc1"]) for n in range(1, 5)})
    coordinator = await _discovered(hass, gateway)

    def app(path):
        if path == f"{_slot(5)}/startStop":
            gateway.dates[5] = "2031-05-01/2031-05-02"

    gateway.before_read = app
    with pytest.raises(holiday_writes.HolidayDeleteNeedsFreeSlot):
        await _delete(coordinator, 1)
    assert gateway.sent_fields() == ["delete"]
    # The fresh reading of that slot is shown.
    shown = coordinator.data[f"{_slot(5)}/startStop"]
    assert shown.resource.value == "2031-05-01/2031-05-02"


async def test_the_dialog_offers_deleting_and_explains_a_missing_empty_value(
    hass, enable_custom_integrations, hass_storage
):
    gateway = Km200(
        holidays={n: (f"2031-0{n}-01/2031-0{n}-02", ["hc1"]) for n in range(1, 6)}
    )
    coordinator = await _discovered(hass, gateway)
    entry = _dialog_entry(hass, coordinator)
    result = await _open(hass, entry, creating=False)
    draft = _holiday_form_input(result)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**draft, "holiday_delete": True}
    )
    assert result["step_id"] == "delete_holiday"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"confirm_delete": True}
    )
    assert result["errors"] == {"base": "delete_needs_free_slot"}
    assert gateway.sent_fields() == ["delete"]


async def test_the_calendar_deletes_and_explains_a_missing_empty_value(
    hass, enable_custom_integrations, hass_storage
):
    gateway = Km200(
        holidays={n: (f"2031-0{n}-01/2031-0{n}-02", ["hc1"]) for n in range(1, 6)}
    )
    coordinator = await _discovered(hass, gateway)
    calendar = BoschBuderusHolidayCalendar(coordinator)
    calendar.hass = hass
    assert calendar.supported_features & CalendarEntityFeature.DELETE_EVENT
    uid = calendar.event.uid
    with pytest.raises(HomeAssistantError) as caught:
        await calendar.async_delete_event(uid)
    assert caught.value.translation_key == "holiday_delete_needs_free_slot"


async def test_a_gateway_with_a_delete_resource_deletes_as_before(
    hass, enable_custom_integrations, hass_storage
):
    gateway = Km200(holidays={1: (DATES, ["hc1"])}, delete="present")
    gateway.refuse[f"{_slot(1)}/delete"] = 403
    coordinator = await _discovered(hass, gateway)
    with pytest.raises(WriteRefused):
        await _delete(coordinator, 1)
    with pytest.raises(WriteRefused):
        await _delete(coordinator, 1)
    # Refused twice, as the user asked twice; never another way.
    assert gateway.sent_fields() == ["delete", "delete"]
    await coordinator._async_note_icom_holiday_marker(coordinator.data)
    assert not [key for key in hass_storage if "icom_holiday_marker" in key]


async def test_other_gateways_offer_no_deleting_without_a_delete_resource(
    hass, enable_custom_integrations, hass_storage
):
    gateway = Km200(holidays={1: (DATES, ["hc1"])})
    coordinator = await _discovered(hass, gateway, device_type="K30")
    configuration = parse_holiday_write_configuration(
        _resources(coordinator),
        source_path=_slot(1),
        delete_missing=coordinator.icom_delete_missing(_slot(1)),
    )
    assert configuration is not None and not configuration.can_delete
    with pytest.raises(WriteValidationError):
        await _delete(coordinator, 1)
    assert gateway.sent == []
    await coordinator._async_note_icom_holiday_marker(coordinator.data)
    assert not [key for key in hass_storage if "icom_holiday_marker" in key]


# -- the empty value of a full calendar: a private file per iCom gateway ---------


def _marker_files(hass_storage):
    return {
        key: value
        for key, value in hass_storage.items()
        if "icom_holiday_marker" in key
    }


async def test_the_empty_value_is_kept_only_when_a_free_slot_shows_a_new_one(
    hass, enable_custom_integrations, hass_storage
):
    gateway = Km200(holidays={1: (DATES, ["hc1"])}, marker="2016-01-01/2016-01-01")
    coordinator = await _discovered(hass, gateway)
    keep = coordinator._async_keep_icom_holiday_marker
    with (
        patch("homeassistant.helpers.storage.Store.async_save", autospec=True) as save,
        patch.object(
            coordinator, "_async_keep_icom_holiday_marker", wraps=keep
        ) as kept,
    ):
        await coordinator._async_note_icom_holiday_marker(coordinator.data)
        # The same reading again: nothing to look at.
        await coordinator._async_note_icom_holiday_marker(coordinator.data)
        assert kept.await_count == 4  # the free slots 2 to 5, once each
        # A new reading with the same value: nothing written again.
        coordinator.data = await coordinator._async_discover_data()
        await coordinator._async_note_icom_holiday_marker(coordinator.data)
    assert save.await_count == 1
    assert save.await_args.args[1] == {"marker": "2016-01-01/2016-01-01"}
    gateway.reads.clear()
    await coordinator._async_note_icom_holiday_marker(coordinator.data)
    assert gateway.reads == []  # no request of its own


async def test_the_file_is_named_without_the_gateway_and_holds_only_the_value(
    hass, enable_custom_integrations, hass_storage
):
    gateway = Km200(holidays={1: (DATES, ["hc1"])}, marker="2016-01-01/2016-01-01")
    coordinator = await _discovered(hass, gateway)
    await coordinator._async_note_icom_holiday_marker(coordinator.data)
    await hass.async_block_till_done()
    files = _marker_files(hass_storage)
    assert len(files) == 1
    key, stored = next(iter(files.items()))
    entry_id = coordinator.config_entry.entry_id
    assert key.startswith(f"{DOMAIN}.icom_holiday_marker.{entry_id}.")
    assert "gateway" not in key.removeprefix(f"{DOMAIN}.icom_holiday_marker.{entry_id}")
    assert stored["data"] == {"marker": "2016-01-01/2016-01-01"}


async def test_an_unknown_stored_value_is_not_used(
    hass, enable_custom_integrations, hass_storage
):
    gateway = Km200(
        holidays={n: (f"2031-0{n}-01/2031-0{n}-02", ["hc1"]) for n in range(1, 6)}
    )
    probe = _coordinator(hass, gateway)
    from custom_components.bosch_buderus_heating.icom_holiday_marker import (
        icom_holiday_marker_key,
    )

    key = icom_holiday_marker_key(probe.config_entry.entry_id, "gateway")
    hass_storage[key] = {
        "version": 1,
        "minor_version": 1,
        "key": key,
        "data": {"marker": "2010-01-01/2010-01-01"},
    }
    coordinator = await _discovered(hass, gateway, entry=probe.config_entry)
    with pytest.raises(holiday_writes.HolidayDeleteNeedsFreeSlot):
        await _delete(coordinator, 1)
    assert gateway.sent_fields() == ["delete"]


async def test_removing_the_entry_removes_the_file(
    hass, enable_custom_integrations, hass_storage
):
    from custom_components.bosch_buderus_heating.store_cleanup import (
        _orphaned,
        async_remove_entry_stores,
    )

    gateway = Km200(holidays={1: (DATES, ["hc1"])})
    coordinator = await _discovered(hass, gateway)
    await coordinator._async_note_icom_holiday_marker(coordinator.data)
    await hass.async_block_till_done()
    (key,) = _marker_files(hass_storage)
    entry = coordinator.config_entry
    assert not _orphaned(key, {entry.entry_id})
    assert _orphaned(key, {"another-entry"})
    await async_remove_entry_stores(hass, entry)
    await hass.async_block_till_done()
    assert _marker_files(hass_storage) == {}


async def test_the_diagnostics_name_the_ways_without_values(
    hass, enable_custom_integrations, hass_storage
):
    gateway = Km200(holidays={1: (DATES, ["hc1"])})
    coordinator = await _discovered(hass, gateway)
    await coordinator.async_create_holiday(
        _new_values(coordinator, dates="2030-12-01/2030-12-03")
    )
    await _delete(coordinator, 1)
    report = _gateway_diagnostics(1, coordinator)["icom"]["holiday_writes"]
    trace = report.pop("last_write")
    assert report == {
        "slots_without_delete": 5,
        "circuits_after_dates": True,
        "delete_command_refused": True,
        "empty_value_known": True,
        "circuits_not_confirmed": 0,
    }
    # X57.2: the last change, a deletion: the delete command was refused,
    # then the empty value of a free slot cleared the holiday.
    assert trace == {
        "operation": "delete",
        "stage": "read_back",
        "planned_fields": ["delete"],
        "sent_fields": ["delete", "startStop"],
        "confirmed_fields": ["startStop"],
        "last_request": "answered",
        "read_back_attempts": 1,
        "last_read_back": "confirmed",
        "delete_method": "empty_value",
        "circuits_after_dates": False,
        "result": "confirmed",
    }
    for text in ("2009", "2030", "hc1", "dhw1", "gateway", "hm1"):
        assert text not in repr(report) + repr(trace)


async def test_the_trace_of_a_new_holiday_names_its_steps(
    hass, enable_custom_integrations
):
    # X57.2: field names in the order sent, the read-backs and the result.
    gateway = Km200(holidays={1: (DATES, ["hc1"])})
    coordinator = await _discovered(hass, gateway)
    await coordinator.async_create_holiday(
        _new_values(coordinator, dates="2030-12-01/2030-12-03")
    )
    trace = coordinator.icom_holiday_write_diagnostics()["last_write"]
    assert trace["operation"] == "create" and trace["result"] == "confirmed"
    assert trace["sent_fields"] == gateway.sent_fields()
    assert set(trace["confirmed_fields"]) <= set(trace["planned_fields"]) | {
        "assignedTo"
    }
    assert trace["read_back_attempts"] >= len(trace["sent_fields"])
    assert trace["stage"] == "final_check"
    assert "2030" not in repr(trace) and "hc1" not in repr(trace)


@pytest.mark.parametrize(
    ("failure", "result", "last_request"),
    [
        (ResourceForbidden(f"{ROOT}/hm2/hcMode", 403), "refused", "refused_403"),
        (RequestTimeout("PointT request timed out"), "not_confirmed", "no_answer"),
        (RateLimited(retry_after=600), "rate_limited", "rate_limited"),
    ],
)
async def test_the_trace_of_a_failed_holiday_change_names_how_it_ended(
    hass, enable_custom_integrations, failure, result, last_request
):
    gateway = Km200(holidays={1: (DATES, ["hc1"])})
    coordinator = await _discovered(hass, gateway)
    gateway.refuse[f"{ROOT}/hm2/hcMode"] = failure
    if isinstance(failure, RequestTimeout):
        gateway.ignored.add(f"{ROOT}/hm2/hcMode")
    with pytest.raises(
        (WriteRefused, WriteNotConfirmed, RateLimited, HomeAssistantError)
    ):
        await coordinator.async_create_holiday(
            _new_values(coordinator, dates="2030-12-01/2030-12-03")
        )
    trace = coordinator.icom_holiday_write_diagnostics()["last_write"]
    assert trace["result"] == result
    assert trace["last_request"] == last_request
    assert trace["sent_fields"][-1] == "hcMode"
    if result == "not_confirmed":
        assert trace["last_read_back"] == "not_yet"
        assert trace["read_back_attempts"] >= 1


# -- what keeps each way narrow ---------------------------------------------------


async def test_a_slot_that_still_has_circuits_keeps_the_order(
    hass, enable_custom_integrations
):
    """Also after the gateway has shown it: a free slot whose ended holiday
    still has circuits gets them before its dates."""
    gateway = Km200(
        holidays={2: ("2025-01-01/2025-01-03", ["hc2"])}
        | {n: (f"2031-0{n}-01/2031-0{n}-02", ["hc1"]) for n in range(3, 6)}
    )
    coordinator = await _discovered(hass, gateway)
    await coordinator.async_create_holiday(_new_values(coordinator))
    gateway.sent.clear()
    await coordinator.async_create_holiday(
        _new_values(coordinator, dates="2030-12-01/2030-12-03")
    )
    assert gateway.sent_fields() == ["hcMode", "assignedTo", "startStop"]
    assert gateway.circuits[2] == ["hc1", "hc2"]


async def test_a_read_back_that_ends_without_an_answer_never_leads_to_the_dates(
    hass, enable_custom_integrations
):
    gateway = Km200()
    coordinator = await _discovered(hass, gateway)
    path = f"{_slot(1)}/assignedTo"
    reads = 0

    def lost(target):
        nonlocal reads
        if target == path and "assignedTo" in gateway.sent_fields():
            reads += 1
            if reads > 1:
                gateway.override[path] = 404
            else:
                gateway.override.pop(path, None)

    gateway.before_read = lost
    with pytest.raises(WriteNotConfirmed):
        await coordinator.async_create_holiday(_new_values(coordinator))
    assert gateway.sent_fields() == ["hcMode", "assignedTo"]


async def test_dates_without_circuits_from_the_gateway_get_the_circuits_after(
    hass, enable_custom_integrations
):
    gateway = Km200()
    gateway.fills_circuits = False
    coordinator = await _discovered(hass, gateway)
    await coordinator.async_create_holiday(_new_values(coordinator))
    assert gateway.sent_fields() == ["hcMode", "assignedTo", "startStop", "assignedTo"]
    assert gateway.circuits[1] == ["hc1", "hc2"]


async def test_other_dates_than_the_ones_sent_stop_at_once(
    hass, enable_custom_integrations
):
    gateway = Km200()
    coordinator = await _discovered(hass, gateway)
    original = gateway.put
    sent_at = 0

    async def put(gw, path, value):
        nonlocal sent_at
        await original(gw, path, value)
        if path.endswith("/startStop"):
            gateway.dates[1] = "2030-11-01/2030-11-02"
            sent_at = len(gateway.reads)

    coordinator.client.put_resource_value.side_effect = put
    with pytest.raises(WriteNotConfirmed) as caught:
        await coordinator.async_create_holiday(_new_values(coordinator))
    assert not isinstance(caught.value, holiday_writes.HolidayCircuitsNotConfirmed)
    # One read-back of the slot, no further attempts.
    assert gateway.reads[sent_at:].count(f"{_slot(1)}/startStop") == 1
    assert gateway.sent_fields() == ["hcMode", "assignedTo", "startStop"]


async def test_circuits_offered_anew_with_the_dates_are_a_conflict(
    hass, enable_custom_integrations
):
    gateway = Km200()
    coordinator = await _discovered(hass, gateway)
    original = gateway.put

    async def put(gw, path, value):
        await original(gw, path, value)
        if path.endswith("/startStop"):
            gateway.allowed = ["hc1", "dhw1"]

    coordinator.client.put_resource_value.side_effect = put
    with pytest.raises(holiday_writes.HolidayCircuitsNotConfirmed):
        await coordinator.async_create_holiday(_new_values(coordinator))
    assert gateway.sent_fields() == ["hcMode", "assignedTo", "startStop"]


async def test_an_app_change_while_the_circuits_follow_the_dates_stops(
    hass, enable_custom_integrations
):
    gateway = Km200()
    coordinator = await _discovered(hass, gateway)
    original = gateway.assign
    calls = 0

    async def assign(gw, slot, circuits):
        nonlocal calls
        calls += 1
        await original(gw, slot, circuits)
        if calls == 2:
            gateway.modes[slot]["dhwMode"] = "LOW"

    coordinator.client.put_icom_holiday_assignments.side_effect = assign
    with pytest.raises(holiday_writes.HolidayCircuitsNotConfirmed):
        await coordinator.async_create_holiday(_new_values(coordinator))
    assert gateway.sent_fields() == ["hcMode", "assignedTo", "startStop", "assignedTo"]


async def test_dates_the_gateway_does_not_keep_are_no_open_circuits(
    hass, enable_custom_integrations
):
    gateway = Km200()
    gateway.ignored.add(f"{_slot(1)}/startStop")
    coordinator = await _discovered(hass, gateway)
    with pytest.raises(WriteNotConfirmed) as caught:
        await coordinator.async_create_holiday(_new_values(coordinator))
    assert not isinstance(caught.value, holiday_writes.HolidayCircuitsNotConfirmed)
    assert gateway.sent_fields() == ["hcMode", "assignedTo", "startStop"]
    assert gateway.dates[1] == MARKER


async def test_a_conflict_after_the_dates_in_the_usual_order_is_no_open_circuits(
    hass, enable_custom_integrations
):
    gateway = Km200()
    gateway.keeps_circuits = lambda _number: True
    coordinator = await _discovered(hass, gateway)
    original = gateway.put

    async def put(gw, path, value):
        await original(gw, path, value)
        if path.endswith("/startStop"):
            gateway.modes[1]["dhwMode"] = "LOW"

    coordinator.client.put_resource_value.side_effect = put
    with pytest.raises(WriteNotConfirmed) as caught:
        await coordinator.async_create_holiday(_new_values(coordinator))
    assert not isinstance(caught.value, holiday_writes.HolidayCircuitsNotConfirmed)
    assert gateway.sent_fields() == ["hcMode", "assignedTo", "startStop"]


async def test_a_new_holiday_does_not_read_the_kept_empty_value(
    hass, enable_custom_integrations, hass_storage
):
    gateway = Km200()
    coordinator = await _discovered(hass, gateway)
    with patch("homeassistant.helpers.storage.Store.async_load") as load:
        await coordinator.async_create_holiday(_new_values(coordinator))
    load.assert_not_called()


@pytest.mark.parametrize("status", [403, 404])
async def test_both_missing_answers_offer_deleting(
    hass, enable_custom_integrations, status
):
    gateway = Km200(holidays={1: (DATES, ["hc1"])}, delete="accepted")
    gateway.delete_status = status
    coordinator = await _discovered(hass, gateway)
    assert coordinator.icom_delete_missing(_slot(1))
    await _delete(coordinator, 1)
    assert gateway.sent == [(f"{_slot(1)}/delete", "TRUE")]


async def test_a_delete_command_without_effect_is_not_confirmed(
    hass, enable_custom_integrations
):
    gateway = Km200(holidays={1: (DATES, ["hc1"])}, delete="accepted")
    gateway.ignored.add(f"{_slot(1)}/delete")
    coordinator = await _discovered(hass, gateway)
    with pytest.raises(WriteNotConfirmed):
        await _delete(coordinator, 1)
    assert gateway.sent_fields() == ["delete"]


async def test_a_refused_delete_keeps_the_holiday_shown(
    hass, enable_custom_integrations, hass_storage
):
    gateway = Km200(
        holidays={n: (f"2031-0{n}-01/2031-0{n}-02", ["hc1"]) for n in range(1, 6)}
    )
    coordinator = await _discovered(hass, gateway)
    with pytest.raises(holiday_writes.HolidayDeleteNeedsFreeSlot):
        await _delete(coordinator, 1)
    snapshot = coordinator.data[f"{_slot(1)}/startStop"]
    assert snapshot.available and snapshot.freshness is Freshness.FRESH


async def test_a_refused_empty_value_keeps_the_holiday_shown(
    hass, enable_custom_integrations
):
    gateway = Km200(holidays={1: (DATES, ["hc1"])})
    gateway.refuse[f"{_slot(1)}/startStop"] = 409
    coordinator = await _discovered(hass, gateway)
    with pytest.raises(WriteRefused):
        await _delete(coordinator, 1)
    assert gateway.sent_fields() == ["delete", "startStop"]
    snapshot = coordinator.data[f"{_slot(1)}/startStop"]
    assert snapshot.available and snapshot.freshness is Freshness.FRESH
    assert snapshot.resource.value == DATES


async def test_a_free_slot_answered_under_another_path_is_no_source(
    hass, enable_custom_integrations
):
    gateway = Km200(holidays={1: (DATES, ["hc1"])})
    coordinator = await _discovered(hass, gateway)
    gateway.override[f"{_slot(2)}/startStop"] = gateway.resource(
        f"{_slot(3)}/startStop"
    )
    with pytest.raises(WriteValidationError):
        await _delete(coordinator, 1)
    assert gateway.sent_fields() == ["delete"]


async def test_the_dialog_offers_deleting_a_slot_without_a_delete_resource(
    hass, enable_custom_integrations
):
    gateway = Km200(holidays={1: (DATES, ["hc1"])}, delete="accepted")
    coordinator = await _discovered(hass, gateway)
    entry = _dialog_entry(hass, coordinator)
    result = await _open(hass, entry, creating=False)
    assert "holiday_delete" in {str(key) for key in result["data_schema"].schema}


async def test_no_search_for_the_empty_value_on_other_gateways_or_every_cycle(
    hass, enable_custom_integrations, hass_storage
):
    calls = 0
    real = coordinator_module.icom_slots

    def counted(resources):
        nonlocal calls
        calls += 1
        return real(resources)

    with patch.object(coordinator_module, "icom_slots", counted):
        other = await _discovered(hass, Km200(), device_type="K30")
        await other._async_note_icom_holiday_marker(other.data)
        assert calls == 0
        icom = await _discovered(hass, Km200())
        await icom._async_note_icom_holiday_marker(icom.data)
        await icom._async_note_icom_holiday_marker(icom.data)
        assert calls == 1


async def test_a_new_discovery_looks_at_the_slots_again(
    hass, enable_custom_integrations, hass_storage
):
    gateway = Km200(delete="present")
    coordinator = await _discovered(hass, gateway)
    await coordinator._async_note_icom_holiday_marker(coordinator.data)
    await hass.async_block_till_done()
    assert _marker_files(hass_storage) == {}
    gateway.delete = "refused"
    coordinator.data = await coordinator._async_discover_data()
    await coordinator._async_note_icom_holiday_marker(coordinator.data)
    await hass.async_block_till_done()
    assert len(_marker_files(hass_storage)) == 1


async def test_a_polling_cycle_keeps_the_empty_value(
    hass, enable_custom_integrations, hass_storage
):
    gateway = Km200(holidays={1: (DATES, ["hc1"])})
    coordinator = await _discovered(hass, gateway)
    await coordinator._async_update_data()
    await hass.async_block_till_done()
    assert len(_marker_files(hass_storage)) == 1


async def test_an_outdated_reading_of_a_free_slot_is_not_kept(
    hass, enable_custom_integrations, hass_storage
):
    gateway = Km200()
    coordinator = await _discovered(hass, gateway)
    coordinator.data = {
        path: replace(snapshot, freshness=Freshness.STALE)
        for path, snapshot in coordinator.data.items()
    }
    await coordinator._async_note_icom_holiday_marker(coordinator.data)
    await hass.async_block_till_done()
    assert _marker_files(hass_storage) == {}


async def test_a_file_that_cannot_be_written_changes_nothing_else(
    hass, enable_custom_integrations, hass_storage
):
    gateway = Km200(
        holidays={n: (f"2031-0{n}-01/2031-0{n}-02", ["hc1"]) for n in range(1, 5)}
    )
    coordinator = await _discovered(hass, gateway)
    with patch(
        "homeassistant.helpers.storage.Store.async_save", side_effect=OSError("full")
    ):
        await coordinator._async_note_icom_holiday_marker(coordinator.data)
    await hass.async_block_till_done()
    assert _marker_files(hass_storage) == {}
    # The next new reading of the free slot is kept.
    coordinator.data = await coordinator._async_discover_data()
    await coordinator._async_note_icom_holiday_marker(coordinator.data)
    await hass.async_block_till_done()
    assert len(_marker_files(hass_storage)) == 1


async def test_a_file_that_cannot_be_read_changes_nothing_else(
    hass, enable_custom_integrations, hass_storage
):
    gateway = Km200(
        holidays={n: (f"2031-0{n}-01/2031-0{n}-02", ["hc1"]) for n in range(1, 6)}
    )
    coordinator = await _discovered(hass, gateway)
    with (
        patch(
            "homeassistant.helpers.storage.Store.async_load", side_effect=OSError("no")
        ),
        pytest.raises(holiday_writes.HolidayDeleteNeedsFreeSlot),
    ):
        await _delete(coordinator, 1)
    assert gateway.sent_fields() == ["delete"]


async def test_circuits_read_as_a_single_value_are_not_empty(
    hass, enable_custom_integrations
):
    gateway = Km200(holidays={1: (DATES, ["hc1"])})
    coordinator = await _discovered(hass, gateway)
    path = f"{_slot(1)}/assignedTo"
    original = gateway.put

    async def put(gw, target, value):
        await original(gw, target, value)
        if target.endswith("/startStop"):
            gateway.override[path] = parse_resource(
                {
                    "id": path,
                    "type": "arrayData",
                    "value": "hc1",
                    "allowedValues": ALLOWED,
                    "writeable": True,
                }
            )

    coordinator.client.put_resource_value.side_effect = put
    with pytest.raises(WriteNotConfirmed):
        await _delete(coordinator, 1)
    assert gateway.sent_fields() == ["delete", "startStop"]


def test_a_delete_resource_read_again_decides_over_the_discovery():
    """A slot reported without a delete resource that reads one meanwhile
    follows that resource's own rules."""
    gateway = Km200(holidays={1: (DATES, ["hc1"])}, delete="present")
    resources = {
        path: gateway.resource(path)
        for number in gateway.dates
        for path in (
            f"{_slot(number)}/{leaf}"
            for leaf in ("startStop", "assignedTo", "hcMode", "dhwMode", "delete")
        )
    }
    delete = resources[f"{_slot(1)}/delete"]
    resources[f"{_slot(1)}/delete"] = replace(
        delete, metadata=replace(delete.metadata, writable=False)
    )
    configuration = parse_holiday_write_configuration(
        resources, source_path=_slot(1), delete_missing=True
    )
    assert configuration is not None and not configuration.can_delete
    del resources[f"{_slot(1)}/delete"]
    configuration = parse_holiday_write_configuration(
        resources, source_path=_slot(1), delete_missing=True
    )
    assert configuration is not None and configuration.can_delete


def _dialog_entry(hass, coordinator):
    entry = _reconfigure_entry(hass)
    entry.runtime_data = BoschBuderusRuntimeData(
        client=AsyncMock(),
        token_manager=AsyncMock(),
        gateways=(coordinator.gateway,),
        coordinators=(coordinator,),
    )
    return entry


async def _open(hass, entry, *, creating):
    result = await _start_holiday_options(hass, entry)
    if result["step_id"] != "holidays":
        return result
    options = next(iter(result["data_schema"].schema.values())).config["options"]
    selected = next(
        option["value"]
        for option in options
        if (option["value"] == "create") is creating
        and option["value"] != "back"
        and not option["value"].startswith("mode:")
    )
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {"holiday_period": selected}
    )


# -- X65: the hints and the time of a new holiday --------------------------------


def _unread_free_slot(gateway: Km200, number: int = 5) -> None:
    """The dates of a free slot cannot be read (HTTP 500)."""
    original = gateway.resource
    path = f"{_slot(number)}/startStop"
    gateway.resource = lambda item: 500 if item == path else original(item)


async def test_an_unread_free_slot_is_named_instead_of_every_slot_taken(
    hass, enable_custom_integrations, hass_storage
):
    """X65 (C-4): hm5 is free, but its dates could not be read; not every
    slot is taken, and the hint says so. Nothing more is sent."""
    gateway = Km200(
        holidays={n: (f"2031-0{n}-01/2031-0{n}-02", ["hc1"]) for n in range(1, 5)}
    )
    _unread_free_slot(gateway)
    coordinator = await _discovered(hass, gateway)
    assert f"{_slot(5)}/startStop" not in _resources(coordinator)
    with pytest.raises(holiday_writes.HolidayDeleteFreeSlotUnread):
        await _delete(coordinator, 1)
    assert gateway.sent_fields() == ["delete"]
    assert gateway.dates[1] == "2031-01-01/2031-01-02"
    calendar = BoschBuderusHolidayCalendar(coordinator)
    calendar.hass = hass
    uid = calendar.event.uid
    with pytest.raises(HomeAssistantError) as caught:
        await calendar.async_delete_event(uid)
    assert caught.value.translation_key == "holiday_delete_free_slot_unread"


async def test_the_dialog_names_an_unread_free_slot(
    hass, enable_custom_integrations, hass_storage
):
    gateway = Km200(
        holidays={n: (f"2031-0{n}-01/2031-0{n}-02", ["hc1"]) for n in range(1, 5)}
    )
    _unread_free_slot(gateway)
    coordinator = await _discovered(hass, gateway)
    entry = _dialog_entry(hass, coordinator)
    result = await _open(hass, entry, creating=False)
    draft = _holiday_form_input(result)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**draft, "holiday_delete": True}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"confirm_delete": True}
    )
    assert result["errors"] == {"base": "delete_free_slot_unread"}
    assert gateway.sent_fields() == ["delete"]


async def test_every_slot_taken_keeps_its_own_hint(
    hass, enable_custom_integrations, hass_storage
):
    gateway = Km200(
        holidays={n: (f"2031-0{n}-01/2031-0{n}-02", ["hc1"]) for n in range(1, 6)}
    )
    coordinator = await _discovered(hass, gateway)
    with pytest.raises(holiday_writes.HolidayDeleteNeedsFreeSlot) as caught:
        await _delete(coordinator, 1)
    assert type(caught.value) is holiday_writes.HolidayDeleteNeedsFreeSlot


async def test_a_slow_cloud_leaves_time_for_every_step_of_a_new_holiday(
    hass, enable_custom_integrations
):
    """X65 (C-3): the first new holiday after a restart sends the mode, the
    circuits (not kept), the dates and the circuits again, each read back. A
    slow cloud (six seconds a reading) still leaves time for all of them."""
    from custom_components.bosch_buderus_heating import write_window

    gateway = Km200()
    coordinator = await _discovered(hass, gateway)
    clock = {"now": 1000.0}
    read = gateway.get

    async def slow_get(gateway_id, path, **kwargs):
        clock["now"] += 6.0
        return await read(gateway_id, path, **kwargs)

    async def wait(seconds):
        clock["now"] += seconds

    coordinator.client.get_resource.side_effect = slow_get
    coordinator._icom_holiday_write_service._sleep = wait
    values = _new_values(coordinator)
    with patch.object(write_window, "_now", lambda: clock["now"]):
        await coordinator.async_create_holiday(values)
    assert gateway.sent_fields() == ["hcMode", "assignedTo", "startStop", "assignedTo"]
    assert gateway.dates[1] == DATES and gateway.circuits[1] == ["hc1", "hc2"]
    assert clock["now"] - 1000.0 > 200  # longer than five steps would allow


async def test_a_new_icom_holiday_not_confirmed_promises_no_guard(
    hass, enable_custom_integrations
):
    """X65 (C-1): only the holiday list remembers an unconfirmed creation; on
    an iCom slot another attempt takes the next free slot."""
    gateway = Km200()
    gateway.ignored.add(f"{_slot(1)}/startStop")
    coordinator = await _discovered(hass, gateway)
    calendar = BoschBuderusHolidayCalendar(coordinator)
    calendar.hass = hass
    with pytest.raises(HomeAssistantError) as caught:
        await calendar.async_create_event(
            dtstart=date(2030, 11, 1), dtend=date(2030, 11, 4), summary="Holiday"
        )
    assert caught.value.translation_key == "holiday_slot_create_unconfirmed"


async def test_the_diagnostics_offer_a_new_holiday_in_an_ended_slot(
    hass, enable_custom_integrations, hass_storage
):
    """X95: like the calendar, the diagnostics read the current slots, where
    a slot whose holiday has ended is free again. At discovery every slot was
    free; meanwhile each holds a holiday that has ended."""
    from datetime import UTC, datetime

    from custom_components.bosch_buderus_heating.coordinator import ResourceSnapshot

    gateway = Km200()
    coordinator = await _discovered(hass, gateway)
    for number in gateway.dates:
        gateway.dates[number] = f"2020-0{number}-01/2020-0{number}-02"
        gateway.circuits[number] = ["hc1"]
    now = datetime.now(UTC)
    for path in list(coordinator.data):
        if path.startswith(ROOT + "/hm") and isinstance(
            item := gateway.resource(path), Resource
        ):
            coordinator.data[path] = ResourceSnapshot(item, True, now)
    calendar = BoschBuderusHolidayCalendar(coordinator)
    calendar.hass = hass
    assert calendar.supported_features & CalendarEntityFeature.CREATE_EVENT
    report = _gateway_diagnostics(1, coordinator)["holidays"]
    assert report["calendar_writes_available"] is True
