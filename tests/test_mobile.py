import asyncio
import base64
import hashlib
import ipaddress
import json
import logging
import threading
import stat
import sys

import cv2
import numpy as np
import pytest
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, ConnectionClosedOK

from neha_captcha.mobile import (
    CAPTCHA_TTL_MS,
    PAIRING_TTL_S,
    MobileServer,
    PairedDevices,
    PUSH_TOPIC,
    PairingError,
    _keep_appearance,
    lan_ipv4,
)
from neha_captcha.profiles import Placement, Point, Rect
from neha_captcha.watcher import Detection

NOW = [1_790_000_000.0]


def detection():
    image = np.zeros((20, 30, 3), np.uint8)
    image[:, :, 2] = 180
    placement = Placement(Rect(100, 200, 30, 20), Point(110, 210), Point(120, 210))
    return Detection("daeva", placement, image, 0.99, 1.0)


@pytest.fixture
def mobile(tmp_path, monkeypatch):
    monkeypatch.setattr("neha_captcha.mobile.lan_ipv4", lambda: "192.168.1.20")
    NOW[0] = 1_790_000_000.0
    commands = []
    store = PairedDevices(tmp_path / "paired_devices.json")
    server = MobileServer(
        store, lambda command, reply: commands.append((command, reply)),
        name="TEST-PC", host="127.0.0.1", port=0,
        log=logging.getLogger("test-mobile"), clock=lambda: NOW[0],
    )
    server.start()
    try:
        yield server, commands, store
    finally:
        server.stop()


def url(server):
    return f"ws://127.0.0.1:{server.port}/mobile"


def pair_message(server, device_id="phone-1", **overrides):
    payload, _ = server.make_pairing()
    message = {
        "type": "pair", "v": 1, "pc_id": payload["pc_id"], "device_id": device_id,
        "device_name": "iPhone", "pairing_token": payload["pairing_token"],
    }
    message.update(overrides)
    return message


async def pair(server, device_id="phone-1"):
    """One pairing over a real socket; the socket closes again afterwards."""
    async with connect(url(server)) as ws:
        await ws.send(json.dumps(pair_message(server, device_id)))
        paired = json.loads(await ws.recv())
        return paired["auth_token"]


async def authed(server, device_id="phone-1"):
    """An authenticated connection; returns (socket, [ready, state])."""
    token = await pair(server, device_id)
    ws = await connect(url(server))
    await ws.send(json.dumps({"type": "auth", "v": 1, "pc_id": server._store.pc_id, "device_id": device_id, "token": token}))
    return ws, [json.loads(await ws.recv()), json.loads(await ws.recv())]


async def closed(ws):
    with pytest.raises(ConnectionClosed):
        await ws.recv()


# -- persistence --


def test_store_persists_hashes_and_keeps_the_pc_id_stable(tmp_path):
    path = tmp_path / "paired_devices.json"
    store = PairedDevices(path)
    store.set_token("phone-1", "the-long-lived-token")
    raw = json.loads(path.read_text())
    assert raw["pc_id"] == store.pc_id and store.pc_id.startswith("pc-")
    assert raw["devices"]["phone-1"] == hashlib.sha256(b"the-long-lived-token").hexdigest()
    assert "the-long-lived-token" not in path.read_text()
    reloaded = PairedDevices(path)
    assert reloaded.pc_id == store.pc_id
    assert reloaded.verify("phone-1", "the-long-lived-token")
    assert not reloaded.verify("phone-1", "other") and not reloaded.verify("phone-2", "the-long-lived-token")


@pytest.mark.skipif(sys.platform == "win32", reason="Windows uses ACLs, not mode bits")
def test_store_file_is_only_readable_by_the_owner(tmp_path):
    path = tmp_path / "paired_devices.json"
    PairedDevices(path)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_a_damaged_store_starts_unpaired_with_a_warning(tmp_path, caplog):
    path = tmp_path / "paired_devices.json"
    path.write_text("not json")
    store = PairedDevices(path, logging.getLogger("test-mobile"))
    assert "could not be read" in caplog.text and not store.verify("any", "any")
    assert json.loads(path.read_text())["pc_id"] == store.pc_id


# -- LAN address and QR payload --


def test_lan_ipv4_finds_a_private_address():
    try:
        address = lan_ipv4()
    except PairingError:
        pytest.skip("this machine has no private LAN address")
    assert ipaddress.ip_address(address).is_private


class _FakeProbe:
    def __init__(self, address=None, error=None):
        self._address = address
        self._error = error

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def connect(self, target):
        if self._error is not None:
            raise self._error

    def getsockname(self):
        return (self._address, 9)


def test_lan_ipv4_rejects_a_public_address(monkeypatch):
    monkeypatch.setattr("socket.socket", lambda *a, **k: _FakeProbe("203.0.113.5"))
    with pytest.raises(PairingError, match="no private LAN address"):
        lan_ipv4()


def test_lan_ipv4_explains_when_there_is_no_network(monkeypatch):
    monkeypatch.setattr("socket.socket", lambda *a, **k: _FakeProbe(error=OSError("unreachable")))
    with pytest.raises(PairingError, match="same Wi-Fi"):
        lan_ipv4()


def test_make_pairing_needs_a_running_service(tmp_path):
    server = MobileServer(PairedDevices(tmp_path / "d.json"), lambda c, r: None, port=0)
    with pytest.raises(PairingError, match="not running"):
        server.make_pairing()


def test_qr_payload_has_every_field_and_decodes_back(mobile):
    server, _, store = mobile
    payload, image = server.make_pairing()
    assert payload == {
        "v": 1,
        "kind": "neha-captcha-pair",
        "url": f"ws://192.168.1.20:{server.port}/mobile",
        "pc_id": store.pc_id,
        "name": "TEST-PC",
        "pairing_token": payload["pairing_token"],
        "expires_at": int(NOW[0]) + PAIRING_TTL_S,
    }
    assert len(payload["pairing_token"]) >= 24
    # The plain QRCodeDetector fails to read about one in forty of these codes.
    decoded, _, _ = cv2.QRCodeDetectorAruco().detectAndDecode(np.array(image.convert("L")))
    assert json.loads(decoded) == payload
    assert image.width == image.height <= 320


def test_reopening_the_qr_rotates_only_the_pairing_token(mobile):
    server, _, _ = mobile
    first, _ = server.make_pairing()
    token = asyncio.run(pair(server))
    second, _ = server.make_pairing()
    assert second["pairing_token"] != first["pairing_token"]

    async def still_paired():
        # The device paired before the QR was reopened still authenticates.
        async with connect(url(server)) as ws:
            await ws.send(json.dumps(
                {"type": "auth", "v": 1, "pc_id": server._store.pc_id, "device_id": "phone-1", "token": token}
            ))
            assert json.loads(await ws.recv())["type"] == "ready"

    asyncio.run(still_paired())


# -- handshake --


def test_pair_success_returns_a_token_then_ready_and_state(mobile):
    server, _, store = mobile

    async def exercise():
        async with connect(url(server)) as ws:
            await ws.send(json.dumps(pair_message(server)))
            paired = json.loads(await ws.recv())
            assert paired["type"] == "paired" and paired["v"] == 1
            assert paired["pc_id"] == store.pc_id and paired["name"] == "TEST-PC"
            assert paired["interactive"] is False and paired["auth_token"]
            assert json.loads(await ws.recv()) == {
                "type": "ready", "v": 1, "pc_id": store.pc_id, "name": "TEST-PC", "interactive": False, "macro": "none", "push_server": None, "push_topic": None,
            }
            assert json.loads(await ws.recv()) == {"type": "waiting", "interactive": False}
            assert store.verify("phone-1", paired["auth_token"])

    asyncio.run(exercise())


@pytest.mark.parametrize(
    "change",
    [
        {"pairing_token": "wrong-token"},
        {"pc_id": "pc-elsewhere"},
        {"v": 2},
        {"device_id": ""},
    ],
)
def test_pair_with_bad_fields_fails_and_closes(mobile, change):
    server, _, _ = mobile

    async def exercise():
        async with connect(url(server)) as ws:
            await ws.send(json.dumps(pair_message(server, **change)))
            status = "unauthorized" if "pairing_token" not in change else "pairing_failed"
            assert json.loads(await ws.recv()) == {"type": "error", "status": status}
            await closed(ws)

    asyncio.run(exercise())


def test_an_expired_pairing_token_fails(mobile):
    server, _, _ = mobile

    async def exercise():
        message = pair_message(server)
        NOW[0] += PAIRING_TTL_S + 1
        async with connect(url(server)) as ws:
            await ws.send(json.dumps(message))
            assert json.loads(await ws.recv()) == {"type": "error", "status": "pairing_failed"}
            await closed(ws)

    asyncio.run(exercise())


def test_pairing_without_an_open_qr_fails(mobile):
    server, _, _ = mobile

    async def exercise():
        async with connect(url(server)) as ws:
            await ws.send(json.dumps({
                "type": "pair", "v": 1, "pc_id": server._store.pc_id,
                "device_id": "phone-1", "device_name": "iPhone", "pairing_token": "never-issued",
            }))
            assert json.loads(await ws.recv()) == {"type": "error", "status": "pairing_failed"}
            await closed(ws)

    asyncio.run(exercise())


def test_repairing_rotates_the_token(mobile):
    server, _, _ = mobile
    first = asyncio.run(pair(server))
    second = asyncio.run(pair(server))
    assert first != second

    async def exercise(token):
        async with connect(url(server)) as ws:
            await ws.send(json.dumps(
                {"type": "auth", "v": 1, "pc_id": server._store.pc_id, "device_id": "phone-1", "token": token}
            ))
            return json.loads(await ws.recv())

    assert asyncio.run(exercise(first)) == {"type": "error", "status": "unauthorized"}
    assert asyncio.run(exercise(second))["type"] == "ready"


def test_bad_auth_is_unauthorized_and_closes(mobile):
    server, _, _ = mobile

    async def exercise():
        async with connect(url(server)) as ws:
            await ws.send(json.dumps(
                {"type": "auth", "v": 1, "pc_id": server._store.pc_id, "device_id": "phone-1", "token": "nope"}
            ))
            assert json.loads(await ws.recv()) == {"type": "error", "status": "unauthorized"}
            await closed(ws)

    asyncio.run(exercise())


def test_commands_before_auth_are_rejected(mobile):
    server, _, _ = mobile

    async def exercise():
        async with connect(url(server)) as ws:
            await ws.send(json.dumps({"type": "answer", "frame_id": 1, "answer": "abc"}))
            assert json.loads(await ws.recv()) == {"type": "error", "status": "unauthorized"}
            await closed(ws)

    asyncio.run(exercise())


def test_five_failed_handshakes_block_the_source_for_a_minute(mobile, caplog):
    server, _, _ = mobile

    async def attempt():
        async with connect(url(server)) as ws:
            await ws.send(json.dumps(pair_message(server, pairing_token="wrong")))
            return json.loads(await ws.recv())

    async def exercise():
        for _ in range(5):
            assert (await attempt())["status"] == "pairing_failed"
        with pytest.raises(ConnectionClosed):
            async with connect(url(server)) as ws:
                await ws.send(json.dumps(pair_message(server)))
                await ws.recv()  # refused before the handshake is even read

    with caplog.at_level(logging.WARNING, "test-mobile"):
        asyncio.run(exercise())
    assert "too many failed handshakes" in caplog.text
    assert "wrong" not in caplog.text  # the rejected token is never logged


def test_a_handshake_that_stays_silent_times_out(mobile):
    server, _, _ = mobile

    async def exercise():
        ws = await connect(url(server))
        try:
            await ws.recv()  # nothing to read; the server must close after its timeout
        except ConnectionClosed:
            return
        raise AssertionError("the server kept a silent handshake open")

    import neha_captcha.mobile as module

    original = module.HANDSHAKE_TIMEOUT_S
    module.HANDSHAKE_TIMEOUT_S = 0.2
    try:
        asyncio.run(exercise())
    finally:
        module.HANDSHAKE_TIMEOUT_S = original


def test_only_the_mobile_path_is_served(mobile):
    server, _, _ = mobile

    async def exercise():
        from websockets.exceptions import InvalidStatus

        with pytest.raises(InvalidStatus) as error:
            async with connect(f"ws://127.0.0.1:{server.port}/ws"):
                pass
        assert error.value.response.status_code == 404

    asyncio.run(exercise())


# -- captcha delivery --


def test_captcha_appeared_carries_the_image_and_the_two_minute_expiry(mobile):
    server, _, _ = mobile

    async def exercise():
        ws, hello = await authed(server)
        async with ws:
            assert hello == [
                {"type": "ready", "v": 1, "pc_id": server._store.pc_id, "name": "TEST-PC", "interactive": False, "macro": "none", "push_server": None, "push_topic": None},
                {"type": "waiting", "interactive": False},
            ]
            server.publish_appeared(31, detection())
            message = json.loads(await ws.recv())
            assert message["event"] == "appeared" and message["session_id"] == 1
            assert message["frame_id"] == 31 and message["profile"] == "daeva"
            assert (message["width"], message["height"]) == (30, 20)
            assert message["interactive"] is False
            assert message["expires_at"] == int(NOW[0] * 1000) + CAPTCHA_TTL_MS
            decoded = cv2.imdecode(np.frombuffer(base64.b64decode(message["image"]), np.uint8), cv2.IMREAD_COLOR)
            assert decoded.shape == (20, 30, 3)

    asyncio.run(exercise())


def test_updates_keep_the_session_and_expiry_with_fresh_frame_ids(mobile):
    server, _, _ = mobile

    async def exercise():
        ws, _ = await authed(server)
        async with ws:
            server.publish_appeared(31, detection())
            appeared = json.loads(await ws.recv())
            NOW[0] += 40  # updates arrive for a while; the deadline must not move
            server.publish_updated(32, detection())
            updated = json.loads(await ws.recv())
            assert updated["event"] == "updated" and updated["frame_id"] == 32
            assert updated["session_id"] == appeared["session_id"]
            assert updated["expires_at"] == appeared["expires_at"]

    asyncio.run(exercise())


def test_a_gone_then_a_new_captcha_starts_a_new_session(mobile):
    server, _, _ = mobile

    async def exercise():
        ws, _ = await authed(server)
        async with ws:
            server.publish_appeared(31, detection())
            appeared = json.loads(await ws.recv())
            server.publish_gone()
            assert json.loads(await ws.recv()) == {
                "type": "captcha", "event": "gone", "session_id": appeared["session_id"], "interactive": False
            }
            NOW[0] += 10
            server.publish_appeared(40, detection())
            again = json.loads(await ws.recv())
            assert again["event"] == "appeared" and again["session_id"] == appeared["session_id"] + 1
            assert again["expires_at"] == int(NOW[0] * 1000) + CAPTCHA_TTL_MS

    asyncio.run(exercise())


def test_a_second_gone_without_a_session_sends_nothing(mobile):
    server, _, _ = mobile

    async def exercise():
        ws, _ = await authed(server)
        async with ws:
            server.publish_appeared(31, detection())
            await ws.recv()
            server.publish_gone()
            await ws.recv()
            server.publish_gone()  # duplicate, e.g. pause right after Gone
            server.publish_appeared(40, detection())
            assert json.loads(await ws.recv())["event"] == "appeared"

    asyncio.run(exercise())


def test_a_late_joiner_gets_the_latest_image_and_the_original_expiry(mobile):
    server, _, _ = mobile
    server.publish_appeared(31, detection())
    NOW[0] += 30

    async def exercise():
        ws, hello = await authed(server)
        async with ws:
            state = hello[1]
            assert state["type"] == "captcha" and state["event"] == "appeared"
            assert state["frame_id"] == 31 and state["image"]
            assert state["expires_at"] == int((NOW[0] - 30) * 1000) + CAPTCHA_TTL_MS

    asyncio.run(exercise())


def test_state_toggles_reach_every_client_and_the_captcha_messages(mobile):
    server, _, _ = mobile

    async def exercise():
        ws, _ = await authed(server)
        async with ws:
            server.set_interactive(True)
            assert json.loads(await ws.recv()) == {"type": "state", "interactive": True, "macro": "none", "push_server": None}
            server.publish_appeared(31, detection())
            assert json.loads(await ws.recv())["interactive"] is True
            server.set_interactive(False)
            assert json.loads(await ws.recv()) == {"type": "state", "interactive": False, "macro": "none", "push_server": None}
            server.publish_updated(32, detection())
            assert json.loads(await ws.recv())["interactive"] is False

    asyncio.run(exercise())


def test_an_unchanged_switch_broadcasts_nothing(mobile):
    server, _, _ = mobile
    server.set_interactive(False)  # already off: no message

    async def exercise():
        ws, _ = await authed(server)
        async with ws:
            server.publish_appeared(31, detection())
            assert json.loads(await ws.recv())["event"] == "appeared"

    asyncio.run(exercise())


# -- commands --


def test_commands_are_refused_while_the_switch_is_off(mobile):
    server, commands, _ = mobile

    async def exercise():
        ws, _ = await authed(server)
        async with ws:
            server.publish_appeared(31, detection())
            await ws.recv()
            await ws.send(json.dumps({"type": "answer", "frame_id": 31, "answer": "abc"}))
            assert json.loads(await ws.recv()) == {"type": "result", "status": "stream_off"}

    asyncio.run(exercise())
    assert commands == []


def test_commands_reach_the_app_and_the_result_comes_back(mobile):
    server, commands, _ = mobile
    server.set_interactive(True)

    async def exercise():
        ws, hello = await authed(server)
        async with ws:
            assert hello[0]["interactive"] is True
            server.publish_appeared(31, detection())
            await ws.recv()
            await ws.send(json.dumps({"type": "click", "frame_id": 31, "x": 0.5, "y": 0.5}))
            command, reply = await asyncio.to_thread(_wait_for, commands)
            assert command == {"type": "click", "frame_id": 31, "x": 0.5, "y": 0.5}
            reply("sent")  # what the controller answers on the Tk thread
            assert json.loads(await ws.recv()) == {"type": "result", "status": "sent"}

    asyncio.run(exercise())


def test_a_result_and_the_session_end_right_after_it_both_arrive(mobile):
    server, commands, _ = mobile
    server.set_interactive(True)

    async def exercise():
        ws, _ = await authed(server)
        async with ws:
            server.publish_appeared(31, detection())
            await ws.recv()
            await ws.send(json.dumps({"type": "answer", "frame_id": 31, "answer": "abc"}))
            _, reply = await asyncio.to_thread(_wait_for, commands)
            # One pass of the Tk thread: the answer is relayed, then the dialog is seen to close.
            reply("sent")
            server.publish_gone()
            assert json.loads(await ws.recv()) == {"type": "result", "status": "sent"}
            assert json.loads(await ws.recv())["event"] == "gone"

    asyncio.run(exercise())


def test_the_frame_that_replaces_an_unsent_appearance_still_announces_it():
    appeared = {"type": "captcha", "event": "appeared", "session_id": 4, "frame_id": 10}
    updated = {"type": "captcha", "event": "updated", "session_id": 4, "frame_id": 11}
    assert _keep_appearance(appeared, updated) == {**updated, "event": "appeared"}
    assert _keep_appearance(updated, {**updated, "frame_id": 12})["event"] == "updated"
    assert _keep_appearance({**appeared, "session_id": 3}, updated) == updated


def _wait_for(items, timeout=2.0):
    import time

    deadline = time.monotonic() + timeout
    while not items:
        assert time.monotonic() < deadline, "no command reached the app"
        time.sleep(0.01)
    return items.pop(0)


def test_malformed_input_is_invalid_but_keeps_the_connection(mobile):
    server, commands, _ = mobile
    server.set_interactive(True)

    async def exercise():
        ws, _ = await authed(server)
        async with ws:
            await ws.send("not json at all")
            assert json.loads(await ws.recv()) == {"type": "result", "status": "invalid"}
            await ws.send(json.dumps({"type": "answer", "frame_id": 1, "answer": "x\n"}))
            assert json.loads(await ws.recv()) == {"type": "result", "status": "invalid"}
            server.publish_appeared(31, detection())
            assert json.loads(await ws.recv())["event"] == "appeared"

    asyncio.run(exercise())
    assert commands == []


def test_an_oversized_message_closes_the_connection(mobile):
    server, _, _ = mobile

    async def exercise():
        ws, _ = await authed(server)
        async with ws:
            await ws.send(json.dumps({"type": "answer", "frame_id": 1, "answer": "x" * 20_000}))
            with pytest.raises(ConnectionClosed) as error:
                await ws.recv()
            assert error.value.rcvd.code == 1009

    asyncio.run(exercise())


def test_disconnect_and_reconnect_keeps_the_server_alive(mobile):
    server, _, _ = mobile

    async def exercise():
        ws, _ = await authed(server)
        await ws.close()
        server.publish_appeared(31, detection())  # nobody is listening; must not fail
        ws2, hello = await authed(server)
        async with ws2:
            assert hello[1]["type"] == "captcha" and hello[1]["frame_id"] == 31
        ws3, hello3 = await authed(server, device_id="phone-2")
        async with ws3:
            assert hello3[1]["frame_id"] == 31

    asyncio.run(exercise())


def test_a_failing_command_callback_does_not_stop_the_server(mobile):
    server, _, _ = mobile
    server.set_interactive(True)
    server._on_command = lambda command, reply: (_ for _ in ()).throw(RuntimeError("queue gone"))

    async def exercise():
        ws, _ = await authed(server)
        async with ws:
            server.publish_appeared(31, detection())
            await ws.recv()
            await ws.send(json.dumps({"type": "click", "frame_id": 31, "x": 0.5, "y": 0.5}))
            assert json.loads(await ws.recv()) == {"type": "result", "status": "error"}
            server.publish_updated(32, detection())
            assert json.loads(await ws.recv())["frame_id"] == 32

    asyncio.run(exercise())


# -- remote push registration --


def test_old_store_without_alert_topics_remains_compatible(tmp_path):
    path = tmp_path / "paired_devices.json"
    old = PairedDevices(path)
    old.set_token("phone-1", "auth-token")
    raw = json.loads(path.read_text())
    raw.pop("push_topics")
    raw["push_tokens"] = {"phone-1": {"token": "a-legacy-registration", "platform": "ios"}}
    path.write_text(json.dumps(raw))
    store = PairedDevices(path)
    assert store.verify("phone-1", "auth-token")
    assert store.push_topics() == []
    topic = store.enable_push("phone-1")
    assert PairedDevices(path).push_topics() == [topic]


def test_each_phone_gets_its_own_unguessable_topic_that_stays_until_switched_off(tmp_path):
    store = PairedDevices(tmp_path / "paired_devices.json")
    store.set_token("phone-1", "one")
    store.set_token("phone-2", "two")
    first, second = store.enable_push("phone-1"), store.enable_push("phone-2")
    assert first != second and all(PUSH_TOPIC.fullmatch(topic) for topic in (first, second))
    assert store.enable_push("phone-1") == first and store.push_topic("phone-1") == first
    assert store.push_topics() == [first, second]
    store.disable_push("phone-1")
    assert store.push_topic("phone-1") is None and store.push_topics() == [second]
    assert store.enable_push("phone-1") != first


def test_pairing_again_forgets_the_alert_topic(tmp_path):
    store = PairedDevices(tmp_path / "paired_devices.json")
    store.set_token("phone-1", "one")
    store.enable_push("phone-1")
    store.set_token("phone-1", "two")
    assert store.push_topics() == []


def test_an_unpaired_device_gets_no_topic(tmp_path):
    store = PairedDevices(tmp_path / "paired_devices.json")
    with pytest.raises(ValueError):
        store.enable_push("stranger")
    assert store.push_topics() == []


@pytest.mark.parametrize(
    "topics",
    [
        {"phone-1": "short"},
        {"phone-1": "neha-0123456789abcdef0123456789abcdef/../admin"},
        {"phone-1": 5},
        {"stranger": "neha-0123456789abcdef0123456789abcdef"},
        ["neha-0123456789abcdef0123456789abcdef"],
    ],
)
def test_a_damaged_topic_in_the_file_is_dropped_and_the_pairing_kept(tmp_path, topics):
    path = tmp_path / "paired_devices.json"
    old = PairedDevices(path)
    old.set_token("phone-1", "auth-token")
    raw = json.loads(path.read_text())
    raw["push_topics"] = topics
    path.write_text(json.dumps(raw))
    store = PairedDevices(path)
    assert store.verify("phone-1", "auth-token")
    assert store.push_topics() == []


def test_a_phone_switches_remote_alerts_on_and_off_while_interaction_is_off(mobile):
    server, commands, store = mobile

    async def exercise():
        ws, (ready, _) = await authed(server)
        async with ws:
            assert ready["push_topic"] is None
            await ws.send(json.dumps({"type": "push_register"}))
            reply = json.loads(await ws.recv())
            assert reply == {"type": "push", "topic": store.push_topic("phone-1")}
            assert PUSH_TOPIC.fullmatch(reply["topic"])
            await ws.send(json.dumps({"type": "push_register"}))
            assert json.loads(await ws.recv()) == reply
            await ws.send(json.dumps({"type": "push_unregister"}))
            assert json.loads(await ws.recv()) == {"type": "push", "topic": None}
            assert store.push_topics() == []

    asyncio.run(exercise())
    assert commands == []


def test_a_reconnecting_phone_is_told_its_own_topic_and_no_other(mobile):
    server, _, store = mobile

    async def login(device_id, token):
        ws = await connect(url(server))
        await ws.send(json.dumps(
            {"type": "auth", "v": 1, "pc_id": store.pc_id, "device_id": device_id, "token": token}
        ))
        return ws, json.loads(await ws.recv())

    async def exercise():
        token = await pair(server, "phone-1")
        ws, ready = await login("phone-1", token)
        async with ws:
            assert ready["push_topic"] is None
            await ws.recv()
            await ws.send(json.dumps({"type": "push_register"}))
            topic = json.loads(await ws.recv())["topic"]
        ws, ready = await login("phone-1", token)
        async with ws:
            assert ready["push_topic"] == topic
        ws, (ready, _) = await authed(server, "phone-2")
        async with ws:
            assert ready["push_topic"] is None

    asyncio.run(exercise())


def test_the_topic_is_never_logged(mobile, caplog):
    server, _, store = mobile

    async def exercise():
        ws, _ = await authed(server)
        async with ws:
            await ws.send(json.dumps({"type": "push_register"}))
            return json.loads(await ws.recv())["topic"]

    with caplog.at_level(logging.DEBUG, "test-mobile"):
        topic = asyncio.run(exercise())
    ours = [record.getMessage() for record in caplog.records if record.name == "test-mobile"]
    assert topic and not any(topic in line for line in ours)


def test_remote_alert_callback_only_runs_for_a_new_appearance(tmp_path):
    alerts = []
    store = PairedDevices(tmp_path / "paired_devices.json")
    server = MobileServer(
        store, lambda command, reply: None, port=0, clock=lambda: NOW[0],
        on_appeared=lambda session, expires: alerts.append((session, expires)),
    )
    server.publish_appeared(1, detection())
    server.publish_updated(2, detection())
    server.publish_gone()
    assert alerts == [(1, int(NOW[0] * 1000) + CAPTCHA_TTL_MS)]


# -- settings the phone mirrors, and the macro pause key --


def test_ready_tells_the_phone_about_the_macro_key_and_remote_alerts(mobile):
    server, _, _ = mobile
    server.set_macro("running")
    server.set_push_server("https://ntfy.sh")

    async def exercise():
        ws, (ready, _) = await authed(server)
        async with ws:
            assert ready["macro"] == "running" and ready["push_server"] == "https://ntfy.sh"
            assert ready["interactive"] is False

    asyncio.run(exercise())


def test_a_change_of_macro_state_or_alert_server_reaches_connected_phones(mobile):
    server, _, _ = mobile

    async def exercise():
        ws, (ready, _) = await authed(server)
        async with ws:
            assert ready["macro"] == "none" and ready["push_server"] is None
            server.set_macro("paused")
            assert json.loads(await ws.recv()) == {
                "type": "state", "interactive": False, "macro": "paused", "push_server": None,
            }
            server.set_push_server("https://ntfy.example.org")
            assert json.loads(await ws.recv())["push_server"] == "https://ntfy.example.org"
            server.set_macro("paused")
            server.set_interactive(True)
            assert json.loads(await ws.recv()) == {
                "type": "state", "interactive": True, "macro": "paused", "push_server": "https://ntfy.example.org",
            }

    asyncio.run(exercise())


def macro_server(tmp_path, on_macro):
    return MobileServer(
        PairedDevices(tmp_path / "paired_devices.json"), lambda command, reply: None,
        name="TEST-PC", host="127.0.0.1", port=0, log=logging.getLogger("test-mobile"),
        clock=lambda: NOW[0], on_macro=on_macro,
    )


def test_a_phone_can_press_the_macro_key_while_interaction_is_off(tmp_path, monkeypatch):
    monkeypatch.setattr("neha_captcha.mobile.lan_ipv4", lambda: "192.168.1.20")
    requests = []
    server = macro_server(tmp_path, requests.append)
    server.start()
    server.set_macro("running")

    async def exercise():
        ws, _ = await authed(server)
        async with ws:
            await ws.send(json.dumps({"type": "macro_toggle"}))
            for _ in range(200):
                if requests:
                    break
                await asyncio.sleep(0.01)
            assert len(requests) == 1
            requests[0]("sent")
            assert json.loads(await ws.recv()) == {"type": "result", "status": "sent"}

    try:
        asyncio.run(exercise())
    finally:
        server.stop()


def test_a_macro_toggle_without_a_configured_key_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr("neha_captcha.mobile.lan_ipv4", lambda: "192.168.1.20")
    requests = []
    server = macro_server(tmp_path, requests.append)
    server.start()

    async def exercise():
        ws, _ = await authed(server)
        async with ws:
            await ws.send(json.dumps({"type": "macro_toggle"}))
            assert json.loads(await ws.recv()) == {"type": "result", "status": "macro_off"}

    try:
        asyncio.run(exercise())
    finally:
        server.stop()
    assert requests == []


def test_a_phone_asks_for_a_test_alert_on_its_own_topic(tmp_path, monkeypatch):
    monkeypatch.setattr("neha_captcha.mobile.lan_ipv4", lambda: "192.168.1.20")
    store = PairedDevices(tmp_path / "paired_devices.json")
    tested = []
    alerts_on = [False]
    reaches_the_server = [True]

    def on_push_test(topic, done):
        tested.append(topic)
        if alerts_on[0]:
            # The real sender answers later, from its own thread.
            threading.Thread(target=done, args=(reaches_the_server[0],)).start()
        return alerts_on[0]

    server = MobileServer(
        store, lambda command, reply: None, name="TEST-PC", host="127.0.0.1", port=0,
        log=logging.getLogger("test-mobile"), clock=lambda: NOW[0], on_push_test=on_push_test,
    )
    server.start()

    async def exercise():
        ws, _ = await authed(server)
        async with ws:
            await ws.send(json.dumps({"type": "push_test"}))
            assert json.loads(await ws.recv()) == {"type": "result", "status": "push_off"}
            assert tested == []
            await ws.send(json.dumps({"type": "push_register"}))
            topic = json.loads(await ws.recv())["topic"]
            await ws.send(json.dumps({"type": "push_test"}))
            assert json.loads(await ws.recv()) == {"type": "result", "status": "push_off"}
            alerts_on[0] = True
            await ws.send(json.dumps({"type": "push_test"}))
            assert json.loads(await ws.recv()) == {"type": "result", "status": "sent"}
            reaches_the_server[0] = False
            await ws.send(json.dumps({"type": "push_test"}))
            assert json.loads(await ws.recv()) == {"type": "result", "status": "push_failed"}
            assert tested == [topic, topic, topic]

    try:
        asyncio.run(exercise())
    finally:
        server.stop()


# -- the PC's pointer, which a screen capture leaves out of the picture --


def pointer_server(tmp_path, pointer, interactive=True):
    server = MobileServer(
        PairedDevices(tmp_path / "paired_devices.json"), lambda command, reply: None,
        port=0, clock=lambda: NOW[0], pointer=pointer,
    )
    server.set_interactive(interactive)
    return server


def picture(server, frame_id):
    shown = detection()
    return server._captcha_message("updated", frame_id, shown, server._pointer_over(shown.placement.dialog))


def test_a_frame_says_where_the_pointer_is_over_the_dialog(tmp_path):
    # detection() places the dialog at (100, 200), 30 wide and 20 high.
    where = [(100, 200)]
    server = pointer_server(tmp_path, lambda: where[0])
    assert picture(server, 1)["pointer"] == {"x": 0.0, "y": 0.0}
    where[0] = (129, 219)
    assert picture(server, 2)["pointer"] == {"x": 1.0, "y": 1.0}
    where[0] = (115, 210)
    pointer = picture(server, 3)["pointer"]
    assert pointer == {"x": pytest.approx(15 / 29, abs=1e-4), "y": pytest.approx(10 / 19, abs=1e-4)}


@pytest.mark.parametrize("position", [(99, 205), (130, 205), (110, 199), (110, 220), None])
def test_a_pointer_away_from_the_dialog_is_not_reported(tmp_path, position):
    server = pointer_server(tmp_path, lambda: position)
    assert "pointer" not in picture(server, 1)


def test_the_pointer_is_only_reported_while_phones_may_interact(tmp_path):
    server = pointer_server(tmp_path, lambda: (110, 210), interactive=False)
    assert "pointer" not in picture(server, 1)


def test_a_pointer_that_cannot_be_read_does_not_stop_the_frame(tmp_path):
    def unreadable():
        raise OSError("GetCursorPos failed")

    message = picture(pointer_server(tmp_path, unreadable), 1)
    assert message["frame_id"] == 1 and "pointer" not in message


# -- the live picture, sent between two checks from its own thread --


def live_image(shade=10):
    return np.full((20, 30, 3), shade, np.uint8)


def test_a_live_picture_reaches_phones_as_an_update_of_the_same_frame(mobile):
    server, _, _ = mobile

    async def exercise():
        ws, _ = await authed(server)
        async with ws:
            server.publish_appeared(31, detection())
            appeared = json.loads(await ws.recv())
            server.publish_live(31, detection(), live_image())
            live = json.loads(await ws.recv())
            assert (live["event"], live["frame_id"], live["session_id"]) == ("updated", 31, appeared["session_id"])
            assert live["expires_at"] == appeared["expires_at"] and live["image"] != appeared["image"]

    asyncio.run(exercise())


def test_a_live_picture_that_shows_nothing_new_is_not_sent(tmp_path):
    where = [(110, 210)]
    server = pointer_server(tmp_path, lambda: where[0])
    sent = []
    server._broadcast = sent.append
    server.publish_appeared(1, detection())
    server.publish_live(1, detection(), live_image())
    server.publish_live(1, detection(), live_image())
    assert len(sent) == 2
    where[0] = (111, 210)  # the pointer moved over an unchanged picture
    server.publish_live(1, detection(), live_image())
    server.publish_live(1, detection(), live_image(11))
    assert len(sent) == 4 and server._latest_state is sent[-1]


def test_a_live_picture_never_starts_or_outlives_a_session(tmp_path):
    alerts = []
    server = MobileServer(
        PairedDevices(tmp_path / "paired_devices.json"), lambda command, reply: None, port=0,
        clock=lambda: NOW[0], on_appeared=lambda session, expires: alerts.append(session),
    )
    sent = []
    server._broadcast = sent.append
    server.publish_live(1, detection(), live_image())
    assert sent == [] and alerts == []
    server.publish_appeared(1, detection())
    server.publish_gone()
    server.publish_live(1, detection(), live_image())
    assert [message["event"] for message in sent] == ["appeared", "gone"] and alerts == [1]
    assert server._latest_state["type"] == "waiting"


def test_phones_count_as_viewers_only_while_connected(mobile):
    server, _, _ = mobile

    async def exercise():
        assert not server.has_viewers()
        ws, _ = await authed(server)
        async with ws:
            assert server.has_viewers()
        for _ in range(50):
            if not server.has_viewers():
                break
            await asyncio.sleep(0.02)
        assert not server.has_viewers()

    asyncio.run(exercise())
