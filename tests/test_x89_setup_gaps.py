"""X89: setup gaps of a cloud added later and of the additional cloud.

An outage of the additional cloud (Bacon) no longer blocks the device search
of the options: the heating gateways stay selectable and the stored selection
of the additional cloud is kept, as in the first setup. An iCom system set up
without a cloud joins a cloud added later after a comparison of its values.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from custom_components.bosch_buderus_heating import local_identity
from custom_components.bosch_buderus_heating.bacon.models import BaconError
from custom_components.bosch_buderus_heating.cloud_configuration import (
    connection_bacon_backoff,
)
from custom_components.bosch_buderus_heating.configuration import (
    ConfigurationError,
    load_configuration,
)
from custom_components.bosch_buderus_heating.configuration_access import (
    EntryConfiguration,
)
from custom_components.bosch_buderus_heating.icom_client import IcomError, IcomProblem
from custom_components.bosch_buderus_heating.icom_setup import (
    IcomVerification,
    local_only_configuration,
)
from custom_components.bosch_buderus_heating.icom_identity import (
    FIRMWARE_PATH,
    HARDWARE_PATH,
    OUTDOOR_PATH,
    PRESSURE_PATH,
)
from custom_components.bosch_buderus_heating.local_identity import (
    verify_local_first_merges,
)
from custom_components.bosch_buderus_heating.managed_entry import ManagedEntry
from custom_components.bosch_buderus_heating.pointt import RateLimited
from custom_components.bosch_buderus_heating.pointt.exceptions import (
    ResourceNotFound,
)
from tests.test_cloud_setup import connect_dialog, empty_entry, existing
from tests.test_cloud_setup import backend as backend
from tests.test_managed_connections import choose_connection

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

OUTAGES = [
    BaconError("unavailable"),
    BaconError("timeout"),
    BaconError("rate_limited", 120),
]


def _offered_fields(result) -> set[str]:
    return {str(key) for key in result["data_schema"].schema}


# ------------------------------------------- a cloud added to a local entry


@pytest.mark.parametrize("error", OUTAGES, ids=lambda error: error.category)
async def test_a_new_cloud_lists_the_gateways_while_the_additional_cloud_is_out(
    hass, backend, error
) -> None:
    entry = empty_entry(hass)
    backend.devices.side_effect = error
    result = await connect_dialog(hass, entry)
    assert result["step_id"] == "cloud_select"
    assert result["errors"] == {"base": "bacon_selection_unavailable"}
    assert _offered_fields(result) == {"gateway_ids"}
    flow = hass.config_entries.options._progress[result["flow_id"]]
    # The additional cloud's limit never pauses the heating cloud.
    assert flow._cloud_backoff.remaining == 0
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"gateway_ids": ["000123"]}
    )
    assert result["type"] == "create_entry"
    cloud = entry.data["default_cloud_connection_id"]
    selected = EntryConfiguration(entry, cloud).cloud_data()
    assert selected["gateway_ids"] == ["000123"]
    assert selected["bacon_device_ids"] == []


@pytest.mark.parametrize(
    ("error", "key"),
    [
        (BaconError("rate_limited", 120), "cloud_rate_limited"),
        (BaconError("unavailable"), "cannot_connect"),
    ],
)
async def test_without_gateways_an_outage_of_the_additional_cloud_is_named(
    hass, backend, error, key
) -> None:
    entry = empty_entry(hass)
    backend.gateways.return_value = ()
    backend.devices.side_effect = error
    result = await connect_dialog(hass, entry)
    assert result["step_id"] == "cloud_retry"
    assert result["errors"] == {"base": key}


# ------------------------------------ the device search of an existing cloud


async def _discover(hass, entry, cloud):
    result = await choose_connection(hass, entry, cloud)
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "connection_discover"}
    )


def _bacon_bindings(entry, cloud):
    return {
        binding["locator"]["value"]: entry.options["bindings"][key]["enabled"]
        for key, binding in entry.data["bindings"].items()
        if binding["connection_id"] == cloud and binding["adapter"] == "bacon"
    }


@pytest.mark.parametrize("error", [*OUTAGES, "paused"], ids=str)
async def test_the_device_search_keeps_the_selection_of_the_additional_cloud(
    hass, backend, error
) -> None:
    entry, cloud, _ = existing(hass)
    before = _bacon_bindings(entry, cloud)
    assert before == {"softener": True}
    if error == "paused":
        connection_bacon_backoff(hass, entry.entry_id, cloud).activate(900)
    else:
        backend.devices.side_effect = error
    result = await _discover(hass, entry, cloud)
    assert result["step_id"] == "connection_discover"
    assert result["errors"] == {"base": "bacon_selection_unavailable"}
    assert _offered_fields(result) == {"gateway_ids"}
    if error == "paused":
        backend.devices.assert_not_awaited()  # its own pause sends nothing
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"gateway_ids": ["000123", "new-gateway"]}
    )
    assert result["step_id"] == "result_connection_saved"
    assert _bacon_bindings(entry, cloud) == before
    enabled = {
        binding["locator"]["value"]
        for key, binding in entry.data["bindings"].items()
        if binding["connection_id"] == cloud
        and binding["adapter"] == "pointt"
        and entry.options["bindings"][key]["enabled"]
    }
    assert enabled == {"000123", "new-gateway"}


async def test_a_search_without_gateways_names_the_limit_of_the_additional_cloud(
    hass, backend
) -> None:
    entry, cloud, _ = existing(hass)
    backend.gateways.return_value = ()
    backend.devices.side_effect = BaconError("rate_limited", 120)
    result = await _discover(hass, entry, cloud)
    assert result["step_id"] == "connection_discover_retry"
    assert result["errors"] == {"base": "cloud_rate_limited"}


@pytest.mark.parametrize("category", ["authentication", "account_changed"])
async def test_a_rejected_sign_in_of_the_additional_cloud_still_asks_again(
    hass, backend, category
) -> None:
    entry, cloud, _ = existing(hass)
    backend.devices.side_effect = BaconError(category)
    result = await _discover(hass, entry, cloud)
    assert result["step_id"] == "cloud_auth"
    assert result["errors"] == {"base": "invalid_auth"}


# --------------------------------- an iCom system set up without a cloud


GATEWAY = "101234567"


def _icom_snapshot(*, enabled=True):
    """An iCom system set up without a cloud (P16.1), from its real builder."""
    built = local_only_configuration(
        "owner_icom",
        IcomVerification(
            "",
            GATEWAY,
            GATEWAY,
            "127.0.0.1",
            80,
            "gateway-password",
            "private-password",
            0.0,
        ),
    )
    data, options = built.to_data(), built.to_options()
    for item in options["connections"].values():
        item["enabled"] = enabled
    return load_configuration(
        built.owner_id, data, options, minor_version=built.minor_version
    )


class _Reply:
    def __init__(self, value):
        self.document = {"value": value}


class _Client:
    def __init__(self, values):
        self.values = values
        self.paths: list[str] = []

    async def get(self, path):
        self.paths.append(path)
        value = self.values.get(path)
        if isinstance(value, IcomError):
            raise value
        if value is None:
            raise IcomError(IcomProblem.NOT_FOUND)
        return _Reply(value)


class _Cloud:
    def __init__(self, values, *, error=None):
        self.values, self.error = values, error
        self.paths: list[str] = []

    async def get_resource(self, gateway, path):
        assert gateway == GATEWAY
        self.paths.append(path)
        if self.error is not None:
            raise self.error
        if path not in self.values:
            raise ResourceNotFound(path, 404)
        return SimpleNamespace(value=self.values[path])

    async def get_local_identity_evidence(self, gateway):  # never for iCom
        raise AssertionError("no system information for an iCom system")


SAME = {
    HARDWARE_PATH: "iCom_low_v1",
    FIRMWARE_PATH: "02.01.01",
    OUTDOOR_PATH: 7.5,
    PRESSURE_PATH: 1.6,
}


def _owner(hass, snapshot, client):
    owner = ManagedEntry.__new__(ManagedEntry)
    (binding_id,) = [
        key for key, b in snapshot.bindings.items() if b.adapter == "k40_local"
    ]
    source = SimpleNamespace(write_ready=lambda: client)
    owner.connections = SimpleNamespace(
        source_driver=lambda key: source if key == binding_id else None,
        management=SimpleNamespace(current=lambda: snapshot),
    )
    entry = SimpleNamespace(runtime_data=owner)
    hass.config_entries.async_get_entry = lambda entry_id: entry
    return owner, binding_id, source


async def _verify(hass, snapshot, cloud):
    return await verify_local_first_merges(
        hass, snapshot, {GATEWAY}, lambda: cloud, "new_cloud"
    )


@pytest.mark.parametrize(
    "cloud_values",
    [
        SAME,  # confirmed by the values
        {OUTDOOR_PATH: 7.0},  # too little to confirm, nothing contradicts
    ],
)
async def test_an_icom_system_without_a_cloud_joins_after_the_comparison(
    hass, cloud_values
) -> None:
    snapshot = _icom_snapshot()
    client = _Client(SAME)
    _, binding_id, _ = _owner(hass, snapshot, client)
    cloud = _Cloud(cloud_values)
    proofs = await _verify(hass, snapshot, cloud)
    (target_id,) = snapshot.targets
    proof = proofs[GATEWAY]
    assert (proof.target_id, proof.gateway_id, proof.binding_id) == (
        target_id,
        GATEWAY,
        binding_id,
    )
    # Only the paths the gateway answered are asked of the cloud.
    assert set(cloud.paths) == set(SAME)


async def test_a_contradicting_icom_system_never_joins(hass) -> None:
    snapshot = _icom_snapshot()
    _owner(hass, snapshot, _Client(SAME))
    cloud = _Cloud({**SAME, HARDWARE_PATH: "other", OUTDOOR_PATH: 30.0})
    with pytest.raises(ConfigurationError, match="cloud_local_first_conflict"):
        await _verify(hass, snapshot, cloud)


async def test_an_icom_system_whose_access_does_not_run_cannot_join(hass) -> None:
    snapshot = _icom_snapshot()
    _owner(hass, snapshot, None)  # paused, stopped or not recognised
    cloud = _Cloud(SAME)
    with pytest.raises(
        ConfigurationError, match="cloud_local_first_local_unavailable"
    ):
        await _verify(hass, snapshot, cloud)
    assert not cloud.paths


async def test_an_icom_gateway_that_stops_answering_cannot_join(hass) -> None:
    snapshot = _icom_snapshot()
    client = _Client({**SAME, HARDWARE_PATH: IcomError(IcomProblem.CONNECT)})
    _owner(hass, snapshot, client)
    with pytest.raises(
        ConfigurationError, match="cloud_local_first_local_unavailable"
    ):
        await _verify(hass, snapshot, _Cloud(SAME))


async def test_a_cloud_limit_during_the_comparison_is_left_to_the_dialog(
    hass,
) -> None:
    snapshot = _icom_snapshot()
    _owner(hass, snapshot, _Client(SAME))
    with pytest.raises(RateLimited):
        await _verify(hass, snapshot, _Cloud(SAME, error=RateLimited(60)))


async def test_a_switched_off_icom_access_cannot_join(hass) -> None:
    snapshot = _icom_snapshot(enabled=False)
    _owner(hass, snapshot, _Client(SAME))
    with pytest.raises(
        ConfigurationError, match="cloud_local_first_local_unavailable"
    ):
        await _verify(hass, snapshot, _Cloud(SAME))


def test_the_builder_joins_the_icom_system_with_its_proof(hass) -> None:
    from custom_components.bosch_buderus_heating.cloud_configuration import (
        LocalFirstProof,
        _merge_targets,
        target_fingerprint,
    )

    snapshot = _icom_snapshot()
    data, options = snapshot.to_data(), snapshot.to_options()
    (target_id,) = data["targets"]
    (binding_id,) = [
        key for key, b in data["bindings"].items() if b["adapter"] == "k40_local"
    ]
    proof = LocalFirstProof(
        snapshot.owner_id,
        target_id,
        GATEWAY,
        binding_id,
        target_fingerprint(data["targets"][target_id]),
    )
    _merge_targets(
        hass,
        snapshot.owner_id,
        data,
        options,
        "cloud-new",
        {GATEWAY},
        set(),
        "",
        None,
        proofs={GATEWAY: proof},
    )
    target = data["targets"][target_id]
    assert target["kind"] == "pointt_object"
    assert {"namespace": "pointt_gateway", "value": GATEWAY} in [
        {key: item[key] for key in ("namespace", "value")}
        for item in target["identities"]
    ]
    # The iCom access stays bound to the same system.
    assert data["bindings"][binding_id]["target_id"] == target_id
    assert "local_plant" not in options["targets"][target_id]


def test_the_k40_way_stays_for_a_k40_system(hass) -> None:
    from tests.test_local_first_merge import stored
    from tests.test_local_first import local_first

    data, options = stored(local_first)
    snapshot = load_configuration("owner", data, options)
    target = data["bindings"]["local"]["target_id"]
    assert local_identity._running_icom_source(None, snapshot, target) is None

