"""Cooperative cancellation and deadlines for deterministic scientific execution.

This module has no session store, model client, agent loop or task scheduler.
The kernel or a workflow host supplies the cancellation signal for each call.
"""

from __future__ import annotations

import math
import os
import time
from contextlib import contextmanager, suppress
from contextvars import ContextVar

_cancel = ContextVar("studyui_task_cancel", default=None)
_deadline = ContextVar("studyui_task_deadline", default=None)
TURN_BUDGET_SECONDS = 240


class TaskCancelled(Exception):
    """Execution was cancelled before the next operation."""


class TaskDeadlineExceeded(TimeoutError):
    """Execution exceeded its deadline; completed artifacts remain available."""


def default_budget_seconds() -> float:
    raw = os.environ.get("STUDYUI_TURN_BUDGET_SECONDS", "").strip()
    with suppress(ValueError):
        value = float(raw)
        if value > 0 and math.isfinite(value):
            return value
    return TURN_BUDGET_SECONDS


@contextmanager
def task_budget(seconds=None):
    proposed = time.monotonic() + (default_budget_seconds() if seconds is None else seconds)
    current = _deadline.get()
    token = _deadline.set(min(current, proposed) if current is not None else proposed)
    try:
        yield
    finally:
        _deadline.reset(token)


def checkpoint():
    signal = _cancel.get()
    if signal is not None and signal.is_set():
        raise TaskCancelled("任务已取消；已完成的操作和产物保留。")
    deadline = _deadline.get()
    if deadline is not None and time.monotonic() >= deadline:
        raise TaskDeadlineExceeded("本次任务已达到时间预算；已完成的工作流和产物保留，可调整任务后继续。")


@contextmanager
def cancellation_scope(signal):
    token = _cancel.set(signal)
    try:
        yield
    finally:
        _cancel.reset(token)
