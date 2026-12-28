"""Small public progress events scoped to a single synchronous graph invocation."""

from contextlib import contextmanager
from contextvars import ContextVar

_sink = ContextVar("progress_sink", default=None)


@contextmanager
def reporting(callback):
    token = _sink.set(callback)
    try:
        yield
    finally:
        _sink.reset(token)


def emit(kind, **payload):
    sink = _sink.get()
    if sink is not None:
        sink(kind, payload)
