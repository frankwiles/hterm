import { View, div } from "gpui-kit";
import { h_flex, v_flex, Input, InputState, ScrollHandle } from "gpui-base";
import { appHome, checking, closeOverlay, exec, props, readTextFile, theme } from "herdr";
import { findProjects } from "./search.js";

async function call({ binary, config }, action, args = []) {
  const result = await exec(binary, [action, "--config", config, "--json", ...args], { timeout: 120_000 });
  let body;
  try { body = JSON.parse(result.stdout); } catch { /* fall back to process diagnostics */ }
  if (result.code !== 0 || body?.ok !== true || body.action !== action) {
    throw new Error(body?.error?.message || result.stderr.trim() || "Unexpected response from hterm.");
  }
  return body;
}

export default class Finder extends View {
  init(_props, cx) {
    this.rows = [];
    this.projects = [];
    this.selected = 0;
    this.loading = true;
    this.opening = false;
    this.error = "";
    this.handle = cx.focus_handle();
    this.scroll = ScrollHandle.new();
    this.input = InputState.new({ placeholder: "Filter by name, alias, keyword, or path…" });
    this.input.on("change", (_event, cx) => {
      this.filter();
      this.scroll.scroll_to_item(0);
      cx.notify();
    });
    this.input.on("submit", (_event, cx) => this.launch(this.rows[this.selected], cx));
    if (checking()) return;
    this.input.focus();
    cx.timer.after(100, () => this.input.focus());
    cx.spawn(async (cx) => {
      try {
        const raw = await readTextFile(`${appHome()}/mods/hterm-finder/hterm.json`);
        if (!raw) throw new Error("Run hterm finder install-desktop to configure the picker.");
        this.config = JSON.parse(raw);
        const result = await call(this.config, "list");
        this.projects = result.projects;
        this.filter();
      } catch (error) { this.error = error.message ?? String(error); }
      this.loading = false;
      cx.notify();
    });
  }

  filter() {
    this.selected = 0;
    this.rows = findProjects(this.projects, this.input.value());
  }

  dismiss() {
    const id = props()?.overlay;
    if (id) closeOverlay(id);
  }

  launch(project, cx) {
    if (!project || this.loading || this.opening) return;
    this.opening = true;
    this.error = "";
    cx.notify();
    cx.spawn(async (cx) => {
      try {
        await call(this.config, "open", ["--backend", "desktop", "--", project.name]);
      } catch (error) {
        this.error = error.message ?? String(error);
        this.opening = false;
        cx.notify();
        return;
      }
      this.dismiss();
    });
  }

  render() {
    const t = theme();
    return v_flex().id("hterm-finder").track_focus(this.handle).size_full().p(14).gap(8).bg(t.popover)
      .on_key_down((event, cx) => {
        if (event.key === "escape") this.dismiss();
        else if ((event.key === "up" || event.key === "down") && this.rows.length) {
          const step = event.key === "up" ? -1 : 1;
          this.selected = (this.selected + step + this.rows.length) % this.rows.length;
          this.scroll.scroll_to_item(this.selected);
          cx.notify();
        } else return;
        cx.stop_propagation();
      })
      .child(div().font_semibold().text_color(t.foreground).child("Find hterm Project"))
      .child(h_flex().h(36).flex_none().px(8).rounded(6).bg(t.input)
        .child(Input.new(this.input).size_full().text_color(t.foreground)))
      .when(Boolean(this.error), (el) => el.child(div().text_color(t.blocked).child(this.error)))
      .when(this.opening, (el) => el.child(div().text_color(t.muted).child("Opening project…")))
      .when(!this.error && !this.rows.length, (el) => el.child(div().text_color(t.muted)
        .child(this.loading ? "Loading projects…" : "No matching projects.")))
      .child(v_flex().id("project-rows").flex_1().min_h(0).overflow_y_scrollbar().track_scroll(this.scroll)
        .children(this.rows.map((project, index) =>
          v_flex().id(`project-${project.name}`).flex_none().px(8).py(5).rounded(5).cursor_pointer()
            .when(index === this.selected, (el) => el.bg(t.selected))
            .hover((el) => el.bg(t.hover))
            .on_click((_event, cx) => this.launch(project, cx))
            .child(div().truncate().text_color(t.foreground).child(project.name))
            .child(div().truncate().text_size(11).text_color(t.muted).child(
              [project.label !== project.name ? project.label : null, project.description, project.cwd].filter(Boolean).join(" · "),
            )),
        )));
  }
}
