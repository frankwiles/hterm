"""Set up the bundled integrations without changing hterm's launch preferences."""

from __future__ import annotations

import os
from enum import StrEnum
from pathlib import Path
from shlex import quote
from typing import Any

from hterm.config import Backend, Config
from hterm.desktop import find_desktop_binary
from hterm.errors import HtermError
from hterm.plugin import (
    current_fzf_executable,
    current_hterm_executable,
    install_desktop_finder,
    install_finder_plugin,
    install_lifecycle_plugin,
)


class SetupTarget(StrEnum):
    TUI = "tui"
    DESKTOP = "desktop"
    BOTH = "both"


def _executable(path: Path) -> bool:
    return path.is_file() and os.access(path, os.X_OK)


def setup_integrations(
    config: Config,
    *,
    target: SetupTarget,
    hterm_binary: Path | None = None,
    fzf_binary: Path | None = None,
    bind_alt_f: bool = False,
    lifecycle: bool = False,
) -> dict[str, Any]:
    tui = target in (SetupTarget.TUI, SetupTarget.BOTH)
    desktop = target in (SetupTarget.DESKTOP, SetupTarget.BOTH)
    settings = config.settings

    # Check required tools for both targets before installing either integration.
    if tui and not _executable(settings.herdr_binary):
        raise HtermError(
            "herdr_not_found",
            f"Herdr TUI executable not found at {settings.herdr_binary}; "
            "install Herdr or set settings.herdr_binary to its absolute path",
        )
    if desktop and find_desktop_binary() is None:
        raise HtermError(
            "desktop_not_found",
            "Install Herdr Desktop in /Applications or put herdr-app on PATH",
        )
    fzf = current_fzf_executable(fzf_binary) if tui else None
    hterm = current_hterm_executable(hterm_binary)

    integrations: dict[str, Any] = {}
    warnings: list[str] = []
    next_steps: list[str] = []
    if tui:
        finder = install_finder_plugin(config, hterm_binary=hterm, fzf_binary=fzf)
        integrations["tui"] = {"finder": finder}
        if lifecycle:
            integrations["tui"]["lifecycle"] = install_lifecycle_plugin(
                config, hterm_binary=hterm
            )
        binary = quote(str(settings.herdr_binary))
        next_steps.append(
            "If not already configured, add the finder binding to your Herdr TUI "
            f"config (usually ~/.config/herdr/config.toml):\n\n{finder['keybinding']}\n"
            f"Choose a free key if prefix+f is taken, then run {binary} server "
            "reload-config in your running TUI."
        )
        if settings.focus:
            if not settings.ghostty_app.is_dir():
                warnings.append(f"Ghostty not found at {settings.ghostty_app}.")
            if not _executable(settings.aerospace_binary):
                warnings.append(f"AeroSpace not found at {settings.aerospace_binary}.")
            if warnings:
                warnings.append(
                    "For TUI launches without Ghostty or AeroSpace, use --no-focus "
                    "or set settings.focus = false."
                )
    if desktop:
        finder = install_desktop_finder(
            config, hterm_binary=hterm, bind_alt_f=bind_alt_f
        )
        integrations["desktop"] = {"finder": finder}
        picker = "press Option+F or " if bind_alt_f else ""
        next_steps.append(
            f"In Herdr Desktop, {picker}choose Find hterm Project in the Command Palette."
        )
    if target != SetupTarget.BOTH and Backend(target.value) != settings.backend:
        next_steps.append(
            f"To make {target.value} the default for shell launches, set backend = "
            f'"{target.value}" under [settings] in {config.path}.'
        )
    return {
        "target": target.value,
        "default_backend": settings.backend.value,
        "integrations": integrations,
        "warnings": warnings,
        "next_steps": next_steps,
    }
