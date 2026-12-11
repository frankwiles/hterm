import json
from pathlib import Path

import pytest
from test_orchestration import FakeRunner, response
from typer.testing import CliRunner

from hterm.cli.app import app
from hterm.config import load_config
from hterm.desktop import fix_desktop, open_desktop
from hterm.errors import HtermError
from hterm.plugin import install_desktop_finder
from hterm.process import ProcessResult


def desktop_project(tmp_path: Path):
    path = tmp_path / "hterm.toml"
    path.write_text("""
version = 1
default = "demo"
[projects.demo]
cwd = "."
label = "Demo"
pre_hook = "echo pre"
setup_hook = "echo setup"
[[projects.demo.tabs]]
name = "code"
command = "printf 'hello world' | wc -c"
[[projects.demo.tabs]]
name = "shell"
focus = true
""")
    return load_config(path)


def test_opens_desktop_project_and_resolves_real_pane_ids(tmp_path):
    config = desktop_project(tmp_path)
    runner = FakeRunner(
        [
            response({"spaces": []}),
            response({}),
            response({"space": "sp1", "tab": "tb1", "terminal": "t1"}),
            response({"space": "sp1", "tab": "tb2", "terminal": "t2"}),
            response(
                {
                    "spaces": [
                        {
                            "id": "sp1",
                            "tabs": [
                                {
                                    "id": "tb1",
                                    "terminals": [{"terminal": "t1", "pane": "p11"}],
                                },
                                {
                                    "id": "tb2",
                                    "terminals": [{"terminal": "t2", "pane": "p12"}],
                                },
                            ],
                        }
                    ]
                }
            ),
            response({}),
            response({}),
        ]
    )
    result = open_desktop(config, config.resolve(), focus=True, runner=runner)
    assert result.workspace_id == "sp1"
    assert [tab.pane_id for tab in result.tabs] == ["p11", "p12"]
    assert [args[-1] for args, *_ in runner.calls][1] == "echo pre"
    assert json.loads(runner.calls[2][0][-1]) == {
        "name": "Demo",
        "folder": str(tmp_path),
        "tab": "code",
        "machine": "",
        "argv": ["/bin/zsh", "-c", "printf 'hello world' | wc -c"],
        "focus": False,
    }
    assert json.loads(runner.calls[3][0][-1]) == {
        "space": "sp1",
        "folder": str(tmp_path),
        "name": "shell",
        "focus": False,
    }
    hook_env = runner.calls[5][2]
    assert hook_env is not None and hook_env["HTERM_PANE_ID"] == "p11"
    assert runner.calls[-1][0][1:3] == ("do", "tab.select")
    assert json.loads(runner.calls[-1][0][-1]) == {"id": "tb2"}


def test_desktop_reuse_only_considers_local_spaces_and_respects_no_focus(tmp_path):
    config = desktop_project(tmp_path)
    runner = FakeRunner(
        [
            response(
                {
                    "spaces": [
                        {
                            "id": "remote/sp1",
                            "name": "Demo",
                            "machine": "remote",
                            "active": True,
                        },
                        {"id": "sp2", "name": "Demo", "machine": None},
                    ]
                }
            )
        ]
    )
    result = open_desktop(config, config.resolve(), focus=False, runner=runner)
    assert result.reused and result.workspace_id == "sp2"
    assert len(runner.calls) == 1


def test_desktop_rolls_back_only_the_created_space(tmp_path):
    config = desktop_project(tmp_path)
    runner = FakeRunner(
        [
            response({"spaces": []}),
            response({}),
            response({"space": "sp1", "tab": "tb1", "terminal": "t1"}),
            response({"error": "tab launch failed"}, returncode=1),
            response({}),
        ]
    )
    with pytest.raises(HtermError, match="tab launch failed"):
        open_desktop(config, config.resolve(), focus=True, runner=runner)
    assert runner.calls[-1][0][1:3] == ("do", "space.close")
    assert json.loads(runner.calls[-1][0][-1]) == {"id": "sp1", "confirmed": True}


def test_desktop_cli_reports_closed_window_before_hooks(tmp_path, monkeypatch):
    config = desktop_project(tmp_path)
    runner = FakeRunner(
        [ProcessResult((), 1, "", "herdr-app: no Herdr window at test.sock")]
    )
    monkeypatch.setattr("hterm.desktop.SubprocessRunner", lambda: runner)
    result = CliRunner().invoke(
        app, ["open", "--config", str(config.path), "--json", "--desktop", "--", "demo"]
    )
    assert result.exit_code == 1
    assert json.loads(result.stdout)["error"]["code"] == "desktop_not_running"
    assert len(runner.calls) == 1


@pytest.fixture
def desktop_fix_case(tmp_path: Path):
    path = tmp_path / "hterm.toml"
    path.write_text("""
version = 1
default = "demo"
[settings]
backend = "desktop"
[[layouts.coding.tabs]]
name = "code"
command = "pi"
focus = true
[[layouts.coding.tabs]]
name = "shell"
[projects.demo]
cwd = "."
""")
    space = {
        "id": "target",
        "name": "demo-worktree",
        "active": True,
        "machine": None,
        "folder": str(tmp_path),
        "tabs": [
            {"id": "keep", "name": "shell"},
            {"id": "extra", "name": "scratch", "active": True},
        ],
    }
    return load_config(path), space


@pytest.mark.parametrize("force", [False, True])
def test_fix_desktop_creates_missing_tabs_in_active_space(desktop_fix_case, force):
    config, space = desktop_fix_case
    after = {
        **space,
        "tabs": [
            *space["tabs"],
            {
                "id": "new",
                "name": "code",
                "terminals": [{"terminal": "t1", "pane": "p1"}],
            },
        ],
    }
    replies: list[ProcessResult | BaseException] = [
        response({"spaces": [{**space, "id": "unrelated", "active": False}, space]}),
        response({"space": "target", "tab": "new", "terminal": "t1"}),
        response({"spaces": [after]}),
        response({}),
    ]
    if force:
        replies.append(response({}))
    runner = FakeRunner(replies)
    result = fix_desktop(config, force=force, runner=runner)

    assert result.workspace_id == "target"
    assert [tab.tab_id for tab in result.kept] == ["keep"]
    assert [tab.pane_id for tab in result.created] == ["p1"]
    assert [tab.tab_id for tab in result.closed] == (["extra"] if force else [])
    assert [tab.tab_id for tab in result.retained_extras] == (
        [] if force else ["extra"]
    )
    commands = [
        (argv[2], json.loads(argv[3])) for argv, *_ in runner.calls if argv[1] == "do"
    ]
    assert commands == [
        (
            "tab.new",
            {
                "space": "target",
                "name": "code",
                "folder": str(config.path.parent),
                "focus": False,
                "argv": ["/bin/zsh", "-c", "pi"],
            },
        ),
        ("tab.select", {"id": "new"}),
        *([("tab.close", {"id": "extra"})] if force else []),
    ]


def test_fix_cli_uses_desktop_default_and_previews_without_writes(
    desktop_fix_case, monkeypatch
):
    config, space = desktop_fix_case
    runner = FakeRunner([response({"spaces": [space]})])
    monkeypatch.setattr("hterm.desktop.SubprocessRunner", lambda: runner)
    result = CliRunner().invoke(
        app, ["fix", "--config", str(config.path), "--dry-run", "--force", "--json"]
    )
    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout)
    assert data["backend"] == "desktop"
    assert data["workspace_id"] == "target"
    assert data["missing"] == ["code"]
    assert [tab["tab_id"] for tab in data["closed"]] == ["extra"]
    assert [argv[1:] for argv, *_ in runner.calls] == [("ls",)]


def test_fix_desktop_rejects_remote_space_before_mutating(desktop_fix_case):
    config, space = desktop_fix_case
    runner = FakeRunner([response({"spaces": [{**space, "machine": "remote"}]})])
    with pytest.raises(HtermError, match="only supports local Desktop spaces"):
        fix_desktop(config, runner=runner)
    assert [argv[1:] for argv, *_ in runner.calls] == [("ls",)]


def test_desktop_finder_install_and_bind(tmp_path, monkeypatch):
    config = desktop_project(tmp_path)
    binary = tmp_path / "hterm with spaces"
    binary.touch(mode=0o755)
    home = tmp_path / "app"
    home.mkdir()
    monkeypatch.setenv("HERDR_APP_HOME", str(home))
    keys = home / "keys.json"
    keys.write_text(
        '{"global":{"alt-f":"mod.open:picker","cmd-p":"mod.open:picker"}, "terminal":{"cmd-f":"terminal.search"}}'
    )
    result = CliRunner().invoke(
        app,
        [
            "finder",
            "install-desktop",
            "--config",
            str(config.path),
            "--hterm-binary",
            str(binary),
            "--bind-alt-f",
            "--json",
        ],
    )
    assert result.exit_code == 0, result.output
    mod = Path(json.loads(result.stdout)["mod_dir"])
    assert (mod / "main.js").is_file()
    assert (mod / "search.js").is_file()
    assert json.loads((mod / "mod.json").read_text())["palette"][0]["args"] == {
        "name": "hterm-finder"
    }
    assert json.loads((mod / "hterm.json").read_text()) == {
        "binary": str(binary),
        "config": str(config.path),
    }
    assert json.loads(keys.read_text()) == {
        "global": {"alt-f": "mod.open:hterm-finder", "cmd-p": "mod.open:picker"},
        "terminal": {"cmd-f": "terminal.search"},
    }
    install_desktop_finder(config, hterm_binary=binary, bind_alt_f=True)
    keys.write_text('{"global":{"alt-f":"space.next"}}')
    with pytest.raises(HtermError, match="already customized"):
        install_desktop_finder(config, hterm_binary=binary, bind_alt_f=True)
    install_desktop_finder(config, hterm_binary=binary)
    assert json.loads(keys.read_text())["global"]["alt-f"] == "space.next"
