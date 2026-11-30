"""A reading that answers HTTP 200 with ``"value": null`` brought no value.

The cloud sometimes answers a scalar (text, float, integer, boolean, or one
without a type) with a null value for an hour or more (hot water operation
mode of one K40 for 88 minutes).
That is no new reading: it must not replace the last good value, so it is
handled like a reading the answer did not contain, and the entities keep
the last value for the short time every other missing answer is held.

The same holds for an answer of a reading with a value that carries no value
at all (an empty object, an object with only references): it must not turn
the reading into one without a value, which is no longer polled. An answer
that says the value is not used or not available is a new reading, also
without a value.
"""

from __future__ import annotations

from typing import Final

from .pointt import BatchItemResult, Resource
from .pointt.exceptions import ResourceOmitted

# X91: a boolean and an answer without a type follow the same rule.
_SCALAR_TYPES: Final = frozenset(
    {"stringValue", "floatValue", "integerValue", "booleanValue", None}
)


def is_null_reading(resource: Resource) -> bool:
    """A scalar resource whose answer carried a null value (also one that
    reports no type)."""
    return (
        resource.metadata.resource_type in _SCALAR_TYPES
        and resource.has_value
        and resource.value is None
        and not resource.references
        and not resource.has_values
    )


def carries_no_value(resource: Resource) -> bool:
    """An answer without a value, without values and without the flags that
    say whether the value is used and available. An answer that reports
    these flags (a room controller setting the device no longer uses) is a
    new reading."""
    metadata = resource.metadata
    return (
        not resource.has_value
        and not resource.has_values
        and metadata.used is None
        and metadata.available is None
    )


def holds_value(resource: Resource) -> bool:
    return resource.has_value and resource.value is not None


def without_answer(result: BatchItemResult) -> BatchItemResult:
    """The result of a null reading: no answer for that path."""
    return BatchItemResult(
        result.gateway_id,
        result.path,
        None,
        error=ResourceOmitted("The answer carried no value"),
    )
