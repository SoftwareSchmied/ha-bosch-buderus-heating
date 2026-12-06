"""P84: random system information against the comparison of P81 (#169).

Pure functions only: whatever the cloud or the gateway reports, the
comparison either joins or refuses with one of its fixed reasons; a serial
number reads alike on both sides, whatever form (text, whole number, float,
Decimal, leading zeros, spaces) it has.
"""

from __future__ import annotations

import json
import math
from dataclasses import replace
from decimal import Decimal

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from custom_components.bosch_buderus_heating.gateway_identity import (
    GatewayNamespace,
    IdentityContext,
    IdentityError,
    parse_pointt_gateway_identity,
)
from custom_components.bosch_buderus_heating.local_api.errors import (
    LocalResourceError,
)
from custom_components.bosch_buderus_heating.local_api.models import SystemInfo
from custom_components.bosch_buderus_heating.local_identity import (
    ComparisonRefused,
    _module_serial,
    compare_systems,
    gateway_refusal,
)
from custom_components.bosch_buderus_heating.local_setup_history import (
    IDENTITY_REASONS,
    _attempt,
)
from tests.test_local_api import example, read
from tests.test_local_identity import MODULE, SYSTEM, cloud_system

SETTINGS = settings(
    max_examples=60,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.filter_too_much],
)

json_leaf = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(min_value=-(2**70), max_value=2**70),
    st.floats(allow_nan=True, allow_infinity=True),
    st.text(max_size=12),
)
json_value = st.recursive(
    json_leaf,
    lambda inner: st.one_of(
        st.lists(inner, max_size=3),
        st.dictionaries(st.text(max_size=6), inner, max_size=3),
    ),
    max_leaves=8,
)
serial_value = st.one_of(
    json_leaf,
    st.decimals(allow_nan=True, allow_infinity=True),
    st.sampled_from(["", " ", "0000", " 0012345678 ", "-12345", "1e21", "N/A"]),
)
row_value = st.one_of(json_leaf, st.sampled_from(["72", "75", "8", "01", 72, 8]))


def _row():
    return st.fixed_dictionaries(
        {},
        optional={
            "Tok": row_value,
            "Id": row_value,
            "ModuleSerialNumber": serial_value,
            "ModuleHwIdentStr": st.one_of(json_leaf, st.just("hardware-a")),
        },
    )


@SETTINGS
@given(
    cloud=st.one_of(
        json_value,
        st.fixed_dictionaries(
            {
                "id": st.sampled_from(["/system/info", "/system/basicInfo"]),
                "type": st.sampled_from(["systeminfo", "x"]),
                "gatewayId": st.sampled_from(["000123", 123, None, "000124"]),
                "status": st.one_of(
                    json_leaf, st.sampled_from(["completed", " COMPLETED "])
                ),
                "values": st.one_of(json_value, st.lists(_row(), max_size=6)),
            }
        ),
    ),
    local_serial=serial_value,
)
def test_any_cloud_answer_joins_or_refuses_with_a_fixed_reason(cloud, local_serial):
    module = replace(MODULE, serial_number=local_serial)
    try:
        compare_systems(replace(SYSTEM, modules=(module,)), cloud, "000123")
    except ComparisonRefused as refused:
        assert refused.reason in IDENTITY_REASONS


def _forms(number: int):
    """The forms a whole number can take in a decoded answer."""
    forms: list[object] = [number, Decimal(number)]
    if abs(number) < 2**53:
        # Text keeps all digits: beyond the exact whole numbers of a double
        # only a number may be rounded (P81, E1), so text compares there
        # only with text.
        forms += [float(number), Decimal(f"{number}.000"), str(number), f" {number} "]
        if number >= 0:
            forms.append(f"00{number}")
    return forms


@SETTINGS
@given(
    number=st.one_of(
        st.integers(min_value=0, max_value=2**53 - 1),
        st.integers(min_value=2**53, max_value=2**80),
        st.integers(min_value=-(2**60), max_value=-1),
        st.sampled_from([0, 7, 1000, 1111, 9999, 10000, 2**53 - 1, 2**53]),
    ),
    data=st.data(),
)
def test_a_serial_number_reads_alike_in_every_form_on_both_sides(number, data):
    local = data.draw(st.sampled_from(_forms(number)))
    cloud = data.draw(st.sampled_from(_forms(number)))
    system = cloud_system()
    system["values"][0]["ModuleSerialNumber"] = cloud
    module = replace(MODULE, serial_number=local)
    expected = _module_serial(number)
    # Each form of one number reads as the same serial number (or none).
    assert _module_serial(local) == _module_serial(cloud) == expected
    if expected is None:
        with pytest.raises(ComparisonRefused) as refused:
            compare_systems(replace(SYSTEM, modules=(module,)), system, "000123")
        assert refused.value.reason == "no_comparable_module"
    else:
        compare_systems(replace(SYSTEM, modules=(module,)), system, "000123")
        # Swapped sides: the same.
        system["values"][0]["ModuleSerialNumber"] = local
        compare_systems(
            replace(SYSTEM, modules=(replace(MODULE, serial_number=cloud),)),
            system,
            "000123",
        )


@pytest.mark.parametrize("flag", [True, False])
@pytest.mark.parametrize("side", ["local", "cloud", "both"])
def test_a_flag_is_never_a_serial_number(flag, side):
    # bool is an int in Python: True must not read as the serial number "1"
    # nor False as "0", on either side.
    system = cloud_system()
    module = MODULE
    if side in ("cloud", "both"):
        system["values"][0]["ModuleSerialNumber"] = flag
    if side in ("local", "both"):
        module = replace(MODULE, serial_number=flag)
    with pytest.raises(ComparisonRefused) as refused:
        compare_systems(replace(SYSTEM, modules=(module,)), system, "000123")
    assert refused.value.reason == "no_comparable_module"
    assert _module_serial(flag) is None
    assert _module_serial(int(flag) * 10**8 + 12345678) is not None


@SETTINGS
@given(
    metadata=st.one_of(
        json_value,
        st.dictionaries(
            st.sampled_from(["deviceId", "id", "gatewayId", "gateway_id", "x"]),
            st.one_of(json_leaf, st.sampled_from(["000123", "000124", "000 123"])),
            max_size=5,
        ),
    )
)
def test_any_cloud_gateway_object_is_read_or_refused_with_a_reason(metadata):
    context = IdentityContext(GatewayNamespace.POINTT, "owner", "cloud", 0)
    try:
        parsed = parse_pointt_gateway_identity(metadata, context=context)
    except IdentityError as error:
        refusal = gateway_refusal(error, metadata, "000123")
        assert refusal.reason in IDENTITY_REASONS
        if refusal.reason == "cloud_gateway_ids_inconsistent":
            # Only when one of the aliases is the gateway's own ID.
            assert "000123" in metadata.values()
    else:
        assert parsed.value in metadata.values()


def _mutate(document, data):
    rows = document["values"]
    for row in rows:
        for key in list(row):
            if data.draw(st.booleans(), label=f"change {key}"):
                if data.draw(st.booleans(), label=f"drop {key}"):
                    del row[key]
                else:
                    row[key] = data.draw(json_leaf, label=key)
    for key in ("status", "timeStamp", "gatewayId", "writeable"):
        if data.draw(st.integers(0, 4), label=f"top {key}") == 0:
            document[key] = data.draw(json_leaf, label=key)
    return document


@SETTINGS
@given(data=st.data())
def test_a_changed_local_system_answer_decodes_or_is_refused(data):
    document = _mutate(example("/system/basicInfo"), data)
    try:
        body = json.dumps(document, allow_nan=True).encode()
    except ValueError:
        return
    try:
        local = read(body, path="/system/basicInfo").data
    except LocalResourceError:
        return
    assert isinstance(local, SystemInfo)
    cloud = {
        "id": "/system/info",
        "type": "systeminfo",
        "status": "completed",
        "gatewayId": local.gateway_id,
        "values": [
            {
                "Tok": module.token,
                "Id": module.id,
                "ModuleSerialNumber": module.serial_number,
                "ModuleHwIdentStr": module.hardware,
            }
            for module in local.modules
        ],
    }
    try:
        compare_systems(local, cloud, local.gateway_id)
    except ComparisonRefused as refused:
        # The same answer on both sides never contradicts itself.
        assert not refused.conflict, refused.reason
        assert refused.reason in IDENTITY_REASONS
    assert all(
        not isinstance(m.serial_number, float | bool)
        or (isinstance(m.serial_number, float) and math.isfinite(m.serial_number))
        for m in local.modules
    )


@SETTINGS
@given(
    stored=st.one_of(
        json_value,
        st.fixed_dictionaries(
            {
                "at": st.one_of(
                    json_leaf,
                    st.sampled_from(["2026-12-06T01:02:03+00:00", "2026-12-06T01:02"]),
                ),
                "step": st.one_of(json_leaf, st.just("local_certificate")),
                "result": st.sampled_from(["failed", "succeeded", None, 1]),
                "error": st.one_of(json_leaf, st.just("local_identity_incomparable")),
                "detail": st.one_of(
                    json_leaf,
                    st.sampled_from(
                        [*sorted(IDENTITY_REASONS), "http_404", "serial 4711"]
                    ),
                ),
            }
        ),
    )
)
def test_a_stored_attempt_is_read_with_known_details_only(stored):
    attempt = _attempt(stored)
    if attempt is not None:
        detail = attempt.get("detail")
        assert detail is None or detail in IDENTITY_REASONS or detail == "http_404"
        assert attempt["result"] in ("failed", "succeeded")
        if attempt["result"] == "succeeded":
            assert "detail" not in attempt
