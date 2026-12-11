"""Tie scientific HTTP admission and execution to the browser request lifetime."""

from __future__ import annotations

import asyncio
import threading
from contextlib import suppress

from starlette.concurrency import run_in_threadpool

from .execution_control import TaskCancelled, cancellation_scope, checkpoint, task_budget
from .kernel_gateway import wait_for_approvals


async def run_with_browser_lifetime(request, function, *args, **kwargs):
    signal = threading.Event()

    def execute():
        with cancellation_scope(signal), task_budget(600), wait_for_approvals():
            checkpoint()
            result = function(*args, **kwargs)
            checkpoint()
            return result

    task = asyncio.create_task(run_in_threadpool(execute))
    try:
        while not task.done():
            await asyncio.wait({task}, timeout=0.2)
            if task.done():
                break
            if await request.is_disconnected():
                signal.set()
                raise TaskCancelled("浏览器已断开，本次运行请求已取消。")
        return await task
    finally:
        signal.set()
        if not task.done():
            with suppress(Exception, asyncio.CancelledError):
                await asyncio.shield(task)
