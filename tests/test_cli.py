"""Tests for CLI parsing and stable output."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from hterm.cli import app as app_module
from hterm.cli.app import LaunchRequest, app
from hterm.config import load_config
from hterm.errors import HtermError
from hterm.orchestration import CloseResult, FixResult, WorkspaceResult

runner = CliRunner()


def test_help() -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "Launch repeatable Herdr workspaces" in result.stdout
    assert "open" in result.stdout


def test_version() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert result.stdout == "hterm 0.2.0\n"


def test_default_project_routing(monkeypatch) -> None:
    requests: list[LaunchRequest] = []
    monkeypatch.setattr(
        app_module, "launch", lambda request: requests.append(request) or {}
    )

    result = runner.invoke(app, [])

    assert result.exit_code == 0
    assert requests[0].project is None


def test_shorthand_and_canonical_route_identically(monkeypatch) -> None:
    requests: list[LaunchRequest] = []
    monkeypatch.setattr(
        app_module, "launch", lambda request: requests.append(request) or {}
    )

    shorthand = runner.invoke(app, ["do2", "--config", "other.toml", "--no-focus"])
    canonical = runner.invoke(
        app, ["open", "do2", "--config", "other.toml", "--no-focus"]
    )

    assert shorthand.exit_code == canonical.exit_code == 0
    assert requests[0] == requests[1]
    assert requests[0].project == "do2"
    assert requests[0].focus is False
    assert requests[0].config_path == Path("other.toml").resolve()


def test_json_success_is_single_document(tmp_path: Path) -> None:
    result = runner.invoke(
        app, ["home", "--config", str(tmp_path / "missing.toml"), "--dry-run", "--json"]
    )

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["ok"] is True
    assert payload["action"] == "open"
    assert payload["project"] == "home"
    assert payload["backend"] == "tui"
    assert result.stderr == ""


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        ([], "desktop"),
        (["demo"], "desktop"),
        (["open", "demo"], "desktop"),
        (["--backend", "tui"], "tui"),
        (["demo", "--backend", "tui"], "tui"),
        (["open", "--backend", "tui", "--", "demo"], "tui"),
    ],
)
def test_launch_uses_configured_backend_unless_overridden(
    tmp_path: Path, monkeypatch, args: list[str], expected: str
) -> None:
    config = tmp_path / "hterm.toml"
    config.write_text(
        'version = 1\ndefault = "demo"\n[settings]\nbackend = "desktop"\n'
        '[projects.demo]\ncwd = "."\n'
    )
    calls = []

    def opener(name):
        def run(_config, project, *, focus):
            calls.append((name, project.name, focus))
            return WorkspaceResult(project.name, "workspace", ())

        return run

    monkeypatch.setattr(app_module, "open_desktop", opener("desktop"))
    monkeypatch.setattr(app_module, "orchestrate", opener("tui"))
    options = ["--config", str(config), "--json"]
    if "--" in args:
        end = args.index("--")
        command = [*args[:end], *options, *args[end:]]
    else:
        command = [*args, *options]
    result = runner.invoke(app, command)
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["backend"] == expected
    assert calls == [(expected, "demo", True)]

    calls.clear()
    result = runner.invoke(app, ["demo", *options, "--dry-run"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["backend"] == "desktop"
    assert calls == []


def test_legacy_desktop_flag_conflicts_with_explicit_tui() -> None:
    result = runner.invoke(app, ["open", "--desktop", "--backend", "tui"])
    assert result.exit_code == 2
    assert "cannot be used with" in result.stderr


def test_json_failure_is_single_document(monkeypatch) -> None:
    def fail(_request: LaunchRequest) -> dict:
        raise HtermError("herdr_command_failed", "Herdr is unavailable")

    monkeypatch.setattr(app_module, "launch", fail)
    result = runner.invoke(app, ["home", "--json"])

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload == {
        "ok": False,
        "error": {
            "code": "herdr_command_failed",
            "message": "Herdr is unavailable",
        },
    }
    assert result.stderr == ""


def test_human_failure_uses_stderr(monkeypatch) -> None:
    def fail(_request: LaunchRequest) -> dict:
        raise HtermError("herdr_command_failed", "Herdr is unavailable")

    monkeypatch.setattr(app_module, "launch", fail)
    result = runner.invoke(app, ["home"])

    assert result.exit_code == 1
    assert result.stdout == ""
    assert "Herdr is unavailable" in result.stderr


def test_finder_data_includes_searchable_project_metadata(tmp_path: Path) -> None:
    project_dir = tmp_path / "demo"
    project_dir.mkdir()
    config = tmp_path / "hterm.toml"
    config.write_text(
        f'''version = 1
default = "demo"
[projects.demo]
cwd = "{project_dir}"
label = "Demo Workspace"
description = "Build the app"
aliases = ["d"]
keywords = ["python", "development"]
'''
    )

    result = runner.invoke(app, ["list", "--config", str(config), "--finder-data"])

    assert result.exit_code == 0
    assert result.stdout == (
        "demo\tBuild the app · Demo Workspace · aliases: d · "
        "keywords: python, development\n"
    )


def test_close_uses_calling_workspace_and_routes_dry_run(monkeypatch) -> None:
    calls: list[tuple[str | None, bool]] = []

    def fake_close(_config, *, workspace_id, dry_run):
        calls.append((workspace_id, dry_run))
        return CloseResult("w7", "demo", "Demo", dry_run=dry_run)

    monkeypatch.setenv("HERDR_WORKSPACE_ID", "w7")
    monkeypatch.setattr(app_module, "close_current_workspace", fake_close)
    result = runner.invoke(app, ["close", "--dry-run", "--json"])

    assert result.exit_code == 0, result.output
    assert calls == [("w7", True)]
    payload = json.loads(result.stdout)
    assert payload["action"] == "close"
    assert payload["workspace_id"] == "w7"
    assert payload["project"] == "demo"
    assert payload["dry_run"] is True


def test_fix_routes_layout_force_and_dry_run(tmp_path: Path, monkeypatch) -> None:
    calls: list[tuple[str | None, bool, bool]] = []

    def fake_fix(_config, *, layout_name, force, dry_run):
        calls.append((layout_name, force, dry_run))
        return FixResult(
            "w1",
            layout_name or "coding",
            None,
            Path("/tmp"),
            (),
            (),
            (),
            (),
            (),
            None,
            dry_run,
        )

    monkeypatch.setattr(app_module, "fix_focused_workspace", fake_fix)
    result = runner.invoke(
        app,
        [
            "fix",
            "--config",
            str(tmp_path / "missing.toml"),
            "--layout=ops",
            "--force",
            "--dry-run",
            "--json",
        ],
    )

    assert result.exit_code == 0, result.output
    assert calls == [("ops", True, True)]
    payload = json.loads(result.stdout)
    assert payload["action"] == "fix"
    assert payload["layout"] == "ops"
    assert payload["dry_run"] is True


def test_reserved_command_is_not_project_shorthand(monkeypatch) -> None:
    called = False

    def fake_launch(_request: LaunchRequest) -> dict:
        nonlocal called
        called = True
        return {}

    monkeypatch.setattr(app_module, "launch", fake_launch)
    result = runner.invoke(app, ["list", "--json"])

    assert result.exit_code == 0
    assert json.loads(result.stdout)["action"] == "list"
    assert called is False


def test_add_creates_config_and_prompts_for_project_fields(
    tmp_path: Path, monkeypatch
) -> None:
    project_dir = tmp_path / "demo"
    project_dir.mkdir()
    monkeypatch.chdir(project_dir)
    config_path = tmp_path / "hterm.toml"

    result = runner.invoke(
        app,
        ["add", "--config", str(config_path)],
        input="\nDemo Workspace\n\n\n",
        catch_exceptions=False,
    )

    assert result.exit_code == 0, result.output
    config = load_config(config_path)
    assert config.resolve().name == "home"
    project = config.resolve("demo")
    assert project.cwd == project_dir
    assert project.label == "Demo Workspace"
    assert project.layout is None
    assert "Added project 'demo'" in result.stdout


@pytest.mark.parametrize(
    ("layout_input", "expected_layout", "prompt_count"),
    [
        ("\n", None, 1),
        ("0\n", None, 1),
        ("1\n", "coding", 1),
        ("ops\n-1\n3\n2\n", "ops", 4),
    ],
)
def test_add_reprompts_for_duplicate_name_and_validates_layout(
    tmp_path: Path,
    monkeypatch,
    layout_input: str,
    expected_layout: str | None,
    prompt_count: int,
) -> None:
    project_dir = tmp_path / "demo"
    project_dir.mkdir()
    monkeypatch.chdir(project_dir)
    config_path = tmp_path / "hterm.toml"
    existing = f'''version = 1
default = "home"

[[layouts.coding.tabs]]
name = "shell"

[[layouts.ops.tabs]]
name = "ops"

[projects.home]
cwd = "~"

[projects.demo]
cwd = "{project_dir}"
'''
    config_path.write_text(existing)

    result = runner.invoke(
        app,
        ["add", "--config", str(config_path)],
        input=f"\nfresh\n\n\n{layout_input}",
        catch_exceptions=False,
    )

    assert result.exit_code == 0, result.output
    assert "already used or reserved" in result.stderr
    assert "  0. None\n  1. coding\n  2. ops\n" in result.stdout
    assert result.stdout.count("Layout [0]:") == prompt_count
    assert config_path.read_text().startswith(existing)
    project = load_config(config_path).resolve("fresh")
    assert project.label == "fresh"
    assert project.cwd == project_dir
    assert project.layout == expected_layout


def test_invalid_usage_exits_two() -> None:
    result = runner.invoke(app, ["open", "one", "two"])
    assert result.exit_code == 2
