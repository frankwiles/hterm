import assert from "node:assert/strict";
import { test } from "node:test";
import { findProjects } from "../src/hterm/desktop_finder/search.js";

const projects = [
  { name: "api-tools", label: "API Tools", aliases: ["tools"], keywords: ["billing"], description: "Developer helpers", cwd: "/code/helpers" },
  { name: "api", label: "Backend", aliases: ["server"], keywords: ["billing"], description: null, cwd: "/code/checkout" },
];
const names = (query) => findProjects(projects, query).map(({ name }) => name);

test("ranks exact names ahead of prefixes; keeps input order for a blank query", () => {
  assert.deepEqual(names(" API "), ["api", "api-tools"]);
  assert.deepEqual(names("  "), ["api-tools", "api"]);
});

test("matches fuzzy terms across searchable fields", () => {
  assert.deepEqual(names("srvr blng chckout"), ["api"]);
  assert.deepEqual(names("devlp hlprs"), ["api-tools"]);
  assert.deepEqual(names("bcknd"), ["api"]);
  assert.deepEqual(names("api nonexistent"), []);
});
