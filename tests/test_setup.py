"""Exercise setup with temporary tools and integration directories."""

from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from hterm.cli.app import app

runner = CliRunner()


def _script(path: Path, body: str = "exit 0") -> Path:
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o755)
    return path


def test_setup_both_is_repeatable_and_installs_optional_lifecycle(
    tmp_path, monkeypatch
):
    hterm = _script(tmp_path / "hterm")
    fzf = _script(tmp_path / "fzf")
    _script(
        tmp_path / "herdr",
        """[ "$1" = plugin ] || exit 1
case "$2" in
  link) [ -f "$3/herdr-plugin.toml" ] ;;
  config-dir) printf '%s/%s\\n' "$TEST_PLUGIN_ROOT" "$3" ;;
  *) exit 1 ;;
esac""",
    )
    _script(tmp_path / "herdr-app")
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("TEST_PLUGIN_ROOT", str(tmp_path))
    home = tmp_path / "app"
    home.mkdir()
    monkeypatch.setenv("HERDR_APP_HOME", str(home))
    keys = home / "keys.json"
    custom_keys = '{"global": {"alt-f": "space.next"}}\n'
    keys.write_text(custom_keys)

    config = tmp_path / "hterm.toml"
    original = (
        'version = 1\ndefault = "example"\n[settings]\nherdr_binary = "./herdr"\n'
        'focus = false\n[projects.example]\ncwd = "."\n'
    )
    config.write_text(original)
    args = [
        "setup",
        "--backend",
        "both",
        "--config",
        str(config),
        "--lifecycle",
        "--json",
    ]

    for _ in range(2):
        result = runner.invoke(app, args)
        assert result.exit_code == 0, result.output
        data = json.loads(result.stdout)
        assert data["target"] == "both"
        assert data["default_backend"] == "tui"
        assert set(data["integrations"]) == {"tui", "desktop"}
        assert data["warnings"] == []
        assert "reload-config" in data["next_steps"][0]
        assert "Find hterm Project" in data["next_steps"][1]

    assert (tmp_path / "hterm.lifecycle" / "hterm-path").read_text() == f"{hterm}\n"
    assert (tmp_path / "hterm.finder" / "fzf-path").read_text() == f"{fzf}\n"
    prefs = home / "mods" / "hterm-finder" / "hterm.json"
    assert json.loads(prefs.read_text()) == {
        "binary": str(hterm),
        "config": str(config),
    }
    assert config.read_text() == original
    assert keys.read_text() == custom_keys


def test_setup_defaults_to_desktop_and_does_not_require_tui_tools(
    tmp_path, monkeypatch
):
    _script(tmp_path / "hterm")
    _script(tmp_path / "herdr-app")
    monkeypatch.setenv("PATH", str(tmp_path))
    home = tmp_path / "app"
    home.mkdir()
    monkeypatch.setenv("HERDR_APP_HOME", str(home))
    keys = home / "keys.json"
    keys.write_text('{"global": {"alt-f": "mod.open:picker"}}')
    config = tmp_path / "hterm.toml"
    config.write_text(
        'version = 1\n[settings]\nbackend = "desktop"\nherdr_binary = "./missing-herdr"\n'
        '[projects.home]\ncwd = "."\n'
    )

    result = runner.invoke(
        app, ["setup", "--config", str(config), "--bind-alt-f", "--json"]
    )
    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout)
    assert data["target"] == "desktop"
    assert set(data["integrations"]) == {"desktop"}
    assert data["warnings"] == []
    assert json.loads(keys.read_text())["global"]["alt-f"] == "mod.open:hterm-finder"


def test_setup_both_reports_missing_desktop_before_installing_tui(
    tmp_path, monkeypatch
):
    invoked = tmp_path / "invoked"
    _script(tmp_path / "herdr", f': > "{invoked}"')
    monkeypatch.setattr("hterm.setup.find_desktop_binary", lambda: None)
    config = tmp_path / "hterm.toml"
    config.write_text(
        'version = 1\n[settings]\nherdr_binary = "./herdr"\n[projects.home]\ncwd = "."\n'
    )

    result = runner.invoke(
        app, ["setup", "--backend", "both", "--config", str(config), "--json"]
    )
    assert result.exit_code == 1, result.output
    assert json.loads(result.stdout)["error"]["code"] == "desktop_not_found"
    assert not invoked.exists()


def test_setup_reports_frontend_specific_option_mismatch(tmp_path):
    result = runner.invoke(
        app,
        [
            "setup",
            "--config",
            str(tmp_path / "missing.toml"),
            "--backend",
            "tui",
            "--bind-alt-f",
        ],
    )
    assert result.exit_code == 2
    assert "requires Desktop setup" in result.output
