"""The log capture of pytest during long chaos runs.

pytest keeps every log record of a test until the test ends (twice: for
``caplog`` and for the report), each with the values it was logged with.
A chaos run sets the plant up and removes it again hundreds of times; in
tests Home Assistant's recorder logs every SQL statement with its
parameters at INFO, and a run that raises the integration's log level to
debug adds every debug line with its traceback. The capture alone made a
test worker grow by gigabytes until the system ended it.

``bounded_log_capture`` keeps pytest's capture bounded: while the block
runs, pytest's capture takes no record; the last records are kept and, when
the block fails, handed to it, so the report shows what led to the failure.
The checks of a run (their own handlers) still see every record.
"""

from __future__ import annotations

import logging
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Final

from _pytest.logging import LogCaptureHandler

# How many log records of a run the report of a failure shows (the last ones).
KEPT_LOG_RECORDS: Final = 2000


class _LastRecords(logging.Handler):
    """The last log records of a run, no more than a fixed number."""

    def __init__(self, keep: int) -> None:
        super().__init__(logging.NOTSET)
        self.records: deque[logging.LogRecord] = deque(maxlen=keep)

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


def _refuse(_record: logging.LogRecord) -> bool:
    return False


@contextmanager
def bounded_log_capture(
    keep: int = KEPT_LOG_RECORDS, *, replace: bool = False
) -> Iterator[None]:
    """pytest's capture takes no record while the block runs; when the block
    fails, it gets the last ``keep`` records of the block.

    ``replace``: the failing block's records replace what the capture
    already holds of this test phase. For a block that runs once per
    example: Hypothesis runs many failing examples while it shrinks one, and
    the report shows the last of them (the minimal one) only.
    """
    root = logging.getLogger()
    captures = [
        handler for handler in root.handlers if isinstance(handler, LogCaptureHandler)
    ]
    last = _LastRecords(keep)
    for handler in captures:
        handler.addFilter(_refuse)
    root.addHandler(last)
    failed = False
    try:
        yield
    except BaseException:
        failed = True
        raise
    finally:
        root.removeHandler(last)
        for handler in captures:
            handler.removeFilter(_refuse)
        if failed:
            for handler in captures:
                if replace:
                    handler.clear()
                for record in last.records:
                    handler.handle(record)
