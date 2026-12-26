"""MOD-01 ConfigurationModel: the stored configuration under every change
(plan 8.4; package OA-3, extended by OA-4b and OA-T1c).

The model keeps one stored entry (data, options, minor version) and changes
it the way the dialogs do: through the commands of access_commands and the
save of ConfigurationManagement (save_rules.checked_save: the projection
for the released versions, the loader and the save rules), and the way a
released version does (``legacy_edit``: switching a binding without any
projection or rule). After every step it checks, with rules of its own:

- INV-03: a save never adds a second active cloud to a plant (the relative
  rule); a refused save stores nothing; a save that adds nothing is never
  refused, also on an entry that already has two active clouds;
- INV-07 (OA-M-17): every stored entry loads in the loaders of 0.9.5 and
  0.9.6-beta.1;
- INV-18: loading stores nothing and gives the same answer every time;
- INV-20: a plant with a binding of the other cloud and none of the app
  cloud is marked ``local_plant``; the released versions then show it from
  its local readings, and so does this version while the other cloud does
  not serve it;
- INV-26: unknown fields of ``options.bindings`` stay;
- INV-32: a binding of an unknown role never serves;
- K06: version 4; minor version 2 until content of the other cloud (an
  access of it or a binding role) is saved, then 3, never lowered;
- SEN: of two active clouds of one plant the kind of smaller seniority serves;
- KEY (OA-4b): a new key of the Open Web API (``replace_key``, also while
  gateways are missing: they rest, the configuration keeps them) is one
  save that raises the key epoch by one and changes no binding; any other
  kind refuses the command;
- INV-41 (``crash_before_flush``, frame of OA-M-22): the state an access
  keeps beside the entry (the accesses of the request gate's store, written
  before the entry in the worst order) may hold an access the flushed entry
  does not have after a stop before the entry was flushed; the start
  cleanup (request_gate_store: the accesses of an entry of version 4) drops
  exactly those, a second cleanup changes nothing, the flushed entry loads.
  Most of this rule is frame: the model writes the side state itself, and
  "the start found the flushed entry" compares the flushed entry with its
  own load. Product code under test is the cleanup's set of accesses
  (gate_store_ids; a product mutant of it is killed) and the loader. The
  stop during ``replace_key`` keeps no key epoch beside the entry: the
  epoch in a side store is OA-M-22's;
- G3 (``second_entry_claims_gateway``, frame): a second entry that binds the
  same gateway loads in this version and the released loaders and leaves
  the first entry as it is; both name the gateway the same way
  (plant_gateway). The second entry is a deep copy, so "changed the first"
  finds only a loader that writes into its input (OA-T1c-S15); the content
  is the released loaders (as INV-07). The refusal of the second claim (G3
  of the cloud change) is OA-7: a strict xfail, OA-T1c-S26.

``switch_access`` covers switch_off/switch_on, ``legacy_edit`` the edits of
a released version (package OA-T1c).

No Home Assistant instance (R-15). The other cloud is the Open Web API, or
the test-only row ``dummy_cloud`` (``registered``, the extension probe of
AK-43): the code under test learns it only from the registry.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, ClassVar, Final
from unittest.mock import patch

from hypothesis import strategies as st
from hypothesis.stateful import precondition, rule

from custom_components.bosch_buderus_heating import access_behaviors, access_types
from custom_components.bosch_buderus_heating.access_commands import (
    plan_binding_enabled,
    plan_remove,
    plan_replace_key,
    plan_set_enabled,
)
from custom_components.bosch_buderus_heating.access_types import (
    AccessType,
    AdapterType,
)
from custom_components.bosch_buderus_heating.configuration import (
    ConfigurationError,
    ConfigurationSnapshot,
    JsonObject,
    load_configuration,
)
from custom_components.bosch_buderus_heating.plant_access import (
    plant_access,
    plant_gateway,
)
from custom_components.bosch_buderus_heating.request_gate_store import (
    _ids as gate_store_ids,
)
from custom_components.bosch_buderus_heating.save_rules import checked_save
from custom_components.bosch_buderus_heating.storage_compat import project_entry
from custom_components.bosch_buderus_heating.storage_shape import stored_object
from tests.helpers import legacy_loader
from tests.models.framework import ModelMachine
from tests.test_configuration import OWNER, proposed

KEY: Final = "synthetic-open-web-api-key"
NEW_KEY: Final = "synthetic-open-web-api-key-2"
# The access and binding of the other cloud, and of the local access.
WEB: Final = "web"
LOCAL: Final = "local"
APP_KIND: Final = "singlekey_cloud"
APP_ADAPTER: Final = "pointt"
LOCAL_ADAPTER: Final = "k40_local"
APP_SENIORITY: Final = 10
# An unknown field in options.bindings (INV-26).
FUTURE: Final = "future_field"
FUTURE_VALUE: Final = {"kept": 1}
# The roles a binding gets in the model: known, of the backup access, of a
# later version; None removes it.
ROLES: Final = (None, "primary", "reserve", "later_role")


@dataclass(frozen=True, slots=True)
class OtherCloud:
    """The second cloud of a heating plant, as the model knows it."""

    kind: str
    adapter: str
    credentials: Mapping[str, Any]
    seniority: int
    min_minor: int


OPEN_WEB_API: Final = OtherCloud(
    "open_web_api", "open_web_api", MappingProxyType({"api_key": KEY}), 20, 3
)
# A row that exists only in tests (plan 3.3 "Probe im Test", AK-43).
DUMMY_CLOUD: Final = OtherCloud(
    "dummy_cloud",
    "dummy_cloud",
    MappingProxyType({"secret": "synthetic-dummy-secret"}),
    30,
    3,
)


def check_dummy_secret(raw: JsonObject, minor_version: int) -> None:
    """The credential check of the test-only row: a secret, not empty."""
    del minor_version
    secret = stored_object(raw.get("credentials")).get("secret")
    if not isinstance(secret, str) or not secret:
        raise ConfigurationError("invalid_credentials")


def dummy_row(cloud: OtherCloud = DUMMY_CLOUD) -> AccessType:
    """The registry row of the test-only cloud: data only, like every row."""
    return AccessType(
        kind=cloud.kind,
        role_in_plant="cloud",
        adapters=MappingProxyType(
            {
                cloud.adapter: AdapterType(
                    family="pointt", namespaces=("pointt_gateway",), heating=True
                )
            }
        ),
        target_kinds=("pointt_object", "local_installation"),
        credentials_schema="dummy_secret",
        driver_factory="dummy",
        max_per_entry=1,
        seniority=cloud.seniority,
        min_minor=cloud.min_minor,
        forget_adapters=(cloud.adapter,),
        offered=False,
    )


@contextmanager
def registered(cloud: OtherCloud = DUMMY_CLOUD) -> Iterator[AccessType]:
    """The registry with the row of a test-only cloud and its credential
    check; nothing else of the integration changes."""
    row = dummy_row(cloud)
    rows = MappingProxyType({**access_types.ACCESS_TYPES, cloud.kind: row})
    adapters = MappingProxyType(
        {
            **access_types._ADAPTERS,
            cloud.adapter: (cloud.kind, row.adapters[cloud.adapter]),
        }
    )
    checks = MappingProxyType(
        {**access_behaviors.CREDENTIAL_CHECKS, "dummy_secret": check_dummy_secret}
    )
    with (
        patch.object(access_types, "ACCESS_TYPES", rows),
        patch.object(access_types, "_ADAPTERS", adapters),
        patch.object(access_behaviors, "ACCESS_TYPES", rows),
        patch.object(access_behaviors, "CREDENTIAL_CHECKS", checks),
    ):
        yield row


# ------------------------------------------------------------ the entries
def plant_target(data: JsonObject) -> str:
    """The first target with a cloud identity of a gateway."""
    targets: dict[str, Any] = data["targets"]  # type: ignore[assignment]
    return next(
        key
        for key, target in targets.items()
        if any(item["namespace"] == "pointt_gateway" for item in target["identities"])
    )


def add_other(
    data: JsonObject,
    options: JsonObject,
    cloud: OtherCloud = OPEN_WEB_API,
    *,
    enabled: bool = True,
    binding_enabled: bool = True,
    namespace: str = "pointt_gateway",
    role: str | None = None,
) -> str:
    """Add an access of the other cloud bound to the plant, as the planned
    setup stores it (plan 3.17); returns the target."""
    target_id = plant_target(data)
    target: dict[str, Any] = data["targets"][target_id]  # type: ignore[index]
    gateway = next(
        item["value"]
        for item in target["identities"]
        if item["namespace"] == "pointt_gateway"
    )
    locator = {"namespace": namespace, "value": gateway}
    if not any(item["namespace"] == namespace for item in target["identities"]):
        target["identities"].append({**locator, "evidence": "synthetic_reference"})
    data["connections"][WEB] = {  # type: ignore[index]
        "kind": cloud.kind,
        "auth_epoch": 0,
        "config_revision": 0,
        "credentials": dict(cloud.credentials),
    }
    data["bindings"][WEB] = {  # type: ignore[index]
        "connection_id": WEB,
        "target_id": target_id,
        "adapter": cloud.adapter,
        "locator": locator,
        "link_evidence": {"basis": "authenticated_listing", "contract": None},
    }
    options["connections"][WEB] = {  # type: ignore[index]
        "enabled": enabled,
        "polling_profile": "standard",
        "key_expiry": "2027-03-24",
    }
    setting: dict[str, Any] = {"enabled": binding_enabled}
    if role is not None:
        setting["role"] = role
    options["bindings"][WEB] = setting  # type: ignore[index]
    options["targets"][target_id]["read_order"].append(WEB)  # type: ignore[index]
    return target_id


def add_local_access(data: JsonObject, options: JsonObject) -> str:
    """Add the local access of the plant (tests.test_configuration.add_local,
    also when the plant keeps its local identity from before)."""
    target_id = plant_target(data)
    target: dict[str, Any] = data["targets"][target_id]  # type: ignore[index]
    gateway = next(
        item["value"]
        for item in target["identities"]
        if item["namespace"] == "pointt_gateway"
    )
    identity = {"namespace": "local_system_gateway", "value": gateway}
    if not any(
        item["namespace"] == "local_system_gateway" for item in target["identities"]
    ):
        target["identities"].append({**identity, "evidence": "synthetic_reference"})
    data["connections"][LOCAL] = {  # type: ignore[index]
        "kind": "k40_local",
        "auth_epoch": 0,
        "config_revision": 1,
        "credentials": {"token": "synthetic-local", "scope": ["open_api.read"]},
        "endpoint": {
            "host": "mx400.example.invalid",
            "port": 443,
            "transport": "https_local_api",
        },
    }
    data["bindings"][LOCAL] = {  # type: ignore[index]
        "connection_id": LOCAL,
        "target_id": target_id,
        "adapter": LOCAL_ADAPTER,
        "locator": identity,
        "link_evidence": {"basis": "synthetic_reference", "contract": "draft"},
    }
    options["connections"][LOCAL] = {"enabled": True}  # type: ignore[index]
    options["bindings"][LOCAL] = {"enabled": True}  # type: ignore[index]
    options["targets"][target_id]["read_order"].insert(0, LOCAL)  # type: ignore[index]
    return target_id


def app_ids(data: JsonObject) -> tuple[str, str] | None:
    """The app cloud's access and its binding of the plant, if any."""
    connections: dict[str, Any] = data["connections"]  # type: ignore[assignment]
    bindings: dict[str, Any] = data["bindings"]  # type: ignore[assignment]
    for key, connection in connections.items():
        if connection["kind"] == APP_KIND:
            return key, next(
                bid for bid, item in bindings.items() if item["connection_id"] == key
            )
    return None


def drop_app(data: JsonObject, options: JsonObject) -> None:
    """Remove the app cloud's access and bindings from the stored entry."""
    found = app_ids(data)
    if found is None:
        return
    cloud, _ = found
    bindings: dict[str, Any] = data["bindings"]  # type: ignore[assignment]
    for key in [k for k, item in bindings.items() if item["connection_id"] == cloud]:
        del bindings[key]
        del options["bindings"][key]  # type: ignore[union-attr]
        for target in options["targets"].values():  # type: ignore[union-attr]
            if key in target["read_order"]:
                target["read_order"].remove(key)
    del data["connections"][cloud]  # type: ignore[union-attr]
    del options["connections"][cloud]  # type: ignore[union-attr]


def stored_entry(
    shape: str, cloud: OtherCloud = OPEN_WEB_API, **other: Any
) -> tuple[JsonObject, JsonObject]:
    """An entry as this version stores a new one: ``shape`` names its
    accesses (A app cloud, O the other cloud, L local), for example "OL" or
    "AO"; ``other``: the arguments of ``add_other``. Projected as the setup
    flow stores it (no removed access, so only the marks of INV-20)."""
    data, options = proposed()
    if "L" in shape:
        add_local_access(data, options)
    if "O" in shape:
        add_other(data, options, cloud, **other)
    if "A" not in shape:
        drop_app(data, options)
    data, options, _ = project_entry(None, data, options, 2)
    return data, options


def legacy_shown_alone(data: JsonObject, options: JsonObject) -> dict[str, bool]:
    """Per target, whether 0.9.5 and 0.9.6-beta.1 show it from its local
    readings without a cloud (their target_view_gateways: the mark, no
    binding of the app cloud's adapter, switched on or off, a gateway and a
    switched-on local access; connection_runtime.py:626-637 of v0.9.5)."""
    bindings: dict[str, Any] = data["bindings"]  # type: ignore[assignment]
    targets: dict[str, Any] = data["targets"]  # type: ignore[assignment]
    target_options: dict[str, Any] = options["targets"]  # type: ignore[assignment]
    binding_options: dict[str, Any] = options["bindings"]  # type: ignore[assignment]
    connection_options: dict[str, Any] = options["connections"]  # type: ignore[assignment]
    result: dict[str, bool] = {}
    for target_id, target in targets.items():
        marked = target_options.get(target_id, {}).get("local_plant") is True
        app = any(
            item["target_id"] == target_id and item["adapter"] == APP_ADAPTER
            for item in bindings.values()
        )
        local = any(
            item["target_id"] == target_id
            and item["adapter"] == LOCAL_ADAPTER
            and binding_options[key].get("enabled") is True
            and connection_options[item["connection_id"]].get("enabled") is True
            for key, item in bindings.items()
        )
        result[target_id] = (
            marked
            and not app
            and local
            and plant_gateway(target["kind"], target) is not None
        )
    return result


def legacy_readable(data: JsonObject, options: JsonObject, minor: int) -> bool:
    """Whether both released loaders read the entry (OA-M-17)."""
    return all(
        legacy_loader.load_entry(
            tag, OWNER, data, options, version=4, minor_version=minor
        )[0]
        == "ok"
        for tag in legacy_loader.TAGS
    )


SECOND_OWNER: Final = "synthetic-second-entry"


@dataclass(frozen=True)
class _StoredEntry:
    """What the start cleanup reads of a config entry."""

    version: int
    data: Mapping[str, Any]


# --------------------------------------------------------------- the model
class ConfigurationModel(ModelMachine):
    """MOD-01 (see the module docstring)."""

    model_id = "MOD-01"
    cloud: ClassVar[OtherCloud] = OPEN_WEB_API
    claims: ClassVar[dict[str, str]] = {
        "INV-03": "a save adds no second active cloud; a refusal stores nothing",
        "INV-07": "every stored entry loads in the released loaders",
        "INV-18": "loading stores nothing",
        "INV-20": "a plant with only the other cloud is marked and shown locally",
        "INV-26": "unknown fields of options.bindings stay",
        "INV-32": "a binding of an unknown role never serves",
        "K06": "version 4, minor 2 until other-cloud content, then 3",
        "SEN": "of two active clouds the senior kind serves",
        "INV-41": "a stop before the flush leaves no access state without access",
        "G3": "a second entry on the gateway loads and leaves the first as it is",
        "KEY": "a new key raises the epoch by one and changes no binding",
    }

    def __init__(self) -> None:
        super().__init__()
        data, options = proposed()
        for setting in options["bindings"].values():  # type: ignore[union-attr]
            setting[FUTURE] = deepcopy(FUTURE_VALUE)
        found = app_ids(data)
        assert found is not None
        cloud, binding = found
        self.app_template = (
            deepcopy(data["connections"][cloud]),  # type: ignore[index]
            deepcopy(data["bindings"][binding]),  # type: ignore[index]
            deepcopy(options["connections"][cloud]),  # type: ignore[index]
            deepcopy(options["bindings"][binding]),  # type: ignore[index]
            cloud,
            binding,
        )
        self.with_future = {binding}
        self.data, self.options, self.minor = data, options, 2
        self.raised = False
        self.refused = 0
        # What is on the disk (the entry after its last flush) and the
        # accesses with state beside the entry (INV-41).
        self.flushed = (deepcopy(data), deepcopy(options), 2)
        self.side: set[str] = set(data["connections"])  # type: ignore[arg-type]
        self._check_all()

    # ---------------------------------------------------------- helpers
    def snapshot(self) -> ConfigurationSnapshot:
        return load_configuration(
            OWNER, self.data, self.options, minor_version=self.minor
        )

    def heating(self, adapter: str) -> bool:
        return adapter in (APP_ADAPTER, self.cloud.adapter)

    def competing(self, data: JsonObject, options: JsonObject) -> frozenset[str]:
        """The model's own rule: per plant, the cloud bindings that would
        serve it (switched on, access on, primary role); two or more compete."""
        per_target: dict[str, list[str]] = {}
        bindings: dict[str, Any] = data["bindings"]  # type: ignore[assignment]
        for key, item in bindings.items():
            setting = options["bindings"][key]  # type: ignore[index]
            access = options["connections"][item["connection_id"]]  # type: ignore[index]
            if (
                self.heating(item["adapter"])
                and setting.get("enabled") is True
                and access.get("enabled") is True
                and setting.get("role", "primary") == "primary"
            ):
                per_target.setdefault(item["target_id"], []).append(key)
        return frozenset(
            key for keys in per_target.values() if len(keys) > 1 for key in keys
        )

    def seniority(self, adapter: str) -> int:
        return APP_SENIORITY if adapter == APP_ADAPTER else self.cloud.seniority

    def content_of_other_cloud(self, data: JsonObject, options: JsonObject) -> bool:
        connections: dict[str, Any] = data["connections"]  # type: ignore[assignment]
        settings: dict[str, Any] = options["bindings"]  # type: ignore[assignment]
        return any(
            item["kind"] == self.cloud.kind for item in connections.values()
        ) or any("role" in setting for setting in settings.values())

    def save(self, data: JsonObject, options: JsonObject) -> bool:
        """What ConfigurationManagement._save does with a change; True when
        it was stored."""
        before = self.snapshot()
        stored = (deepcopy(self.data), deepcopy(self.options), self.minor)
        data["revision"] = before.revision + 1
        new = self.competing(data, options) - self.competing(self.data, self.options)
        try:
            snapshot, minor = checked_save(
                before, deepcopy(data), deepcopy(options), self.minor
            )
        except ConfigurationError as error:
            self.refused += 1
            self.step(f"  refused: {error}")
            self.check(
                "INV-03",
                bool(new) and str(error) == "two_cloud_accesses",
                f"refused with {error}, new competing bindings {sorted(new)}",
            )
            self.check(
                "INV-03",
                (self.data, self.options, self.minor) == stored,
                "a refused save changed the entry",
            )
            return False
        self.check("INV-03", not new, f"stored new competing bindings {sorted(new)}")
        self.check("K06", minor >= self.minor, f"minor {self.minor} -> {minor}")
        self.data, self.options, self.minor = (
            snapshot.to_data(),
            snapshot.to_options(),
            minor,
        )
        self.raised = self.raised or self.content_of_other_cloud(
            self.data, self.options
        )
        self.flush()
        return True

    def flush(self) -> None:
        """The entry reaches the disk; the state of a removed access goes with
        it, a new access has its state (request_gate_store: "they go with the
        access or the entry")."""
        self.flushed = (deepcopy(self.data), deepcopy(self.options), self.minor)
        self.side = set(self.data["connections"])  # type: ignore[arg-type]

    def ids(self, which: str) -> tuple[str, str] | None:
        """(access, binding) of "app", "web" or "local", if present."""
        if which == "app":
            return app_ids(self.data)
        return (which, which) if which in self.data["connections"] else None  # type: ignore[operator]

    # ---------------------------------------------------------- rules
    def present(self, *names: str) -> list[str]:
        return [name for name in names if self.ids(name) is not None]

    @precondition(lambda self: self.ids(WEB) is None)
    @rule(access_on=st.booleans(), binding_on=st.booleans())
    def add_cloud(self, access_on: bool, binding_on: bool) -> None:
        self.step(f"add_cloud(access_on={access_on}, binding_on={binding_on})")
        data, options = deepcopy(self.data), deepcopy(self.options)
        add_other(
            data, options, self.cloud, enabled=access_on, binding_enabled=binding_on
        )
        self.save(data, options)
        self._check_all()

    @precondition(lambda self: self.ids("app") is None)
    @rule(access_on=st.booleans())
    def add_app(self, access_on: bool) -> None:
        self.step(f"add_app(access_on={access_on})")
        data, options = deepcopy(self.data), deepcopy(self.options)
        connection, binding, connection_option, binding_option, cid, bid = deepcopy(
            self.app_template
        )
        binding["target_id"] = plant_target(data)
        data["connections"][cid] = connection  # type: ignore[index]
        data["bindings"][bid] = binding  # type: ignore[index]
        options["connections"][cid] = {**connection_option, "enabled": access_on}  # type: ignore[index]
        options["bindings"][bid] = binding_option  # type: ignore[index]
        options["targets"][binding["target_id"]]["read_order"].append(bid)  # type: ignore[index]
        self.with_future.add(bid)
        self.save(data, options)
        self._check_all()

    @precondition(lambda self: self.ids(LOCAL) is None)
    @rule()
    def add_local(self) -> None:
        self.step("add_local()")
        data, options = deepcopy(self.data), deepcopy(self.options)
        add_local_access(data, options)
        self.save(data, options)
        self._check_all()

    @precondition(lambda self: self.present("app", WEB, LOCAL))
    @rule(data=st.data())
    def remove(self, data: st.DataObject) -> None:
        self.remove_access(data.draw(st.sampled_from(self.present("app", WEB, LOCAL))))

    def remove_access(self, which: str) -> bool:
        found = self.ids(which)
        assert found is not None
        self.step(f"remove({which})")
        change = plan_remove(self.snapshot(), found[0])
        stored = self.save(change.data, change.options)
        self._check_all()
        return stored

    @precondition(lambda self: self.present("app", WEB, LOCAL))
    @rule(data=st.data(), on=st.booleans())
    def switch_access(self, data: st.DataObject, on: bool) -> None:
        self.switch_access_to(
            data.draw(st.sampled_from(self.present("app", WEB, LOCAL))), on
        )

    def switch_access_to(self, which: str, on: bool) -> bool:
        found = self.ids(which)
        assert found is not None
        self.step(f"switch_access({which}, {on})")
        change = plan_set_enabled(self.snapshot(), found[0], on)
        stored = self.save(change.data, change.options)
        self._check_all()
        return stored

    @precondition(lambda self: self.present("app", WEB, LOCAL))
    @rule(data=st.data(), on=st.booleans())
    def switch_binding(self, data: st.DataObject, on: bool) -> None:
        self.switch_binding_to(
            data.draw(st.sampled_from(self.present("app", WEB, LOCAL))), on
        )

    def switch_binding_to(self, which: str, on: bool) -> bool:
        found = self.ids(which)
        assert found is not None
        self.step(f"switch_binding({which}, {on})")
        change = plan_binding_enabled(self.snapshot(), found[0], found[1], on)
        stored = self.save(change.data, change.options)
        self._check_all()
        return stored

    @precondition(lambda self: self.present("app", WEB))
    @rule(data=st.data(), role=st.sampled_from(ROLES))
    def set_role(self, data: st.DataObject, role: str | None) -> None:
        self.set_role_to(data.draw(st.sampled_from(self.present("app", WEB))), role)

    def set_role_to(self, which: str, role: str | None) -> bool:
        found = self.ids(which)
        assert found is not None
        self.step(f"set_role({which}, {role})")
        changed, options = deepcopy(self.data), deepcopy(self.options)
        setting = options["bindings"][found[1]]  # type: ignore[index]
        if role is None:
            setting.pop("role", None)
        else:
            setting["role"] = role
        stored = self.save(changed, options)
        self._check_all()
        return stored

    @precondition(lambda self: self.ids(WEB) is not None)
    @rule(validity=st.sampled_from(("7", "90", "365", "never", "unknown")))
    def replace_key(self, validity: str) -> None:
        self.replace_key_with(validity)

    def replace_key_with(self, validity: str) -> bool:
        """OA-4b: the command of a new key (the dialog has checked it and
        the missing gateways were confirmed); True when it was stored."""
        self.step(f"replace_key({validity})")
        before = self.snapshot()
        expiry = None if validity == "never" else "2027-03-26"
        try:
            change = plan_replace_key(
                before, WEB, NEW_KEY, key_expiry=expiry, key_validity=validity
            )
        except ConfigurationError as error:
            self.check(
                "KEY",
                self.cloud is not OPEN_WEB_API
                and str(error) == "unsupported_connection",
                f"refused with {error}",
            )
            self._check_all()
            return False
        stored = self.save(change.data, change.options)
        after = self.snapshot()
        self.check("KEY", stored, "a new key was refused")
        self.check(
            "KEY",
            after.connections[WEB].auth_epoch == before.connections[WEB].auth_epoch + 1,
            "the key epoch did not rise by one",
        )
        self.check(
            "KEY",
            after.to_data()["bindings"] == before.to_data()["bindings"]
            and after.to_options()["bindings"] == before.to_options()["bindings"],
            "a new key changed a binding",
        )
        self._check_all()
        return stored

    @rule()
    def unchanged_save(self) -> None:
        """A save that changes nothing of the accesses (any other setting)."""
        self.step("unchanged_save()")
        snapshot = self.snapshot()
        stored = self.save(snapshot.to_data(), snapshot.to_options())
        self.check("INV-03", stored, "a save that adds nothing was refused")
        self._check_all()

    @precondition(
        lambda self: (
            self.present("app", WEB)
            and legacy_readable(self.data, self.options, self.minor)
        )
    )
    @rule(data=st.data(), on=st.booleans())
    def legacy_edit(self, data: st.DataObject, on: bool) -> None:
        """A released version switches a binding of the plant ("Systems" of
        the access menu, set_targets_enabled) and stores the entry as it
        is: no projection, no rule of this version."""
        which = data.draw(st.sampled_from(self.present("app", WEB)))
        self.edit_as_released_version(which, on)

    def edit_as_released_version(self, which: str, on: bool) -> None:
        found = self.ids(which)
        assert found is not None
        self.step(f"legacy_edit({which}, {on})")
        options = deepcopy(self.options)
        options["bindings"][found[1]]["enabled"] = on  # type: ignore[index]
        data = deepcopy(self.data)
        data["revision"] = int(data["revision"]) + 1  # type: ignore[call-overload]
        self.data, self.options = data, options
        self._check_all()

    @rule(action=st.sampled_from(("add_cloud", "add_local", "remove", "replace_key")))
    def crash_before_flush(self, action: str) -> None:
        """A change of the accesses is decided and the state of its accesses
        written; Home Assistant stops before the entry is flushed. At the
        start the entry is the flushed one and the cleanup runs."""
        self.crash(action)

    def crash(self, action: str) -> None:
        self.step(f"crash_before_flush({action})")
        data, options = deepcopy(self.data), deepcopy(self.options)
        if action == "add_cloud" and self.ids(WEB) is None:
            add_other(data, options, self.cloud)
        elif action == "add_local" and self.ids(LOCAL) is None:
            add_local_access(data, options)
        elif (
            action == "replace_key"
            and self.ids(WEB) is not None
            and self.cloud is OPEN_WEB_API
        ):
            change = plan_replace_key(
                self.snapshot(), WEB, NEW_KEY, key_expiry=None, key_validity="never"
            )
            data, options = change.data, change.options
        elif present := self.present("app", WEB, LOCAL):
            found = self.ids(present[0])
            assert found is not None
            change = plan_remove(self.snapshot(), found[0])
            data, options = change.data, change.options
        # The worst order: the state of the new accesses first.
        self.side |= set(data["connections"])  # type: ignore[arg-type]
        self.data, self.options, self.minor = deepcopy(self.flushed)
        self.raised = self.minor == 3
        written = set(self.side)
        first = self.cleanup()
        second = self.cleanup()
        accesses = set(self.data["connections"])  # type: ignore[arg-type]
        self.check("INV-41", first <= accesses, sorted(first - accesses))
        self.check("INV-41", second == first, "a second cleanup changed the state")
        flushed = load_configuration(
            OWNER, self.flushed[0], self.flushed[1], minor_version=self.flushed[2]
        )
        self.check(
            "INV-41",
            self.snapshot().to_data() == flushed.to_data(),
            "the start found another entry than the flushed one (key, epoch)",
        )
        self.check(
            "INV-41",
            accesses & written <= first,
            "the cleanup dropped the state of an access the entry has",
        )
        self.restart()

    def cleanup(self) -> set[str]:
        """The start cleanup of the request gate's store for this entry."""
        entry = _StoredEntry(4, self.data)
        known = gate_store_ids(entry, "connections")  # type: ignore[arg-type]
        if known is not None:
            self.side &= known
        return set(self.side)

    @precondition(lambda self: self.plant_gateway() is not None)
    @rule()
    def second_entry_claims_gateway(self) -> None:
        """A second entry binds the gateway of the plant (a second setup of
        the same key or app account)."""
        self.claim_twice()

    def plant_gateway(self) -> str | None:
        targets: dict[str, Any] = self.data["targets"]  # type: ignore[assignment]
        target = targets[plant_target(self.data)]
        return plant_gateway(target["kind"], target)

    def claim_twice(self) -> None:
        self.step("second_entry_claims_gateway()")
        first = (deepcopy(self.data), deepcopy(self.options), self.minor)
        second = load_configuration(
            SECOND_OWNER,
            deepcopy(self.data),
            deepcopy(self.options),
            minor_version=self.minor,
        )
        targets: dict[str, Any] = second.to_data()["targets"]  # type: ignore[assignment]
        named = {plant_gateway(item["kind"], item) for item in targets.values()}
        self.check("G3", self.plant_gateway() in named, f"{named}")
        self.check(
            "G3",
            all(
                legacy_loader.load_entry(
                    tag,
                    SECOND_OWNER,
                    second.to_data(),
                    second.to_options(),
                    version=4,
                    minor_version=self.minor,
                )[0]
                == "ok"
                for tag in legacy_loader.TAGS
            ),
            "a released loader refuses the second entry",
        )
        self.check(
            "G3",
            (self.data, self.options, self.minor) == first,
            "the second entry changed the first",
        )
        self._check_all()

    @rule()
    def restart(self) -> None:
        """Home Assistant starts again: the entry is loaded, nothing stored."""
        self.step("restart()")
        first, second = self.snapshot(), self.snapshot()
        self.check(
            "INV-18",
            first.to_data() == second.to_data() == self.data
            and first.to_options() == second.to_options() == self.options,
            "loading changed the entry",
        )
        self._check_all()

    # ------------------------------------------------------ invariants
    def _check_all(self) -> None:
        snapshot = self.snapshot()
        self.check("K06", snapshot.version == 4, snapshot.version)
        self.check(
            "K06",
            self.minor == (3 if self.raised else 2),
            f"minor {self.minor}, other-cloud content saved: {self.raised}",
        )
        self.check(
            "INV-07",
            legacy_readable(self.data, self.options, self.minor),
            "a released loader refuses the entry",
        )
        self.check(
            "INV-18",
            snapshot.to_data() == self.data and snapshot.to_options() == self.options,
            "loading changed the entry",
        )
        settings: dict[str, Any] = self.options["bindings"]  # type: ignore[assignment]
        for key in self.with_future & set(settings):
            self.check("INV-26", settings[key].get(FUTURE) == FUTURE_VALUE, key)
        accesses = plant_access(snapshot)
        alone = legacy_shown_alone(self.data, self.options)
        bindings: dict[str, Any] = self.data["bindings"]  # type: ignore[assignment]
        competing = self.competing(self.data, self.options)
        for target_id, access in accesses.items():
            linked = {
                key: item
                for key, item in bindings.items()
                if item["target_id"] == target_id
            }
            adapters = {item["adapter"] for item in linked.values()}
            if access.active_cloud is not None:
                role = settings[access.active_cloud].get("role", "primary")
                self.check("INV-32", role == "primary", access.active_cloud)
            serving = [key for key in linked if key in competing]
            if serving:
                senior = min(
                    serving, key=lambda key: self.seniority(linked[key]["adapter"])
                )
                self.check(
                    "SEN",
                    access.conflict and access.active_cloud == senior,
                    f"{access.active_cloud} serves instead of {senior}",
                )
            if self.cloud.adapter not in adapters or APP_ADAPTER in adapters:
                continue
            marked = (
                self.options["targets"][target_id].get("local_plant") is True  # type: ignore[index]
            )
            self.check("INV-20", marked, f"{target_id} is not marked")
            local = access.local is not None
            self.check("INV-20", alone[target_id] == local, f"old view of {target_id}")
            if local:
                expected = "cloud" if access.active_cloud is not None else "local_plant"
                self.check(
                    "INV-20",
                    access.view_mode == expected,
                    f"{target_id}: {access.view_mode}, expected {expected}",
                )


class DummyCloudModel(ConfigurationModel):
    """MOD-01 with the test-only row ``dummy_cloud`` instead of the Open Web
    API (run inside ``registered()``)."""

    cloud = DUMMY_CLOUD
