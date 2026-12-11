"""The hterm command-line interface."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import click
import typer
from typer.core import TyperGroup

from hterm import __version__
from hterm.completion import (
    ZSH_COMPLETION,
    project_alias_lines,
    project_completion_lines,
)
from hterm.config import RESERVED_NAMES, Backend, Config, load_config
from hterm.desktop import fix_desktop, open_desktop
from hterm.errors import ConfigurationError, HtermError
from hterm.lifecycle import workspace_closed
from hterm.orchestration import (
    close_current_workspace,
    dry_run_result,
    fix_focused_workspace,
    orchestrate,
)
from hterm.output import emit_error, emit_success
from hterm.plugin import (
    install_desktop_finder,
    install_finder_plugin,
    install_lifecycle_plugin,
)
from hterm.setup import SetupTarget, setup_integrations

DEFAULT_CONFIG_PATH = Path("~/.hterm.toml")

_INITIAL_CONFIG = """version = 1
default = "home"

[projects.home]
cwd = "~"
label = "home"
"""


@dataclass(frozen=True, slots=True)
class LaunchRequest:
    """Input passed from every launch syntax to the orchestration layer."""

    project: str | None
    config_path: Path
    dry_run: bool
    focus: bool
    backend: Backend | None = None


def _config_path(value: Path) -> Path:
    return value.expanduser().resolve(strict=False)


def launch(request: LaunchRequest) -> dict[str, Any]:
    """Resolve and launch one configured project."""
    config = load_config(request.config_path)
    project = config.resolve(request.project)
    backend = request.backend or config.settings.backend
    if request.dry_run:
        data = dry_run_result(config, project, focus=request.focus)
    else:
        opener = open_desktop if backend == Backend.DESKTOP else orchestrate
        data = opener(config, project, focus=request.focus).to_dict()
    return {**data, "backend": backend.value}


def _run_launch(
    project: str | None,
    *,
    config: Path,
    json_output: bool,
    dry_run: bool,
    no_focus: bool,
    backend: Backend | None = None,
) -> None:
    try:
        data = launch(
            LaunchRequest(
                project=project,
                config_path=_config_path(config),
                dry_run=dry_run,
                focus=not no_focus,
                backend=backend,
            )
        )
    except HtermError as error:
        emit_error(error, json_output=json_output)
        raise typer.Exit(error.exit_code) from error

    label = project or "the default project"
    emit_success(
        "open",
        data,
        json_output=json_output,
        human_message=f"Opened {label}" if not dry_run else f"Would open {label}",
    )


class ProjectGroup(TyperGroup):
    """Treat unknown, non-option command names as project shorthand."""

    def get_command(self, ctx, cmd_name):
        command = super().get_command(ctx, cmd_name)
        if command is not None or cmd_name.startswith("-"):
            return command

        @click.command(name=cmd_name, help=f"Open the {cmd_name!r} project.")
        @click.option(
            "--config", type=click.Path(path_type=Path), default=DEFAULT_CONFIG_PATH
        )
        @click.option("--json", "json_output", is_flag=True)
        @click.option("--dry-run", is_flag=True)
        @click.option("--no-focus", is_flag=True)
        @click.option("--backend", type=click.Choice([item.value for item in Backend]))
        def project_command(
            config: Path,
            json_output: bool,
            dry_run: bool,
            no_focus: bool,
            backend: str | None,
        ) -> None:
            _run_launch(
                cmd_name,
                config=config,
                json_output=json_output,
                dry_run=dry_run,
                no_focus=no_focus,
                backend=Backend(backend) if backend else None,
            )

        return project_command


app = typer.Typer(
    cls=ProjectGroup,
    name="hterm",
    help="Launch repeatable Herdr workspaces.",
    no_args_is_help=False,
    invoke_without_command=True,
    pretty_exceptions_enable=False,
)


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"hterm {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    ctx: typer.Context,
    config: Path = typer.Option(
        DEFAULT_CONFIG_PATH, "--config", help="TOML config path."
    ),
    json_output: bool = typer.Option(False, "--json", help="Emit one JSON result."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Plan without side effects."),
    no_focus: bool = typer.Option(False, "--no-focus", help="Do not focus a terminal."),
    backend: Backend | None = typer.Option(
        None, "--backend", help="Backend for launching the default project."
    ),
    version: bool = typer.Option(
        False,
        "--version",
        callback=_version_callback,
        is_eager=True,
        help="Show the version and exit.",
    ),
) -> None:
    """Open the default project when no subcommand is given."""
    del version
    if ctx.invoked_subcommand is None:
        _run_launch(
            None,
            config=config,
            json_output=json_output,
            dry_run=dry_run,
            no_focus=no_focus,
            backend=backend,
        )


def _prompt_nonempty(prompt: str, *, default: str) -> str:
    """Prompt until a non-empty value is entered."""
    while True:
        value = typer.prompt(prompt, default=default).strip()
        if value:
            return value
        typer.echo(f"{prompt} cannot be empty.", err=True)


def _prompt_project_name(config: Config, *, default: str) -> str:
    occupied = set(config.projects) | set(config.aliases) | RESERVED_NAMES
    while True:
        name = _prompt_nonempty("Name", default=default)
        if name not in occupied:
            return name
        typer.echo(f"Project name {name!r} is already used or reserved.", err=True)


def _prompt_directory(*, default: Path) -> Path:
    while True:
        value = _prompt_nonempty("Working directory", default=str(default))
        expanded = Path(os.path.expandvars(value)).expanduser()
        if not expanded.is_absolute():
            expanded = Path.cwd() / expanded
        directory = expanded.resolve(strict=False)
        if directory.is_dir():
            return directory
        typer.echo(f"Directory does not exist: {directory}", err=True)


def _prompt_layout(config: Config) -> str | None:
    layouts = list(config.layouts)
    typer.echo("Layout:")
    typer.echo("  0. None")
    for index, layout in enumerate(layouts, start=1):
        typer.echo(f"  {index}. {layout}")
    while True:
        selection = typer.prompt("Layout", default=0, type=int)
        if 0 <= selection <= len(layouts):
            return None if selection == 0 else layouts[selection - 1]
        typer.echo(f"Choose a layout number between 0 and {len(layouts)}.", err=True)


def _project_toml(name: str, cwd: Path, label: str, layout: str | None) -> str:
    def quote(value: str) -> str:
        return json.dumps(value, ensure_ascii=False)

    lines = [
        f"[projects.{quote(name)}]",
        f"cwd = {quote(str(cwd))}",
        f"label = {quote(label)}",
    ]
    if layout is not None:
        lines.append(f"layout = {quote(layout)}")
    return "\n".join(lines) + "\n"


@app.command("add")
def add_project(
    config: Path = typer.Option(
        DEFAULT_CONFIG_PATH, "--config", help="TOML config path."
    ),
) -> None:
    """Interactively append a project to the configuration."""
    path = _config_path(config)
    loaded = _load_or_exit(path, json_output=False)
    current_directory = Path.cwd().resolve()
    name = _prompt_project_name(loaded, default=current_directory.name or "project")
    label = _prompt_nonempty("Label", default=name)
    cwd = _prompt_directory(default=current_directory)
    layout = _prompt_layout(loaded)

    existing = path.read_text() if path.exists() else _INITIAL_CONFIG
    separator = (
        ""
        if existing.endswith("\n\n")
        else ("\n" if existing.endswith("\n") else "\n\n")
    )
    contents = existing + separator + _project_toml(name, cwd, label, layout)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(contents)
        load_config(path)
    except (OSError, HtermError) as error:
        if isinstance(error, HtermError):
            failure = error
        else:
            failure = ConfigurationError(
                f"Unable to write configuration: {error}", path=str(path)
            )
        emit_error(failure, json_output=False)
        raise typer.Exit(failure.exit_code) from error

    typer.echo(f"Added project {name!r} to {path}")


@app.command("open")
def open_project(
    project: str | None = typer.Argument(None, help="Project name or alias."),
    config: Path = typer.Option(
        DEFAULT_CONFIG_PATH, "--config", help="TOML config path."
    ),
    json_output: bool = typer.Option(False, "--json", help="Emit one JSON result."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Plan without side effects."),
    no_focus: bool = typer.Option(False, "--no-focus", help="Do not focus a terminal."),
    backend: Backend | None = typer.Option(
        None, "--backend", help="Override settings.backend."
    ),
    desktop: bool = typer.Option(
        False, "--desktop", help="Alias for --backend desktop."
    ),
) -> None:
    """Open a project, or the configured default project."""
    if desktop and backend == Backend.TUI:
        raise typer.BadParameter(
            "cannot be used with --backend tui", param_hint="--desktop"
        )
    _run_launch(
        project,
        config=config,
        json_output=json_output,
        dry_run=dry_run,
        no_focus=no_focus,
        backend=Backend.DESKTOP if desktop else backend,
    )


@app.command("close")
def close_workspace(
    config: Path = typer.Option(
        DEFAULT_CONFIG_PATH, "--config", help="TOML config path."
    ),
    json_output: bool = typer.Option(False, "--json", help="Emit one JSON result."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Plan without side effects."),
) -> None:
    """Close the current configured Herdr workspace and all of its processes."""
    loaded = _load_or_exit(config, json_output=json_output)
    try:
        result = close_current_workspace(
            loaded,
            workspace_id=os.environ.get("HERDR_WORKSPACE_ID"),
            dry_run=dry_run,
        )
    except HtermError as error:
        emit_error(error, json_output=json_output)
        raise typer.Exit(error.exit_code) from error
    data = result.to_dict()
    verb = "Would close" if dry_run else "Closed"
    emit_success(
        "close",
        data,
        json_output=json_output,
        human_message=f"{verb} {result.project!r} workspace {result.workspace_id}",
    )


@app.command("fix")
def fix_workspace(
    layout: str | None = typer.Option(
        None, "--layout", help="Named layout (defaults to settings.fix_layout)."
    ),
    force: bool = typer.Option(
        False, "--force", help="Close tabs that are not part of the layout."
    ),
    backend: Backend | None = typer.Option(
        None, "--backend", help="Override settings.backend."
    ),
    config: Path = typer.Option(
        DEFAULT_CONFIG_PATH, "--config", help="TOML config path."
    ),
    json_output: bool = typer.Option(False, "--json", help="Emit one JSON result."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Plan without side effects."),
) -> None:
    """Reconcile the active Herdr workspace or Desktop space with a named layout."""
    loaded = _load_or_exit(config, json_output=json_output)
    selected_backend = backend or loaded.settings.backend
    desktop = selected_backend == Backend.DESKTOP
    fixer = fix_desktop if desktop else fix_focused_workspace
    try:
        data = fixer(loaded, layout_name=layout, force=force, dry_run=dry_run).to_dict()
    except HtermError as error:
        emit_error(error, json_output=json_output)
        raise typer.Exit(error.exit_code) from error
    data["backend"] = selected_backend.value
    target = "Desktop space" if desktop else "TUI workspace"
    added = len(data["missing"] if dry_run else data["created"])
    closed = len(data["closed"])
    label = f"{target} {data['workspace_id']} (layout {data['layout']!r})"
    if not (added or closed):
        message = f"{label}: no tabs to add or close"
    elif dry_run:
        message = f"{label}: would add {added} and close {closed} tab(s)"
    else:
        message = f"{label}: added {added} and closed {closed} tab(s)"
    extras = len(data["retained_extras"])
    if extras:
        message += f"; retained {extras} extra tab(s) (use --force to close)"
    emit_success("fix", data, json_output=json_output, human_message=message)


def _load_or_exit(path: Path, *, json_output: bool) -> Config:
    try:
        return load_config(_config_path(path))
    except HtermError as error:
        emit_error(error, json_output=json_output)
        raise typer.Exit(error.exit_code) from error


def _finder_field(value: str) -> str:
    """Keep one fzf candidate on one tab-delimited line."""
    return " ".join(value.replace("\t", " ").splitlines()).strip()


def _finder_lines(config: Config) -> list[str]:
    lines: list[str] = []
    for project in config.projects.values():
        details = [project.description or str(project.cwd)]
        if project.label != project.name:
            details.append(project.label)
        if project.aliases:
            details.append(f"aliases: {', '.join(project.aliases)}")
        if project.keywords:
            details.append(f"keywords: {', '.join(project.keywords)}")
        lines.append(f"{project.name}\t{_finder_field(' · '.join(details))}")
    return lines


@app.command("list")
def list_projects(
    json_output: bool = typer.Option(False, "--json", help="Emit one JSON result."),
    config: Path = typer.Option(
        DEFAULT_CONFIG_PATH, "--config", help="TOML config path."
    ),
    completion_data: bool = typer.Option(False, "--completion-data", hidden=True),
    completion_aliases: bool = typer.Option(False, "--completion-aliases", hidden=True),
    finder_data: bool = typer.Option(False, "--finder-data", hidden=True),
) -> None:
    """List configured projects."""
    loaded = _load_or_exit(config, json_output=json_output)
    if completion_data:
        typer.echo("\n".join(project_completion_lines(loaded)))
        return
    if completion_aliases:
        typer.echo("\n".join(project_alias_lines(loaded)))
        return
    if finder_data:
        typer.echo("\n".join(_finder_lines(loaded)))
        return
    projects = [project.listing() for project in loaded.projects.values()]
    human = "\n".join(
        f"{item['name']}\t{item['description'] or item['cwd']}" for item in projects
    )
    emit_success(
        "list", {"projects": projects}, json_output=json_output, human_message=human
    )


@app.command("check")
def check_project(
    project: str | None = typer.Argument(None, help="Optional project name or alias."),
    json_output: bool = typer.Option(False, "--json", help="Emit one JSON result."),
    config: Path = typer.Option(
        DEFAULT_CONFIG_PATH, "--config", help="TOML config path."
    ),
) -> None:
    """Validate configuration and an optional project."""
    loaded = _load_or_exit(config, json_output=json_output)
    try:
        checked = loaded.resolve(project) if project is not None else None
    except HtermError as error:
        emit_error(error, json_output=json_output)
        raise typer.Exit(error.exit_code) from error
    data = {"path": str(loaded.path), "project": checked.name if checked else None}
    message = f"Configuration is valid: {loaded.path}"
    if checked:
        message = f"Project is valid: {checked.name}"
    emit_success("check", data, json_output=json_output, human_message=message)


@app.command("completion")
def completion(
    shell: str = typer.Argument(..., help="Shell name (currently zsh)."),
) -> None:
    """Generate shell completion code."""
    if shell != "zsh":
        raise typer.BadParameter("only zsh completion is supported", param_hint="shell")
    typer.echo(ZSH_COMPLETION, nl=False)


config_app = typer.Typer(help="Inspect configuration.")
app.add_typer(config_app, name="config")


@config_app.command("path")
def show_config_path(
    config: Path = typer.Option(
        DEFAULT_CONFIG_PATH, "--config", help="TOML config path."
    ),
    json_output: bool = typer.Option(False, "--json", help="Emit one JSON result."),
) -> None:
    """Print the effective configuration path."""
    path = _config_path(config)
    emit_success(
        "config-path",
        {"path": str(path)},
        json_output=json_output,
        human_message=str(path),
    )


@app.command("setup")
def setup_command(
    backend: SetupTarget | None = typer.Option(
        None, "--backend", help="Frontend(s) to set up. Defaults to settings.backend."
    ),
    config: Path = typer.Option(
        DEFAULT_CONFIG_PATH, "--config", help="TOML config path."
    ),
    hterm_binary: Path | None = typer.Option(
        None, "--hterm-binary", help="Absolute hterm executable path."
    ),
    fzf_binary: Path | None = typer.Option(
        None, "--fzf-binary", help="Absolute fzf executable path (TUI only)."
    ),
    bind_alt_f: bool = typer.Option(
        False, "--bind-alt-f", help="Replace the stock Desktop Option+F shortcut."
    ),
    lifecycle: bool = typer.Option(
        False, "--lifecycle", help="Install the TUI plugin for post-close hooks."
    ),
    json_output: bool = typer.Option(False, "--json", help="Emit one JSON result."),
) -> None:
    """Install the project finder for Herdr TUI, Desktop, or both."""
    loaded = _load_or_exit(config, json_output=json_output)
    target = backend or SetupTarget(loaded.settings.backend.value)
    if target == SetupTarget.TUI and bind_alt_f:
        raise typer.BadParameter("requires Desktop setup", param_hint="--bind-alt-f")
    if target == SetupTarget.DESKTOP and (lifecycle or fzf_binary is not None):
        option = "--lifecycle" if lifecycle else "--fzf-binary"
        raise typer.BadParameter("requires TUI setup", param_hint=option)
    try:
        data = setup_integrations(
            loaded,
            target=target,
            hterm_binary=hterm_binary,
            fzf_binary=fzf_binary,
            bind_alt_f=bind_alt_f,
            lifecycle=lifecycle,
        )
    except HtermError as error:
        emit_error(error, json_output=json_output)
        raise typer.Exit(error.exit_code) from error
    summaries = [
        "Installed hterm integrations for " + " and ".join(data["integrations"]) + ".",
        *(f"Warning: {warning}" for warning in data["warnings"]),
        *data["next_steps"],
    ]
    emit_success(
        "setup", data, json_output=json_output, human_message="\n\n".join(summaries)
    )


finder_app = typer.Typer(help="Install the Herdr project finder.")
app.add_typer(finder_app, name="finder")


@finder_app.command("install-desktop")
def finder_install_desktop(
    config: Path = typer.Option(
        DEFAULT_CONFIG_PATH, "--config", help="TOML config path."
    ),
    hterm_binary: Path | None = typer.Option(
        None, "--hterm-binary", help="Absolute hterm executable path."
    ),
    bind_alt_f: bool = typer.Option(
        False,
        "--bind-alt-f",
        help="Bind Alt+F in the desktop app, replacing its stock picker shortcut.",
    ),
    json_output: bool = typer.Option(False, "--json", help="Emit one JSON result."),
) -> None:
    """Install the native project finder mod for Herdr Desktop."""
    loaded = _load_or_exit(config, json_output=json_output)
    try:
        data = install_desktop_finder(
            loaded, hterm_binary=hterm_binary, bind_alt_f=bind_alt_f
        )
    except HtermError as error:
        emit_error(error, json_output=json_output)
        raise typer.Exit(error.exit_code) from error
    key_message = (
        f"Bound Alt+F in {data['keys_path']}."
        if bind_alt_f
        else f"For Alt+F, set {data['keybinding']} under global in {data['keys_path']}."
    )
    emit_success(
        "install-desktop-finder",
        data,
        json_output=json_output,
        human_message=(
            f"Installed {data['mod_dir']}. Look for Find hterm Project in the Command Palette.\n"
            f"{key_message}"
        ),
    )


@finder_app.command("install-plugin")
def finder_install_plugin(
    config: Path = typer.Option(
        DEFAULT_CONFIG_PATH, "--config", help="TOML config path."
    ),
    hterm_binary: Path | None = typer.Option(
        None,
        "--hterm-binary",
        help="Absolute hterm executable path if it cannot be auto-detected.",
    ),
    fzf_binary: Path | None = typer.Option(
        None,
        "--fzf-binary",
        help="Absolute fzf executable path if it cannot be auto-detected.",
    ),
    json_output: bool = typer.Option(False, "--json", help="Emit one JSON result."),
) -> None:
    """Link and configure the bundled Herdr fzf picker plugin."""
    loaded = _load_or_exit(config, json_output=json_output)
    try:
        data = install_finder_plugin(
            loaded, hterm_binary=hterm_binary, fzf_binary=fzf_binary
        )
    except HtermError as error:
        emit_error(error, json_output=json_output)
        raise typer.Exit(error.exit_code) from error
    message = (
        f"Installed Herdr plugin {data['plugin_id']}. Add this to your Herdr config "
        f"and reload it:\n\n{data['keybinding']}"
    )
    emit_success(
        "install-finder-plugin",
        data,
        json_output=json_output,
        human_message=message,
    )


lifecycle_app = typer.Typer(help="Handle Herdr workspace lifecycle events.")
app.add_typer(lifecycle_app, name="lifecycle")


@lifecycle_app.command("workspace-closed", hidden=True)
def lifecycle_workspace_closed(
    workspace_id: str = typer.Argument(..., help="Closed Herdr workspace ID."),
    json_output: bool = typer.Option(False, "--json", help="Emit one JSON result."),
) -> None:
    """Run a claimed post-hook for a closed workspace."""
    try:
        result = workspace_closed(workspace_id)
    except HtermError as error:
        emit_error(error, json_output=json_output)
        raise typer.Exit(error.exit_code) from error
    data = result.to_dict()
    emit_success(
        "workspace-closed",
        data,
        json_output=json_output,
        human_message=f"Workspace {workspace_id}: {result.status}",
    )


@lifecycle_app.command("install-plugin")
def lifecycle_install_plugin(
    config: Path = typer.Option(
        DEFAULT_CONFIG_PATH, "--config", help="TOML config path."
    ),
    hterm_binary: Path | None = typer.Option(
        None,
        "--hterm-binary",
        help="Absolute hterm executable path if it cannot be auto-detected.",
    ),
    json_output: bool = typer.Option(False, "--json", help="Emit one JSON result."),
) -> None:
    """Link and configure the bundled Herdr workspace-close plugin."""
    loaded = _load_or_exit(config, json_output=json_output)
    try:
        data = install_lifecycle_plugin(loaded, hterm_binary=hterm_binary)
    except HtermError as error:
        emit_error(error, json_output=json_output)
        raise typer.Exit(error.exit_code) from error
    emit_success(
        "install-lifecycle-plugin",
        data,
        json_output=json_output,
        human_message=f"Installed Herdr plugin {data['plugin_id']}",
    )
