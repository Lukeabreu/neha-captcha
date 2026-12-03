import asyncio
import json
import logging
import threading
import urllib.error
import urllib.request
from pathlib import Path

import cv2
import numpy as np
import pytest
from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus

from neha_captcha.profiles import Placement, Point, Rect
from neha_captcha.watcher import Detection
from neha_captcha.web import LIVE_KEYS, MAX_DRAG_POINTS, MAX_LIVE_TEXT, WebServer, parse_command


@pytest.fixture
def server():
    commands = []
    instance = WebServer(Path("web/index.html"), commands.append, logging.getLogger("test-web"))
    instance.start()
    try:
        yield instance, commands
    finally:
        instance.stop()


def detection():
    image = np.zeros((20, 30, 3), np.uint8)
    image[:, :, 2] = 180
    placement = Placement(Rect(100, 200, 30, 20), Point(110, 210), Point(120, 210))
    return Detection("daeva", placement, image, 0.99, 1.0)


def test_http_serves_the_interactive_page_only(server):
    instance, _ = server
    with urllib.request.urlopen(instance.url, timeout=2) as response:
        html = response.read().decode()
        assert response.status == 200
        assert response.headers["Cache-Control"] == "no-store"
        assert "Interactive captcha" in html and "new WebSocket" in html
    with pytest.raises(urllib.error.HTTPError) as missing:
        urllib.request.urlopen(instance.url + "missing", timeout=2)
    assert missing.value.code == 404
    missing.value.close()


def test_http_and_websocket_reject_nonlocal_browser_origins(server):
    instance, _ = server
    request = urllib.request.Request(instance.url, headers={"Host": "attacker.example"})
    with pytest.raises(urllib.error.HTTPError) as forbidden:
        urllib.request.urlopen(request, timeout=2)
    assert forbidden.value.code == 403
    forbidden.value.close()

    async def rejected_origin():
        with pytest.raises(InvalidStatus) as error:
            async with connect(instance.websocket_url, origin="https://attacker.example"):
                pass
        assert error.value.response.status_code == 403

    asyncio.run(rejected_origin())


def test_real_websocket_receives_jpeg_frames_and_commands(server):
    instance, commands = server
    arrived = threading.Event()
    instance._on_command = lambda command: (commands.append(command), arrived.set())

    async def exercise():
        async with connect(instance.websocket_url, origin=instance.url.rstrip("/")) as websocket:
            assert json.loads(await websocket.recv()) == {"type": "waiting"}
            instance.publish(7, detection())
            metadata = json.loads(await websocket.recv())
            image = await websocket.recv()
            assert metadata == {
                "type": "frame", "frame_id": 7, "width": 30, "height": 20, "profile": "daeva"
            }
            decoded = cv2.imdecode(np.frombuffer(image, np.uint8), cv2.IMREAD_COLOR)
            assert decoded.shape == (20, 30, 3)
            command = {"type": "click", "frame_id": 7, "x": 0.25, "y": 0.75}
            await websocket.send(json.dumps(command))
            assert await asyncio.to_thread(arrived.wait, 2)
            instance.publish(None, None)
            assert json.loads(await websocket.recv()) == {"type": "waiting"}

    asyncio.run(exercise())
    assert commands == [{"type": "click", "frame_id": 7, "x": 0.25, "y": 0.75}]


def test_invalid_command_does_not_reach_the_app_or_stop_the_connection(server):
    instance, commands = server

    async def exercise():
        async with connect(instance.websocket_url) as websocket:
            await websocket.recv()
            await websocket.send(json.dumps({"type": "click", "frame_id": 1, "x": 2, "y": 0}))
            assert json.loads(await websocket.recv()) == {"type": "result", "status": "invalid"}
            instance.publish(None, None)
            assert json.loads(await websocket.recv()) == {"type": "waiting"}

    asyncio.run(exercise())
    assert commands == []


def test_a_disconnect_leaves_the_server_ready_for_another_client(server):
    instance, _ = server

    async def exercise():
        async with connect(instance.websocket_url) as first:
            assert json.loads(await first.recv()) == {"type": "waiting"}
        async with connect(instance.websocket_url) as second:
            assert json.loads(await second.recv()) == {"type": "waiting"}

    asyncio.run(exercise())


def test_a_result_and_the_frame_that_follows_it_both_arrive(server):
    instance, _ = server

    async def exercise():
        async with connect(instance.websocket_url) as websocket:
            assert json.loads(await websocket.recv()) == {"type": "waiting"}
            # Queued back to back, as the Tk thread does after relaying a click.
            instance.result("sent")
            instance.publish(8, detection())
            assert json.loads(await websocket.recv()) == {"type": "result", "status": "sent"}
            assert json.loads(await websocket.recv())["frame_id"] == 8

    asyncio.run(exercise())


def test_a_later_viewer_starts_from_the_picture_not_from_an_old_result(server):
    instance, _ = server

    async def exercise():
        async with connect(instance.websocket_url) as first:
            await first.recv()
            instance.publish(3, detection())
            await first.recv()
            await first.recv()
            instance.result("sent")
            assert json.loads(await first.recv()) == {"type": "result", "status": "sent"}
        async with connect(instance.websocket_url) as second:
            assert json.loads(await second.recv())["frame_id"] == 3

    asyncio.run(exercise())


@pytest.mark.parametrize(
    "command",
    [
        None,
        [],
        {},
        {"type": "click", "frame_id": True, "x": 0, "y": 0},
        {"type": "click", "frame_id": 1, "x": -1, "y": 0},
        {"type": "click", "frame_id": 1, "x": float("nan"), "y": 0},
        {"type": "drag", "frame_id": 1, "points": [{"x": 0, "y": 0}]},
        {"type": "drag", "frame_id": 1, "points": [{"x": 0, "y": 0}] * (MAX_DRAG_POINTS + 1)},
        {"type": "drag", "frame_id": 1, "points": [{"x": 0, "y": 0, "t": 0}, {"x": 1, "y": 1, "t": -1}]},
        {"type": "drag", "frame_id": 1, "points": [{"x": 0, "y": 0, "t": 0}, {"x": 1, "y": 1, "t": True}]},
        {"type": "drag", "frame_id": 1, "points": [{"x": 0, "y": 0, "t": 0}, {"x": 1, "y": 1, "t": 1e9}]},
        {"type": "answer", "frame_id": 1, "answer": " "},
        {"type": "answer", "frame_id": 1, "answer": "x\n"},
        {"type": "key", "frame_id": 1, "key": "f4"},
        {"type": "key", "frame_id": 1, "key": "alt+f4"},
        {"type": "key", "frame_id": 1, "key": ["enter"]},
        {"type": "key", "key": "enter"},
        {"type": "text", "frame_id": 1, "text": ""},
        {"type": "text", "frame_id": 1, "text": "a\tb"},
        {"type": "text", "frame_id": 1, "text": "line\n"},
        {"type": "text", "frame_id": 1, "text": "x" * (MAX_LIVE_TEXT + 1)},
        {"type": "text", "frame_id": 1, "text": 5},
        {"type": "focus_input"},
        {"type": "confirm"},
        {"type": "confirm", "frame_id": 0},
    ],
)
def test_command_validation_rejects_malformed_or_unsupported_input(command):
    with pytest.raises((ValueError, TypeError, json.JSONDecodeError)):
        parse_command(json.dumps(command))


def test_answer_is_trimmed_and_commands_are_normalised():
    assert parse_command('{"type":"answer","frame_id":3,"answer":"  abc  "}') == {
        "type": "answer", "frame_id": 3, "answer": "abc"
    }
    assert parse_command('{"type":"drag","frame_id":4,"points":[{"x":0,"y":1},{"x":1,"y":0}]}') == {
        "type": "drag", "frame_id": 4,
        "points": [{"x": 0.0, "y": 1.0}, {"x": 1.0, "y": 0.0}],
    }


def test_live_typing_commands_keep_the_text_exactly_as_typed():
    assert parse_command('{"type":"text","frame_id":3,"text":" a B\u00e7 "}') == {
        "type": "text", "frame_id": 3, "text": " a B\u00e7 "
    }
    for key in LIVE_KEYS:
        assert parse_command(json.dumps({"type": "key", "frame_id": 3, "key": key, "extra": 1})) == {
            "type": "key", "frame_id": 3, "key": key
        }
    assert parse_command('{"type":"focus_input","frame_id":9,"x":0.5}') == {"type": "focus_input", "frame_id": 9}
    assert parse_command('{"type":"confirm","frame_id":9}') == {"type": "confirm", "frame_id": 9}
