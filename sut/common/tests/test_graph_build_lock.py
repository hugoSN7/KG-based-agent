"""The graph pipeline builds one graph at a time (generation/build.py `staging_lock`).

The staging directories of the pipeline are fixed paths keyed on node names that repeat
across labs, so two lanes building at once overwrote each other's staging. These tests hold
the lock the way another lane's process would and check that a build waits for it, holds it
while it runs, and gives it back when it fails. `KG_full_context.graph.build_graph` runs the
evidence staging and the pipeline under it.
"""
from __future__ import annotations

import fcntl
import multiprocessing
import time

import pytest

from sut.KG_full_context.graph_management.generation import build


def _held_elsewhere(path) -> bool:
    """Whether some other open file description holds the lock, as another lane would."""
    with open(path, "a+") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(handle, fcntl.LOCK_UN)
        return False


def _hold(path, seconds: float, ready) -> None:
    with open(path, "a+") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        ready.set()
        time.sleep(seconds)
        fcntl.flock(handle, fcntl.LOCK_UN)


@pytest.fixture
def lock(tmp_path, monkeypatch):
    path = tmp_path / ".build.lock"
    monkeypatch.setattr(build, "BUILD_LOCK", path)
    return path


def test_a_build_waits_for_a_build_in_another_process(lock):
    context = multiprocessing.get_context("fork")
    ready = context.Event()
    other = context.Process(target=_hold, args=(lock, 1.0, ready))
    other.start()
    try:
        assert ready.wait(10)
        started = time.monotonic()
        with build.staging_lock():
            waited = time.monotonic() - started
    finally:
        other.join(10)
    assert waited >= 0.7


def test_the_build_holds_the_lock_while_it_runs(lock):
    with build.staging_lock():
        assert _held_elsewhere(lock) is True
    assert _held_elsewhere(lock) is False


def test_a_failed_build_gives_the_lock_back(lock):
    with pytest.raises(RuntimeError, match="disk full"):
        with build.staging_lock():
            raise RuntimeError("disk full")
    assert _held_elsewhere(lock) is False
