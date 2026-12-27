"""System tray icon (RF-34, ADR-012) - best-effort, non-blocking.

`build_icon` assembles a `pystray.Icon` with a menu (status, pause/resume, edit
configuration, quit); `TrayIcon` runs it on a separate worker thread, leaving
Flet's UI loop as the exclusive owner of the main thread (ADR-006). Any failure while
building or starting the icon (missing graphical backend, GNOME/Wayland without
a tray extension, etc.) is isolated: a *warning* is logged and the agent keeps
running without the icon, just like `notify/toast.py` and `geoloc.py`.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from PIL import Image

from vigia_eew.agent_state import AgentState
from vigia_eew.i18n import DEFAULT_LOCALE, t
from vigia_eew.subprocess_env import system_env

if TYPE_CHECKING:
    # pystray selects (and connects to) its GUI backend at import time, which fails on a
    # headless host (no X display). Importing it lazily inside `build_icon` keeps this
    # module — and everything that imports it, including `--tui` on a headless server
    # (RF-36) — import-safe without a display.
    from pystray import Icon

_ICON_FILE_NAME = "tray_icon.png"


def default_icon_path() -> Path:
    """Path to the icon PNG packaged alongside the package."""
    return Path(__file__).parent / "assets" / _ICON_FILE_NAME


def _open_command(path: Path) -> list[str] | None:
    """OS command to open `path` with its associated app; `None` = use `os.startfile`."""
    if sys.platform == "darwin":
        return ["open", str(path)]
    if sys.platform == "win32":
        return None
    return ["xdg-open", str(path)]


def menu_reachable(*, backend: str, env: Mapping[str, str], platform: str) -> bool:
    """Whether an icon built on `backend` can actually open its menu.

    pystray picks its backend at import time: AppIndicator (StatusNotifierItem
    over D-Bus) when PyGObject is installed, and `_xorg` -- a legacy XEmbed
    tray icon drawn with python-xlib -- when it is not. A frozen build carries
    no PyGObject, so it always lands on `_xorg`.

    Under X11 that is fine. Under Wayland it is the worst kind of broken: a
    GNOME extension still shows the icon, so the agent looks configurable, and
    the click that should open the menu reaches nothing. Naming it in the log
    is the difference between "the tray is unavailable" -- which the user can
    act on -- and an icon that silently does nothing.
    """
    if platform in ("darwin", "win32"):
        return True
    if backend != "pystray._xorg":
        return True
    return not (env.get("WAYLAND_DISPLAY") or env.get("XDG_SESSION_TYPE") == "wayland")


def tray_supported(*, platform: str | None = None) -> bool:
    """Whether the pystray worker thread can run safely alongside Flet on `platform`.

    On macOS (`darwin`), Flet drives the AppKit/NSApplication loop while
    pystray's `_darwin` backend invokes `NSStatusItem` / `NSApplication` from a
    worker thread, triggering `EXC_BREAKPOINT` (`SIGTRAP`) in
    `BSServiceMainRunLoopQueue assertBarrierOnQueue` on modern macOS.
    """
    target = sys.platform if platform is None else platform
    return target != "darwin"


def open_config(path: Path, *, logger: logging.Logger | None = None) -> None:
    """Opens `config.toml` with the OS's associated app; creates it if missing (RF-34)."""
    log = logger or logging.getLogger("vigia_eew.tray")
    try:
        # Seed the full documented template (not a stub) if the file is missing,
        # so "Edit configuration…" opens something the user can actually customize.
        from vigia_eew.config import seed_config_if_missing

        seed_config_if_missing(path, logger=log)
        command = _open_command(path)
        if command is None:
            os.startfile(path)  # type: ignore[attr-defined]  # only exists on Windows
        else:
            # env=system_env() strips the PyInstaller-injected library path so xdg-open
            # (and whatever it launches) uses the system libraries, not the bundle's.
            subprocess.Popen(command, env=system_env())
    except OSError as exc:
        log.warning("tray_could_not_open_config detail=%s", exc)


def build_icon(
    *,
    state: AgentState,
    paused: Callable[[], bool],
    toggle_pause: Callable[[], None],
    edit_config: Callable[[], None],
    exit: Callable[[], None],
    open_panel: Callable[[], None] | None = None,
    open_history: Callable[[], None] | None = None,
    open_about: Callable[[], None] | None = None,
    icon_path: Path | None = None,
    locale_code: str = DEFAULT_LOCALE,
    logger: logging.Logger | None = None,
) -> Icon:
    """Assembles the `pystray.Icon` with its menu; does not start it (see `TrayIcon`)."""
    from pystray import Icon, Menu, MenuItem  # lazy: backend connects to X at import

    log = logger or logging.getLogger("vigia_eew.tray")
    if not menu_reachable(backend=Icon.__module__, env=os.environ, platform=sys.platform):
        # Not fatal, and not silent either: the icon appears and its menu does
        # not, so the way into the configuration is `vigia-eew --settings`
        # (what the desktop entry's action runs).
        log.warning(
            "tray_menu_unreachable backend=%s detail=%s",
            Icon.__module__,
            "no AppIndicator backend on a Wayland session; use `vigia-eew --settings`",
        )

    image = Image.open(icon_path or default_icon_path())

    def _status_text(_item: MenuItem) -> str:
        key = "tray_ws_connected" if state.ws_connected else "tray_ws_reconnecting"
        return t(key, locale_code)

    def _last_alert_text(_item: MenuItem) -> str:
        return state.last_alert or t("tray_no_alerts_yet", locale_code)

    def _guarantee_text(_item: MenuItem) -> str:
        # The product promises an alert that cannot be ignored. Where it
        # cannot keep that promise, saying so is the least it owes the user
        # (REQ-ALE-003, CA-106.2).
        return t(f"tray_alert_{state.presentation.guarantee}", locale_code)

    def _pause_text(_item: MenuItem) -> str:
        key = "tray_resume_notifications" if paused() else "tray_pause_notifications"
        return t(key, locale_code)

    # Both ways in, in this order: the panel first because it is the one the
    # product's own user needs, the file second because it is the one that
    # stays the source of truth (REQ-GUI-005, CA-108.10). `open_panel` is
    # optional -- the headless frontend has no window to put a panel in,
    # and losing the file entry there would leave no way in at all.
    entries = [
        MenuItem(_status_text, action=None, enabled=False),
        MenuItem(_last_alert_text, action=None, enabled=False),
        MenuItem(_guarantee_text, action=None, enabled=False),
        Menu.SEPARATOR,
        MenuItem(_pause_text, action=lambda icon, item: toggle_pause()),
    ]
    if open_panel is not None:
        entries.append(
            MenuItem(t("tray_open_panel", locale_code), action=lambda icon, item: open_panel())
        )
    if open_history is not None:
        entries.append(
            MenuItem(t("tray_open_history", locale_code), action=lambda icon, item: open_history())
        )
    entries.append(
        MenuItem(t("tray_edit_config", locale_code), action=lambda icon, item: edit_config())
    )
    if open_about is not None:
        entries.append(
            MenuItem(t("tray_about", locale_code), action=lambda icon, item: open_about())
        )
    entries += [
        Menu.SEPARATOR,
        MenuItem(t("tray_quit", locale_code), action=lambda icon, item: exit()),
    ]
    menu = Menu(*entries)
    return Icon("vigia-eew", icon=image, title="Vigía-eew", menu=menu)


class TrayIcon:
    """Runs the `pystray.Icon` on a separate worker thread (best-effort)."""

    def __init__(self, icon: Icon, *, logger: logging.Logger | None = None) -> None:
        self._icon = icon
        self._thread: threading.Thread | None = None
        self._log = logger or logging.getLogger("vigia_eew.tray")

    def start(self) -> None:
        """Starts the icon on a separate thread (skipped where unsafe, e.g. macOS)."""
        if not tray_supported():
            self._log.warning(
                "tray_disabled_on_macos detail=%s",
                "pystray requires the AppKit main thread owned by Flet; "
                "use `vigia-eew --settings` or `--history`",
            )
            return
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        # Runs on the icon's thread: any failure in the graphical backend (no
        # display, GNOME/Wayland without extension, etc.) is logged here and
        # not propagated - the agent keeps running without the icon (RF-34).
        try:
            self._icon.run()
        except Exception as exc:  # noqa: BLE001 - deliberate best-effort
            self._log.warning("tray_run_error type=%s detail=%s", type(exc).__name__, exc)

    def stop(self) -> None:
        """Stops the icon and waits for its thread to finish."""
        if self._thread is None:
            return
        try:
            self._icon.stop()
        except Exception as exc:  # noqa: BLE001 - must not prevent agent shutdown
            self._log.warning("tray_stop_error type=%s detail=%s", type(exc).__name__, exc)
        self._thread.join(timeout=2.0)
