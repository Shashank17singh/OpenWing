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

function appCallback(matches, context) {
  const file = path.resolve(__dirname, "../src/App.tsx");
  const source = ts.createSourceFile(file, fs.readFileSync(file, "utf8"), ts.ScriptTarget.ES2022);
  let callback;
  function visit(node) {
    if (ts.isArrowFunction(node) && matches(node.getText(source))) callback = node.getText(source);
    ts.forEachChild(node, visit);
  }
  visit(source);
  assert.ok(callback);
  return vm.runInNewContext(ts.transpileModule("(" + callback + ")", {
    compilerOptions: { target: ts.ScriptTarget.ES2022 },
  }).outputText, context);
}

test("finishing an empty answer removes only its pending card", () => {
  let answers = [{ id: "other", text: "keep" }, { id: "empty", text: "", streaming: true }];
  const receive = appCallback(text => text.includes('case "answer_done"'), {
    setAnswers(update) { answers = update(answers); },
  });
  receive({ data: JSON.stringify({ type: "answer_done", id: "empty" }) });
  assert.deepEqual(answers, [{ id: "other", text: "keep" }]);
});

test("auto-answer toggle reports rejected changes", async () => {
  let message;
  const toggle = appCallback(text => text.includes("auto_answer: !config.auto_answer"), {
    config: { auto_answer: true }, Error,
    async syncConfigToBackend() { throw new Error("Failed to save config (500)"); },
    setError(value) { message = value; },
  });
  await toggle();
  assert.match(message, /Failed to save config/);
});
