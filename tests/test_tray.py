"""Tests for the tray icon (RF-34). Pure logic; does not start the real pystray backend."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from vigia_eew.agent_state import AgentState
from vigia_eew.tray import (
    TrayIcon,
    _open_command,
    build_icon,
    default_icon_path,
    menu_reachable,
    open_config,
    tray_supported,
)

# --- OS command to open a file (pure) ---


def test_open_command_linux(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "linux")
    assert _open_command(tmp_path / "config.toml") == ["xdg-open", str(tmp_path / "config.toml")]


def test_open_command_macos(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "darwin")
    assert _open_command(tmp_path / "config.toml") == ["open", str(tmp_path / "config.toml")]


def test_open_command_windows_uses_startfile(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "win32")
    assert _open_command(tmp_path / "config.toml") is None


# --- open_config: creates the file if missing and opens it (isolated effect) ---


def test_open_config_creates_file_if_missing(monkeypatch, tmp_path):
    path = tmp_path / "sub" / "config.toml"
    calls = []
    monkeypatch.setattr(subprocess, "Popen", lambda cmd, **kw: calls.append((cmd, kw)))
    monkeypatch.setattr(sys, "platform", "linux")

    open_config(path)

    assert path.exists()
    assert calls == [(["xdg-open", str(path)], {"env": None})]  # None = inherit (unfrozen)


def test_open_config_does_not_overwrite_existing_file(monkeypatch, tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("[filter]\nmin_magnitude = 4.0\n", encoding="utf-8")
    monkeypatch.setattr(subprocess, "Popen", lambda cmd, **kw: None)
    monkeypatch.setattr(sys, "platform", "linux")

    open_config(path)

    assert "min_magnitude" in path.read_text(encoding="utf-8")


def test_open_config_failure_does_not_raise(monkeypatch, tmp_path):
    path = tmp_path / "config.toml"

    def _fail(cmd, **kw):
        raise OSError("no xdg-open available")

    monkeypatch.setattr(subprocess, "Popen", _fail)
    monkeypatch.setattr(sys, "platform", "linux")

    open_config(path)  # must not raise


# --- Icon construction (without starting the real backend) ---


def test_default_icon_path_exists():
    assert default_icon_path().exists()


def test_build_icon_assembles_menu_with_actions():
    state = AgentState()
    calls = {"pause": 0, "config": 0, "exit": 0}
    icon = build_icon(
        state=state,
        paused=lambda: False,
        toggle_pause=lambda: calls.__setitem__("pause", calls["pause"] + 1),
        edit_config=lambda: calls.__setitem__("config", calls["config"] + 1),
        exit=lambda: calls.__setitem__("exit", calls["exit"] + 1),
    )
    items = list(icon.menu)
    texts = [str(i.text) for i in items if i.text is not None]
    assert any("connected" in t.lower() or "reconnecting" in t.lower() for t in texts)
    assert any("pause" in t.lower() for t in texts)
    assert any("edit configuration" in t.lower() for t in texts)
    assert any("quit" in t.lower() for t in texts)

    # Triggering each action invokes the injected callback (without touching real pystray).
    for item in items:
        if item.text and "quit" in str(item.text).lower():
            item(icon)
    assert calls["exit"] == 1


# --- TrayIcon: failure isolation (RF-34) ---


class _FakeIcon:
    def __init__(self, *, run_fails=None):
        self._run_fails = run_fails
        self.run_called = False
        self.stopped = False

    def run(self):
        self.run_called = True
        if self._run_fails is not None:
            raise self._run_fails

    def stop(self):
        self.stopped = True


def test_start_does_not_propagate_backend_failure(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    icon = TrayIcon(_FakeIcon(run_fails=RuntimeError("no display")))
    icon.start()  # must not raise
    icon._thread.join(timeout=2.0)
    assert icon._thread.is_alive() is False


def test_stop_calls_stop_and_waits_for_the_thread(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    fake = _FakeIcon()
    icon = TrayIcon(fake)
    icon.start()
    icon.stop()
    assert fake.stopped is True


def test_tray_supported_is_false_on_macos_and_true_elsewhere():
    assert tray_supported(platform="darwin") is False
    assert tray_supported(platform="linux") is True
    assert tray_supported(platform="win32") is True


def test_start_is_noop_on_macos_and_logs_warning(monkeypatch, caplog):
    monkeypatch.setattr(sys, "platform", "darwin")
    fake = _FakeIcon()
    icon = TrayIcon(fake)

    with caplog.at_level("WARNING"):
        icon.start()
        icon.stop()

    assert icon._thread is None
    assert fake.run_called is False
    assert fake.stopped is False
    assert any("tray_disabled_on_macos" in record.message for record in caplog.records)


# --- Headless import safety (RF-36): the agent must import with no X display ---


@pytest.mark.integration
def test_app_imports_without_display():
    # pystray connects to its GUI backend at import; importing it lazily keeps
    # `vigia_eew.app` (and `--tui` on a headless server) import-safe without a display.
    env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY")}
    result = subprocess.run(
        [sys.executable, "-c", "import vigia_eew.app"],
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


# --- T-137 · Both ways in are offered (REQ-GUI-005, CA-108.10) ---


def _menu_texts(**overrides):
    icon = build_icon(
        state=AgentState(),
        paused=lambda: False,
        toggle_pause=lambda: None,
        edit_config=lambda: None,
        exit=lambda: None,
        **overrides,
    )
    return icon, [str(i.text) for i in icon.menu if i.text is not None]


def test_the_menu_offers_the_panel_and_the_file() -> None:
    """CA-108.10: the panel is another way in, not a replacement for the file.

    The file is what lets somebody version it with Git, copy it between
    machines and edit it over SSH. Replacing it with a panel would take all
    three away.
    """
    _icon, texts = _menu_texts(open_panel=lambda: None)

    assert any("configuration…" in t.lower() and "edit" not in t.lower() for t in texts)
    assert any("edit configuration" in t.lower() for t in texts)


def test_the_panel_entry_invokes_its_callback() -> None:
    opened: list[int] = []
    icon, _texts = _menu_texts(open_panel=lambda: opened.append(1))

    for item in icon.menu:
        if item.text and str(item.text).lower().startswith("configuration"):
            item(icon)

    assert opened == [1]


def test_without_a_panel_the_file_entry_is_still_there() -> None:
    """The TUI has no panel (REQ-GUI-006 is deferred) and must not lose the file."""
    _icon, texts = _menu_texts()

    assert any("edit configuration" in t.lower() for t in texts)
    assert not any(t.lower().startswith("configuration") for t in texts)


# --- Whether the icon's menu can be opened at all (pure) ---


def test_menu_is_reachable_with_the_appindicator_backend():
    """StatusNotifierItem is what a GNOME shell extension speaks; the menu works."""
    assert (
        menu_reachable(
            backend="pystray._appindicator",
            env={"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0"},
            platform="linux",
        )
        is True
    )


def test_menu_is_unreachable_with_the_x11_tray_on_wayland():
    """Without PyGObject pystray falls back to `_xorg`: an XEmbed icon nobody hosts.

    The icon still appears -- a GNOME extension picks it up -- and clicking it
    opens nothing, which is the failure this predicate exists to name.
    """
    assert (
        menu_reachable(
            backend="pystray._xorg",
            env={"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0"},
            platform="linux",
        )
        is False
    )


def test_the_x11_tray_is_fine_on_a_real_x11_session():
    """Under X11 an XEmbed host is the normal case; nothing to warn about."""
    assert (
        menu_reachable(backend="pystray._xorg", env={"XDG_SESSION_TYPE": "x11"}, platform="linux")
        is True
    )


def test_macos_and_windows_are_never_the_x11_case():
    assert menu_reachable(backend="pystray._darwin", env={}, platform="darwin") is True
    assert menu_reachable(backend="pystray._win32", env={}, platform="win32") is True


def test_build_icon_warns_when_the_menu_cannot_be_opened(monkeypatch, caplog):
    """An icon whose menu never opens has to say so; the user sees only the icon."""
    import vigia_eew.tray as tray_mod

    monkeypatch.setattr(tray_mod, "menu_reachable", lambda **kw: False)
    with caplog.at_level("WARNING"):
        build_icon(
            state=AgentState(),
            paused=lambda: False,
            toggle_pause=lambda: None,
            edit_config=lambda: None,
            exit=lambda: None,
        )
    assert any("tray_menu_unreachable" in record.message for record in caplog.records)


def test_build_icon_stays_quiet_when_the_menu_works(monkeypatch, caplog):
    import vigia_eew.tray as tray_mod

    monkeypatch.setattr(tray_mod, "menu_reachable", lambda **kw: True)
    with caplog.at_level("WARNING"):
        build_icon(
            state=AgentState(),
            paused=lambda: False,
            toggle_pause=lambda: None,
            edit_config=lambda: None,
            exit=lambda: None,
        )
    assert not any("tray_menu_unreachable" in record.message for record in caplog.records)


# --- T-151 · What the application is, from the icon (REQ-GUI-010) ---


def test_the_menu_offers_an_about_entry() -> None:
    _icon, texts = _menu_texts(open_about=lambda: None)

    assert any("about" in t.lower() for t in texts)


def test_the_about_entry_invokes_its_callback() -> None:
    opened: list[int] = []
    icon, _texts = _menu_texts(open_about=lambda: opened.append(1))

    for item in icon.menu:
        if item.text and "about" in str(item.text).lower():
            item(icon)

    assert opened == [1]


def test_without_an_about_callback_the_entry_is_absent() -> None:
    """Same rule as the panel: an entry with nothing behind it is a dead menu item."""
    _icon, texts = _menu_texts()

    assert not any("about" in t.lower() for t in texts)


def test_virtual_display_runs_with_noreset_in_ci_and_devcontainer() -> None:
    """Xvfb resets when its last client disconnects unless `-noreset` is passed.

    `pystray._xorg.Icon` opens an X11 display per instance and holds a reference
    cycle, so cyclic GC closes accumulated displays mid-suite; a subsequent
    `build_icon()` can then race the Xvfb reset and fail with
    `Xlib.error.ConnectionClosedError: Broken pipe`.
    """
    repo_root = Path(__file__).resolve().parent.parent
    ci = (repo_root / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    devcontainer = (repo_root / ".devcontainer" / "devcontainer.json").read_text(encoding="utf-8")

    assert "-noreset" in ci
    assert "-noreset" in devcontainer
