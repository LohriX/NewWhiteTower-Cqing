from __future__ import annotations

import asyncio

import pytest

from project_pet.application.heartbeat import AsyncHeartbeat


def test_heartbeat_ticks_then_stops_cleanly() -> None:
    async def scenario() -> None:
        ticks: list[int] = []
        reached_three = asyncio.Event()

        def on_tick(count: int) -> None:
            ticks.append(count)
            if count >= 3:
                reached_three.set()

        heartbeat = AsyncHeartbeat(0.005, on_tick=on_tick)
        task = asyncio.create_task(heartbeat.run())
        await asyncio.wait_for(reached_three.wait(), timeout=1.0)
        assert heartbeat.is_running
        assert ticks[:3] == [1, 2, 3]

        await heartbeat.stop()
        assert task.done()
        assert task.cancelled()
        assert not heartbeat.is_running
        count_after_stop = heartbeat.tick_count
        await asyncio.sleep(0.02)
        assert heartbeat.tick_count == count_after_stop

        # 重复停止不应报错。
        await heartbeat.stop()

    asyncio.run(scenario())


@pytest.mark.parametrize("interval", [0, -1, float("inf"), float("nan")])
def test_heartbeat_rejects_invalid_interval(interval: float) -> None:
    with pytest.raises(ValueError):
        AsyncHeartbeat(interval)

