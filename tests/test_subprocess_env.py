"""Tests for the system-subprocess environment sanitization (PyInstaller onefile).

A PyInstaller onefile bundle injects its extraction dir (`sys._MEIPASS`) into
`LD_LIBRARY_PATH`/`DYLD_LIBRARY_PATH` so the frozen app finds its bundled shared
libraries. That value leaks into subprocesses: a system binary like `systemctl`
then loads the bundle's (older) `libcrypto.so.3` instead of the system's, failing
with a missing versioned symbol. `system_env()` strips that injected path so
spawned system binaries use the OS libraries.
"""

from __future__ import annotations

import os
import sys
import types

import pytest

from vigia_eew.subprocess_env import sanitized_library_path, system_env
from vigia_eew.wiring import run_flet as _REAL_RUN_FLET


def test_not_frozen_returns_none(monkeypatch):
    monkeypatch.delattr(sys, "frozen", raising=False)
    assert system_env() is None


def test_frozen_without_orig_removes_ld_library_path(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setenv("LD_LIBRARY_PATH", "/tmp/_MEIabc123")
    monkeypatch.delenv("LD_LIBRARY_PATH_ORIG", raising=False)
    env = system_env()
    assert env is not None
    assert "LD_LIBRARY_PATH" not in env


def test_frozen_with_orig_restores_original_value(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setenv("LD_LIBRARY_PATH", "/tmp/_MEIabc123")
    monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", "/usr/local/lib")
    env = system_env()
    assert env is not None
    assert env["LD_LIBRARY_PATH"] == "/usr/local/lib"
    assert "LD_LIBRARY_PATH_ORIG" not in env


def test_frozen_strips_dyld_library_path_on_macos(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setenv("DYLD_LIBRARY_PATH", "/tmp/_MEIabc123")
    monkeypatch.delenv("DYLD_LIBRARY_PATH_ORIG", raising=False)
    env = system_env()
    assert env is not None
    assert "DYLD_LIBRARY_PATH" not in env


def test_frozen_without_lib_vars_returns_environ_copy(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.delenv("LD_LIBRARY_PATH", raising=False)
    monkeypatch.delenv("DYLD_LIBRARY_PATH", raising=False)
    monkeypatch.setenv("PATH", "/usr/bin")
    env = system_env()
    assert env is not None
    assert env["PATH"] == "/usr/bin"  # a real copy of the environment


def test_returned_env_is_a_copy_not_os_environ(monkeypatch):
    import os

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    env = system_env()
    assert env is not None
    assert env is not os.environ  # mutating it must not touch the process env


# --- Wiring: the systemd runner (the reported failure) passes the sanitized env ---


def test_systemd_runner_passes_sanitized_env(monkeypatch):
    import vigia_eew.autostart.linux_systemd as mod

    captured: dict = {}

    class _Completed:
        returncode = 0

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["env"] = kwargs.get("env")
        return _Completed()

    monkeypatch.setattr(mod.subprocess, "run", fake_run)
    monkeypatch.setattr(mod, "system_env", lambda: {"CLEAN": "1"})

    rc = mod._subprocess_runner(["systemctl", "--user", "daemon-reload"])
    assert rc == 0
    assert captured["cmd"] == ["systemctl", "--user", "daemon-reload"]
    assert captured["env"] == {"CLEAN": "1"}


# --- sanitized_library_path() context manager (for Flet desktop client) ---


def test_sanitized_library_path_is_noop_when_not_frozen(monkeypatch):
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.setenv("LD_LIBRARY_PATH", "/custom/lib")
    with sanitized_library_path():
        assert os.environ["LD_LIBRARY_PATH"] == "/custom/lib"
    assert os.environ["LD_LIBRARY_PATH"] == "/custom/lib"


def test_sanitized_library_path_removes_and_restores_without_orig(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setenv("LD_LIBRARY_PATH", "/tmp/_MEIabc123")
    monkeypatch.delenv("LD_LIBRARY_PATH_ORIG", raising=False)

    with sanitized_library_path():
        assert "LD_LIBRARY_PATH" not in os.environ

    assert os.environ["LD_LIBRARY_PATH"] == "/tmp/_MEIabc123"


def test_sanitized_library_path_restores_orig_and_reverts_after(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setenv("LD_LIBRARY_PATH", "/tmp/_MEIabc123:/opt/custom")
    monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", "/opt/custom")

    with sanitized_library_path():
        assert os.environ["LD_LIBRARY_PATH"] == "/opt/custom"
        assert "LD_LIBRARY_PATH_ORIG" not in os.environ

    assert os.environ["LD_LIBRARY_PATH"] == "/tmp/_MEIabc123:/opt/custom"
    assert os.environ["LD_LIBRARY_PATH_ORIG"] == "/opt/custom"


def test_sanitized_library_path_restores_on_exception(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setenv("LD_LIBRARY_PATH", "/tmp/_MEIabc123")
    monkeypatch.delenv("LD_LIBRARY_PATH_ORIG", raising=False)

    with pytest.raises(RuntimeError, match="boom"):
        with sanitized_library_path():
            assert "LD_LIBRARY_PATH" not in os.environ
            raise RuntimeError("boom")

    assert os.environ["LD_LIBRARY_PATH"] == "/tmp/_MEIabc123"


def test_run_flet_sanitizes_library_path_while_running(monkeypatch):
    """Flet spawns an external Flutter client using `{**os.environ}`."""
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setenv("LD_LIBRARY_PATH", "/tmp/_MEIabc123")
    monkeypatch.delenv("LD_LIBRARY_PATH_ORIG", raising=False)

    seen: dict[str, object] = {}

    fake_flet = types.ModuleType("flet")
    fake_flet.AppView = types.SimpleNamespace(FLET_APP_HIDDEN="hidden")  # type: ignore[attr-defined]

    def fake_run(main, *, view):
        seen["ld"] = os.environ.get("LD_LIBRARY_PATH")
        seen["view"] = view

    fake_flet.run = fake_run  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "flet", fake_flet)

    _REAL_RUN_FLET(lambda _page: None)

    assert seen == {"ld": None, "view": "hidden"}
    assert os.environ["LD_LIBRARY_PATH"] == "/tmp/_MEIabc123"
