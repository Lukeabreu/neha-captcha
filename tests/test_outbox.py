import asyncio

import pytest

from neha_captcha.outbox import Outbox


def drain(outbox, count):
    async def take():
        return [await outbox.get() for _ in range(count)]

    return asyncio.run(take())


def test_an_unsent_frame_is_replaced_by_the_next_one():
    outbox = Outbox()
    assert outbox.put_frame("frame 1") and outbox.put_frame("frame 2")
    assert drain(outbox, 1) == ["frame 2"]


def test_a_result_is_not_lost_to_the_frame_that_follows_it():
    outbox = Outbox()
    outbox.put_frame("frame 1")
    outbox.put("result")
    outbox.put_frame("frame 2")
    outbox.put_frame("frame 3")
    assert drain(outbox, 3) == ["frame 1", "result", "frame 3"]


def test_a_session_end_is_not_lost_to_a_result_queued_right_after_it():
    outbox = Outbox()
    outbox.put("gone")
    outbox.put("result")
    assert drain(outbox, 2) == ["gone", "result"]


def test_merge_decides_what_replaces_an_unsent_frame():
    outbox = Outbox()
    outbox.put_frame("appeared")
    outbox.put_frame("updated", merge=lambda unsent, latest: f"{unsent}+{latest}")
    assert drain(outbox, 1) == ["appeared+updated"]


def test_a_frame_sent_already_is_not_merged_into_the_next():
    outbox = Outbox()
    outbox.put_frame("frame 1")
    assert drain(outbox, 1) == ["frame 1"]
    outbox.put_frame("frame 2", merge=lambda unsent, latest: pytest.fail("nothing was unsent"))
    assert drain(outbox, 1) == ["frame 2"]


def test_a_client_too_far_behind_is_reported_instead_of_growing_without_bound():
    outbox = Outbox(limit=2)
    assert outbox.put("result 1") and outbox.put("result 2")
    assert not outbox.put("result 3")
    assert not outbox.put_frame("frame")
    assert drain(outbox, 2) == ["result 1", "result 2"]


def test_a_frame_still_replaces_the_unsent_one_at_the_limit():
    outbox = Outbox(limit=2)
    outbox.put("result")
    outbox.put_frame("frame 1")
    assert outbox.put_frame("frame 2")
    assert drain(outbox, 2) == ["result", "frame 2"]


def test_get_waits_for_the_next_message():
    async def exercise():
        outbox = Outbox()
        waiting = asyncio.create_task(outbox.get())
        await asyncio.sleep(0)
        assert not waiting.done()
        outbox.put("late")
        assert await asyncio.wait_for(waiting, 1) == "late"

    asyncio.run(exercise())
