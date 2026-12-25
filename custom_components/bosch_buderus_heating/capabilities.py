"""What a gateway and a plant view can do (Plan 3.5).

There is one system of capabilities. ``GatewayCapabilities`` says what a
gateway offers through the active access: the paths it reads and writes and
the functions of the gateway. For the app cloud "offered" is "known" (the
behaviour of today): every path the catalog, the inventory or a description
knows is offered, and every offered path may be written.
``ViewCapabilities`` is one plant view: the gateway's capabilities with the
way the plant is shown (``PlantAccess``) and the functions of the cloud
account behind it. The flags the other modules read from a coordinator by
name (``read_only_view``, ``reads_gateway_tree``, ``without_cloud``,
``for_switched_off_cloud``) are derived from it (``ViewFlags``); nothing
sets them on their own.

Guards ask ``offers(path)``; a path the active access does not offer counts
as never reported. The dialogs and actions ask per plant
(``capable_coordinators``, ``cloud_only_actions.refuse_unless``), never the
kind of access.

No Home Assistant import here: the module runs without Home Assistant.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from enum import Enum, StrEnum, auto
from typing import Final


class ViewSource(Enum):
    """Where a plant view takes its readings from."""

    # A cloud binding of the plant.
    CLOUD = auto()
    # P49b: the local readings alone (a read-only view, never a request).
    LOCAL_READINGS = auto()
    # P16b: the gateway's whole tree, read through its local access.
    GATEWAY_TREE = auto()


class AccessBlock(StrEnum):
    """Why a readable value cannot be changed through the active access.

    The reasons are an open list (OA-RES adds the one of the backup access);
    today the only one is the kind of access itself.
    """

    ACCESS_KIND = "blocked_by_access"


@dataclass(frozen=True, slots=True)
class GatewayCapabilities:
    """What one gateway offers through the active access (Plan 3.5).

    ``paths_read``/``paths_write``: None offers every known path, as the app
    cloud does; a set offers only its paths. ``features``: the functions of
    the gateway.
    """

    paths_read: frozenset[str] | None = None
    paths_write: frozenset[str] | None = None
    features: frozenset[str] = frozenset()

    def offers(self, path: str) -> bool:
        """Whether the active access delivers this path."""
        return self.paths_read is None or path in self.paths_read

    def writes(self, path: str) -> bool:
        """Whether the active access takes a change of this path."""
        return self.offers(path) and (
            self.paths_write is None or path in self.paths_write
        )

    def offered[T](self, readings: Mapping[str, T]) -> dict[str, T]:
        """The readings of offered paths only."""
        return {path: value for path, value in readings.items() if self.offers(path)}


# The app cloud: offered is known.
APP_GATEWAY: Final = GatewayCapabilities()


@dataclass(frozen=True, slots=True)
class ViewCapabilities:
    """What one plant view can do: ``PlantAccess`` x ``GatewayCapabilities``.

    ``account_features``: the functions of the cloud account behind the
    view (the registry's ``account_features``); None does not restrict them
    (the app cloud, as today); an empty set: no cloud account at all.
    ``source``: where the view reads. ``switched_off_cloud``: built for a
    plant whose cloud access is switched off (X152).
    """

    gateway: GatewayCapabilities = APP_GATEWAY
    account_features: frozenset[str] | None = None
    source: ViewSource = ViewSource.CLOUD
    switched_off_cloud: bool = False

    @property
    def read_only_view(self) -> bool:
        """P49b: a view from local readings alone: never writes, never
        requests."""
        return self.source is ViewSource.LOCAL_READINGS

    @property
    def reads_gateway_tree(self) -> bool:
        """P16b.1: a plant read in full through the local access of its
        gateway."""
        return self.source is ViewSource.GATEWAY_TREE

    @property
    def without_cloud(self) -> bool:
        """P16b: the plant has no cloud account; the actions only the cloud
        carries out say so."""
        return self.account_features is not None and not self.account_features

    def offers(self, path: str) -> bool:
        """Whether the active access delivers this path."""
        return self.gateway.offers(path)

    def lacks(self, feature: str | None) -> bool:
        """Whether the view has a cloud account that does not carry this
        function (a plant without any cloud account does not lack it: its
        dialogs and actions say that a cloud account is needed)."""
        return (
            feature is not None
            and bool(self.account_features)
            and feature not in (self.account_features or ())
        )

    def carries(self, feature: str | None = None) -> bool:
        """Whether a function of the cloud account goes through this view;
        ``None`` asks for the account itself."""
        return not self.without_cloud and not self.lacks(feature)

    def blocked_by_access(self, path: str) -> AccessBlock | None:
        """Why a readable path cannot be changed through the active access;
        None when it can (always for the app cloud)."""
        if self.gateway.offers(path) and not self.gateway.writes(path):
            return AccessBlock.ACCESS_KIND
        return None


# The view of a plant through the app cloud.
APP_VIEW: Final = ViewCapabilities()
# P49b: the read-only view of a plant from its local readings.
LOCAL_READINGS_VIEW: Final = ViewCapabilities(source=ViewSource.LOCAL_READINGS)
# P16b: a plant without a cloud account, read through its gateway's tree.
GATEWAY_TREE_VIEW: Final = ViewCapabilities(
    account_features=frozenset(), source=ViewSource.GATEWAY_TREE
)


def view_capabilities(owner: object) -> ViewCapabilities:
    """The capabilities of a view; those of the app cloud for an owner
    without any (an air conditioner or wallbox coordinator, a test double)."""
    found = getattr(owner, "view_capabilities", None)
    return found if isinstance(found, ViewCapabilities) else APP_VIEW


def offers(owner: object, path: str) -> bool:
    """Whether the active access of a view delivers this path."""
    return view_capabilities(owner).offers(path)


def capable_coordinators[T](
    coordinators: Iterable[T], feature: str | None = None
) -> tuple[T, ...]:
    """The coordinators that do not lack a function of the cloud account
    (``None``: none lacks the account itself), in their order; one without
    any cloud account stays, its dialog or action says so."""
    return tuple(
        item for item in coordinators if not view_capabilities(item).lacks(feature)
    )


class ViewFlags:
    """The flags of a coordinator, derived from its ``view_capabilities``.

    A class or an instance sets only ``view_capabilities``; assigning a
    flag replaces the capabilities with ones that have it.
    """

    view_capabilities: ViewCapabilities = APP_VIEW

    @property
    def read_only_view(self) -> bool:
        return self.view_capabilities.read_only_view

    @read_only_view.setter
    def read_only_view(self, value: bool) -> None:
        current = self.view_capabilities.source
        if value:
            current = ViewSource.LOCAL_READINGS
        elif current is ViewSource.LOCAL_READINGS:
            current = ViewSource.CLOUD
        self.view_capabilities = replace(self.view_capabilities, source=current)

    @property
    def reads_gateway_tree(self) -> bool:
        return self.view_capabilities.reads_gateway_tree

    @property
    def without_cloud(self) -> bool:
        return self.view_capabilities.without_cloud

    @without_cloud.setter
    def without_cloud(self, value: bool) -> None:
        features = frozenset[str]() if value else None
        self.view_capabilities = replace(
            self.view_capabilities, account_features=features
        )

    @property
    def for_switched_off_cloud(self) -> bool:
        return self.view_capabilities.switched_off_cloud

    @for_switched_off_cloud.setter
    def for_switched_off_cloud(self, value: bool) -> None:
        self.view_capabilities = replace(
            self.view_capabilities, switched_off_cloud=value
        )

    def offers(self, path: str) -> bool:
        """Whether the active access delivers this path (Plan 3.5)."""
        return self.view_capabilities.offers(path)
