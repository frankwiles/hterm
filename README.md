# hterm

`hterm` is a macOS CLI for launching repeatable [Herdr](https://github.com/herdrdev/herdr) workspaces from project definitions. The Python CLI is the source of truth for the bundled private Raycast extension and Zsh completion.

![The hterm project picker in Herdr Desktop](docs/herdr-desktop-picker.png)

*Frank’s local setup in Herdr Desktop. The TUI picker looks a little different but works the same way.*

## Requirements

- macOS
- Python 3.14+
- [uv](https://docs.astral.sh/uv/)
- **TUI:** Herdr 0.8+ and [fzf](https://github.com/junegunn/fzf) for the picker. Window creation and focus also use Ghostty 1.3+ with `macos-applescript` enabled and AeroSpace 0.20+.
- **Desktop:** Herdr Desktop. No `fzf`, Ghostty, or AeroSpace required.

## Installation

From a checkout, install the CLI as an isolated uv tool:

```sh
cd /path/to/hterm
uv tool install .
hterm --version
```

After pulling updates, run `uv tool upgrade hterm` (or `uv tool install --force .` for an uncommitted local checkout). Ensure uv's tool bin directory is on `PATH`; `uv tool update-shell` configures this automatically.

Then install the picker for the frontend you use:

```sh
hterm setup --backend tui       # add the printed binding in Herdr and reload
hterm setup --backend desktop   # open Herdr Desktop, then use its Command Palette
hterm setup --backend both      # install both pickers with the same project config
```

Setup doesn't edit `~/.hterm.toml` or change shortcuts by default. It uses your configured backend if `--backend` is omitted. Add `--bind-alt-f` to replace the stock Desktop picker shortcut (custom bindings are left alone; setup reports a conflict), or `--lifecycle` to install TUI post-close hooks. Rerun setup after moving the `hterm` executable or config, or to refresh the bundled files after upgrading. The integrations are included in the wheel; the source checkout isn't needed after installation.

## Development

```sh
uv sync
uv run hterm --help
just check
cd raycast && npm ci && npm run lint && npm run build
```

Other useful recipes in `Justfile` include `just test`, `just lint`, and `just build`.

## Configuration

The default path is `~/.hterm.toml`. If it does not exist, hterm supplies a built-in `home` project rooted at `~`. See [`docs/example.hterm.toml`](docs/example.hterm.toml) for every setting and [`docs/PLAN.md`](docs/PLAN.md) for the full behavior.

Minimal configuration:

```toml
version = 1
default = "home"

[[layouts.coding.tabs]]
name = "code"
command = "pi"
focus = true

[[layouts.coding.tabs]]
name = "server"
command = "uv run server"

[[layouts.coding.tabs]]
name = "git"
command = "lazygit"

[[layouts.coding.tabs]]
name = "shell"

[projects.home]
cwd = "~"
label = "home"

[projects.example]
cwd = "~/src/example"
aliases = ["ex"]
keywords = ["development"]
layout = "coding"
```

TUI is the default. For Desktop launches from the shell or Raycast, add this to `~/.hterm.toml` (or add `backend` under your existing `[settings]`):

```toml
[settings]
backend = "desktop"
```

`hterm`, `hterm PROJECT`, and `hterm open PROJECT` all honor this setting. Use `hterm open PROJECT --backend tui` or `--backend desktop` to override it. `hterm open --desktop` still works. Neither picker uses this default: each always launches into its own frontend. Use `--dry-run --json` to see the selected backend without opening anything.

Named layouts are reusable sets of tabs. Set `layout = "coding"` on any number of projects, or continue defining project-specific `[[projects.NAME.tabs]]` entries. A project cannot specify both. Tabs without a `cwd` inherit each project's directory, so one layout can be shared across projects; an explicit layout-tab `cwd` is resolved like any other path.

Paths expand `~` and environment variables. Project names and aliases must be unique and cannot use reserved CLI command names. Project and tab working directories must exist. At most one tab per project or layout may set `focus = true`.

## CLI

```sh
hterm --version
hterm config path
hterm add                         # interactively add the current project
hterm close                       # close the current configured workspace
hterm close --dry-run             # inspect which workspace would close
hterm fix                        # reconcile the focused workspace with coding
hterm fix --layout=ops --force   # use ops and close extra tabs
hterm list --json
hterm check [PROJECT]
hterm setup --backend both        # set up both project pickers
hterm lifecycle install-plugin     # link the Herdr workspace-close plugin
hterm finder install-plugin        # link the Herdr fzf project finder
hterm                              # configured default project
hterm example                      # shorthand
hterm open example                 # canonical form
hterm example --dry-run            # inspect the launch without side effects
```

`hterm add` prompts for the project name, label, working directory, and an optional existing layout, then appends the project to the configuration. It creates a missing configuration with the built-in `home` project. Pass `--config PATH` to edit another configuration.

`hterm close` uses `HERDR_WORKSPACE_ID` when run inside a Herdr pane, so it closes the calling pane's workspace rather than whichever workspace another client happens to have focused. Outside Herdr it closes the focused workspace. The workspace must match a project in the active hterm configuration. Herdr closes all tabs and panes and terminates their shells, agents, and child processes; the existing `workspace.closed` lifecycle event still runs the project's configured post-hook. Use `--dry-run` to verify the target without closing it.

`hterm fix` reconciles the focused TUI workspace or active local Desktop space with `settings.fix_layout` (default: `coding`), or the layout passed with `--layout`. It uses `settings.backend`, or `--backend tui|desktop` to override it. Matching tabs are preserved and missing tabs are created; extra tabs are retained unless `--force` is supplied. In the TUI, linked worktrees use the active checkout for inherited tab directories. On Desktop, new tabs inherit the space's folder. Fixing does not run project hooks. Use `hterm fix --backend desktop --dry-run --json` to inspect the plan before changing tabs.

`--config PATH`, `--json`, and `--no-focus` are supported for launches. If a Herdr workspace already has the project's label, hterm reuses it instead of running hooks or creating and configuring another workspace; with focus enabled, it focuses that workspace and returns `"reused": true`. If duplicate labels exist, hterm deterministically prefers the focused workspace, then the lowest workspace number.

For TUI launches with focus enabled, hterm also reuses a Ghostty window whose title contains `herdr` (customizable with `settings.herdr_title_match`); if none exists, it creates a Ghostty window using the configured absolute `settings.herdr_binary` to attach to the default session and identifies the new AeroSpace window by ID snapshot difference. Among multiple matches it prefers the focused workspace, then a visible workspace, then the lowest window ID. It focuses the exact result with `aerospace focus --window-id ID`. Presentation failures are returned as structured warnings because the Herdr workspace was still created or found successfully.

Herdr 0.8.2 changed its default outer terminal title to `{hostname}: {workspace}`. Give Herdr windows a stable marker matching `settings.herdr_title_match` so hterm can distinguish them from ordinary Ghostty windows:

```toml
# ~/.config/herdr/config.toml
[ui]
window_title = "herdr — {hostname}: {workspace}"
```

Apply that change with `herdr server reload-config`.

JSON mode writes exactly one result envelope to stdout; expected failures exit with status 1, while invalid CLI usage exits with status 2.

## Herdr Desktop project finder

With the native Herdr app installed, open it once and install the bundled mod:

```sh
hterm finder install-desktop --bind-alt-f
```

Press **Alt+F** (Option+F on macOS), or open Herdr's Command Palette and choose **Find hterm Project**. Type to fuzzy-match project names, labels, aliases, descriptions, keywords, and paths. Use the arrow keys and Enter or click a result; Escape dismisses the picker. No `fzf`, Ghostty, or AeroSpace is needed for this finder.

`--bind-alt-f` replaces the stock desktop picker's global Alt+F binding without changing its other shortcuts. It refuses a custom Alt+F binding; omit the flag for a palette-only install, or set `"alt-f": "mod.open:hterm-finder"` under `global` in Herdr's `keys.json` yourself. The installer records the absolute `hterm` executable and config paths. Pass `--hterm-binary` or `--config` to override them. It honors `HERDR_APP_HOME` (default `~/.config/herdr-app`).

The picker calls `hterm open --backend desktop PROJECT`. This launch mode requires an open desktop window and creates or reuses a **local** space. It uses the same project tab definitions and pre/setup hooks; tab command strings run through `/bin/zsh -c`. Desktop does not support worktree integration or automatic post-close hooks. `hterm close` still targets the TUI, even when Desktop is the launch default.

## Herdr TUI fzf project finder

Install the bundled finder plugin after installing `hterm` and `fzf`:

```sh
hterm finder install-plugin
```

The command links the `hterm.finder` plugin and records absolute paths for `hterm`, `fzf`, and the active hterm config so it remains reliable in Herdr's reduced plugin environment. Add the keybinding it prints to `~/.config/herdr/config.toml` (or use this default):

```toml
[[keys.command]]
key = "prefix+f"
type = "plugin_action"
command = "hterm.finder.open"
description = "find an hterm project"
```

Then apply it with `herdr server reload-config`. Press `prefix+f` to open an 80% × 70% modal popup, type to filter project names, descriptions, labels, aliases, keywords, and paths, and press Enter to launch the selected project. Escape closes the popup without changing the current workspace.

If either executable cannot be discovered during setup, provide it explicitly:

```sh
hterm finder install-plugin \
  --hterm-binary "$(command -v hterm)" \
  --fzf-binary "$(command -v fzf)"
```

Inspect registration and action logs with:

```sh
herdr plugin list --plugin hterm.finder --json
herdr plugin action list --plugin hterm.finder
herdr plugin log list --plugin hterm.finder
```

## Workspace post-hooks

Install the bundled Herdr plugin after installing or moving the `hterm` executable:

```sh
hterm lifecycle install-plugin
# If hterm cannot discover its own installed entry point:
hterm lifecycle install-plugin --hterm-binary "$(command -v hterm)"
```

This links the `hterm.lifecycle` plugin, subscribes it to `workspace.closed`, and records the absolute hterm executable path in the plugin config directory. Herdr event hooks are asynchronous, so workspace closure is never held open while a post-hook runs. The same event is emitted for explicit workspace closure and natural closure after the last panes exit.

Each newly created workspace writes `~/.local/state/hterm/workspaces/<workspace-id>.json` (or the equivalent under `XDG_STATE_HOME`); reusing an existing workspace does not replace its lifecycle record. On closure, the handler atomically claims the record, runs the configured post-hook once through the configured hook shell (`/bin/zsh -lc` by default), and records status, exit code, stdout, stderr, and timestamps. It supplies `HTERM_PROJECT`, `HTERM_PROJECT_DIR`, `HTERM_CONFIG_PATH`, `HTERM_WORKSPACE_ID`, `HTERM_TAB_ID`, and `HTERM_PANE_ID`.

Duplicate events and canceled rollback records do not rerun hooks. A permanent claim marker deliberately favors at-most-once behavior: if hterm crashes or the machine shuts down after claiming a record, it will not automatically retry a hook whose side effects are unknown. Events lost during a Herdr/server crash or shutdown are also best effort.

Inspect plugin registration and event-command logs with:

```sh
herdr plugin list --plugin hterm.lifecycle --json
herdr plugin log list --plugin hterm.lifecycle
```

## Zsh completion

Try completion in the current shell:

```zsh
source <(hterm completion zsh)
```

For persistent installation:

```zsh
mkdir -p ~/.zfunc
hterm completion zsh > ~/.zfunc/_hterm
```

Ensure `~/.zfunc` is on `fpath` before initializing completion in `.zshrc`:

```zsh
fpath=(~/.zfunc $fpath)
autoload -Uz compinit && compinit
```

Project names and aliases are queried from the active TOML file whenever completion runs, so configuration changes do not require regenerating `_hterm`. Both `hterm PROJECT` and `hterm open PROJECT` are supported.

## Raycast extension

The private TypeScript extension lives in [`raycast/`](raycast/). Install the CLI first, then load the extension for development with:

```sh
cd raycast
npm install
npm run dev
```

In its preferences, set **hterm Executable** to the absolute path printed by `command -v hterm`. The extension intentionally delegates project listing, validation, launch orchestration, and config path resolution to the CLI. See [`raycast/README.md`](raycast/README.md) for its actions and setup details.

## Acceptance check

After installation and configuration:

```sh
hterm --version
hterm check
hterm list --json
hterm home --dry-run --json
hterm lifecycle install-plugin --json
hterm finder install-plugin --json
```

Then launch one project from the shell and from Raycast. Confirm the first launch creates and configures a Herdr workspace, while the second reuses and focuses it. Close the workspace and inspect its terminal lifecycle record under `~/.local/state/hterm/workspaces/`; a configured post-hook should have a terminal status and should not run again for a duplicate close event.

Presentation checks require macOS Automation permission for the process running hterm to control Ghostty. A denied permission or unavailable AeroSpace is reported as a warning after successful workspace creation rather than losing the workspace result.

Maintainers can opt into non-destructive installed-tool integration checks with `HTERM_RUN_MACOS_INTEGRATION=1 uv run pytest -m macos_integration`. The Herdr test creates and closes a temporary workspace; the AeroSpace test only lists windows.

## License

MIT
