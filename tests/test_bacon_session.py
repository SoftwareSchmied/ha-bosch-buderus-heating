"""Ordering, connection recovery and confirmation without command replay."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import aiomqtt
import pytest

from custom_components.bosch_buderus_heating.bacon import session as bacon_session
from custom_components.bosch_buderus_heating.bacon.client import BaconClient
from custom_components.bosch_buderus_heating.bacon.models import (
    BaconError,
    Device,
    topic,
)
from custom_components.bosch_buderus_heating.bacon.session import BaconAccount
from tests.test_bacon_contracts import provider, token

MODULE = "custom_components.bosch_buderus_heating.bacon.session"


def environment():
    client = BaconClient(None, provider())
    client.subject = "account-A"
    client.get_devices = AsyncMock(return_value=("serial-A", "serial-B"))
    # The active-client report has its own tests; it must not use up tokens here.
    client.report_live = AsyncMock()
    account = BaconAccount(client, ("serial-A", "serial-B"), command_timeout=0.025)
    account._set_membership(("serial-A", "serial-B"))
    account.connected = True
    account.generation = 1
    account._mqtt = SimpleNamespace(publish=AsyncMock())
    for serial in account.selected:
        emit(account, "topics/info", {"online": True, "timestamp": 1}, serial)
    return account


def emit(account, suffix, payload, serial="serial-A", **kwargs):
    account.ingest(
        topic("account-A", serial, suffix),
        json.dumps(payload).encode(),
        "account-A",
        **kwargs,
    )


def state(version=1, value="off", desired=None, timestamp=1):
    return {
        "state": {"reported": {"mode": value}, "desired": desired or {}},
        "version": version,
        "timestamp": timestamp,
    }


def test_message_routing_order_and_freshness():
    account = environment()
    listener = Mock()
    unsubscribe = account.add_listener(listener)
    emit(account, "shadows/state/get/accepted", state(3))
    emit(account, "shadows/state/update/accepted", state(2, "on"))
    emit(account, "topics/info", {"online": False, "timestamp": 0})
    assert account.devices["serial-A"].state.version == 3
    assert account.available("serial-A")
    # Another account, removed device and unknown topics cannot mutate this state.
    account.ingest(topic("account-B", "serial-A", "topics/info"), b"{}", "account-A")
    emit(account, "topics/info", {}, "not-selected")
    emit(account, "firmware/get/rejected", {})
    assert "serial-A" not in account._rejected
    with pytest.raises(BaconError, match="conflicting_version"):
        emit(account, "shadows/state/get/accepted", state(3, "on"))
    emit(account, "shadows/state/get/accepted", state(3, timestamp=2))
    assert account.devices["serial-A"].state.timestamp == 2
    emit(account, "topics/meta", {"private": "metadata"})
    emit(account, "topics/sensor", {"items": [{"timestamp": 1, "private": "sensor"}]})
    assert "private" not in json.dumps(account.diagnostics())
    assert "serial-A" not in json.dumps(account.diagnostics())
    unsubscribe()
    listener.reset_mock()
    account._set_membership(("serial-B",))
    emit(account, "topics/info", {"online": True, "timestamp": 99})
    assert not account.available("serial-A")
    listener.assert_not_called()
    account._disconnected()
    assert not account.available("serial-B")


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"online": 1, "timestamp": 5},
        {"online": None, "timestamp": -1},
        {"timestamp": True},
    ],
)
def test_information_fields_are_read_one_by_one(payload):
    """S-41: a missing or malformed online state keeps the known one, a
    missing or malformed timestamp only skips the ordering; nothing raises
    and the message is not counted as invalid."""
    account = environment()
    device = account.devices["serial-A"]
    emit(account, "topics/info", payload)
    assert device.online is True
    assert account.available("serial-A")
    assert account.invalid_messages == 0
    assert device.info_timestamp == (5 if payload.get("timestamp") == 5 else 1)


def test_stored_information_on_the_new_connection_makes_the_device_available():
    account = environment()
    # More than an hour of silence before our reconnect (issue 136).
    account.devices["serial-A"].alive_at -= 3601
    account._disconnected()
    account.connected = True
    account.generation = 2
    assert not account.available("serial-A")
    before = account.devices["serial-A"].alive_at
    emit(account, "topics/info", {"online": True, "timestamp": 2}, retained=True)
    # Stored state and rejections stay ignored; the stored information alone
    # carries the online state.
    emit(account, "shadows/state/get/accepted", state(10), retained=True)
    emit(account, "shadows/state/update/rejected", {}, retained=True)
    assert account.available("serial-A")
    assert account.devices["serial-A"].state is None
    assert not account._rejected
    assert account.devices["serial-A"].alive_at == before
    with patch(MODULE + ".monotonic", return_value=before + 36000):
        assert account.available("serial-A")


@pytest.mark.parametrize("stamp", [1, 2], ids=["unchanged", "newer"])
def test_reconnect_keeps_the_device_at_any_age_of_the_last_sign_of_life(stamp):
    account = environment()
    device = account.devices["serial-A"]
    alive = device.alive_at
    account._disconnected()
    assert not account.available("serial-A")
    account.connected = True
    account.generation = 2
    # Not yet seen on the new connection.
    assert not account.available("serial-A")
    with patch(MODULE + ".monotonic", return_value=alive + 3000):
        emit(
            account, "topics/info", {"online": True, "timestamp": stamp}, retained=True
        )
        assert account.available("serial-A")
        assert device.alive_at == alive
    for offset in (3601, 36000):
        with patch(MODULE + ".monotonic", return_value=alive + offset):
            assert account.available("serial-A")


def test_reconnect_after_hours_of_silence_is_available_from_stored_information():
    account = environment()
    alive = account.devices["serial-A"].alive_at
    account._disconnected()
    account.connected = True
    account.generation = 2
    with patch(MODULE + ".monotonic", return_value=alive + 3 * 3600):
        emit(account, "topics/info", {"online": True, "timestamp": 1}, retained=True)
        assert account.available("serial-A")
        assert account.devices["serial-A"].alive_at == alive


def test_device_without_any_message_of_its_own_is_available_after_boot():
    """Issue 136: the stored information is enough; no sign of life is needed."""
    account = environment()
    account.devices["serial-A"] = Device("serial-A")
    with patch(MODULE + ".monotonic", return_value=100.0):
        emit(account, "topics/info", {"online": True, "timestamp": 5}, retained=True)
        assert account.devices["serial-A"].online is True
        assert account.devices["serial-A"].alive_at is None
        assert account.available("serial-A")


def test_regained_membership_takes_online_state_from_unchanged_information():
    account = environment()
    device = account.devices["serial-A"]
    account._set_membership(("serial-B",))
    assert device.online is None
    account._set_membership(("serial-A", "serial-B"))
    before = device.alive_at
    with patch(MODULE + ".monotonic", return_value=before + 10):
        emit(account, "topics/info", {"online": True, "timestamp": 1}, retained=True)
    assert device.online is True and device.alive_at == before
    # Once set, an equal timestamp is a duplicate again.
    emit(account, "topics/info", {"online": False, "timestamp": 1}, retained=True)
    assert device.online is True


async def test_fake_broker_redelivery_restores_online_state():
    account = environment()
    device = account.devices["serial-A"]
    account._set_membership(("serial-B",))
    account._set_membership(("serial-A", "serial-B"))
    mqtt = Mqtt()
    for _ in range(2):
        mqtt.queue.put_nowait(
            SimpleNamespace(
                topic=topic("account-A", "serial-A", "topics/info"),
                payload=json.dumps({"online": True, "timestamp": 1}).encode(),
                retain=True,
            )
        )
    mqtt.queue.put_nowait(None)
    with pytest.raises(BaconError, match="connection"):
        await account._receive(mqtt, "account-A")
    assert device.online is True and account.invalid_messages == 0
    assert account.available("serial-A")


def reconnected():
    """A fresh connection after more than an hour of device silence."""
    account = environment()
    account.devices["serial-A"].alive_at -= 3601
    account._disconnected()
    account.connected = True
    account.generation = 2
    emit(account, "topics/info", {"online": True, "timestamp": 2}, retained=True)
    assert account.available("serial-A")
    return account, account.devices["serial-A"]


def test_sensor_only_device_stays_available():
    account, device = reconnected()
    start = device.alive_at
    for step, stamp in enumerate((3, 4, 5), start=1):
        with patch(MODULE + ".monotonic", return_value=start + step * 1200):
            emit(account, "topics/sensor", {"items": [{"timestamp": stamp, "t": 1}]})
            assert account.available("serial-A")
            assert device.online is True
    # The last sign of life has no limit any more (issue 136).
    with patch(MODULE + ".monotonic", return_value=start + 3 * 1200 + 3601):
        assert account.available("serial-A")


def test_information_only_on_change_stays_available_without_a_limit():
    account = environment()
    device = account.devices["serial-A"]
    start = device.alive_at
    for offset in (900, 901, 3599.5, 3601, 36000):
        with patch(MODULE + ".monotonic", return_value=start + offset):
            assert account.available("serial-A")


def test_device_reported_state_update_is_sign_of_life():
    account, device = reconnected()
    with patch(MODULE + ".monotonic", return_value=device.alive_at + 1000):
        emit(account, "shadows/state/update/accepted", state(5, "on"))
        assert account.available("serial-A")
        assert device.alive_at == pytest.approx(device.state_received_at)


@pytest.mark.parametrize(
    "suffix,payload",
    [
        ("shadows/state/get/accepted", state(5, "on")),
        (
            "shadows/state/update/accepted",
            {"state": {"desired": {"mode": "on"}}, "version": 5, "timestamp": 1},
        ),
        ("topics/meta", {"ecoEnabled": {"ro": False}}),
    ],
    ids=["own-get-response", "desired-only-ack", "metadata"],
)
def test_cloud_responses_are_not_signs_of_life(suffix, payload):
    account, device = reconnected()
    before = device.alive_at
    with patch(MODULE + ".monotonic", return_value=before + 10):
        emit(account, suffix, payload)
        assert device.alive_at == before
    # Diagnostics only: the stored information keeps the device available.
    assert account.available("serial-A")


@pytest.mark.parametrize(
    "suffix,payload",
    [
        ("topics/info", {"online": True, "timestamp": 9}),
        ("topics/sensor", {"items": [{"timestamp": 9, "t": 1}]}),
        ("shadows/state/update/accepted", state(9, "on")),
    ],
)
def test_retained_messages_never_count_as_sign_of_life(suffix, payload):
    account, device = reconnected()
    before = device.alive_at
    with patch(MODULE + ".monotonic", return_value=before + 10):
        emit(account, suffix, payload, retained=True)
        assert device.alive_at == before
    assert account.available("serial-A")


def test_replayed_sensor_sample_is_not_a_sign_of_life():
    account, device = reconnected()
    emit(account, "topics/sensor", {"items": [{"timestamp": 3, "t": 1}]})
    first = device.alive_at
    with patch(MODULE + ".monotonic", return_value=first + 3000):
        emit(account, "topics/sensor", {"items": [{"timestamp": 3, "t": 1}]})
    assert device.alive_at == first


def test_explicit_offline_information_takes_effect_immediately():
    account, device = reconnected()
    emit(account, "topics/sensor", {"items": [{"timestamp": 3, "t": 1}]})
    assert account.available("serial-A") and device.online is True
    emit(account, "topics/info", {"online": False, "timestamp": 3})
    assert device.online is False
    assert account.available("serial-A")  # connectivity reports "off"
    # Later measurements cannot override the newest information message.
    emit(account, "topics/sensor", {"items": [{"timestamp": 4, "t": 1}]})
    assert device.online is False
    # An older information message cannot bring the device back online.
    emit(account, "topics/info", {"online": True, "timestamp": 2})
    assert device.online is False
    emit(account, "topics/info", {"online": True, "timestamp": 4})
    assert device.online is True


def test_sensor_fields_expire_individually_after_an_hour():
    account = environment()
    device = account.devices["serial-A"]
    emit(account, "shadows/state/get/accepted", state())
    emit(account, "topics/sensor", {"items": [{"timestamp": 1, "a": 1, "b": 2}]})
    start = device.sensor_fields_received_at["a"]
    with patch(MODULE + ".monotonic", return_value=start + 1800):
        emit(account, "topics/sensor", {"items": [{"timestamp": 2, "b": 3}]})
    with patch(MODULE + ".monotonic", return_value=start + 3599.5):
        account.expire_values(device)
        assert device.sensor["a"] == 1
    with patch(MODULE + ".monotonic", return_value=start + 3601):
        account.expire_values(device)
        assert "a" not in device.sensor and device.sensor["b"] == 3
        assert "mode" not in device.state.reported


def test_state_fields_still_expire_after_fifteen_minutes():
    account = environment()
    device = account.devices["serial-A"]
    emit(account, "shadows/state/get/accepted", state())
    start = device.state_fields_received_at["mode"]
    with patch(MODULE + ".monotonic", return_value=start + 899.5):
        account.expire_values(device)
        assert device.state.reported["mode"] == "off"
    with patch(MODULE + ".monotonic", return_value=start + 901):
        account.expire_values(device)
        assert "mode" not in device.state.reported


@pytest.mark.parametrize(
    "outcome",
    [
        "reported",
        "lost_puback",
        "desired_only",
        "rejected",
        "disconnected",
        "offline",
        "removed",
        "new_connection",
        "stale_version",
        "retained",
        "cancel",
    ],
)
async def test_command_needs_reported_confirmation(outcome):
    account = environment()
    published = []

    async def publish(name, payload, **kwargs):
        published.append((name, payload, kwargs))
        if name.endswith("/get"):
            # The first read is the baseline; a later one sees a newer shadow.
            reads = sum(n.endswith("/get") for n, _, _ in published)
            later = reads > 1
            emit(
                account,
                "shadows/state/get/accepted",
                state(10 if later else 1, timestamp=9 if later else 1),
            )
            return
        assert kwargs == {"qos": 1, "retain": False}
        if json.loads(payload) == {"state": {"desired": {"mode": None}}}:
            # X70: the open field of the unconfirmed command is taken back.
            return
        assert json.loads(payload) == {"state": {"desired": {"mode": "on"}}}
        if outcome in ("reported", "lost_puback"):
            emit(account, "shadows/state/update/accepted", state(2, "on", timestamp=2))
            if outcome == "lost_puback":
                raise aiomqtt.MqttError("PUBACK lost")
        elif outcome == "desired_only":
            emit(
                account,
                "shadows/state/update/accepted",
                state(2, desired={"mode": "on"}),
            )
        elif outcome == "rejected":
            emit(account, "shadows/state/update/rejected", {"code": 400})
        elif outcome == "disconnected":
            account._disconnected()
        elif outcome == "offline":
            emit(account, "topics/info", {"online": False, "timestamp": 2})
        elif outcome == "removed":
            account._set_membership(())
        elif outcome == "new_connection":
            account.generation += 1
            emit(account, "shadows/state/update/accepted", state(2, "on", timestamp=2))
        elif outcome == "stale_version":
            emit(account, "shadows/state/update/accepted", state())
        elif outcome == "retained":
            emit(
                account, "shadows/state/update/accepted", state(2, "on"), retained=True
            )
        else:
            raise asyncio.CancelledError

    account._mqtt.publish.side_effect = publish
    if outcome in ("reported", "lost_puback"):
        assert (
            await account.write_state("serial-A", {"mode": "on"}, lambda d, v: True)
        ).version == 2
    elif outcome == "cancel":
        with pytest.raises(asyncio.CancelledError):
            await account.write_state("serial-A", {"mode": "on"}, lambda d, v: True)
        assert account.devices["serial-A"].uncertain
    else:
        with pytest.raises(BaconError, match="command_unconfirmed"):
            await account.write_state("serial-A", {"mode": "on"}, lambda d, v: True)
        # C50: a plain read follows at once while the connection still holds
        # the device; its full response settles the uncertainty.
        clarified = outcome not in ("disconnected", "removed")
        assert account.devices["serial-A"].uncertain is not clarified
        assert sum(n.endswith("/get") for n, _, _ in published) == 1 + clarified
    updates = [json.loads(p) for n, p, _ in published if n.endswith("/update")]
    # The command goes out once; X70: an open field is taken back once, but
    # never after a rejection, without the connection or when it was taken.
    withdrawn = outcome in ("desired_only", "offline", "stale_version", "retained")
    assert (
        updates
        == [{"state": {"desired": {"mode": "on"}}}]
        + [{"state": {"desired": {"mode": None}}}] * withdrawn
    )
    assert account.withdrawn_commands == withdrawn


@pytest.mark.parametrize(
    "case,category",
    [
        ("unsupported", "unsupported_command"),
        ("pending", "busy"),
        ("offline", "device_unavailable"),
        ("empty", "device_unavailable"),
        ("invalid", "invalid_payload"),
        ("unknown", "invalid_identifier"),
    ],
)
async def test_command_preconditions_never_publish_update(case, category):
    account = environment()

    async def publish(*args, **kwargs):
        emit(
            account,
            "shadows/state/get/accepted",
            state(desired={"mode": "on"} if case == "pending" else {}),
        )

    account._mqtt.publish.side_effect = publish
    if case == "offline":
        emit(account, "topics/info", {"online": False, "timestamp": 2})
    desired = (
        {}
        if case == "empty"
        else {"mode": float("nan")}
        if case == "invalid"
        else {"mode": "on"}
    )
    with pytest.raises(BaconError, match=category):
        await account.write_state(
            "other" if case == "unknown" else "serial-A",
            desired,
            lambda d, v: case != "unsupported",
        )
    assert all(
        not c.args[0].endswith("/update") for c in account._mqtt.publish.await_args_list
    )


async def test_noop_and_parallel_reads_are_safe():
    account = environment()

    async def publish(*args, **kwargs):
        with pytest.raises(BaconError, match="busy"):
            await account.read_state("serial-A")
        emit(account, "shadows/state/get/accepted", state())

    account._mqtt.publish.side_effect = publish
    assert (
        await account.write_state("serial-A", {"mode": "off"}, lambda d, v: True)
    ).version == 1
    assert account._mqtt.publish.await_count == 1
    account._disconnected()
    with pytest.raises(BaconError, match="connection"):
        await account.read_state("serial-A")


@pytest.mark.parametrize("case", ["timeout", "error", "rejected", "disconnected"])
async def test_read_failure_cleans_waiter(case):
    account = environment()

    async def publish(*args, **kwargs):
        if case == "error":
            raise aiomqtt.MqttError("private")
        if case == "rejected":
            emit(account, "shadows/state/get/rejected", {"code": 400})
        if case == "disconnected":
            account._disconnected()

    account._mqtt.publish.side_effect = publish
    with pytest.raises(BaconError):
        await account.read_state("serial-A")
    assert not account._readers


async def test_writes_are_serialized_per_device_and_freeze_input():
    account = environment()
    versions = {"serial-A": 1, "serial-B": 1}
    values = {"serial-A": "off", "serial-B": "off"}
    active = set()

    async def publish(name, payload, **kwargs):
        serial = name.split("/")[3]
        if name.endswith("/get"):
            assert serial not in active
            active.add(serial)
            await asyncio.sleep(0)
            emit(
                account,
                "shadows/state/get/accepted",
                state(versions[serial], values[serial]),
                serial,
            )
        else:
            versions[serial] += 1
            values[serial] = json.loads(payload)["state"]["desired"]["mode"]
            active.remove(serial)
            emit(
                account,
                "shadows/state/update/accepted",
                state(versions[serial], values[serial]),
                serial,
            )

    account._mqtt.publish.side_effect = publish
    await asyncio.gather(
        account.write_state("serial-A", {"mode": "on"}, lambda d, v: True),
        account.write_state("serial-A", {"mode": "off"}, lambda d, v: True),
        account.write_state("serial-B", {"mode": "on"}, lambda d, v: True),
    )
    assert values == {"serial-A": "off", "serial-B": "on"}


@pytest.mark.parametrize(
    "error,category,retry",
    [
        (BaconError("authentication"), "authentication", False),
        (BaconError("account_changed"), "account_changed", False),
        (BaconError("rate_limited", 120), "rate_limited", True),
        (aiomqtt.MqttCodeError(135), "authentication", False),
        (aiomqtt.MqttCodeError(151), "rate_limited", True),
        (aiomqtt.MqttError("secret"), "connection", True),
    ],
)
async def test_lifecycle_classifies_errors_and_backs_off(error, category, retry):
    account = environment()
    account.run_connection = AsyncMock(side_effect=error)
    with patch(MODULE + ".asyncio.sleep", side_effect=asyncio.CancelledError) as sleep:
        if retry:
            with pytest.raises(asyncio.CancelledError):
                await account.run()
            assert sleep.call_args.args[0] >= 5
        else:
            await account.run()
            sleep.assert_not_called()
    assert account.error == category
    assert not account.connected
    assert category in json.dumps(account.diagnostics())


class Mqtt:
    def __init__(self):
        self.queue = asyncio.Queue()
        self.publish = AsyncMock()
        self.subscribe = AsyncMock()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    @property
    def messages(self):
        return self.stream()

    async def stream(self):
        while True:
            value = await self.queue.get()
            if value is None:
                return
            yield value


async def test_connection_uses_exact_transport_and_renews_token():
    account = environment()
    mqtt = Mqtt()
    factory = Mock(return_value=mqtt)
    account._factory = factory
    account.client.tokens.get_access_token.side_effect = [
        token(),
        token(signature="new"),
    ]
    with patch(MODULE + ".MAINTENANCE_INTERVAL", 0.001):
        await account.run_connection()
    kwargs = factory.call_args.kwargs
    assert kwargs["protocol"] == aiomqtt.ProtocolVersion.V5
    assert kwargs["username"] == "account-A"
    assert kwargs["password"] == token()
    assert kwargs["websocket_headers"]["Authorization"] == "Bearer " + token()
    assert kwargs["websocket_path"] == "/mqtt"
    assert kwargs["clean_start"] is True
    mqtt.subscribe.assert_awaited_once_with("users/account-A/#", qos=1)
    assert mqtt.publish.await_count == 2
    assert all(c.args[1] == b"" for c in mqtt.publish.await_args_list)


async def test_removed_devices_and_malformed_messages_during_stream():
    account = environment()
    mqtt = Mqtt()
    account._factory = Mock(return_value=mqtt)
    removed = asyncio.Event()

    async def listed(_selected):
        if account.client.get_devices.await_count == 1:
            return ("serial-A",)
        removed.set()
        return ()

    account.client.get_devices.side_effect = listed
    mqtt.queue.put_nowait(
        SimpleNamespace(
            topic=topic("account-A", "serial-A", "topics/info"),
            payload=b"bad",
            retain=False,
        )
    )
    with (
        patch(MODULE + ".MAINTENANCE_INTERVAL", 0.001),
        patch(MODULE + ".RESYNC_INTERVAL", 0.001),
    ):
        task = asyncio.create_task(account.run_connection())
        await removed.wait()
        mqtt.queue.put_nowait(None)
        with pytest.raises(BaconError, match="connection"):
            await task
    assert account.invalid_messages == 1
    assert not account.available("serial-A")


async def test_stream_rate_limit_and_empty_account():
    account = environment()
    account.client.get_devices.return_value = ()
    with pytest.raises(BaconError, match="devices_unavailable"):
        await account.run_connection()
    account._set_membership(("serial-A",))
    mqtt = Mqtt()
    mqtt.queue.put_nowait(
        SimpleNamespace(
            topic=topic("account-A", "serial-A", "shadows/state/get/rejected"),
            payload=b'{"code":429}',
            retain=False,
        )
    )
    with pytest.raises(BaconError, match="rate_limited"):
        await account._receive(mqtt, "account-A")


async def test_close_cancels_background_task():
    account = environment()
    task = asyncio.create_task(asyncio.sleep(60))
    account.attach_task(task)
    await account.close()
    assert task.cancelled()
    assert not account.connected


# ------------------------------------------------- 0.9 review fixes (C45-C59)


class Refusing(Mqtt):
    """A broker refusing the sign-in with an MQTT 5 CONNACK reason."""

    def __init__(self, code):
        super().__init__()
        self.code = code

    async def __aenter__(self):
        raise aiomqtt.MqttCodeError(self.code, "refused")


def broker_sequence(*clients):
    """Hand out the given clients; each working session ends at once."""
    for client in clients:
        if not isinstance(client, Refusing):
            client.queue.put_nowait(None)
    return Mock(side_effect=list(clients))


@pytest.mark.parametrize(
    ("codes", "outcome"),
    [
        ((135,), "connected"),
        ((134,), "connected"),
        ((135, 135), "authentication"),
        ((151,), "rate_limited"),
    ],
)
async def test_refused_mqtt_sign_in_retries_once_with_a_fresh_token(codes, outcome):
    """C45: as for HTTP 401, a refused sign-in first gets one fresh token."""
    account = environment()
    working = Mqtt()
    account._factory = broker_sequence(*(Refusing(c) for c in codes), working)
    tokens = account.client.tokens.get_access_token
    tokens.side_effect = [token(), token(signature="fresh")]
    if outcome == "connected":
        # The fresh token connects; the closed stream then ends the session.
        with pytest.raises(BaconError, match="connection"):
            await account.run_connection()
        assert account._factory.call_count == 2
        fresh = token(signature="fresh")
        assert account._factory.call_args.kwargs["password"] == fresh
        working.subscribe.assert_awaited_once()
    else:
        with pytest.raises(aiomqtt.MqttCodeError) as caught:
            await account.run_connection()
        assert caught.value.rc == codes[-1]
        assert account._factory.call_count == len(codes)
    refreshes = [c for c in tokens.await_args_list if c.kwargs.get("force_refresh")]
    retried = outcome != "rate_limited"
    assert len(refreshes) == int(retried)
    if retried:
        assert refreshes[0].kwargs["rejected_token"] == token()


async def test_refused_mqtt_sign_in_twice_still_requests_sign_in():
    """C45: only the second refusal ends the session as a sign-in failure."""
    account = environment()
    account._factory = broker_sequence(Refusing(135), Refusing(135))
    account.client.tokens.get_access_token.side_effect = [
        token(),
        token(signature="fresh"),
    ]
    errors = []
    account.on_error = errors.append
    with patch(MODULE + ".asyncio.sleep") as sleep:
        await account.run()
    sleep.assert_not_called()
    assert account.error == "authentication"
    assert [e.category for e in errors] == ["authentication"]


@pytest.mark.parametrize(
    ("codes", "rejected"),
    [([SimpleNamespace(value=0x87)], True), ((0x80,), True), ([1], False)],
)
async def test_rejected_subscription_is_a_connection_failure(codes, rejected):
    """C46: SUBACK reason codes of 0x80 or higher never count as connected."""
    account = environment()
    mqtt = Mqtt()
    mqtt.subscribe.return_value = codes
    mqtt.queue.put_nowait(None)
    account._factory = Mock(return_value=mqtt)
    account.connected = False
    seen = []
    account.add_listener(lambda: seen.append(account.connected))
    with pytest.raises(
        BaconError, match="subscription_rejected" if rejected else "connection"
    ):
        await account.run_connection()
    assert any(seen) is not rejected
    account.run_connection = AsyncMock(side_effect=BaconError("subscription_rejected"))
    with (
        patch(MODULE + ".asyncio.sleep", side_effect=asyncio.CancelledError) as sleep,
        pytest.raises(asyncio.CancelledError),
    ):
        await account.run()
    assert account.error == "subscription_rejected"
    assert sleep.call_args.args[0] == 60


@pytest.mark.parametrize(
    ("desired", "reported", "busy"),
    [
        ({"temp": 22.0}, {"temp": 22}, False),
        ({"temp": 22}, {"temp": 22.0}, False),
        ({"nested": {"temp": 21.5}}, {"nested": {"temp": 21.5}}, False),
        ({"temp": 22.5}, {"temp": 22}, True),
        ({"power": True}, {"power": 1}, True),
        ({"power": 0}, {"power": False}, True),
        ({"mode": "22"}, {"mode": 22}, True),
    ],
)
async def test_pending_numbers_compare_by_value(desired, reported, busy):
    """C47: 22.0 and 22 are equal; booleans and texts never equal numbers."""
    account = environment()
    writes = []

    async def publish(name, payload, **kwargs):
        if name.endswith("/get"):
            shadow = {
                "state": {"reported": {"level": 1, **reported}, "desired": desired},
                "version": 1,
                "timestamp": 1,
            }
            emit(account, "shadows/state/get/accepted", shadow)
            return
        writes.append(json.loads(payload))
        emit(account, "shadows/state/update/accepted", state(2, "on", timestamp=2))

    account._mqtt.publish.side_effect = publish
    # X70: an open change makes only a command of the same field wait.
    command = {"mode": "on", **desired}
    if busy:
        with pytest.raises(BaconError, match="busy"):
            await account.write_state("serial-A", command, lambda d, v: True)
        assert writes == []
    else:
        await account.write_state("serial-A", command, lambda d, v: True)
        assert writes == [{"state": {"desired": command}}]


async def test_failed_clarifying_read_keeps_the_uncertainty():
    """C50: the follow-up read is bounded and never turns into a command."""
    account = environment()
    reads, updates = [], []

    async def publish(name, payload, **kwargs):
        if name.endswith("/update"):
            updates.append(name)
            return
        reads.append(name)
        if len(reads) == 1:
            emit(account, "shadows/state/get/accepted", state())
            return
        # The follow-up read hangs beyond the command timeout.
        await asyncio.sleep(1)

    account._mqtt.publish.side_effect = publish
    with pytest.raises(BaconError, match="command_unconfirmed"):
        await account.write_state("serial-A", {"mode": "on"}, lambda d, v: True)
    assert account.devices["serial-A"].uncertain
    # The command once and, X70, the withdrawal of its open field once.
    assert len(reads) == 2 and len(updates) == 2
    # A later full read settles it, as before.
    emit(account, "shadows/state/get/accepted", state(3, "on"))
    assert not account.devices["serial-A"].uncertain


async def run_connection_until(account, mqtt, condition):
    """Run one connection with short intervals until the condition holds."""
    account._factory = Mock(return_value=mqtt)
    with (
        patch(MODULE + ".MAINTENANCE_INTERVAL", 0.001),
        patch(MODULE + ".RESYNC_INTERVAL", 0.001),
    ):
        task = asyncio.create_task(account.run_connection())
        try:
            for _ in range(2000):
                if condition() or task.done():
                    break
                await asyncio.sleep(0.001)
            assert condition()
            assert not task.done()
        finally:
            mqtt.queue.put_nowait(None)
            with pytest.raises(BaconError, match="connection"):
                await task


@pytest.mark.parametrize(
    "category", ["service_unavailable", "connection", "invalid_device_list"]
)
async def test_failed_periodic_device_list_keeps_the_connection(category):
    """C48: a single failure of the claim service keeps MQTT and membership."""
    account = environment()
    mqtt = Mqtt()
    calls, during = [], []

    async def listed(_selected):
        calls.append(1)
        if len(calls) == 2:
            raise BaconError(category)
        if len(calls) == 1:
            return ("serial-A", "serial-B")
        if len(calls) == 3:
            during.append((account.connected, account.error, set(account._claimed)))
        return ("serial-A",)

    account.client.get_devices.side_effect = listed
    errors = []
    account.on_error = errors.append
    await run_connection_until(account, mqtt, lambda: len(calls) >= 3)
    assert during == [(True, category, {"serial-A", "serial-B"})]
    assert [e.category for e in errors] == [category]
    # The next successful list applies the membership and clears the error.
    assert account._claimed == {"serial-A"} and account.error is None
    gets = [c.args[0] for c in mqtt.publish.await_args_list]
    # Read after connecting and after the failed list, not after removal.
    assert gets.count(topic("account-A", "serial-B", "shadows/state/get")) == 2


@pytest.mark.parametrize("category", ["paused", "rate_limited"])
async def test_paused_periodic_device_list_skips_the_state_reads(category):
    """C48: during a shared pause, the state reads of that round wait too."""
    account = environment()
    mqtt = Mqtt()
    calls = []

    async def listed(_selected):
        calls.append(1)
        if len(calls) == 1:
            return ("serial-A",)
        raise BaconError(category, 120)

    account.client.get_devices.side_effect = listed
    await run_connection_until(account, mqtt, lambda: len(calls) >= 3)
    # Only the first round after connecting read the state.
    assert mqtt.publish.await_count == 1
    assert account.error == category and account._claimed == {"serial-A"}


@pytest.mark.parametrize(
    "category", ["authentication", "account_changed", "source_stopped"]
)
async def test_fatal_periodic_device_list_failure_still_ends_the_connection(
    category,
):
    account = environment()
    mqtt = Mqtt()
    calls = []

    async def listed(_selected):
        calls.append(1)
        if len(calls) == 1:
            return ("serial-A",)
        raise BaconError(category)

    account.client.get_devices.side_effect = listed
    account._factory = Mock(return_value=mqtt)
    with (
        patch(MODULE + ".MAINTENANCE_INTERVAL", 0.001),
        patch(MODULE + ".RESYNC_INTERVAL", 0.001),
        pytest.raises(BaconError, match=category),
    ):
        await account.run_connection()


async def test_local_pause_does_not_extend_the_shared_pause():
    """C49: a locally blocked attempt waits for the pause, never extends it."""
    import aiohttp

    from custom_components.bosch_buderus_heating.managed_bacon import (
        ManagedBaconAccount,
    )
    from custom_components.bosch_buderus_heating.pointt.transport import (
        RateLimitBackoff,
    )

    now = [1000.0]
    backoff = RateLimitBackoff(clock=lambda: now[0])
    backoff.activate(60)
    now[0] += 30

    def refuse(*args, **kwargs):
        raise aiohttp.ClientError()

    client = BaconClient(
        SimpleNamespace(get=refuse), provider(), backoff=backoff, clock=lambda: now[0]
    )
    pool = SimpleNamespace(
        updated=lambda serial=None: None,
        connection=SimpleNamespace(bacon_backoff=backoff),
        guard=lambda: None,
        auth_failed=asyncio.Event(),
        sources={},
    )
    account = ManagedBaconAccount(pool, client)
    sleeps = []

    async def sleep(delay):
        sleeps.append((now[0], backoff.remaining, delay, account.error))
        now[0] += delay
        if len(sleeps) == 2:
            raise asyncio.CancelledError

    with (
        patch(MODULE + ".asyncio.sleep", side_effect=sleep),
        pytest.raises(asyncio.CancelledError),
    ):
        await account.run()
    # The pause still ends at t=1060, and the first wait lasts until then.
    assert sleeps[0] == (1030.0, 30.0, 30.0, "paused")
    assert sleeps[1][:2] == (1060.0, 0.0) and sleeps[1][3] == "connection"


async def test_planned_renewal_reconnects_at_once_without_a_device_list():
    """C52: a token renewal reconnects without a pause and without a claim."""
    account = environment()
    first, second = Mqtt(), Mqtt()
    account._factory = Mock(side_effect=[first, second])
    account.client.tokens.get_access_token.side_effect = [
        token(),
        token(signature="2"),
        token(signature="2"),
        token(signature="3"),
    ]
    with (
        patch(MODULE + ".MAINTENANCE_INTERVAL", 0.001),
        patch(MODULE + ".asyncio.sleep", side_effect=asyncio.CancelledError) as sleep,
        pytest.raises(asyncio.CancelledError),
    ):
        await account.run()
    assert account._factory.call_count == 2
    assert account._factory.call_args.kwargs["password"] == token(signature="2")
    assert account.client.get_devices.await_count == 1
    assert account.renewals == 1
    # A second renewal within five minutes takes the normal backoff.
    assert account.reconnects == 1
    sleep.assert_called_once_with(5)
    diagnostics = account.diagnostics()
    assert diagnostics["renewals"] == 1 and diagnostics["reconnects"] == 1


async def test_renewal_with_an_old_device_list_asks_the_claim_service():
    account = environment()
    account._renewing = True
    account._synced_at = None
    account.client.get_devices.return_value = ()
    with pytest.raises(BaconError, match="devices_unavailable"):
        await account.run_connection()
    account.client.get_devices.assert_awaited_once()


def test_offline_device_shows_disconnected_after_restart_and_hour():
    """C51: an offline state needs no sign of life to be shown."""
    from custom_components.bosch_buderus_heating.bacon.entity import (
        BaconConnectivity,
    )

    account = environment()
    account.devices["serial-A"] = Device("serial-A")
    entity = BaconConnectivity(account, "serial-A")
    # Retained information after a restart, without any sign of life.
    emit(account, "topics/info", {"online": False, "timestamp": 7}, retained=True)
    assert entity.available and entity.is_on is False
    emit(account, "topics/info", {"online": False, "timestamp": 8})
    later = account.devices["serial-A"].alive_at + 3601
    with patch(MODULE + ".monotonic", return_value=later):
        assert entity.available and entity.is_on is False
        # Online needs no recent sign of life either (issue 136).
        emit(account, "topics/info", {"online": True, "timestamp": 9}, retained=True)
        assert entity.available and entity.is_on is True
    # A new connection needs the information again.
    account._disconnected()
    account.connected, account.generation = True, 2
    assert not entity.available


def test_information_without_a_type_keeps_model_and_descriptions():
    """C53: a missing or empty appliance type is no model change."""
    account = environment()
    device = account.devices["serial-A"]
    info = {"online": True, "timestamp": 2, "appliance": {"type": "model-1"}}
    emit(account, "topics/info", info)
    emit(account, "topics/meta", {"field": {"ro": False}})
    emit(account, "shadows/state/get/accepted", state())
    for stamp, partial in enumerate(
        ({}, {"appliance": None}, {"appliance": {"type": ""}}), start=3
    ):
        emit(account, "topics/info", {"online": True, "timestamp": stamp, **partial})
        assert device.model == "model-1"
        assert device.metadata and device.state is not None
    assert not account._refresh
    emit(
        account,
        "topics/info",
        {"online": True, "timestamp": 9, "appliance": {"type": "model-2"}},
    )
    assert device.model == "model-2"
    assert not device.metadata and device.state is None
    assert account._refresh == {"serial-A"}


async def test_model_change_requests_descriptions_without_reconnecting():
    """C53: metadata and state of a replaced model arrive on the same session."""
    from unittest.mock import call

    account = environment()
    mqtt = Mqtt()
    emit(
        account,
        "topics/info",
        {"online": True, "timestamp": 2, "appliance": {"type": "model-1"}},
    )
    mqtt.queue.put_nowait(
        SimpleNamespace(
            topic=topic("account-A", "serial-A", "topics/info"),
            payload=json.dumps(
                {"online": True, "timestamp": 3, "appliance": {"type": "model-2"}}
            ).encode(),
            retain=False,
        )
    )
    meta = call(topic("account-A", "serial-A", "topics/meta"), qos=1)
    await run_connection_until(
        account, mqtt, lambda: meta in mqtt.subscribe.await_args_list
    )
    assert account._factory.call_count == 1
    gets = [c.args[0] for c in mqtt.publish.await_args_list]
    assert gets.count(topic("account-A", "serial-A", "shadows/state/get")) >= 2
    assert not account._refresh


async def test_unexpected_failure_reconnects_with_backoff_and_logs_once(caplog):
    """C59: an unexpected error neither ends the session nor floods the log."""
    account = environment()
    account.run_connection = AsyncMock(
        side_effect=[RuntimeError("private detail"), RuntimeError("private detail")]
    )
    delays = []

    async def sleep(delay):
        delays.append(delay)
        if len(delays) == 2:
            raise asyncio.CancelledError

    with (
        patch(MODULE + ".asyncio.sleep", side_effect=sleep),
        pytest.raises(asyncio.CancelledError),
    ):
        await account.run()
    assert delays == [5, 10]
    assert account.error == "internal" and account.reconnects == 2
    warnings = [r for r in caplog.records if r.levelname == "WARNING"]
    assert len(warnings) == 1
    assert "RuntimeError" in warnings[0].getMessage()
    assert "private detail" not in warnings[0].getMessage()


async def test_failing_listener_does_not_end_the_session():
    """C59: a listener failure on the receive path retries the connection."""
    account = environment()
    account._factory = Mock(return_value=Mqtt())
    failing = [True]

    def listener():
        if failing[0]:
            raise ValueError("entity")

    account.add_listener(listener)
    delays = []

    async def sleep(delay):
        delays.append(delay)
        failing[0] = False
        raise asyncio.CancelledError

    with (
        patch(MODULE + ".asyncio.sleep", side_effect=sleep),
        pytest.raises(asyncio.CancelledError),
    ):
        await account.run()
    assert delays == [5]
    assert account.error == "internal" and not account.connected


async def test_close_tolerates_a_task_that_already_failed():
    """C59: unloading never re-raises an earlier failure of the session task."""
    account = environment()

    async def failed():
        raise RuntimeError("earlier")

    task = asyncio.create_task(failed())
    await asyncio.gather(task, return_exceptions=True)
    account.attach_task(task)
    await account.close()
    assert not account.connected


def test_first_sensor_sample_after_a_restart_is_not_shown_when_old():
    account, device = reconnected()
    device.sensor.clear()
    device.sensor_fields_received_at.clear()
    device.sensor_timestamp = -1
    # The cloud still delivers the last sample of 20 hours ago.
    with patch(MODULE + ".time", return_value=1_800_000_000):
        emit(
            account,
            "topics/sensor",
            {"items": [{"timestamp": 1_800_000_000 - 20 * 3600, "t": 1}]},
        )
        assert device.sensor == {}
        assert device.sensor_timestamp == -1
        # A sample of the last minutes is current.
        emit(
            account,
            "topics/sensor",
            {"items": [{"timestamp": 1_800_000_000 - 60, "t": 2}]},
        )
    assert device.sensor["t"] == 2


class ShadowService:
    """A shadow like the cloud keeps it: requested and reported state.

    The unit takes a requested field only when ``accepts`` allows it, as
    an air conditioner that ignores Turbo while Eco is on. A ``null``
    removes a requested field.
    """

    def __init__(self, account, reported, accepts):
        self.account, self.accepts = account, accepts
        self.reported, self.desired = dict(reported), {}
        self.version, self.updates = 1, []
        account._mqtt.publish.side_effect = self.publish

    def document(self):
        return {
            "state": {"reported": dict(self.reported), "desired": dict(self.desired)},
            "version": self.version,
            "timestamp": self.version,
        }

    async def publish(self, name, payload, **kwargs):
        if name.endswith("/get"):
            emit(self.account, "shadows/state/get/accepted", self.document())
            return
        patch = json.loads(payload)["state"]["desired"]
        self.updates.append(patch)
        for key, value in patch.items():
            if value is None:
                self.desired.pop(key, None)
            else:
                self.desired[key] = value
        self.version += 1
        emit(
            self.account,
            "shadows/state/update/accepted",
            {"state": {"desired": patch}, "version": self.version, "timestamp": 1},
        )
        taken = {
            key: value
            for key, value in patch.items()
            if value is not None and self.accepts(key)
        }
        if taken:
            self.reported.update(taken)
            for key in taken:
                self.desired.pop(key, None)
            self.version += 1
            emit(
                self.account,
                "shadows/state/update/accepted",
                {
                    "state": {"reported": taken},
                    "version": self.version,
                    "timestamp": self.version,
                },
            )


async def test_an_ignored_comfort_function_never_blocks_the_unit():
    """X70: Turbo during Eco is not taken; every other command still works,
    and the open Turbo request is taken back, so Turbo may be tried again."""
    account = environment()
    shadow = ShadowService(
        account,
        {"mode": "cool", "fullPowerEnabled": False, "ecoEnabled": True},
        lambda key: key != "fullPowerEnabled",
    )
    with pytest.raises(BaconError, match="command_unconfirmed"):
        await account.write_state(
            "serial-A", {"fullPowerEnabled": True}, lambda d, v: True
        )
    assert shadow.desired == {}
    assert account.withdrawn_commands == 1
    result = await account.write_state("serial-A", {"mode": "heat"}, lambda d, v: True)
    assert result.reported["mode"] == "heat"
    # The same function again: sent once more, as a new command.
    with pytest.raises(BaconError, match="command_unconfirmed"):
        await account.write_state(
            "serial-A", {"fullPowerEnabled": True}, lambda d, v: True
        )
    assert shadow.updates == [
        {"fullPowerEnabled": True},
        {"fullPowerEnabled": None},
        {"mode": "heat"},
        {"fullPowerEnabled": True},
        {"fullPowerEnabled": None},
    ]


async def test_an_open_request_of_another_source_blocks_only_its_field():
    """X70: an open request (for example from the app) of another field does
    not block; one of the same field still makes the command wait."""
    account = environment()
    shadow = ShadowService(account, {"mode": "cool", "fanSpeed": "low"}, bool)
    shadow.desired = {"fanSpeed": "high"}
    result = await account.write_state("serial-A", {"mode": "heat"}, lambda d, v: True)
    assert result.reported["mode"] == "heat"
    with pytest.raises(BaconError, match="busy"):
        await account.write_state("serial-A", {"fanSpeed": "auto"}, lambda d, v: True)
    # The other source's open request stays untouched.
    assert shadow.desired == {"fanSpeed": "high"}
    assert shadow.updates == [{"mode": "heat"}]


async def test_a_failed_withdrawal_is_not_counted_and_not_repeated():
    account = environment()
    shadow = ShadowService(account, {"mode": "off"}, lambda key: False)
    serve = shadow.publish

    async def publish(name, payload, **kwargs):
        if json.loads(payload or b"{}").get("state", {}).get("desired") == {
            "mode": None
        }:
            shadow.updates.append({"mode": None})
            raise aiomqtt.MqttError("lost")
        await serve(name, payload, **kwargs)

    account._mqtt.publish.side_effect = publish
    with pytest.raises(BaconError, match="command_unconfirmed"):
        await account.write_state("serial-A", {"mode": "on"}, lambda d, v: True)
    assert shadow.updates == [{"mode": "on"}, {"mode": None}]
    assert account.withdrawn_commands == 0
    assert account.diagnostics()["withdrawn_commands"] == 0


async def unconfirmed_heat(account, shadow, desired=None):
    """Start a command the unit does not take; return once it went out."""
    desired = desired or {"mode": "heat"}
    sent = asyncio.Event()
    serve = shadow.publish

    async def publish(name, payload, **kwargs):
        await serve(name, payload, **kwargs)
        if name.endswith("/update"):
            sent.set()

    account._mqtt.publish.side_effect = publish
    command = asyncio.create_task(
        account.write_state("serial-A", desired, lambda d, v: True)
    )
    await sent.wait()
    return command


def withdrawals(account, *, lost=False, hang=None):
    """The null requests a stop sends: lost on their way, or hanging until
    ``hang`` is set."""
    serve = account._mqtt.publish.side_effect

    async def publish(name, payload, **kwargs):
        if name.endswith("/update") and None in (
            json.loads(payload)["state"]["desired"].values()
        ):
            if lost:
                raise aiomqtt.MqttError("lost")
            if hang is not None:
                await hang.wait()
        await serve(name, payload, **kwargs)

    account._mqtt.publish.side_effect = publish


def successor(shadow):
    """A new session of the same account after a reload, on the same cloud."""
    account = environment()
    shadow.account = account
    account._mqtt.publish.side_effect = shadow.publish
    return account


@pytest.mark.parametrize("stop", ["unload", "cancel"])
async def test_a_reload_during_an_unconfirmed_command_leaves_no_busy_field(stop):
    """X134: the unit has not taken the mode yet when a reload stops the
    command. Its open request stays in the cloud, as nothing gets through
    any more (X134b: the withdrawal of the unload is lost); the next
    session's command of that field replaces it instead of waiting for it
    as busy."""
    account = environment()
    shadow = ShadowService(account, {"mode": "cool"}, lambda key: False)
    command = await unconfirmed_heat(account, shadow)
    if stop == "unload":
        withdrawals(account, lost=True)
        await account.close()
        with pytest.raises(BaconError, match="command_unconfirmed"):
            await command
    else:
        command.cancel()
        with pytest.raises(asyncio.CancelledError):
            await command
    assert shadow.desired == {"mode": "heat"}
    assert account.withdrawn_commands == 0
    # After the reload the unit takes requests again.
    shadow.accepts = bool
    account = successor(shadow)
    result = await account.write_state("serial-A", {"mode": "dry"}, lambda d, v: True)
    assert result.reported["mode"] == "dry"
    assert shadow.desired == {}
    assert shadow.updates == [{"mode": "heat"}, {"mode": "dry"}]
    # Nothing of the old command is left over for a later one.
    assert await account.write_state("serial-A", {"mode": "auto"}, lambda d, v: True)


@pytest.mark.parametrize("end", ["waiting", "stopped", "handed_over"])
async def test_a_command_ended_before_it_was_sent_keeps_the_left_request(end):
    """P61 R4: a command that would replace an own request left open (X134)
    ends before its message reaches the connection: it waited for its turn
    to send when a reload cancelled it, or its source stopped first. In the
    cloud the old request stays, so it stays remembered and the next command
    replaces it instead of waiting for it as busy. A command whose message
    was handed over may be out: its value is remembered instead."""
    account = environment()
    shadow = ShadowService(account, {"mode": "cool"}, lambda key: False)
    command = await unconfirmed_heat(account, shadow)
    command.cancel()
    with pytest.raises(asyncio.CancelledError):
        await command
    assert bacon_session._LEFT_OPEN == {("account-A", "serial-A"): {"mode": "heat"}}
    account = successor(shadow)
    turn = asyncio.Event()
    if end == "handed_over":
        serve = shadow.publish

        async def publish(name, payload, **kwargs):
            await serve(name, payload, **kwargs)
            if name.endswith("/update"):
                turn.set()
                await asyncio.Event().wait()  # no acknowledgement

        account._mqtt.publish.side_effect = publish
    else:
        publish = account._publish

        async def before_sending(serial, suffix, payload):
            if suffix != "shadows/state/update":
                await publish(serial, suffix, payload)
                return
            if end == "stopped":
                raise BaconError("source_stopped")
            turn.set()
            await asyncio.Event().wait()  # the publish lock never frees

        account._publish = before_sending
    second = asyncio.create_task(
        account.write_state("serial-A", {"mode": "dry"}, lambda d, v: True)
    )
    if end == "stopped":
        with pytest.raises(BaconError, match="command_unconfirmed"):
            await second
    else:
        await turn.wait()
        second.cancel()
        with pytest.raises(asyncio.CancelledError):
            await second
    sent = end == "handed_over"
    assert shadow.desired == {"mode": "dry" if sent else "heat"}
    assert {
        ("account-A", "serial-A"): {"mode": "dry" if sent else "heat"}
    } == bacon_session._LEFT_OPEN
    # The unit takes requests again: the next command is no busy one.
    shadow.accepts = bool
    account = successor(shadow)
    result = await account.write_state("serial-A", {"mode": "auto"}, lambda d, v: True)
    assert result.reported["mode"] == "auto"
    assert shadow.desired == {}
    assert bacon_session._LEFT_OPEN == {}


async def test_a_left_request_changed_by_another_source_still_waits():
    """X134: only the own value left open is replaced. When another source
    has requested another value of the field since, a command still waits."""
    account = environment()
    shadow = ShadowService(account, {"mode": "cool"}, lambda key: False)
    command = await unconfirmed_heat(account, shadow)
    command.cancel()
    with pytest.raises(asyncio.CancelledError):
        await command
    shadow.desired = {"mode": "fan"}
    account = successor(shadow)
    with pytest.raises(BaconError, match="busy"):
        await account.write_state("serial-A", {"mode": "dry"}, lambda d, v: True)
    assert shadow.desired == {"mode": "fan"}
    assert shadow.updates == [{"mode": "heat"}]


async def test_a_left_request_of_a_value_the_unit_shows_is_taken_back():
    """X134: the new command asks for the value the unit already shows. It
    sends no command, but takes back the old open request once, so the unit
    does not carry it out much later."""
    account = environment()
    shadow = ShadowService(account, {"mode": "cool"}, lambda key: False)
    command = await unconfirmed_heat(account, shadow)
    command.cancel()
    with pytest.raises(asyncio.CancelledError):
        await command
    account = successor(shadow)
    result = await account.write_state("serial-A", {"mode": "cool"}, lambda d, v: True)
    assert result.reported["mode"] == "cool"
    assert shadow.desired == {}
    assert shadow.updates == [{"mode": "heat"}, {"mode": None}]
    assert account.withdrawn_commands == 1


async def test_an_unload_takes_back_an_open_command_first():
    """X134b: an unload (also the one of a reload) first takes back the open
    field of a running command with null, while the connection still sends.
    Nothing is kept as open, and the next session sends only its command."""
    account = environment()
    account._timeout = 30  # the command waits on; only the unload ends it
    shadow = ShadowService(account, {"mode": "cool"}, lambda key: False)
    command = await unconfirmed_heat(account, shadow)
    await account.close()
    with pytest.raises(BaconError, match="command_unconfirmed"):
        await command
    assert shadow.updates == [{"mode": "heat"}, {"mode": None}]
    assert shadow.desired == {}
    assert account.withdrawn_commands == 1
    assert bacon_session._LEFT_OPEN == {}
    shadow.accepts = bool
    account = successor(shadow)
    result = await account.write_state("serial-A", {"mode": "dry"}, lambda d, v: True)
    assert result.reported["mode"] == "dry"
    assert shadow.updates == [{"mode": "heat"}, {"mode": None}, {"mode": "dry"}]
    assert account.withdrawn_commands == 0


async def test_a_withdrawal_that_hangs_never_holds_up_the_unload():
    """X134b: best effort. A withdrawal that gets no answer is given up after
    about two seconds altogether; the unload goes on, and the open field
    stays kept for the next command (X134)."""
    account = environment()
    account._timeout = 30
    shadow = ShadowService(account, {"mode": "cool"}, lambda key: False)
    command = await unconfirmed_heat(account, shadow)
    hang = asyncio.Event()
    withdrawals(account, hang=hang)
    loop = asyncio.get_running_loop()
    started = loop.time()
    async with asyncio.timeout(10):
        await account.close()
    assert 1.9 <= loop.time() - started < 3
    with pytest.raises(BaconError, match="command_unconfirmed"):
        await command
    assert shadow.updates == [{"mode": "heat"}]
    assert account.withdrawn_commands == 0
    assert bacon_session._LEFT_OPEN == {("account-A", "serial-A"): {"mode": "heat"}}
    hang.set()


@pytest.mark.parametrize("shown", [False, True])
async def test_the_next_command_takes_back_own_open_requests_of_other_fields(shown):
    """X134b: Turbo the unit did not take stays open after a reload. The
    next command to the unit, of another field, also takes it back with null,
    also when that command itself needs no sending."""
    account = environment()
    shadow = ShadowService(
        account, {"mode": "cool", "fullPowerEnabled": False}, lambda key: False
    )
    command = await unconfirmed_heat(account, shadow, {"fullPowerEnabled": True})
    command.cancel()
    with pytest.raises(asyncio.CancelledError):
        await command
    shadow.accepts = bool
    account = successor(shadow)
    mode = "cool" if shown else "heat"
    result = await account.write_state("serial-A", {"mode": mode}, lambda d, v: True)
    assert result.reported["mode"] == mode
    assert shadow.desired == {}
    assert shadow.updates == [
        {"fullPowerEnabled": True},
        {"fullPowerEnabled": None},
        *([] if shown else [{"mode": "heat"}]),
    ]
    assert account.withdrawn_commands == 1
    assert bacon_session._LEFT_OPEN == {}


async def test_an_open_request_of_another_field_changed_since_stays():
    """X134b: another source (the app) has requested another fan speed since.
    That request is not ours: the next command neither takes it back nor
    waits for it."""
    account = environment()
    shadow = ShadowService(
        account, {"mode": "cool", "fanSpeed": "low"}, lambda key: False
    )
    command = await unconfirmed_heat(account, shadow, {"fanSpeed": "high"})
    command.cancel()
    with pytest.raises(asyncio.CancelledError):
        await command
    shadow.desired = {"fanSpeed": "auto"}
    shadow.accepts = lambda key: key != "fanSpeed"
    account = successor(shadow)
    result = await account.write_state("serial-A", {"mode": "heat"}, lambda d, v: True)
    assert result.reported["mode"] == "heat"
    assert shadow.desired == {"fanSpeed": "auto"}
    assert shadow.updates == [{"fanSpeed": "high"}, {"mode": "heat"}]
    assert account.withdrawn_commands == 0


@pytest.mark.parametrize("reports", [True, False])
async def test_a_trigger_is_sent_although_reported_and_needs_a_new_report(reports):
    """X109: a command button sends its value also while it is reported;
    the cloud's acknowledgement alone never confirms it."""
    account = environment()
    shadow = ShadowService(account, {"filterReset": True}, lambda key: reports)
    if reports:
        result = await account.write_state(
            "serial-A", {"filterReset": True}, lambda d, v: True, trigger=True
        )
        assert result.reported["filterReset"] is True
        assert shadow.updates == [{"filterReset": True}]
    else:
        with pytest.raises(BaconError, match="command_unconfirmed"):
            await account.write_state(
                "serial-A", {"filterReset": True}, lambda d, v: True, trigger=True
            )
        assert shadow.updates == [{"filterReset": True}, {"filterReset": None}]
    # Without the trigger flag a reported value still sends nothing.
    shadow.updates.clear()
    await account.write_state("serial-A", {"filterReset": True}, lambda d, v: True)
    assert shadow.updates == []


class Unreachable(Mqtt):
    """The broker cannot be reached."""

    async def __aenter__(self):
        raise aiomqtt.MqttError("unreachable")


class Dropping(Mqtt):
    """A working connection that is lost after a while."""

    def __init__(self, ending):
        super().__init__()
        self.ending = ending

    async def stream(self):
        # (No asyncio.sleep here: the test replaces it to count the waits.)
        if self.ending == "mqtt":
            raise aiomqtt.MqttError("Disconnected during message iteration")
        return
        yield


@pytest.mark.parametrize(
    ("ending", "stable", "after"),
    [
        ("mqtt", 0, [5, 10, 20]),
        ("stream", 0, [60, 120, 240]),
        # A connection dropped at once is no working one: the wait grows on.
        ("mqtt", 60, [160, 300, 300]),
    ],
)
async def test_a_working_connection_restarts_the_reconnect_backoff(
    ending, stable, after
):
    """X80: an outage drives the wait up; once a connection works again, the
    next drop waits the first step again (60 s for a closed stream), not the
    300 s of the outage, so the short hold keeps the devices."""
    account = environment()
    account.connected = False
    account._factory = Mock(
        side_effect=[
            *(Unreachable() for _ in range(5)),
            Dropping(ending),
            Unreachable(),
            Unreachable(),
        ]
    )
    waits = []

    async def sleep(seconds, *args):
        waits.append(seconds)
        if len(waits) == 8:
            raise asyncio.CancelledError

    with (
        patch(MODULE + ".STABLE_CONNECTION", stable),
        patch(MODULE + ".asyncio.sleep", side_effect=sleep),
        pytest.raises(asyncio.CancelledError),
    ):
        await account.run()
    assert waits[:5] == [5, 10, 20, 40, 80]
    # The drop after the working connection, then failed attempts double again.
    assert waits[5:] == after
    assert account.reconnects == 8


def test_a_message_tells_only_the_consumers_of_its_device():
    """X97: in the managed mode a message of one device updates that device's
    entities only, and only its values are checked for age."""
    from custom_components.bosch_buderus_heating.managed_bacon import (
        BaconPool,
        ManagedBaconAccount,
    )

    client = BaconClient(None, provider())
    client.subject = "account-A"
    pool = BaconPool(SimpleNamespace())
    sources = {
        serial: SimpleNamespace(updated=Mock(), current=lambda: True)
        for serial in ("serial-A", "serial-B")
    }
    pool.sources = sources
    account = ManagedBaconAccount(pool, client)
    for serial in sources:
        account.devices[serial] = Device(serial)
    account.selected = tuple(sources)
    account._set_membership(tuple(sources))
    account.connected, account.generation = True, 1
    for source in sources.values():
        source.updated.reset_mock()
    checked = []
    account.expire_values = checked.append
    emit(account, "topics/info", {"online": True, "timestamp": 1}, "serial-A")
    emit(account, "shadows/state/get/accepted", state(), "serial-A")
    assert sources["serial-A"].updated.call_count == 2
    sources["serial-B"].updated.assert_not_called()
    assert {device.serial for device in checked} == {"serial-A"}
    # A change of the whole account still tells every device.
    account._set_membership(("serial-A",))
    assert sources["serial-B"].updated.call_count == 1


def test_values_are_copied_only_when_one_expired():
    """X97: checking the age of the values replaces the state only when a
    field actually expired."""
    account = environment()
    device = account.devices["serial-A"]
    emit(account, "shadows/state/get/accepted", state())
    before = device.state
    account.expire_values(device)
    assert device.state is before
    start = device.state_fields_received_at["mode"]
    with patch(MODULE + ".monotonic", return_value=start + 901):
        account.expire_values(device)
    assert device.state is not before and "mode" not in device.state.reported


async def test_a_state_read_during_the_wait_never_confirms_a_trigger():
    """X109: a full state read (for example the periodic one) gives every
    field a newer version; only a report pushed by the unit confirms."""
    account = environment()
    shadow = ShadowService(account, {"filterReset": True}, lambda key: False)
    serve = shadow.publish

    async def publish(name, payload, **kwargs):
        await serve(name, payload, **kwargs)
        if name.endswith("/update") and json.loads(payload)["state"]["desired"].get(
            "filterReset"
        ):
            shadow.version += 1
            emit(account, "shadows/state/get/accepted", shadow.document())

    account._mqtt.publish.side_effect = publish
    with pytest.raises(BaconError, match="command_unconfirmed"):
        await account.write_state(
            "serial-A", {"filterReset": True}, lambda d, v: True, trigger=True
        )
    assert shadow.updates == [{"filterReset": True}, {"filterReset": None}]
