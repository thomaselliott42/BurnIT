"""Keeping the computer awake during a burn, without starting any real helper."""

import subprocess

from burnit import awake
from burnit.awake import KeepAwake


class FakeProcess:
    started: list["FakeProcess"] = []

    def __init__(self, cmd, **kwargs):
        self.cmd, self.kwargs, self.pid, self.stopped = cmd, kwargs, 4242, False
        FakeProcess.started.append(self)

    def terminate(self):
        self.stopped = True

    def wait(self, timeout=None):
        return 0

    def kill(self):
        self.stopped = True


def test_macos_uses_caffeinate_tied_to_burnit():
    cmd = awake.command("darwin", 123)
    assert cmd[0].endswith("caffeinate") and "-i" in cmd
    assert cmd[-2:] == ["-w", "123"]  # it stops by itself if BurnIT does


def test_linux_uses_systemd_inhibit_when_there_is_one(monkeypatch):
    monkeypatch.setattr(awake.shutil, "which", lambda name: "/usr/bin/systemd-inhibit")
    cmd = awake.command("linux", 123)
    assert cmd[0] == "/usr/bin/systemd-inhibit" and "--what=sleep:idle" in cmd
    assert "kill -0 123" in cmd[-1]  # it stops by itself if BurnIT does
    monkeypatch.setattr(awake.shutil, "which", lambda name: None)
    assert awake.command("linux", 123) is None  # no systemd: carry on without


def test_start_and_stop_run_the_helper_once(monkeypatch):
    FakeProcess.started = []
    monkeypatch.setattr(subprocess, "Popen", FakeProcess)
    # Windows has no killpg (and never gets this far with darwin's helper): stand one in anyway
    monkeypatch.setattr(awake.os, "killpg", lambda pid, sig: FakeProcess.started[-1].terminate(), raising=False)
    keep = KeepAwake("darwin")
    keep.start()
    keep.start()  # already holding: no second helper
    assert len(FakeProcess.started) == 1
    assert FakeProcess.started[0].kwargs["start_new_session"] is True
    keep.stop()
    keep.stop()
    assert FakeProcess.started[0].stopped


def test_a_helper_that_wont_start_never_stops_a_burn(monkeypatch):
    def broken(*args, **kwargs):
        raise OSError("no such file")

    monkeypatch.setattr(subprocess, "Popen", broken)
    keep = KeepAwake("darwin")
    keep.start()  # no exception
    keep.stop()
