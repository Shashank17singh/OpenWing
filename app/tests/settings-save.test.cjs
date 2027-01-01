const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");
const ts = require("typescript");

function loadSaveHandler(context) {
  const file = path.resolve(__dirname, "../src/App.tsx");
  const source = ts.createSourceFile(file, fs.readFileSync(file, "utf8"), ts.ScriptTarget.ES2022);
  let callback;
  function visit(node) {
    if (ts.isVariableDeclaration(node) && node.name.getText(source) === "syncConfigToBackend") {
      callback = node.initializer.arguments[0].getText(source);
    }
    ts.forEachChild(node, visit);
  }
  visit(source);
  assert.ok(callback, "Settings save handler must exist");
  const js = ts.transpileModule(`(${callback})`, {
    compilerOptions: { target: ts.ScriptTarget.ES2022 },
  }).outputText;
  return vm.runInNewContext(js, context);
}

test("rejected settings leave local state and storage unchanged", async () => {
  const writes = [];
  const settings = [];
  const save = loadSaveHandler({
    STORAGE_KEY: "settings",
    API_BASE: "mock-backend",
    localStorage: { setItem: (...args) => writes.push(args) },
    setConfig: (config) => settings.push(config),
    setError() {},
    authHeaders: (headers) => headers,
    fetch: async () => ({ ok: false, status: 500 }),
  });
  await assert.rejects(save({ whisper_model: "tiny.en" }), /Failed to save config/);
  assert.deepEqual(writes, []);
  assert.deepEqual(settings, []);
});

for (const modal of ["ApiKeysModal", "ContextModal"]) {
  test(modal + " reports save failure and allows retry", async () => {
    const file = path.resolve(__dirname, "../src/components", modal + ".tsx");
    const source = ts.createSourceFile(file, fs.readFileSync(file, "utf8"), ts.ScriptTarget.ES2022);
    let handler;
    function visit(node) {
      if (ts.isVariableDeclaration(node) && node.name.getText(source) === "handleSubmit") {
        handler = node.initializer.getText(source);
      }
      ts.forEachChild(node, visit);
    }
    visit(source);
    let message, saving, closed = false;
    const context = {
      draft: {}, config: {}, resumeText: "", jobDescription: "", customInstructions: "",
      setSaving(value) { saving = value; },
      setSaveError(value) { message = value; },
      onClose() { closed = true; },
      async onSave() { throw new Error("Save failed"); },
      Error,
    };
    const submit = vm.runInNewContext(ts.transpileModule("(" + handler + ")", {
      compilerOptions: { target: ts.ScriptTarget.ES2022 },
    }).outputText, context);
    const event = { preventDefault() {} };
    await submit(event);
    assert.equal(message, "Save failed");
    assert.equal(saving, false);
    assert.equal(closed, false);
    context.onSave = async () => {};
    await submit(event);
    assert.equal(message, "");
    assert.equal(closed, true);
  });
}
