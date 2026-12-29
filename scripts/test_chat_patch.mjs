// Run with node --test scripts/test_chat_patch.mjs. No server or model required.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

const html = readFileSync(new URL("./chat-harness.html", import.meta.url), "utf8");
const script = new vm.Script(html.split("<script>")[1].split("</script>")[0]);
const patch = [
  "--- a/one.txt", "+++ b/one.txt", "@@ -1 +1 @@", "-old", "+new",
  "--- a/two.txt", "+++ /dev/null", "@@ -1 +0,0 @@", "-removed", "",
].join("\n");

function harness() {
  const element = { addEventListener() {}, closest() {} };
  const notice = {};
  const handlers = {};
  const body = { replaceChildren(node) { this.child = node; } };
  const api = vm.createContext({
    document: { body, getElementById: id => id === "chatLaunch" ? { content: notice } : element },
    window: { location: { protocol: "file:" }, addEventListener: (key, fn) => { handlers[key] = fn; } },
    fetch() { assert.fail("Opening the file directly must not start network requests"); },
  });
  script.runInContext(api);
  const { state, els } = vm.runInContext("({ state, els })", api);
  state.workspace = { path: "/test", supports_patch: true };
  state.openFilePath = "one.txt";
  els.fileEditor = { value: "old", defaultValue: "old" };
  els.fileCloseBtn = { click() { state.openFilePath = null; } };
  const requests = [], opened = [], notices = [];
  const response = { revision: "verified", summary: "Changed 2 files.", paths: ["one.txt", "two.txt"],
                     deleted: ["two.txt"], diff: patch };
  Object.assign(api, {
    async apiJson(url, options) {
      const payload = JSON.parse(options.body);
      requests.push({ url, ...payload });
      if (payload.preview && api.stopDuringPreview) state.stopped = true;
      if (!payload.preview && api.stale) throw new Error("Stale preview");
      return response;
    },
    updateAssistantCard() {},
    scrollIfNearBottom() {},
    loadFileList() {},
    openFileInDrawer(path) { opened.push(path); },
    showToast(message) { notices.push(message); },
  });
  // The client must discard any model-supplied revision and preview flags.
  const tool = { id: "call-1", name: "apply_patch", args: { patch, preview: false, revision: "forged" } };
  const send = () => api.executeToolCall(tool);
  async function decide(decision) {
    const done = send();
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(tool.status, "waiting");
    assert.equal(tool.diffPreview, patch);
    assert.equal(requests.length, 1);
    api.resolveApproval(tool.id, decision);
    return done;
  }
  return { api, body, notice, handlers, state, els, requests, opened, notices, response, tool, send, decide };
}

test("opening chat as a file shows launch instructions and disables discovery", () => {
  const { body, notice, handlers } = harness();
  assert.equal(body.child, notice);
  assert.equal(handlers.focus, undefined);
  assert.match(html, /<code>mise run chat<\/code>/);
  assert.match(html, /href="http:\/\/127\.0\.0\.1:8088\/"/);
});

test("only writable, patch-capable workspaces advertise and accept apply_patch", async () => {
  const { api, state, requests, send } = harness();
  const model = { endpoint: { kind: "openai", url: "http://127.0.0.1:8000" } };
  for (const [mode, supported] of [["read", true], ["off", true], ["read+write", undefined], ["read+write", true]]) {
    state.cfg.filesMode = mode;
    state.workspace.supports_patch = supported;
    const tools = (api.toolDefinitions() || []).map(t => t.function.name);
    const enabled = mode === "read+write" && supported === true;
    assert.equal(tools.includes("apply_patch"), enabled);
    assert.equal(api.buildApiMessages(model, true)[0].content.includes("apply_patch"), enabled);
    assert.equal(tools.includes("search_files"), mode !== "off");
    if (!enabled) assert.match(await send(), /^Error/);
  }
  assert.equal(requests.length, 0);
});

test("one approval covers the combined preview and the server's revision", async () => {
  const { api, tool, requests, opened, decide } = harness();
  assert.equal(await decide("allow"), "Changed 2 files.");
  assert.equal(tool.status, "done");
  assert.equal(api.formatToolTitle(tool), "apply_patch 2 files");
  assert.deepEqual(opened, ["one.txt"]);
  assert.deepEqual(requests, [
    { url: "/api/files/patch", patch, preview: true },
    { url: "/api/files/patch", patch, preview: false, revision: "verified" },
  ]);
});

test("decline, cancellation or an incomplete preview never sends a write", async () => {
  const denied = harness();
  assert.match(await denied.decide("deny"), /declined/);
  const stopped = harness();
  stopped.api.stopDuringPreview = true;
  assert.match(await stopped.send(), /Cancelled/);
  const incomplete = harness();
  incomplete.response.revision = "";
  assert.match(await incomplete.send(), /Incomplete/);
  for (const h of [denied, stopped, incomplete]) {
    assert.deepEqual(h.requests, [{ url: "/api/files/patch", patch, preview: true }]);
    assert.equal(h.state.approvals.size, 0);
  }
});

test("a stale preview fails without retrying or refreshing files", async () => {
  const { api, tool, requests, opened, decide } = harness();
  api.stale = true;
  assert.match(await decide("allow"), /Stale preview/);
  assert.equal(tool.status, "failed");
  assert.equal(requests.length, 2);
  assert.equal(opened.length, 0);
});

test("always allow closes deleted files and subsequent patches preserve unsaved edits", async () => {
  const { state, els, requests, opened, notices, decide, send } = harness();
  state.openFilePath = "two.txt";
  await decide("always");
  assert.equal(state.openFilePath, null);
  assert.equal(state.cfg.confirmWrites, false);
  state.openFilePath = "one.txt";
  els.fileEditor.value = "unsaved";
  requests.length = 0;
  await send();
  assert.deepEqual(requests, [{ url: "/api/files/patch", patch, preview: false }]);
  assert.equal(opened.length, 0);
  assert.match(notices[0], /unsaved/);
});

test("single edits still use the existing preview and edit endpoints", async () => {
  const { tool, requests, decide } = harness();
  tool.name = "edit_file";
  tool.args = { path: "one.txt", old_text: "old", new_text: "new" };
  await decide("allow");
  assert.deepEqual(requests.map(r => r.url), ["/api/files/diff", "/api/files/edit"]);
});

test("setAutoAllow approves pending writes, skips future prompts, and can be turned off", async () => {
  const { api, state, els, tool, requests, send } = harness();
  api.renderEmptyState = () => {};
  els.autoAllowSelect = { value: "confirm" };
  const pending = send();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(tool.status, "waiting");
  assert.equal(state.approvals.size, 1);

  api.setAutoAllow(true);
  assert.equal(state.cfg.confirmWrites, false);
  assert.equal(els.autoAllowSelect.value, "auto");
  assert.equal(await pending, "Changed 2 files.");
  assert.equal(tool.status, "done");
  assert.equal(state.approvals.size, 0);

  requests.length = 0;
  const editTool = { id: "call-2", name: "edit_file", args: { path: "one.txt", old_text: "old", new_text: "new" } };
  assert.equal(await api.executeToolCall(editTool), "Changed 2 files.");
  assert.deepEqual(requests, [{ url: "/api/files/edit", path: "one.txt", old_text: "old", new_text: "new" }]);

  api.setAutoAllow(false);
  assert.equal(state.cfg.confirmWrites, true);
  assert.equal(els.autoAllowSelect.value, "confirm");
  requests.length = 0;
  const next = send();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(tool.status, "waiting");
  assert.deepEqual(requests, [{ url: "/api/files/patch", patch, preview: true }]);
  api.resolveApproval(tool.id, "deny");
  assert.match(await next, /declined/);
});

test("window.__LAB_AUTO_ALLOW__ boots with confirmWrites disabled", () => {
  const element = { addEventListener() {}, closest() {} };
  const api = vm.createContext({
    document: { body: { replaceChildren() {} }, getElementById: () => element },
    window: { __LAB_AUTO_ALLOW__: true, location: { protocol: "file:" }, addEventListener() {} },
    fetch() { assert.fail("Opening the file directly must not start network requests"); },
  });
  script.runInContext(api);
  const { state } = vm.runInContext("({ state })", api);
  assert.equal(state.cfg.confirmWrites, false);
});

test("chat harness never enforces a max_tokens cap and strips stale localStorage maxTokens", () => {
  assert.doesNotMatch(html, /cfgMaxTokens/);
  assert.doesNotMatch(html, /body\.max_tokens/);
  assert.match(html, /options\.num_predict = -1;/);
  const element = { addEventListener() {}, closest() {} };
  const api = vm.createContext({
    document: { body: { replaceChildren() {} }, getElementById: () => element },
    window: { location: { protocol: "file:" }, addEventListener() {} },
    localStorage: { getItem: () => JSON.stringify({ maxTokens: "8192", temperature: "0.7" }) },
    fetch() { assert.fail("Opening the file directly must not start network requests"); },
  });
  script.runInContext(api);
  const { state } = vm.runInContext("({ state })", api);
  assert.equal("maxTokens" in state.cfg, false);
  assert.equal(state.cfg.temperature, "0.7");
});
