"""X16: which entities have to look again after a pass of local readings."""

from __future__ import annotations

from collections.abc import Callable, Hashable, Iterable
from typing import Any, cast


def follow_clock(coordinator: Any, update: Callable[[], None]) -> Callable[[], None]:
    """X120: ``update`` also after a cloud cycle without news.

    Such a cycle notifies only these listeners: entities and monitors whose
    state changes with the clock alone (a holiday that starts, a tariff hour,
    a time window). Returns the function that ends it; a coordinator without
    such cycles gives one that does nothing.
    """
    add = getattr(coordinator, "async_add_clock_listener", None)
    if not callable(add):
        return _nothing
    remove: Callable[[], None] = add(update)
    return remove


def _nothing() -> None:
    """Nothing to end."""


def untouched(coordinator: Any, paths: Iterable[str]) -> bool:
    """Whether an update pass of local readings changed none of ``paths``.

    Only the pass that carries new local readings knows which paths changed
    (``local_changed_paths``); every other pass, and any pass in which more
    than readings changed, leaves it empty, and every entity looks again.
    """
    changed = getattr(coordinator, "local_changed_paths", None)
    return isinstance(changed, frozenset) and changed.isdisjoint(paths)


class PassMemo:
    """X105: answers that stay the same during one synchronous update pass.

    The coordinator holds one while it notifies its listeners; it belongs to
    the snapshots of that pass, so a pass that replaces them asks again. A
    pass started during another one has its own memo and gives the outer
    pass its memo back when it ends (P76)."""

    __slots__ = ("answers", "data")

    def __init__(self, data: object) -> None:
        self.data = data
        self.answers: dict[Hashable, object] = {}


def per_pass[T](coordinator: Any, key: Hashable, compute: Callable[[], T]) -> T:
    """``compute()``, worked out once per update pass for all entities.

    Outside a pass (a service call, a write, a coordinator without a memo)
    every call works it out again."""
    memo = getattr(coordinator, "pass_memo", None)
    if not isinstance(memo, PassMemo) or memo.data is not getattr(
        coordinator, "data", None
    ):
        return compute()
    if key in memo.answers:
        return cast(T, memo.answers[key])
    answer = memo.answers[key] = compute()
    return answer
