"""Launch configured projects in an already-open Herdr Desktop window."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from contextlib import suppress
from pathlib import Path
from typing import Any

from hterm.config import Config, Project, Tab
from hterm.errors import HtermError
from hterm.orchestration import CreatedTab, WorkspaceResult, run_hook
from hterm.process import ProcessRunner, SubprocessRunner


def _invalid() -> HtermError:
    return HtermError("desktop_protocol_error", "Unexpected Herdr Desktop response")


def _id(record: dict[str, Any], key: str) -> str:
    value = record.get(key)
    if not isinstance(value, str) or not value:
        raise _invalid()
    return value


def _records(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list) or not all(isinstance(row, dict) for row in value):
        raise _invalid()
    return value


DESKTOP_BUNDLE_BINARY = Path("/Applications/Herdr.app/Contents/MacOS/Herdr")


def find_desktop_binary() -> str | None:
    return shutil.which("herdr-app") or next(
        (
            str(path)
            for path in (
                Path.home() / ".local/bin/herdr-app",
                DESKTOP_BUNDLE_BINARY,
            )
            if path.is_file() and os.access(path, os.X_OK)
        ),
        None,
    )


class DesktopClient:
    def __init__(self, runner: ProcessRunner) -> None:
        self.binary = find_desktop_binary() or str(DESKTOP_BUNDLE_BINARY)
        self.runner = runner

    def request(self, *args: str) -> dict[str, Any]:
        try:
            result = self.runner.run((self.binary, *args), timeout=30)
        except FileNotFoundError as exc:
            raise HtermError(
                "desktop_not_found", "Herdr Desktop CLI was not found"
            ) from exc
        except (subprocess.TimeoutExpired, OSError) as exc:
            raise HtermError("desktop_command_failed", str(exc)) from exc
        try:
            body = json.loads(result.stdout)
        except json.JSONDecodeError:
            body = None
        detail = body.get("error") if isinstance(body, dict) else None
        if result.returncode or detail is not None:
            message = str(
                detail or result.stderr.strip() or "Herdr Desktop command failed"
            )
            if "no Herdr window" in message:
                raise HtermError("desktop_not_running", "Open Herdr Desktop first")
            raise HtermError("desktop_command_failed", message)
        if not isinstance(body, dict):
            raise _invalid()
        return body

    def do(self, action: str, **args: Any) -> dict[str, Any]:
        return self.request("do", action, json.dumps(args))

    def spaces(self) -> list[dict[str, Any]]:
        return _records(self.request("ls").get("spaces"))


def _tab_args(tab: Tab) -> dict[str, Any]:
    args: dict[str, Any] = {"folder": str(tab.cwd), "focus": False}
    if tab.command:
        # argv is escaped as literal arguments by Herdr. Keep the whole TOML
        # command as shell source, rather than splitting it into words.
        args["argv"] = ["/bin/zsh", "-c", tab.command]
    return args


def _created_tabs(
    snapshot: dict[str, Any], created: list[tuple[Tab, dict[str, Any]]]
) -> tuple[CreatedTab, ...]:
    tabs = {_id(tab, "id"): tab for tab in _records(snapshot.get("tabs"))}
    results = []
    for definition, response in created:
        tab_id = _id(response, "tab")
        terminal = _id(response, "terminal")
        if tab_id not in tabs:
            raise _invalid()
        pane_id = next(
            (
                _id(row, "pane")
                for row in _records(tabs[tab_id].get("terminals"))
                if row.get("terminal") == terminal
            ),
            None,
        )
        if pane_id is None:
            raise _invalid()
        results.append(CreatedTab(definition.name, tab_id, pane_id))
    return tuple(results)


def open_desktop(
    config: Config,
    project: Project,
    *,
    focus: bool,
    runner: ProcessRunner | None = None,
) -> WorkspaceResult:
    active_runner = runner or SubprocessRunner()
    client = DesktopClient(active_runner)
    focus = focus and config.settings.focus
    matches = [
        space
        for space in client.spaces()
        if space.get("machine") is None and space.get("name") == project.label
    ]
    if matches:
        workspace_id = _id(
            next((s for s in matches if s.get("active")), matches[0]), "id"
        )
        if focus:
            client.do("space.select", id=workspace_id)
        return WorkspaceResult(project.name, workspace_id, (), reused=True)

    run_hook(
        "pre", project.pre_hook, config=config, project=project, runner=active_runner
    )
    first, *rest = project.tabs or (Tab(None, None, project.cwd),)
    response = client.do(
        "space.new", name=project.label, tab=first.name, machine="", **_tab_args(first)
    )
    workspace_id = _id(response, "space")
    try:
        created = [(first, response)]
        for tab in rest:
            reply = client.do(
                "tab.new", name=tab.name, space=workspace_id, **_tab_args(tab)
            )
            if _id(reply, "space") != workspace_id:
                raise _invalid()
            created.append((tab, reply))
        snapshot = next(
            (s for s in client.spaces() if s.get("id") == workspace_id), None
        )
        if snapshot is None:
            raise _invalid()
        tabs = _created_tabs(snapshot, created)
        run_hook(
            "setup",
            project.setup_hook,
            config=config,
            project=project,
            runner=active_runner,
            workspace_id=workspace_id,
            tab_id=tabs[0].tab_id,
            pane_id=tabs[0].pane_id,
        )
        if focus:
            selected = next(
                (
                    result.tab_id
                    for (tab, _), result in zip(created, tabs, strict=True)
                    if tab.focus
                ),
                None,
            )
            if selected is None:
                client.do("space.select", id=workspace_id)
            else:
                client.do("tab.select", id=selected)
        return WorkspaceResult(project.name, workspace_id, tabs)
    except HtermError:
        with suppress(HtermError):
            client.do("space.close", id=workspace_id, confirmed=True)
        raise
