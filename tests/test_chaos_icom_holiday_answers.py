"""Random and broken holiday answers of an iCom gateway.

The holiday slots of an iCom gateway are answered at random: dates in every
format (also the empty value of a free slot written slightly differently),
circuit lists with unknown, repeated or wrong entries, modes and their
offered values of every kind, fixed temperatures, delete resources, missing
leaves. Whatever the gateway answers:

- reading it never raises anything (the calendar, the dialog, the write
  rules), and a holiday shown has a first day before its end;
- a polling cycle sends nothing;
- a change that keeps every value sends nothing, a new holiday sends only
  the values asked for, a deletion only the delete command or one of the
  three known empty values; anything that fails is a PointT error.
"""

from __future__ import annotations

from contextlib import suppress
from dataclasses import replace
from datetime import UTC, date, datetime
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.data_entry_flow import FlowResultType
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from custom_components.bosch_buderus_heating.calendar import (
    BoschBuderusHolidayCalendar,
)
from custom_components.bosch_buderus_heating.holiday_writes import (
    holiday_resources_from_snapshots,
)
from custom_components.bosch_buderus_heating.holidays import (
    HolidayWriteValues,
    icom_write_configuration,
    icom_write_values,
    parse_holiday_state,
    parse_holiday_write_configuration,
)
from custom_components.bosch_buderus_heating.legacy_holiday_writes import (
    IcomHolidayWriteService,
)
from custom_components.bosch_buderus_heating.legacy_holidays import (
    ICOM_EMPTY_PERIODS,
    icom_slots,
)
from custom_components.bosch_buderus_heating.pointt import (
    InvalidPayload,
    PointTError,
    Resource,
    ResourceError,
    ResourceNotFound,
)
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from tests.helpers.chaos_icom_holidays import ROOT, SLOTS, slot_path

pytestmark = pytest.mark.chaos

LEAVES = ("startStop", "assignedTo", "hcMode", "dhwMode", "fixTemperature", "delete")
TODAY = date(2026, 11, 20)
MARKER_VARIANTS = (
    *sorted(ICOM_EMPTY_PERIODS),
    " 2009-01-01/2009-01-01",
    "2009-01-01/2009-01-01 ",
    "2009-1-1/2009-1-1",
    "2016-01-01 / 2016-01-01",
    "2017-01-01T00:00/2017-01-01T00:00",
    "2009-01-01",
    "2009-01-01/",
    "/2009-01-01",
    "0000-00-00/0000-00-00",
    "2009-01-01/2009-01-01/2009-01-01",
    "",
)
CIRCUIT_ITEMS = ("hc1", "dhw1", "hc2", "HC1", "", "vent1", "hc01", None, 1, ["hc1"])
MODE_ITEMS = (
    "OFF",
    "ECO",
    "AUTO_SAT",
    "SATURDAY",
    "FIX_TEMP",
    "LOW",
    "eco",
    "",
    " ECO",
    "ECO PLUS",
    None,
    0,
    True,
    ["ECO"],
)


def _dates() -> st.SearchStrategy[Any]:
    day = st.dates(date(1990, 1, 1), date(2110, 12, 31))
    return st.one_of(
        st.tuples(day, day).map(lambda pair: f"{pair[0]}/{pair[1]}"),
        st.sampled_from(MARKER_VARIANTS),
        st.sampled_from(("2030-02-30/2030-03-01", "2030-13-01/2030-13-02")),
        st.text(max_size=24),
        st.integers(),
        st.none(),
        st.lists(st.sampled_from(MARKER_VARIANTS), max_size=2),
    )


def _payload(path: str, leaf: str, data: st.DataObject) -> Any:
    """One answer of a holiday leaf: a document, or an HTTP status."""
    if data.draw(st.integers(0, 9), label=f"{leaf} missing") == 0:
        return data.draw(st.sampled_from((403, 404, 500)), label=f"{leaf} status")
    kind = data.draw(
        st.sampled_from(("stringValue", "arrayData", "floatValue", "refEnum", None)),
        label=f"{leaf} type",
    )
    document: dict[str, Any] = {"id": path, "type": kind}
    writable = data.draw(st.sampled_from((1, 0, True, "1", None)), label="writeable")
    if writable is not None:
        document["writeable"] = writable
    if leaf == "startStop":
        value = data.draw(_dates(), label="dates")
    elif leaf == "assignedTo":
        value = data.draw(st.lists(st.sampled_from(CIRCUIT_ITEMS), max_size=4))
        document["allowedValues"] = data.draw(
            st.lists(st.sampled_from(CIRCUIT_ITEMS), max_size=4), label="allowed"
        )
    elif leaf in ("hcMode", "dhwMode"):
        value = data.draw(st.sampled_from(MODE_ITEMS), label=leaf)
        document["allowedValues"] = data.draw(
            st.lists(st.sampled_from(MODE_ITEMS), max_size=6), label=f"{leaf} offered"
        )
    elif leaf == "fixTemperature":
        value = data.draw(
            st.one_of(
                st.floats(allow_nan=False, allow_infinity=False, width=32),
                st.sampled_from(("15", None, [15.0])),
            ),
            label="temperature",
        )
        document["unitOfMeasure"] = data.draw(
            st.sampled_from(("C", "°C", "Celsius", "F", "", None)), label="unit"
        )
        for bound in ("minValue", "maxValue", "stepSize"):
            if data.draw(st.booleans(), label=bound):
                document[bound] = data.draw(
                    st.sampled_from((5.0, 30.0, 0.5, 0.0, -1.0, "x")), label=bound
                )
    else:
        value = data.draw(st.sampled_from(("TRUE", "FALSE", "true", "", None)))
        document["allowedValues"] = ["TRUE", "FALSE"]
    if (isinstance(value, list) and leaf != "startStop") or kind == "arrayData":
        document["values"] = value if isinstance(value, list) else [value]
    else:
        document["value"] = value
    return document


def _answers(data: st.DataObject) -> dict[str, Any]:
    answers: dict[str, Any] = {}
    for number in SLOTS:
        for leaf in LEAVES:
            path = slot_path(number, leaf)
            answers[path] = _payload(path, leaf, data)
    return answers


def _resource(path: str, answer: Any) -> Resource | PointTError:
    if isinstance(answer, int):
        return (
            ResourceNotFound(path, answer)
            if answer == 404
            else ResourceError(path, answer)
        )
    try:
        return parse_resource(answer, path=path)
    except PointTError as err:
        return err
    except (TypeError, ValueError) as err:
        return InvalidPayload(str(err))


def _readings(answers: dict[str, Any]) -> dict[str, Resource]:
    readings: dict[str, Resource] = {
        ROOT: parse_resource(
            {
                "id": ROOT,
                "type": "refEnum",
                "references": [{"id": slot_path(number)} for number in SLOTS],
            }
        )
    }
    for path, answer in answers.items():
        resource = _resource(path, answer)
        if isinstance(resource, Resource):
            readings[path] = resource
    return readings


class _Gateway:
    """Serves the random answers; every write is recorded."""

    def __init__(self, answers: dict[str, Any]) -> None:
        self.answers = answers
        self.sent: list[tuple[str, Any]] = []
        self.client = AsyncMock()
        self.client.get_resource.side_effect = self.get
        self.client.put_resource_value.side_effect = self.put
        self.client.put_icom_holiday_assignments.side_effect = self.assign

    async def get(self, _gateway: str, path: str, **_kwargs: Any) -> Resource:
        resource = _resource(path, self.answers.get(path, 404))
        if isinstance(resource, PointTError):
            raise resource
        return resource

    async def put(self, _gateway: str, path: str, value: Any) -> None:
        self.sent.append((path, value))

    async def assign(self, _gateway: str, slot: int, circuits: Any) -> None:
        self.sent.append((f"{ROOT}/hm{slot}/assignedTo", list(circuits)))


def _service(gateway: _Gateway) -> IcomHolidayWriteService:
    return IcomHolidayWriteService(
        gateway.client, sleep=AsyncMock(), read_back_delays=(1.0,)
    )


async def _write(service: IcomHolidayWriteService, *args: Any, **kwargs: Any) -> None:
    # Refused, changed meanwhile, not confirmed: each is an answer.
    with suppress(PointTError):
        await service.async_write("gateway", *args, today=TODAY, **kwargs)


@given(data=st.data(), delete_missing=st.booleans())
def test_any_holiday_answer_reads_without_an_error(
    data: st.DataObject, delete_missing: bool
) -> None:
    readings = _readings(_answers(data))
    state = parse_holiday_state(readings, fallback_timezone=UTC, timezones={})
    for period in state.periods:
        assert period.start < period.end
        assert period.source_path in {slot_path(number) for number in SLOTS}
    assert parse_holiday_write_configuration(readings, today=TODAY) is not False
    for slot in icom_slots(readings):
        configuration = parse_holiday_write_configuration(
            readings, source_path=slot, delete_missing=delete_missing
        )
        icom_write_configuration(readings, slot, delete_missing=delete_missing)
        values = icom_write_values(readings, slot)
        if configuration is not None:
            assert set(configuration.assigned_to) <= {"hc1", "dhw1", "hc2", "hc01"}
        if values is not None:
            assert all(isinstance(item, str) for item in values.assigned_to)


@given(data=st.data(), delete_missing=st.booleans(), number=st.sampled_from(SLOTS))
@example(data=None, delete_missing=True, number=1)
async def test_a_change_never_writes_what_it_read(
    data: st.DataObject | None, delete_missing: bool, number: int
) -> None:
    if data is None:
        answers = {
            slot_path(1, "startStop"): {
                "id": slot_path(1, "startStop"),
                "type": "stringValue",
                "value": "2030-11-01/2030-11-03",
                "writeable": 1,
            },
            slot_path(1, "assignedTo"): {
                "id": slot_path(1, "assignedTo"),
                "type": "arrayData",
                "values": ["hc1"],
                "allowedValues": ["hc1"],
                "writeable": 1,
            },
            slot_path(2, "startStop"): {
                "id": slot_path(2, "startStop"),
                "type": "stringValue",
                "value": "2009-01-01/2009-01-01 ",
                "writeable": 1,
            },
        }
    else:
        answers = _answers(data)
    gateway = _Gateway(answers)
    readings = _readings(answers)
    slot = slot_path(number)
    stored = icom_write_values(readings, slot)
    # A change that keeps every value: nothing to send.
    if stored is not None:
        await _write(_service(gateway), readings, "update", slot, stored, stored)
        assert gateway.sent == [], gateway.sent
        # A deletion: the delete command, or one of the known empty values.
        await _write(
            _service(gateway),
            readings,
            "delete",
            slot,
            None,
            stored,
            delete_missing=delete_missing,
            stored_marker=None,
        )
        for path, value in gateway.sent:
            assert path.startswith(slot + "/"), gateway.sent
            assert (path.endswith("/delete") and value == "TRUE") or (
                path.endswith("/startStop") and value in ICOM_EMPTY_PERIODS
            ), gateway.sent
        gateway.sent.clear()
    # A new holiday sends only what was asked for.
    wanted = HolidayWriteValues(
        start_date="2031-07-01",
        end_date="2031-07-14",
        heating_mode="ECO",
        dhw_mode="OFF",
        ventilation_mode=None,
        assigned_to=("hc1",),
        name=None,
        thermal_disinfection=None,
        fix_temperature=stored.fix_temperature if stored is not None else 0.0,
        source_path=slot,
    )
    if stored is not None:
        wanted = replace(
            stored,
            **{
                key: getattr(wanted, key)
                for key in ("start_date", "end_date", "heating_mode", "dhw_mode")
            },
            assigned_to=("hc1",),
        )
    await _write(_service(gateway), readings, "create", slot, wanted, None)
    asked = {
        "startStop": "2031-07-01/2031-07-14",
        "assignedTo": ["hc1"],
        "hcMode": "ECO",
        "dhwMode": "OFF",
        "fixTemperature": wanted.fix_temperature,
    }
    for path, value in gateway.sent:
        assert path.startswith(slot + "/"), gateway.sent
        assert asked[path.rsplit("/", 1)[-1]] == value, gateway.sent


@settings(
    # A coordinator, a calendar and a dialog per example (ci 5, chaos 333).
    max_examples=max(4, settings.default.max_examples // 6),
    # One coordinator and calendar per example, on the loop of the test.
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
@given(data=st.data())
async def test_any_holiday_answer_leaves_the_calendar_and_the_dialog(
    hass, enable_custom_integrations, data: st.DataObject
) -> None:
    from tests.test_legacy_holiday_gateway_paths import (
        Km200,
        _coordinator,
        _dialog_entry,
    )

    answers = _answers(data)
    gateway = Km200()

    def answer(path: str) -> Any:
        if path in answers:
            resource = _resource(path, answers[path])
            return (
                resource.status
                if isinstance(resource, ResourceError)
                else (500 if isinstance(resource, PointTError) else resource)
            )
        return Km200.resource(gateway, path)

    gateway.resource = answer  # type: ignore[method-assign]
    coordinator = _coordinator(hass, gateway)
    coordinator.data = await coordinator._async_discover_data()
    coordinator.last_update_success = True
    await coordinator._async_update_data()
    assert gateway.sent == []
    calendar = BoschBuderusHolidayCalendar(coordinator)
    calendar.hass = hass
    calendar.supported_features  # noqa: B018
    calendar.event  # noqa: B018
    for event in await calendar.async_get_events(
        hass, datetime(2000, 1, 1, tzinfo=UTC), datetime(2101, 1, 1, tzinfo=UTC)
    ):
        assert event.start < event.end
    holiday_resources_from_snapshots(coordinator.data)
    entry = _dialog_entry(hass, coordinator)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "holidays"}
    )
    if result["type"] is not FlowResultType.ABORT:
        hass.config_entries.options.async_abort(result["flow_id"])
    assert gateway.sent == []
    await hass.config_entries.async_remove(entry.entry_id)
