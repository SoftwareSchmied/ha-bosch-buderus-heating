"""MQTT 5 account lifecycle and reported-state confirmation for Bacon."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import re
import ssl
from collections.abc import Callable, Coroutine, Iterable
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime
from time import monotonic, time
from typing import Any, Final
from uuid import uuid4

import aiomqtt

from ..cloud_hold import GRACE_MAX_SECONDS, CloudHold
from ..pointt.transport import MAX_TRACE_STEPS
from ..write_trace import KIND_COMMAND, KIND_SETTING, WriteTraces
from . import (
    availability_report,
    dhw,
    dry,
    history,
    info,
    purifier,
    rac,
    schedule,
    softener,
)
from .client import BaconClient
from .live_report import DISABLING, LiveReport
from .models import (
    MAX_BYTES,
    USER_AGENT,
    BaconError,
    Device,
    Shadow,
    object_payload,
    token_subject,
    topic,
)
from .updates import expire_values, ingest_sensor, ingest_state

_LOGGER = logging.getLogger(__name__)

# Reported state is refreshed by our own periodic get requests.
STATE_STALE_AFTER = 900
# Devices may publish measurements and information only on change.
SENSOR_STALE_AFTER = 3600
RESYNC_INTERVAL = 300
# Report as an active client (one in the foreground).
LIVE_REPORT_INTERVAL = 300
# Over a planned token renewal or a short loss of the connection the devices
# stay shown by the rules of every cloud family (``cloud_hold``): at most
# three failed connections in a row and five minutes since the connection was
# lost, never after a rejected sign-in, a changed account, a stopped source or
# an unexpected error.
HOLD_FAILURES = frozenset(
    {"connection", "service_unavailable", "rate_limited", "paused"}
)
MAINTENANCE_INTERVAL = 60
# X80: a connection that lasted this long ends an outage; a later drop starts
# the reconnect backoff from the beginning. One that drops sooner does not.
STABLE_CONNECTION = MAINTENANCE_INTERVAL
# A planned token renewal reconnects at once, but never more often than this.
RENEWAL_MIN_INTERVAL = 300
# Failures of a periodic device list that still end the connection.
FATAL_SYNC_ERRORS = frozenset({"authentication", "account_changed", "source_stopped"})
# X134: own command fields left open in the cloud's requested state, because
# the command ended without taking them back: a reload or an unload stopped
# it, or the connection was gone. Per account and device; a reload starts a
# new session, so they are kept here (not over a restart of Home Assistant).
_LEFT_OPEN: dict[tuple[str, str], dict[str, Any]] = {}
# P61 R4: set by a command around its own publish. The session marks it when
# it hands the message to the connection (it may be out from then on, even
# without an acknowledgement); unmarked, nothing of the command was sent.
_HANDED_OVER: ContextVar[list[bool] | None] = ContextVar(
    "home_comfort_bacon_handed_over", default=None
)
# X134b: an unload or a stop of Home Assistant first takes back the open fields
# of running commands; all of it together waits at most this long.
STOP_WITHDRAWAL_TIMEOUT = 2.0
# Shared pauses also block the state reads of the same round.
_PAUSES = frozenset({"paused", "rate_limited"})
WriteValidator = Callable[[Device, dict[str, Any]], bool]

# P51b (X115): the trace of a command for the diagnostics. Its steps name the
# kind of message (a topic suffix without account or device), how it went and
# how long it took; never a value, a serial or an account.
STATE_GET: Final = "shadows/state/get"
STATE_UPDATE: Final = "shadows/state/update"
# The report of the unit a command waits for (pushed, no request).
STATE_REPORT: Final = "shadows/state"
# A field name of a command is kept only in this form, at most this many.
_FIELD_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,47}")
MAX_TRACE_FIELDS = 10
# How a step ended, by the category of its error.
_STEP_OUTCOMES: Final = {
    "busy": "busy",
    "connection": "connection",
    "request_rejected": "rejected",
    "state_unconfirmed": "timeout",
}


@dataclass(slots=True)
class _CommandTrace:
    """The steps of the running command; requests of other tasks (a stop's
    withdrawal, a reading) are not part of it."""

    task: asyncio.Task[Any] | None = field(default_factory=asyncio.current_task)
    steps: list[dict[str, object]] = field(default_factory=list)
    dropped: int = 0
    sent: bool = False

    def record(
        self,
        kind: str,
        path: str,
        outcome: str,
        started: float,
        *,
        method: str = "PUBLISH",
        phase: str | None = None,
    ) -> None:
        if self.task is not asyncio.current_task():
            return
        if len(self.steps) >= MAX_TRACE_STEPS:
            self.dropped += 1
            return
        step: dict[str, object] = {
            "type": kind,
            "method": method,
            "path": path,
            "status": None,
            "outcome": outcome,
            "ms": round(max(0.0, monotonic() - started) * 1000),
            "attempt": 1,
        }
        if phase is not None:
            step["phase"] = phase
        self.steps.append(step)


_TRACE: ContextVar[_CommandTrace | None] = ContextVar(
    "home_comfort_bacon_command_trace", default=None
)


def _trace_step(
    kind: str,
    path: str,
    outcome: str,
    started: float,
    *,
    method: str = "PUBLISH",
    phase: str | None = None,
) -> None:
    """P51b: add one step to the running command's trace, if any."""
    trace = _TRACE.get()
    if trace is not None:
        trace.record(kind, path, outcome, started, method=method, phase=phase)


def _step_outcome(err: BaseException) -> str:
    """A fixed code of how a step of a command failed."""
    if isinstance(err, asyncio.CancelledError):
        return "cancelled"
    if isinstance(err, TimeoutError):
        return "timeout"
    if isinstance(err, aiomqtt.MqttError):
        return "connection"
    if isinstance(err, BaconError):
        if err.category == "state_unconfirmed" and isinstance(
            err.__cause__, aiomqtt.MqttError
        ):
            return "connection"
        return _STEP_OUTCOMES.get(err.category, "error")
    return "error"


def _command_result(sent: bool, error: BaseException | None) -> str:
    """P51b: the trace code of how a command ended."""
    if error is None:
        return "confirmed" if sent else "nothing_sent"
    if isinstance(error, asyncio.CancelledError):
        return "cancelled"
    if isinstance(error, BaconError):
        if error.category == "busy":
            return "busy"
        return "not_confirmed" if sent else "not_sent"
    return "failed"


def _trace_fields(desired: object) -> list[str]:
    """The names of the fields of a command (protocol names, never values);
    another form counts as ``other``."""
    if not isinstance(desired, dict):
        return []
    names = {
        key if isinstance(key, str) and _FIELD_NAME.fullmatch(key) else "other"
        for key in desired
    }
    return sorted(names)[:MAX_TRACE_FIELDS]


def _device_group(device: Device | None) -> str:
    """The kind of a device as the diagnostics group it, never its model."""
    if device is None:
        return "other"
    if rac.supported(device):
        return "air_conditioner"
    if dry.family(device) is not None:
        return "dehumidifier"
    if purifier.family(device) is not None:
        return "air_purifier"
    if dhw.family(device) is not None:
        return "water_heater"
    if softener.family(device) is not None:
        return "water_softener"
    return "other"


class BaconAccount:
    """One selected account, with no command replay across connections."""

    def __init__(
        self,
        client: BaconClient,
        selected: tuple[str, ...],
        *,
        notify: Callable[[], None] = lambda: None,
        mqtt_factory: Callable[..., Any] = aiomqtt.Client,
        command_timeout: float = 20,
    ) -> None:
        self.client, self.selected, self.notify = client, selected, notify
        self.devices = {serial: Device(serial) for serial in selected}
        self.connected = False
        self.error: str | None = None
        self.generation = 0
        self.reconnects = 0
        self.renewals = 0
        self.invalid_messages = 0
        # X70: unconfirmed commands whose open fields were taken back.
        self.withdrawn_commands = 0
        # P51b (X115): the traces of the last commands (diagnostics).
        self.write_traces = WriteTraces()
        # X134b: the command each device runs, and the fields a stop has
        # taken back of it already.
        self._commands: dict[str, tuple[dict[str, Any], bool]] = {}
        self._taken_back: dict[str, set[str]] = {}
        # P18.1: reconnects because the device list named another region.
        self.region_changes = 0
        # The broker of the current connection.
        self._broker: str | None = None
        self._factory, self._timeout = mqtt_factory, command_timeout
        self._mqtt: Any = None
        self._task: asyncio.Task[None] | None = None
        self._locks = {serial: asyncio.Lock() for serial in selected}
        self._readers: dict[str, asyncio.Future[Shadow]] = {}
        self._changed = asyncio.Event()
        self._rejected: set[str] = set()
        self._listeners: set[Callable[[], None]] = set()
        self._claimed: set[str] = set()
        # Devices whose model changed; their descriptions are requested again.
        self._refresh: set[str] = set()
        self._renewing = False
        # X80: when the current attempt reached a working connection.
        self._established_at: float | None = None
        self._renewed_at: float | None = None
        self._synced_at: float | None = None
        self._logged_failures: set[str] = set()
        self._live = LiveReport()
        # Hold over a short blip: the generation whose readings stay shown.
        self.cloud_hold = CloudHold()
        self._grace_generation = 0
        # The hold of this outage ran out: no new hold until a message of a
        # connection reached a device again.
        self._hold_spent = False
        self._grace_timer: asyncio.TimerHandle | None = None
        # Holds that ran out with a device still carried over.
        self.grace_expired = 0

    def add_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        self._listeners.add(listener)
        return lambda: self._listeners.discard(listener)

    def _notify(self, serial: str | None = None) -> None:
        """Tell the consumers about a change.

        X97: a message of one device lets only that device's values expire
        and, with separate device consumers (managed mode), tells only them.
        """
        devices = self.devices.values() if serial is None else (self.devices[serial],)
        for device in devices:
            self.expire_values(device)
        self._changed.set()
        self._device_updated(serial)
        for listener in tuple(self._listeners):
            listener()

    def _device_updated(self, serial: str | None) -> None:
        """Allow a managed owner to tell only the consumers of one device."""
        self.notify()

    def expire_values(self, device: Device) -> None:
        expire_values(device, monotonic(), STATE_STALE_AFTER, SENSOR_STALE_AFTER)

    def attach_task(self, task: asyncio.Task[None]) -> None:
        self._task = task

    def check_connection(self) -> None:
        """Allow a managed owner to reject obsolete connection work."""

    def on_error(self, error: BaconError) -> None:
        """Allow a managed owner to share authentication and quota failures."""

    async def _selection_update(self, mqtt: Any, subject: str) -> None:
        """Allow selected devices to change without reconnecting other consumers."""

    async def _wait_for_maintenance(self, receiver: asyncio.Task[None]) -> None:
        await asyncio.wait({receiver}, timeout=MAINTENANCE_INTERVAL)

    async def _publish(self, serial: str, suffix: str, payload: str | bytes) -> None:
        if self._mqtt is None or self.client.subject is None:
            raise BaconError("connection")
        if (handed_over := _HANDED_OVER.get()) is not None:
            handed_over.append(True)
        await self._mqtt.publish(
            topic(self.client.subject, serial, suffix), payload, qos=1, retain=False
        )

    async def close(self) -> None:
        # X134b: before the connection ends, while it still sends.
        await self.withdraw_open()
        task = self._task
        if task is not None:
            if task.done():
                # C59: the failure of a finished task must not fail the unload.
                if not task.cancelled():
                    task.exception()
            else:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
        self._disconnected()

    def _disconnected(
        self, *, renewal: bool = False, failure: str | None = None
    ) -> None:
        """Drop the connection; a short blip keeps the devices for a while.

        A planned renewal is our own reconnect and a lost connection or a
        server error a short blip of the cloud, no sign of device trouble: for
        the hold (``cloud_hold``, the rules of every cloud family) entities keep
        their availability. Writing stays blocked, see write_state. Every
        other disconnect ends the hold.
        """
        self.connected = False
        self._mqtt = None
        for future in tuple(self._readers.values()):
            if not future.done():
                future.set_exception(BaconError("connection"))
        if self._hold_disconnect(renewal=renewal, failure=failure):
            return
        self._hard_disconnect()

    def _hard_disconnect(self) -> None:
        self._end_grace()
        for device in self.devices.values():
            # Readings keep their stream generations: a reconnect is our own
            # connection event, see _start_generation. Availability needs a
            # message on the new connection.
            device.generation = 0
        self._notify()

    def _hold_disconnect(self, *, renewal: bool, failure: str | None) -> bool:
        """Count this disconnect for the hold; whether the devices stay shown.

        A planned renewal begins the hold without a failure; every failed
        connection counts one. A rejected sign-in, a changed account, a
        stopped source or an unexpected error is no blip.
        """
        if not (self.generation and self._claimed) or self._hold_spent:
            return False
        if not renewal and failure not in HOLD_FAILURES:
            return False
        now = monotonic()
        if self._grace_generation == 0 or (
            self.generation != self._grace_generation and self._confirmed()
        ):
            # The last connection delivered readings: a new outage begins.
            self.cloud_hold.recovered()
            self._grace_generation = self.generation
        if renewal:
            self.cloud_hold.begin(now)
        else:
            self.cloud_hold.failed(now)
        if not self.cloud_hold.holding(now):
            self._hold_spent = True
            return False
        self._cancel_grace_timer()
        since = self.cloud_hold.since if self.cloud_hold.since is not None else now
        self._grace_timer = asyncio.get_running_loop().call_later(
            max(0.0, GRACE_MAX_SECONDS - (now - since)), self._grace_ended
        )
        return True

    def _confirmed(self) -> bool:
        """Whether a message of the current connection reached a device."""
        return any(
            serial in self._claimed and device.generation == self.generation
            for serial, device in self.devices.items()
        )

    def _carried_over(self) -> bool:
        """Whether a device is shown only from before the outage."""
        return self._grace_generation > 0 and any(
            serial in self._claimed and device.generation == self._grace_generation
            for serial, device in self.devices.items()
        )

    def _device_confirmed(self) -> None:
        """A message of the new connection reached a device: the outage ends
        once no device is carried over any more."""
        self._hold_spent = False
        if (
            self._grace_generation
            and self._grace_generation != self.generation
            and not self._carried_over()
        ):
            self._end_grace()

    def _cancel_grace_timer(self) -> None:
        if self._grace_timer is not None:
            self._grace_timer.cancel()
            self._grace_timer = None

    def _end_grace(self) -> None:
        self._cancel_grace_timer()
        self._grace_generation = 0
        self.cloud_hold.recovered()

    def _grace_active(self) -> bool:
        return self._grace_generation > 0 and self.cloud_hold.holding(monotonic())

    def _grace_ended(self) -> None:
        """The hold ran out without a message of the new connection."""
        self._grace_timer = None
        if self._grace_generation == 0:
            return
        if self._carried_over():
            self.grace_expired += 1
        self.cloud_hold.expire()
        self._hold_spent = True
        # The carried readings are dropped for good: a failed attempt after
        # this must not show them again (no new hold without a connection).
        self._hard_disconnect()

    async def run(self) -> None:
        delay = 5.0
        renewed = False
        try:
            while True:
                self._renewing, renewed = renewed, False
                self._established_at = None
                failure: str | None = None
                try:
                    try:
                        await self.run_connection()
                        # Only a token renewal ends a connection without error.
                        renewed = self._renewal_allowed()
                        delay = 5
                    except BaconError as err:
                        if self._stable():
                            # X80: a working connection ends the outage; a
                            # later drop starts the backoff from the beginning.
                            delay = 5.0
                        failure = err.category
                        self._failed(err.category)
                        self.on_error(err)
                        delay = max(delay, err.retry_after)
                        if err.category in {"authentication", "account_changed"}:
                            return
                    except aiomqtt.MqttError as err:
                        if self._stable():
                            delay = 5.0
                        category = _mqtt_error(err)
                        failure = category
                        self._failed(category)
                        self.on_error(BaconError(category))
                        if category == "authentication":
                            return
                        if category == "rate_limited":
                            delay = max(60, delay)
                    finally:
                        # Only a planned renewal or a short blip of the cloud
                        # keeps the devices for a while.
                        self._disconnected(renewal=renewed, failure=failure)
                except Exception as err:
                    # C59: an unexpected failure, also one of a listener, must
                    # not end the session for good; it retries with the backoff.
                    renewed = False
                    self._failed("internal", err)
                    if self._grace_generation:
                        # An unexpected error is no blip: no hold.
                        self._hard_disconnect()
                if renewed:
                    # C52: a planned token renewal reconnects without a pause.
                    self.renewals += 1
                    continue
                self.reconnects += 1
                await asyncio.sleep(delay)
                delay = min(300, delay * 2)
        finally:
            self._disconnected()

    def _stable(self) -> bool:
        """X80: whether this attempt's connection worked long enough."""
        return (
            self._established_at is not None
            and monotonic() - self._established_at >= STABLE_CONNECTION
        )

    def _renewal_allowed(self) -> bool:
        """Reconnect at once for a planned renewal, unless renewals pile up."""
        now = monotonic()
        if (
            self._renewed_at is not None
            and now - self._renewed_at < RENEWAL_MIN_INTERVAL
        ):
            return False
        self._renewed_at = now
        return True

    def _failed(self, category: str, error: Exception | None = None) -> None:
        self.error = category
        if error is None:
            _LOGGER.debug("Additional cloud connection failed (%s)", category)
            return
        name = type(error).__name__
        if name not in self._logged_failures:
            self._logged_failures.add(name)
            _LOGGER.warning(
                "Additional cloud connection failed unexpectedly (%s); reconnecting",
                name,
            )
        _LOGGER.debug("Details of the additional cloud failure", exc_info=error)

    def _membership_current(self) -> bool:
        return (
            bool(self._claimed)
            and self._synced_at is not None
            and monotonic() - self._synced_at <= RESYNC_INTERVAL + MAINTENANCE_INTERVAL
        )

    async def run_connection(self) -> None:
        renewing, self._renewing = self._renewing, False
        self._live.new_connection()
        # C52: a planned renewal reuses the recent device list.
        if not (renewing and self._membership_current()):
            offered = await self.client.get_devices(self.selected)
            self._synced_at = monotonic()
            self._set_membership(offered)
            for serial in self.selected:
                if serial not in offered:
                    self.devices[serial].online = None
            if not set(offered).intersection(self.selected):
                raise BaconError("devices_unavailable", RESYNC_INTERVAL)
        token = await self.client.access_token()
        subject = token_subject(token)
        if subject != self.client.subject:
            raise BaconError("account_changed")
        tls = await asyncio.to_thread(ssl.create_default_context)
        async with contextlib.AsyncExitStack() as stack:
            mqtt, token = await self._connect(stack, token, subject, tls)
            self.check_connection()
            self._mqtt = mqtt
            check_subscription(await mqtt.subscribe(f"users/{subject}/#", qos=1))
            self.check_connection()
            # The new subscription redelivers every retained description.
            self._refresh.clear()
            self._start_generation()
            self.connected, self.error = True, None
            self._established_at = monotonic()
            self._notify()
            receiver = asyncio.create_task(self._receive(mqtt, subject))
            last_sync = last_live = 0.0
            try:
                while True:
                    now = monotonic()
                    if not last_sync or now - last_sync >= RESYNC_INTERVAL:
                        if not last_sync or await self._resync_membership():
                            for serial in sorted(self._claimed):
                                await self._publish(serial, "shadows/state/get", b"")
                                if schedule.offered(self.devices[serial]):
                                    await self._publish(serial, schedule.GET, b"")
                        last_sync = now
                    if not last_live or now - last_live >= LIVE_REPORT_INTERVAL:
                        last_live = now
                        await self._report_live()
                    await self._selection_update(mqtt, subject)
                    if self._region_moved():
                        return
                    await self._refresh_descriptions(mqtt, subject)
                    await self._wait_for_maintenance(receiver)
                    if receiver.done():
                        await receiver
                        raise BaconError("connection")
                    current = await self.client.access_token()
                    if current != token:
                        # Renew the authenticated WebSocket before using the new token.
                        return
                    self._notify()
            finally:
                receiver.cancel()
                with contextlib.suppress(
                    asyncio.CancelledError, BaconError, aiomqtt.MqttError
                ):
                    await receiver

    async def _connect(
        self,
        stack: contextlib.AsyncExitStack,
        token: str,
        subject: str,
        tls: ssl.SSLContext,
    ) -> tuple[Any, str]:
        """Connect; a rejected sign-in is retried once with a fresh token."""
        try:
            return await self._enter(stack, token, subject, tls), token
        except aiomqtt.MqttCodeError as err:
            if _mqtt_error(err) != "authentication":
                raise
        # C45: as for HTTP 401, a token race must not request a new sign-in.
        token = await self.client.access_token(rejected=token)
        if token_subject(token) != subject:
            raise BaconError("account_changed")
        return await self._enter(stack, token, subject, tls), token

    def _region_moved(self) -> bool:
        """P18.1: a device list of another region ends this connection once.

        It ends like a token renewal (no failure, the devices stay shown over
        the hold), and the next connection uses the broker of the new region.
        """
        if self._broker is None or self.client.broker == self._broker:
            return False
        self.region_changes += 1
        _LOGGER.info(
            "The additional cloud names another region for the account; "
            "connecting to its service"
        )
        return True

    async def _enter(
        self,
        stack: contextlib.AsyncExitStack,
        token: str,
        subject: str,
        tls: ssl.SSLContext,
    ) -> Any:
        self.check_connection()
        self._broker = self.client.broker
        # A fresh client has no queued messages from an earlier connection.
        return await stack.enter_async_context(
            self._factory(
                self._broker,
                443,
                identifier=hashlib.sha256(uuid4().bytes).hexdigest(),
                username=subject,
                password=token,
                protocol=aiomqtt.ProtocolVersion.V5,
                transport="websockets",
                websocket_path="/mqtt",
                websocket_headers={
                    "Authorization": f"Bearer {token}",
                    "User-Agent": USER_AGENT,
                },
                tls_context=tls,
                clean_start=True,
                keepalive=60,
                timeout=20,
                max_queued_incoming_messages=256,
                max_queued_outgoing_messages=1,
                max_inflight_messages=1,
                max_concurrent_outgoing_calls=1,
            )
        )

    async def _resync_membership(self) -> bool:
        """Return whether the state reads of this round follow.

        C48: a failed periodic device list keeps the working connection and the
        last confirmed membership. Only failed authentication, a changed account
        or a stopped source still end the connection.
        """
        try:
            offered = await self.client.get_devices(self.selected)
        except BaconError as err:
            if err.category in FATAL_SYNC_ERRORS:
                raise
            self._failed(err.category)
            self.on_error(err)
            return err.category not in _PAUSES
        self._synced_at = monotonic()
        self.error = None
        self._set_membership(offered)
        return True

    async def _report_live(self) -> None:
        """Report as an active client; a failure never ends the connection.

        Only failed authentication, a changed account or a stopped source do, as
        for the periodic device list. A shared pause or a rejection by the
        service skips the report; a rejection also stops it for this connection.
        """
        if self._live.disabled or not self._claimed:
            return
        try:
            await self.client.report_live()
        except BaconError as err:
            if err.category in FATAL_SYNC_ERRORS:
                raise
            self._live.failed(err.category)
            if err.category == "rate_limited":
                self.on_error(err)
            elif err.category in DISABLING:
                key = "live_report_" + err.category
                if key not in self._logged_failures:
                    self._logged_failures.add(key)
                    _LOGGER.info(
                        "The cloud does not accept the active-client report (%s); "
                        "it is not sent again",
                        err.category,
                    )
            elif (
                err.category == "live_media_type"
                and "live_report_live_media_type" not in self._logged_failures
            ):
                self._logged_failures.add("live_report_live_media_type")
                _LOGGER.warning(
                    "The cloud refuses the active-client report as an "
                    "unsupported media type (415); the device may send no "
                    "measurements until it is accepted"
                )
            _LOGGER.debug("Active-client report failed (%s)", err.category)
            return
        except Exception as err:
            # An unexpected failure of this optional report never ends the
            # connection; it is counted and logged at debug level only.
            self._live.failed("internal")
            _LOGGER.debug("Active-client report failed (%s)", type(err).__name__)
            return
        self._live.sent += 1
        self._live.last_sent_at = monotonic()

    async def _refresh_descriptions(self, mqtt: Any, subject: str) -> None:
        """C53: request retained metadata and state again after a model change."""
        while self._refresh:
            serial = self._refresh.pop()
            if serial not in self._claimed:
                continue
            self.check_connection()
            check_subscription(
                await mqtt.subscribe(topic(subject, serial, "topics/meta"), qos=1)
            )
            await self._publish(serial, "shadows/state/get", b"")

    def _start_generation(self) -> None:
        """Begin a new connection and carry readings of the previous one over.

        A reconnect, for example after a token renewal, is not device silence:
        sensor and reported state fields stay visible until their own age limit
        expires them. Membership loss or a re-added device clears the stream
        generations instead, so nothing is carried over for those.
        """
        previous = self.generation
        self.generation += 1
        if not previous:
            return
        for device in self.devices.values():
            if device.state_generation == previous:
                device.state_generation = self.generation
            if device.sensor_generation == previous:
                device.sensor_generation = self.generation
            if device.metadata_generation == previous:
                device.metadata_generation = self.generation
            if device.schedule_generation == previous:
                device.schedule_generation = self.generation

    def _set_membership(self, offered: tuple[str, ...]) -> None:
        self._claimed = set(offered).intersection(self.selected)
        for serial, device in self.devices.items():
            if serial not in self._claimed:
                device.generation = device.state_generation = 0
                device.sensor_generation = device.metadata_generation = 0
                device.schedule_generation = 0
                device.online = None
        self._notify()

    async def _receive(self, mqtt: Any, subject: str) -> None:
        async for message in mqtt.messages:
            try:
                self.ingest(
                    str(message.topic),
                    bytes(message.payload),
                    subject,
                    retained=message.retain,
                )
            except BaconError as err:
                if err.category == "rate_limited":
                    raise
                self.invalid_messages += 1
        raise BaconError("connection")

    def ingest(
        self, name: str, payload: bytes, subject: str, *, retained: bool = False
    ) -> None:
        prefix = f"users/{subject}/devices/"
        if not name.startswith(prefix):
            return
        serial, _, suffix = name[len(prefix) :].partition("/")
        if serial not in self._claimed:
            return
        device = self.devices[serial]
        if suffix in {"shadows/state/get/rejected", "shadows/state/update/rejected"}:
            if retained:
                return
            data = object_payload(payload)
            if data.get("code") == 429:
                raise BaconError("rate_limited")
            self._rejected.add(serial)
            reader = self._readers.get(serial)
            if reader is not None and not reader.done():
                reader.set_exception(BaconError("request_rejected"))
            self._notify(serial)
            return
        if suffix in schedule.TOPICS:
            # L-35: the schedule configuration; never a sign of life.
            if retained:
                return
            config = schedule.configuration(object_payload(payload))
            if config is None:
                raise BaconError("invalid_schedule")
            if suffix.startswith(schedule.UPDATE) and device.schedule is not None:
                config = {**device.schedule, **config}
            device.schedule, device.schedule_generation = config, self.generation
            self._notify(serial)
            return
        if suffix not in {
            "topics/info",
            "topics/meta",
            "topics/sensor",
            "shadows/state/get/accepted",
            "shadows/state/update/accepted",
        }:
            return
        data = object_payload(payload)
        if suffix == "topics/info":
            self._ingest_information(device, serial, data, retained=retained)
        elif suffix == "topics/meta":
            device.metadata = data
            # Retained capability metadata is valid for this subscription.
            # It does not establish device connectivity or fresh measurements.
            device.metadata_generation = self.generation
        elif suffix == "topics/sensor":
            if retained:
                return
            self.expire_values(device)
            if ingest_sensor(
                device,
                data,
                self.generation,
                monotonic(),
                wall_now=time(),
                max_age=SENSOR_STALE_AFTER,
            ):
                self._alive(device)
        else:
            if retained:
                return
            self.expire_values(device)
            reports = device.state_reports
            if suffix == "shadows/state/get/accepted":
                device.state_answered_at = monotonic()
            current = ingest_state(
                device,
                data,
                self.generation,
                monotonic(),
                full=suffix == "shadows/state/get/accepted",
            )
            # Our own get response and desired-only acknowledgements come from
            # the cloud; only newly reported fields show that the device is live.
            if (
                suffix == "shadows/state/update/accepted"
                and device.state_reports != reports
            ):
                self._alive(device)
            reader = self._readers.get(serial)
            if current is not None:
                device.uncertain = False
                if reader and not reader.done():
                    reader.set_result(current)
        device.received_at = monotonic()
        self._notify(serial)

    def _ingest_information(
        self, device: Device, serial: str, data: dict[str, Any], *, retained: bool
    ) -> None:
        """S-41: each field of the information is read on its own (``info``)."""
        raw_stamp, online = data.get("timestamp"), data.get("online")
        stamp = raw_stamp if type(raw_stamp) is int and raw_stamp >= 0 else None
        # A reconnect is our own connection event, not device silence: the
        # redelivered information returns the device to this connection.
        # Its online state is all the availability needs.
        device.generation = self.generation
        self._device_confirmed()
        # A re-added device or regained membership starts without an online
        # state; the redelivered information with the same timestamp may set
        # it once. It never counts as a sign of life.
        repeated = (
            stamp is not None
            and stamp == device.info_timestamp
            and device.online is None
        )
        if stamp is not None:
            if stamp <= device.info_timestamp and not repeated:
                return
            # The information timestamp's unit is not established. Use it only
            # for ordering; a retained message cannot prove a live connection.
            device.info_timestamp = stamp
        # Without a usable online state the known one stays.
        if type(online) is bool:
            device.online = online
        appliance = data.get("appliance")
        model = appliance.get("type") if isinstance(appliance, dict) else None
        # C53: information without a usable type keeps the known model.
        if isinstance(model, str) and 0 < len(model) <= 80:
            if device.model is not None and model != device.model:
                # Never combine a replacement model with its predecessor's data.
                device.state = None
                device.sensor = {}
                device.metadata = {}
                device.sensor_fields_received_at.clear()
                device.state_fields_received_at.clear()
                device.state_fields_version.clear()
                device.state_fields_pushed.clear()
                device.state_snapshot_version = -1
                device.sensor_timestamp = -1
                device.state_generation = 0
                device.sensor_generation = device.metadata_generation = 0
                device.schedule, device.schedule_generation = None, 0
                for attribute in info.DETAILS:
                    setattr(device, attribute, None)
                self._refresh.add(serial)
            device.model = model
        for attribute, value in info.details(data).items():
            setattr(device, attribute, value)
        # F-06: the fault of ``errorInfo``, with its codes and class. X80: the
        # stored information is the last one the unit sent, so after a restart
        # it gives the fault state at once; there a missing or null fault never
        # clears a fault that is already known, only a live message does. A
        # malformed fault field leaves the fault unknown.
        present, fault = info.fault(data)
        if present is False and retained and device.error_present is True:
            present, fault = True, device.fault
        device.error_present, device.fault = present, fault
        if not retained and not repeated:
            device.info_received_at = monotonic()
            self._alive(device)

    def _alive(self, device: Device) -> None:
        """Record a device-originated, non-retained message on any channel."""
        device.alive_at = monotonic()
        device.generation = self.generation
        self._device_confirmed()

    def available(self, serial: str) -> bool:
        """Online state comes from the newest information message.

        Devices send information only on change and some stay silent for hours,
        so the online state of the information on the current connection is
        enough; the redelivered stored message counts. Freshness of values is
        regulated per field (state 15 minutes, measurements one hour). An offline
        state is shown at once (C51). During the grace window of a planned token
        renewal the readings of the previous connection stay available.
        """
        device = self.devices[serial]
        if serial not in self._claimed or device.online is None:
            return False
        if self.connected and device.generation == self.generation:
            return True
        return (
            self._grace_generation > 0
            and self._grace_active()
            and device.generation == self._grace_generation
        )

    def carried(self, serial: str) -> bool:
        """Whether the device is not yet confirmed on the current connection.

        It may still be shown from the previous one, inside the grace window.
        """
        return not (
            self.connected and self.devices[serial].generation == self.generation
        )

    async def read_state(self, serial: str) -> Shadow:
        started = monotonic()
        try:
            shadow = await self._read_state(serial)
        except BaseException as err:
            _trace_step("read", STATE_GET, _step_outcome(err), started)
            raise
        _trace_step("read", STATE_GET, "success", started)
        return shadow

    async def _read_state(self, serial: str) -> Shadow:
        if not self.connected or self._mqtt is None or serial not in self._claimed:
            raise BaconError("connection")
        if serial in self._readers:
            raise BaconError("busy")
        assert self.client.subject is not None
        future: asyncio.Future[Shadow] = asyncio.get_running_loop().create_future()
        self._readers[serial] = future
        try:
            await self._publish(serial, "shadows/state/get", b"")
            async with asyncio.timeout(self._timeout):
                return await future
        except (TimeoutError, aiomqtt.MqttError) as err:
            raise BaconError("state_unconfirmed") from err
        finally:
            self._readers.pop(serial, None)
            if not future.done():
                future.cancel()
            elif not future.cancelled():
                future.exception()

    async def write_state(
        self,
        serial: str,
        desired: dict[str, Any],
        validator: WriteValidator,
        *,
        trigger: bool = False,
    ) -> Shadow:
        """Internal family adapter API; no generic HA write service is exposed.

        X109: a ``trigger`` (a command button such as a filter reset) is sent
        also while the unit still reports the value, and only a newer report
        of each field by the unit confirms it.

        P51b (X115): every command leaves a trace for the diagnostics
        (``write_traces``): the kind of device, the names of its fields, its
        messages and the unit's report, and how it ended.
        """
        trace = _CommandTrace()
        token = _TRACE.set(trace)
        started_at = datetime.now(UTC)
        started = monotonic()
        fields = _trace_fields(desired)
        error: BaseException | None = None
        try:
            return await self._write_state(serial, desired, validator, trigger=trigger)
        except BaseException as err:
            error = err
            raise
        finally:
            _TRACE.reset(token)
            self.write_traces.add(
                kind=KIND_COMMAND if trigger else KIND_SETTING,
                path=None,
                route="cloud",
                started=started_at,
                seconds=monotonic() - started,
                scope=None,
                steps=trace.steps,
                steps_dropped=trace.dropped,
                sent=trace.sent,
                error=error,
                result=_command_result(trace.sent, error),
                extra={
                    "device": _device_group(self.devices.get(serial)),
                    "fields": fields,
                    # The reviewed category of the error (``BaconError``).
                    "reason": error.category if isinstance(error, BaconError) else None,
                },
            )

    async def _write_state(
        self,
        serial: str,
        desired: dict[str, Any],
        validator: WriteValidator,
        *,
        trigger: bool = False,
    ) -> Shadow:
        if serial not in self.devices:
            raise BaconError("invalid_identifier")
        async with self._locks[serial]:
            device = self.devices[serial]
            try:
                # Freeze the caller's values before awaiting a response.
                desired = object_payload(json.dumps(desired, allow_nan=False))
            except (TypeError, ValueError, RecursionError) as err:
                raise BaconError("invalid_payload") from err
            baseline = await self.read_state(serial)
            assert self.client.subject is not None
            own = (self.client.subject, serial)
            left = _still_open(_LEFT_OPEN.pop(own, {}), baseline)
            if left:
                _LEFT_OPEN[own] = left
            if (
                not self.available(serial)
                or self.carried(serial)
                or device.online is not True
                or not desired
            ):
                raise BaconError("device_unavailable")
            # X70: only an open change of a field this command touches makes it
            # wait. An open change of another field, for example a comfort
            # function the unit did not take, never blocks other commands.
            # X134: an own field left open before a reload is no other
            # request; this command replaces it.
            superseded = {key: left[key] for key in desired if key in left}
            pending = {
                key: value
                for key, value in baseline.desired.items()
                if key in desired and key not in superseded
            }
            if not _contains(baseline.reported, pending):
                raise BaconError("busy")
            # Family-specific options, limits and metadata must be checked here.
            if not validator(device, desired):
                raise BaconError("unsupported_command")
            encoded = json.dumps({"state": {"desired": desired}}, allow_nan=False)
            object_payload(encoded)
            if len(encoded.encode()) > MAX_BYTES:
                raise BaconError("invalid_payload")
            # X134b: own requests of other fields left open before are taken
            # back with this command; one another source changed since is
            # no longer ours (see _still_open) and stays.
            others = {key: value for key, value in left.items() if key not in desired}
            if not trigger and _contains(baseline.reported, desired):
                if superseded or others:
                    # The unit already shows the value: take back the old
                    # request instead of sending the same value again.
                    await self._settle(serial, {**superseded, **others})
                return baseline
            if others:
                await self._settle(serial, others)
            self._rejected.discard(serial)
            assert self.client.subject is not None
            mqtt = self._mqtt
            generation = self.generation
            if mqtt is None:
                raise BaconError("connection")
            command = (desired, trigger)
            self._commands[serial] = command
            trace = _TRACE.get()
            # P51b: when the wait for the unit's report began.
            waiting: float | None = None
            handed_over: list[bool] = []
            try:
                async with asyncio.timeout(self._timeout):
                    sending = monotonic()
                    handing = _HANDED_OVER.set(handed_over)
                    # A lost PUBACK is ambiguous. Never publish the command twice.
                    try:
                        await self._publish(serial, "shadows/state/update", encoded)
                    except aiomqtt.MqttError:
                        _trace_step("write", STATE_UPDATE, "no_ack", sending)
                    except BaseException as err:
                        _trace_step("write", STATE_UPDATE, _step_outcome(err), sending)
                        raise
                    else:
                        _trace_step("write", STATE_UPDATE, "success", sending)
                    finally:
                        _HANDED_OVER.reset(handing)
                        # P61 K3: sent once the message reached the
                        # connection, not when a check before ended it.
                        if trace is not None and handed_over:
                            trace.sent = True
                    waiting = monotonic()
                    # The new value replaces the old open request.
                    _forget(own, superseded)
                    while True:
                        self._changed.clear()
                        if (
                            serial in self._rejected
                            or not self.available(serial)
                            or self.carried(serial)
                            or device.online is not True
                            or self.generation != generation
                        ):
                            raise BaconError("command_unconfirmed")
                        current = device.state
                        if (
                            current is not None
                            and device.state_generation == generation
                            and current.version > baseline.version
                            and current.timestamp >= baseline.timestamp
                            and _contains(current.reported, desired)
                            and all(
                                # X109: a trigger needs a newer report pushed
                                # by the unit; a state read refreshes every
                                # field and confirms nothing.
                                (
                                    device.state_fields_pushed.get(key, -1)
                                    > baseline.version
                                )
                                if trigger
                                else (
                                    _contains(baseline.reported, {key: value})
                                    or device.state_fields_version.get(key, -1)
                                    > baseline.version
                                )
                                for key, value in desired.items()
                            )
                        ):
                            _trace_step(
                                "read",
                                STATE_REPORT,
                                "success",
                                waiting,
                                method="REPORT",
                            )
                            return current
                        await self._changed.wait()
            except asyncio.CancelledError:
                if waiting is not None:
                    _trace_step(
                        "read", STATE_REPORT, "cancelled", waiting, method="REPORT"
                    )
                device.uncertain = True
                # X134: a stop sends nothing more; the open fields are
                # replaced by the next command of the same field.
                self._leave_open(
                    serial,
                    _not_replaced(
                        self._open_fields(serial, desired, trigger),
                        superseded,
                        handed_over,
                    ),
                )
                self._notify(serial)
                raise
            except (TimeoutError, BaconError) as err:
                if waiting is not None:
                    _trace_step(
                        "read",
                        STATE_REPORT,
                        self._report_outcome(serial, device, generation, err),
                        waiting,
                        method="REPORT",
                    )
                device.uncertain = True
                self._notify(serial)
                self._leave_open(
                    serial,
                    _not_replaced(
                        await self._withdraw(serial, desired, trigger=trigger),
                        superseded,
                        handed_over,
                    ),
                )
                await self._clarify(serial)
                raise BaconError("command_unconfirmed") from err
            finally:
                if self._commands.get(serial) is command:
                    del self._commands[serial]
                    self._taken_back.pop(serial, None)

    def _report_outcome(
        self, serial: str, device: Device, generation: int, err: BaseException
    ) -> str:
        """P51b: why the unit's report did not confirm a command."""
        if serial in self._rejected:
            return "rejected"
        if self.generation != generation or not self.connected:
            return "connection"
        if not self.available(serial) or device.online is not True:
            return "unavailable"
        return "timeout" if isinstance(err, TimeoutError) else "not_confirmed"

    def _open_fields(
        self, serial: str, desired: dict[str, Any], trigger: bool
    ) -> dict[str, Any]:
        """The fields of a command the reported state does not show.

        Fields a stop has taken back already (X134b) are no longer open.
        """
        if serial in self._rejected:
            # A rejected command changed nothing.
            return {}
        state = self.devices[serial].state
        reported = state.reported if state is not None else {}
        taken = self._taken_back.get(serial, set())
        return {
            key: value
            for key, value in desired.items()
            if key not in taken and (trigger or not _contains(reported, {key: value}))
        }

    async def withdraw_open(self, within: float = STOP_WITHDRAWAL_TIMEOUT) -> None:
        """X134b: take back the open fields of running commands before a stop."""
        await withdraw_open_commands((self,), within)

    def _stop_withdrawals(self) -> list[Coroutine[Any, Any, None]]:
        return [self._withdraw_on_stop(serial) for serial in tuple(self._commands)]

    async def _withdraw_on_stop(self, serial: str) -> None:
        """X134b: an unload or a stop takes back the fields of a running
        command the unit has not taken yet, once, while the connection still
        sends. The command then ends as before; the fields taken back are no
        longer kept as open (X134). Without the connection nothing is sent and
        the fields stay kept, as before."""
        command = self._commands.get(serial)
        if command is None:
            return
        fields = self._open_fields(serial, *command)
        if (
            not fields
            or not self.connected
            or self._mqtt is None
            or serial not in self._claimed
        ):
            return
        await self._send_withdrawal(serial, fields)
        self.withdrawn_commands += 1
        if self._commands.get(serial) is command:
            self._taken_back.setdefault(serial, set()).update(fields)

    async def _send_withdrawal(self, serial: str, fields: dict[str, Any]) -> None:
        """Set each field to ``null``, which removes it from the requested state."""
        encoded = json.dumps({"state": {"desired": dict.fromkeys(fields)}})
        started = monotonic()
        try:
            await self._publish(serial, "shadows/state/update", encoded)
        except BaseException as err:
            _trace_step(
                "withdraw",
                STATE_UPDATE,
                _step_outcome(err),
                started,
                phase="withdraw",
            )
            raise
        _trace_step("withdraw", STATE_UPDATE, "success", started, phase="withdraw")

    def _leave_open(self, serial: str, fields: dict[str, Any]) -> None:
        """X134: remember own fields that stay open in the requested state."""
        if fields and self.client.subject is not None:
            _LEFT_OPEN.setdefault((self.client.subject, serial), {}).update(fields)

    async def _settle(self, serial: str, fields: dict[str, Any]) -> None:
        """X134: take back own open fields the unit already shows otherwise."""
        assert self.client.subject is not None
        own = (self.client.subject, serial)
        with contextlib.suppress(TimeoutError, BaconError, aiomqtt.MqttError):
            async with asyncio.timeout(self._timeout):
                await self._send_withdrawal(serial, fields)
                self.withdrawn_commands += 1
                _forget(own, fields)

    async def _withdraw(
        self, serial: str, desired: dict[str, Any], *, trigger: bool = False
    ) -> dict[str, Any]:
        """X70: take back the open fields of an unconfirmed command.

        A field the unit did not take stays in the requested state of the
        cloud and would make every later command of that field wait; the unit
        could also still carry it out much later. Each field of the command
        that the reported state does not show is set to ``null`` once, which
        removes it from the requested state. A rejected command changed
        nothing, and without the connection nothing is sent. This is no
        retransmission of the command. An unconfirmed trigger is taken back
        as a whole: the unit may report its value already.

        Returns the fields that stay open (X134): all open fields when nothing
        could be sent, none once the withdrawal went out.
        """
        open_fields = self._open_fields(serial, desired, trigger)
        if (
            not open_fields
            or not self.connected
            or self._mqtt is None
            or serial not in self._claimed
        ):
            return open_fields
        with contextlib.suppress(TimeoutError, BaconError, aiomqtt.MqttError):
            async with asyncio.timeout(self._timeout):
                await self._send_withdrawal(serial, open_fields)
                self.withdrawn_commands += 1
                return {}
        return open_fields

    async def _clarify(self, serial: str) -> None:
        """C50: a plain state read settles an unconfirmed outcome quickly.

        It is no command and no retransmission. Its full response clears the
        uncertainty as soon as it arrives.
        """
        if not self.connected or serial not in self._claimed:
            return
        started = monotonic()
        try:
            async with asyncio.timeout(self._timeout):
                await self._publish(serial, "shadows/state/get", b"")
        except (TimeoutError, BaconError, aiomqtt.MqttError) as err:
            _trace_step("read", STATE_GET, _step_outcome(err), started)
        else:
            # A plain read; its answer is not awaited.
            _trace_step("read", STATE_GET, "sent", started)

    def diagnostics(self) -> dict[str, object]:
        return {
            "connected": self.connected,
            "selected_devices": len(self.selected),
            "online_devices": sum(
                self.available(s) and d.online is True for s, d in self.devices.items()
            ),
            "error": self.error,
            "reconnects": self.reconnects,
            "renewals": self.renewals,
            # P18.1: the region and which list named it; no device data.
            "region": self.client.region,
            "device_list": self.client.device_list_source,
            "region_changes": self.region_changes,
            "cloud_hold": {
                **self.cloud_hold.diagnostics(monotonic()),
                "carried_over_expired": self.grace_expired,
            },
            "live_report": {
                **self._live.diagnostics(monotonic()),
                # P21.8: "regionless" or "regional", never the address.
                "host": self.client.live_host,
            },
            "availability": availability_report.report(
                self.devices, monotonic(), self.available
            ),
            "invalid_messages": self.invalid_messages,
            "states_received": sum(d.state is not None for d in self.devices.values()),
            "metadata_received": sum(bool(d.metadata) for d in self.devices.values()),
            "unconfirmed_commands": sum(d.uncertain for d in self.devices.values()),
            "withdrawn_commands": self.withdrawn_commands,
            # P51b (X115): the last commands with their messages and the
            # unit's report; fixed codes and field names, never a value, a
            # serial or the account.
            "write_traces": self.write_traces.as_dict(),
            "air_conditioners": {
                "midea_climate": {
                    "identified": sum(rac.supported(d) for d in self.devices.values()),
                    "metadata_current": sum(
                        rac.supported(d)
                        and d.metadata_generation == self.generation
                        and self.available(s)
                        and d.online is True
                        for s, d in self.devices.items()
                    ),
                    "sensor_current": sum(
                        rac.supported(d)
                        and d.sensor_generation == self.generation
                        and monotonic() - d.sensor_received_at <= SENSOR_STALE_AFTER
                        and self.available(s)
                        and d.online is True
                        for s, d in self.devices.items()
                    ),
                },
            },
            "dehumidifiers": {
                name: {
                    "identified": sum(
                        dry.family(d) == name for d in self.devices.values()
                    ),
                    "metadata_current": sum(
                        dry.family(d) == name
                        and d.metadata_generation == self.generation
                        and self.available(s)
                        and d.online is True
                        for s, d in self.devices.items()
                    ),
                    "sensor_current": sum(
                        dry.family(d) == name
                        and d.sensor_generation == self.generation
                        and monotonic() - d.sensor_received_at <= SENSOR_STALE_AFTER
                        and self.available(s)
                        and d.online is True
                        for s, d in self.devices.items()
                    ),
                }
                for name in dry.FAMILIES
            },
            "air_purifiers": {
                name: {
                    "identified": sum(
                        purifier.family(d) == name for d in self.devices.values()
                    ),
                    "metadata_current": sum(
                        purifier.family(d) == name
                        and d.metadata_generation == self.generation
                        and self.available(s)
                        and d.online is True
                        for s, d in self.devices.items()
                    ),
                    "sensor_current": sum(
                        purifier.family(d) == name
                        and d.sensor_generation == self.generation
                        and monotonic() - d.sensor_received_at <= SENSOR_STALE_AFTER
                        and self.available(s)
                        and d.online is True
                        for s, d in self.devices.items()
                    ),
                }
                for name in purifier.FAMILIES
            },
            "water_heaters": {
                name: {
                    "identified": sum(
                        dhw.family(d) == name for d in self.devices.values()
                    ),
                    "metadata_current": sum(
                        dhw.family(d) == name
                        and d.metadata_generation == self.generation
                        and self.available(s)
                        and d.online is True
                        for s, d in self.devices.items()
                    ),
                    "sensor_current": sum(
                        dhw.family(d) == name
                        and d.sensor_generation == self.generation
                        and monotonic() - d.sensor_received_at <= SENSOR_STALE_AFTER
                        and self.available(s)
                        and d.online is True
                        for s, d in self.devices.items()
                    ),
                }
                for name in dhw.FAMILIES
            },
            # P18.2: counts only, never values, identifiers or names.
            "water_softeners": {
                name: {
                    "identified": sum(
                        softener.family(d) == name for d in self.devices.values()
                    ),
                    "metadata_current": sum(
                        softener.family(d) == name
                        and d.metadata_generation == self.generation
                        and self.available(s)
                        and d.online is True
                        for s, d in self.devices.items()
                    ),
                    "sensor_current": sum(
                        softener.family(d) == name
                        and d.sensor_generation == self.generation
                        and monotonic() - d.sensor_received_at <= SENSOR_STALE_AFTER
                        and self.available(s)
                        and d.online is True
                        for s, d in self.devices.items()
                    ),
                    "unknown_phase": sum(
                        softener.family(d) == name and softener.unknown_phase(d)
                        for d in self.devices.values()
                    ),
                }
                for name in softener.FAMILIES
            },
            # P18.3: where the daily energy imports stand, per family.
            "bacon_history": history.diagnostics(self.client),
        }


async def withdraw_open_commands(
    accounts: Iterable[BaconAccount], within: float = STOP_WITHDRAWAL_TIMEOUT
) -> None:
    """X134b: best effort before an unload or a stop of Home Assistant.

    The open fields of every running command are taken back at the same time,
    in at most ``within`` seconds altogether. A failure or the time running
    out never fails or holds up the stop; the fields then stay kept as open
    (X134), and the next command of such a field replaces them.
    """
    withdrawals = [item for account in accounts for item in account._stop_withdrawals()]
    if not withdrawals:
        return
    try:
        async with asyncio.timeout(within):
            results = await asyncio.gather(*withdrawals, return_exceptions=True)
    except TimeoutError:
        _LOGGER.debug("Open commands could not all be taken back before the stop")
        return
    for result in results:
        if isinstance(result, BaseException):
            _LOGGER.debug(
                "An open command could not be taken back before the stop",
                exc_info=result,
            )


def _still_open(left: dict[str, Any], baseline: Shadow) -> dict[str, Any]:
    """X134: own open fields the requested state still holds unchanged.

    A field the unit took meanwhile, one removed from the requested state or
    one another source changed since is no longer ours.
    """
    return {
        key: value
        for key, value in left.items()
        if key in baseline.desired
        and _equal(baseline.desired[key], value)
        and not _contains(baseline.reported, {key: value})
    }


def _not_replaced(
    fields: dict[str, Any], superseded: dict[str, Any], handed_over: list[bool]
) -> dict[str, Any]:
    """P61 R4: the open fields a command leaves to remember (X134). One that
    never reached the connection (it waited for its turn to send, or its
    source stopped first) replaced nothing: the own value left open before
    is still the one in the cloud and stays remembered instead of the new."""
    if handed_over:
        return fields
    return {key: value for key, value in fields.items() if key not in superseded}


def _forget(own: tuple[str, str], fields: dict[str, Any]) -> None:
    left = _LEFT_OPEN.get(own)
    if left is None:
        return
    for key in fields:
        left.pop(key, None)
    if not left:
        del _LEFT_OPEN[own]


def _equal(actual: object, value: object) -> bool:
    if isinstance(actual, dict) and isinstance(value, dict):
        return actual.keys() == value.keys() and all(
            _equal(actual[key], value[key]) for key in value
        )
    return _same(actual, value)


def _contains(actual: dict[str, Any], desired: dict[str, Any]) -> bool:
    return all(
        key in actual
        and (
            isinstance(actual[key], dict) and _contains(actual[key], value)
            if isinstance(value, dict)
            else _same(actual[key], value)
        )
        for key, value in desired.items()
    )


def _same(actual: object, value: object) -> bool:
    """C47: 22 and 22.0 are the same number; a bool never equals a number."""
    if (
        isinstance(actual, int | float)
        and isinstance(value, int | float)
        and not isinstance(actual, bool)
        and not isinstance(value, bool)
    ):
        return actual == value
    return type(actual) is type(value) and actual == value


def check_subscription(result: object) -> None:
    """C46: a rejected subscription never counts as a working connection."""
    codes = result if isinstance(result, list | tuple) else ()
    for code in codes:
        value = getattr(code, "value", code)
        if isinstance(value, int) and value >= 0x80:
            raise BaconError("subscription_rejected")


def _mqtt_error(err: aiomqtt.MqttError) -> str:
    if isinstance(err, aiomqtt.MqttCodeError):
        code = getattr(err.rc, "value", err.rc)
        if code in (134, 135):
            return "authentication"
        if code in (151, 152, 159):
            return "rate_limited"
    return "connection"
