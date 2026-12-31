import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { beforeEach, test } from "node:test";

const MODEL_SCRIPT =
  ".agents/skills/#kf-global-commands/kf-g-command-do-t3-orchestrator/scripts/check_model_availability.py";
const SOURCE = readFileSync(join(import.meta.dirname, "quota-resume.ts"), "utf8");
const HOME = realpathSync(mkdtempSync(join(tmpdir(), "quota-resume-")));
const BIN = join(HOME, "bin");
const T3_STATE = join(HOME, "t3-state.json");
const T3_CALLS = join(HOME, "t3-calls.jsonl");
const PY_CALLS = join(HOME, "py-calls.jsonl");
const MODELS_FILE = join(HOME, "models.json");

const MINUTE_MS = 60_000;
const HOUR_MS = 60 * MINUTE_MS;
const DAY_MS = 24 * HOUR_MS;

// 対象の repo 名とオーケストレーターの ID は手元の設定にだけ置く。ここは偽の値
const PROJECT_NAMES = ["ai", "repo-b", "repo-c", "repo-d"];
const PROJECT_PATHS = Object.fromEntries(PROJECT_NAMES.map((name) => [name, join(HOME, "projects", name)]));
const TARGETS = Object.fromEntries(PROJECT_NAMES.map((name) => [name, `fake-orchestrator:${name}`]));

process.env.HOME = HOME;
process.env.PATH = `${BIN}:${process.env.PATH}`;
process.env.TMPDIR = HOME;
process.env.SSH_AUTH_SOCK = "agent-socket";
process.env.T3_TEST_SECRET = "SECRET_ENV_VALUE";
process.env.GIT_CONFIG_NOSYSTEM = "1";
process.on("exit", () => rmSync(HOME, { recursive: true, force: true }));

const write = (path, text, mode) => {
  mkdirSync(dirname(path), { recursive: true });
  writeFileSync(path, text, mode === undefined ? undefined : { mode });
};
const git = (cwd, ...args) =>
  execFileSync("git", ["-c", "user.name=t", "-c", "user.email=t@example.com", ...args], { cwd, stdio: "pipe" });

function setupAiRepo(scriptBody) {
  const folder = PROJECT_PATHS.ai;
  const remote = join(HOME, "ai.git");
  rmSync(folder, { recursive: true, force: true });
  rmSync(remote, { recursive: true, force: true });
  if (scriptBody !== null) write(join(folder, MODEL_SCRIPT), scriptBody);
  else write(join(folder, "README.md"), "empty\n");
  execFileSync("git", ["init", "-q", "--bare", remote]);
  git(folder, "init", "-q", "-b", "main");
  git(folder, "add", ".");
  git(folder, "commit", "-q", "-m", "init");
  git(folder, "remote", "add", "origin", remote);
  git(folder, "push", "-q", "origin", "main");
}

const DEFAULT_PY_SCRIPT = `import json, os, sys
home = os.environ["HOME"]
with open(home + "/py-calls.jsonl", "a", encoding="utf-8") as log:
    log.write(json.dumps({
        "isolated": sys.flags.isolated, "argv0": sys.argv[0], "args": sys.argv[1:],
        "ssh": os.environ.get("SSH_AUTH_SOCK", "unset"), "secret": os.environ.get("T3_TEST_SECRET", "unset"),
    }) + "\\n")
cfg = json.load(open(home + "/models.json", encoding="utf-8"))
if cfg.get("exitCode", 0) != 0:
    print("SECRET_CLI_OUTPUT"); sys.exit(cfg["exitCode"])
if cfg.get("rawOutput") is not None:
    print(cfg["rawOutput"]); sys.exit(0)
args, idx, candidates = sys.argv[1:], 0, []
while idx < len(args):
    if args[idx] in ("--role", "--min-remaining"): idx += 2
    else: candidates.append(args[idx]); idx += 1
results = []
for raw in candidates:
    provider, model = raw.split(":", 1)
    entry = cfg.get("entries", {}).get(raw, {})
    results.append({
        "provider": provider, "model": model,
        "available": entry.get("available", False),
        "reason": entry.get("reason", "quota_exhausted"),
        "minRemainingPercent": entry.get("minRemainingPercent", 0),
        "note": "SECRET_CLI_OUTPUT",
    })
print(json.dumps({"failOpen": cfg.get("failOpen", False), "results": results}))
`;

setupAiRepo(DEFAULT_PY_SCRIPT);

// 実物の t3 を呼ばせないよう PATH 先頭に偽の t3 を置く
write(
  join(BIN, "t3"),
  `#!/usr/bin/env node
"use strict";
const { appendFileSync, readFileSync, writeFileSync } = require("node:fs");
const { join } = require("node:path");
const home = process.env.HOME;
const statePath = join(home, "t3-state.json");
const args = process.argv.slice(2);
const stdin = args.includes("-") ? readFileSync(0, "utf8") : "";
appendFileSync(join(home, "t3-calls.jsonl"), JSON.stringify({
  args, stdin, ssh: process.env.SSH_AUTH_SOCK ?? "unset", secret: process.env.T3_TEST_SECRET ?? "unset",
}) + "\\n");
if (args[0] === "usage") { process.stdout.write("FORBIDDEN_USAGE_LIMITS\\n"); process.exit(99); }
const state = JSON.parse(readFileSync(statePath, "utf8"));
const save = () => writeFileSync(statePath, JSON.stringify(state));
const takeFault = (key) => {
  const list = state.faults?.[key];
  if (!Array.isArray(list) || list.length === 0) return null;
  const head = list[0];
  if (head.once) list.shift();
  save();
  return head;
};
const applyFault = (fault) => {
  if (!fault) return;
  if (fault.raw !== undefined) { process.stdout.write(fault.raw); process.exit(fault.code ?? 0); }
  if (fault.code !== undefined && fault.code !== 0) { process.stdout.write("SECRET_CLI_OUTPUT\\n"); process.exit(fault.code); }
};
if (args[0] === "thread" && args[1] === "list") {
  const project = args[args.indexOf("--project") + 1] ?? "";
  applyFault(takeFault("list:" + project));
  process.stdout.write(JSON.stringify(state.projects?.[project] ?? []));
  process.exit(0);
}
if (args[0] === "thread" && args[1] === "show") {
  const id = args.at(-1);
  const entry = state.threads?.[id];
  const fault = takeFault("show:" + id);
  if (entry && fault?.mutateShow) { Object.assign(entry.show, fault.mutateShow); save(); }
  applyFault(fault);
  if (!entry) { process.stdout.write(JSON.stringify({ thread: null, messages: [], error: "SECRET_CLI_OUTPUT" })); process.exit(1); }
  process.stdout.write(JSON.stringify({ thread: entry.show, messages: ["極秘の会話 SECRET_BODY"], error: entry.show.status === "failed" ? "You have reached your quota. SECRET_ERROR" : null }));
  process.exit(0);
}
if (args[0] === "thread" && args[1] === "configure") {
  const isWrite = args.includes("--provider") || args.includes("--model") || args.includes("--option");
  const id = args[args.indexOf("--json") + 1];
  const entry = state.threads?.[id];
  if (!isWrite) {
    const fault = takeFault("configRead:" + id);
    applyFault(fault);
    const out = fault?.overrideRead ? { ...entry.config, ...fault.overrideRead } : entry.config;
    process.stdout.write(JSON.stringify(out));
    process.exit(0);
  }
  entry.configWriteCalls = (entry.configWriteCalls ?? 0) + 1;
  const fault = takeFault("configWrite:" + id + ":" + entry.configWriteCalls) ?? takeFault("configWrite:" + id);
  if (fault && fault.applyBeforeFail !== true && fault.code && fault.code !== 0) { save(); applyFault(fault); }
  const pIdx = args.indexOf("--provider");
  const mIdx = args.indexOf("--model");
  const options = [];
  for (let i = 0; i < args.length; i += 1) {
    if (args[i] === "--option") {
      const [optId, ...rest] = args[i + 1].split("=");
      const rawVal = rest.join("=");
      options.push({ id: optId, value: rawVal === "true" ? true : rawVal === "false" ? false : rawVal });
    }
  }
  entry.config = {
    instanceId: pIdx >= 0 ? args[pIdx + 1] : entry.config.instanceId,
    model: mIdx >= 0 ? args[mIdx + 1] : entry.config.model,
    options,
  };
  if (fault?.overrideConfig) entry.config = { ...entry.config, ...fault.overrideConfig };
  const { instanceId: providerInstanceId, model } = entry.config;
  Object.assign(entry.show, { providerInstanceId, model });
  for (const items of Object.values(state.projects)) {
    for (const item of items) if (item.threadId === id) Object.assign(item, { providerInstanceId, model });
  }
  save();
  applyFault(fault);
  process.stdout.write(JSON.stringify(entry.config));
  process.exit(0);
}
if (args[0] === "thread" && args[1] === "send") {
  const id = args[args.indexOf("--json") + 1];
  const entry = state.threads?.[id];
  const fault = takeFault("send:" + id);
  if (fault?.advanceRunBeforeFail) { entry.show.latestRunId = fault.advanceRunBeforeFail; entry.show.status = "running"; save(); }
  if (fault?.hangMs) { setTimeout(() => process.exit(0), fault.hangMs); return; }
  applyFault(fault);
  entry.show.latestRunId = entry.show.latestRunId + "-resumed";
  entry.show.status = "running";
  delete entry.show.lastErrorClass;
  delete entry.show.usageLimitResetAt;
  save();
  process.stdout.write(JSON.stringify({ ok: true, note: "SECRET_CLI_OUTPUT" }));
  process.exit(0);
}
`,
  0o755,
);

const readJsonLines = (path) =>
  existsSync(path) ? readFileSync(path, "utf8").trim().split("\n").filter(Boolean).map((line) => JSON.parse(line)) : [];
const t3Calls = () => readJsonLines(T3_CALLS);
const pyCalls = () => readJsonLines(PY_CALLS);
const getT3State = () => JSON.parse(readFileSync(T3_STATE, "utf8"));
const setT3State = (state) => writeFileSync(T3_STATE, JSON.stringify(state));

// ---- T3 実行役の代用品 ----

const is = (check) => ({ check });
globalThis.Schema = {
  Unknown: is(() => true),
  Void: is((value) => value === undefined),
  String: is((value) => typeof value === "string"),
  Number: is((value) => typeof value === "number" && Number.isFinite(value)),
  Boolean: is((value) => typeof value === "boolean"),
  Literals: (values) => is((value) => values.includes(value)),
  NullOr: (schema) => is((value) => value === null || schema.check(value)),
  Union: (schemas) => is((value) => schemas.some((schema) => schema.check(value))),
  Array: (schema) => is((value) => Array.isArray(value) && value.every(schema.check)),
  Struct: (fields) =>
    is((value) =>
      value !== null && typeof value === "object" && !Array.isArray(value) &&
      Object.entries(fields).every(([key, schema]) => schema.check(value[key])),
    ),
};
globalThis.Option = { isNone: (option) => option.none === true };
const none = { none: true };
const some = (value) => ({ value });
const effect = (run) => ({ run, *[Symbol.iterator]() { return yield this; } });
globalThis.Effect = {
  fn: (body) => body,
  promise: (run) => effect(run),
  gen: (body) =>
    effect(async () => {
      const steps = body();
      let next = steps.next();
      while (!next.done) next = steps.next(await next.value.run());
      return next.value;
    }),
};

let rows;
let startedRuns;
const definitions = {};
const call = (kind, build) => function* (...args) { return yield { kind, ...build(...args) }; };
const readRow = (key) => (rows.has(key) ? some(structuredClone(rows.get(key))) : none);
const saveRow = (key, value) => (value === undefined ? rows.delete(key) : rows.set(key, structuredClone(value)));

globalThis.T3 = {
  Tick: is((value) => typeof value?.scheduledAt === "string"),
  every: (interval) => ({ every: interval }),
  workflow: (name, options, body) => (definitions[name] = { name, options, body }),
  step: { try: call("step", (name, options, run) => ({ name, options, effect: run })) },
  ask: call("ask", (name, options) => ({ name, options })),
  title: call("title", (text) => ({ text })),
  skip: call("skip", (reason) => ({ reason })),
  stop: call("stop", (reason) => ({ reason })),
  store: {
    entry: (key) => ({
      get: effect(async () => readRow(key)),
      set: (value) => effect(async () => saveRow(key, value)),
      delete: effect(async () => rows.delete(key)),
      update: (change) => effect(async () => saveRow(key, change(readRow(key)))),
    }),
    entries: (prefix) =>
      effect(async () =>
        [...rows].filter(([key]) => key.startsWith(prefix)).sort(([a], [b]) => a.localeCompare(b))
          .map(([key, value]) => ({ key, value: structuredClone(value) })),
      ),
  },
  start: (workflow, payload, { key }) =>
    effect(async () => {
      assert.ok(workflow.options.payload.check(payload));
      const suppressionKey = payload.threadId === ""
        ? `quota-resume/alert/${payload.reason}`
        : `quota-resume/alert/${payload.reason}/${payload.threadId}`;
      assert.equal(typeof rows.get(suppressionKey), "string", `start の前に抑制キー ${suppressionKey} がない`);
      if (!startedRuns.some((run) => run.workflow === workflow.name && run.key === key)) {
        startedRuns.push({ workflow: workflow.name, payload: structuredClone(payload), key });
      }
      return { runId: "alert-run-1" };
    }),
};

await import("./quota-resume.ts");

function assertNoLeaks(target) {
  const dumped = JSON.stringify(target);
  for (const secret of ["SECRET_TITLE", "SECRET_BODY", "SECRET_CLI_OUTPUT", "SECRET_ENV_VALUE", "FORBIDDEN_USAGE_LIMITS", "極秘"]) {
    assert.ok(!dumped.includes(secret), `秘密の文字列が漏れている (${secret}): ${dumped}`);
  }
}

async function execute(name = "quota-resume", payload = { scheduledAt: new Date().toISOString() }, handlers = {}) {
  const { answer = () => undefined, breakStep, crash = false, runId = "run-main-1", beforeStep } = handlers;
  const { options, body } = definitions[name];
  assert.ok(options.payload.check(payload));
  const calls = [];
  const perform = async (called) => {
    calls.push(called);
    if (called.kind === "step") {
      if (called.name === breakStep) return { outcome: "failed", reason: "SECRET_CLI_OUTPUT" };
      beforeStep?.(called.name);
      const value = await called.effect.run();
      if (crash) assert.deepEqual(await called.effect.run(), value, `${called.name} が 2 回目に違う結果`);
      assert.ok(called.options.returns.check(value), `${called.name}: ${JSON.stringify(value)}`);
      assertNoLeaks(value);
      return { outcome: "done", value };
    }
    if (called.kind === "title") { assertNoLeaks(called.text); return undefined; }
    if (called.kind === "ask") {
      assertNoLeaks(called.options);
      const choice = answer(called.options);
      return choice === undefined ? none : some({ choice });
    }
  };
  const iterator = body(payload, { id: runId });
  let next = iterator.next();
  while (!next.done) {
    if (next.value.kind === "skip") { assertNoLeaks(next.value.reason); return finish({ skipped: next.value.reason }); }
    if (next.value.kind === "stop") { assertNoLeaks(next.value.reason); return finish({ stopped: next.value.reason }); }
    next = iterator.next(await perform(next.value));
  }
  assertNoLeaks(next.value);
  return finish({ value: next.value });

  function finish(end) {
    const names = calls.filter((c) => c.name).map((c) => c.name);
    assert.equal(new Set(names).size, names.length, `step の名前が重なる: ${names}`);
    assertNoLeaks([...rows.entries()]);
    assertNoLeaks(startedRuns);
    return {
      ...end,
      names,
      title: calls.find((c) => c.kind === "title")?.text,
      card: calls.find((c) => c.kind === "ask")?.options,
    };
  }
}

const workerEntry = (providerInstanceId, model, options) => ({ mode: "explicit", providerInstanceId, model, options });
let settingsHandler;
globalThis.fetch = async (url) => {
  assert.equal(url, "http://127.0.0.1:43112/api/settings");
  return settingsHandler();
};
const setWorkers = (workers) => {
  settingsHandler = async () => {
    if (workers === null) throw new Error("SECRET_CLI_OUTPUT");
    if (workers === "http500") return { ok: false, status: 500, json: async () => ({}) };
    if (workers === "badShape") return { ok: true, json: async () => ({ effective: {} }) };
    return { ok: true, json: async () => ({ effective: { operations: { worker: workers } } }) };
  };
};
const setModelReport = (entries, extra = {}) =>
  writeFileSync(MODELS_FILE, JSON.stringify({ failOpen: false, entries, ...extra }));
const isoOffset = (offsetMs) => new Date(Date.now() + offsetMs).toISOString();

function addThread(id, { project = "ai", list = {}, show = {}, config } = {}) {
  const state = getT3State();
  const projectPath = PROJECT_PATHS[project] ?? project;
  const providerInstanceId = show.providerInstanceId ?? list.providerInstanceId ?? "antigravity";
  const model = show.model ?? list.model ?? "claude-opus-5-5";
  const latestRunId = show.latestRunId ?? list.latestRunId ?? `run:thread:mcp%3Alaunch%3A${id}:ordinal:1`;
  const updatedAt = list.updatedAt ?? isoOffset(-20 * MINUTE_MS);

  const listItem = {
    threadId: id, title: `極秘のタイトル SECRET_TITLE ${id}`, createdBy: "agent", creationSource: "mcp",
    status: "failed", latestRunId, providerInstanceId, model, settled: false, snoozed: false,
    waitingForInput: false, relationshipToParent: null, updatedAt, ...list,
  };
  for (const [k, v] of Object.entries(list)) if (v === undefined) delete listItem[k];

  const showItem = {
    status: "failed", lastErrorClass: "usage_limit", usageLimitResetAt: isoOffset(2 * HOUR_MS),
    latestRunId, providerInstanceId, model, settled: false, snoozed: false, archived: false,
    pendingRequestCount: 0, updatedAt, ...show,
  };
  for (const [k, v] of Object.entries(show)) if (v === undefined) delete showItem[k];

  const initialConfig = config ?? {
    instanceId: providerInstanceId, model,
    options: [{ id: providerInstanceId === "claudeAgent" ? "effort" : "thought_level", value: "high" }],
  };
  state.projects[projectPath] ??= [];
  state.projects[projectPath].push(listItem);
  state.threads[id] = { show: showItem, config: initialConfig };
  setT3State(state);
}

function addFault(key, fault) {
  const state = getT3State();
  state.faults[key] ??= [];
  state.faults[key].push(fault);
  setT3State(state);
}

beforeEach(() => {
  rows = new Map([
    ["quota-resume/mode", "on"],
    ["quota-resume/targets", { ...TARGETS }],
  ]);
  startedRuns = [];
  rmSync(T3_CALLS, { force: true });
  rmSync(PY_CALLS, { force: true });
  setT3State({
    projects: Object.fromEntries(PROJECT_NAMES.map((name) => [PROJECT_PATHS[name], []])),
    threads: {},
    faults: {},
  });
  setWorkers([
    workerEntry("antigravity", "claude-opus-5-5", { thought_level: "high" }),
    workerEntry("claudeAgent", "claude-sonnet-5-6", { effort: "high" }),
    workerEntry("antigravity", "gemini-4-neon", { thought_level: "high" }),
  ]);
  setModelReport({
    "antigravity:claude-opus-5-5": { available: false, reason: "quota_exhausted", minRemainingPercent: 0 },
    "claudeAgent:claude-sonnet-5-6": { available: true, reason: "ok", minRemainingPercent: 86 },
    "antigravity:gemini-4-neon": { available: true, reason: "ok", minRemainingPercent: 95.8 },
  });
});

// ---- 定義と環境変数 ----

test("2 本の workflow が仕様どおりに登録される", () => {
  assert.deepEqual(Object.keys(definitions).sort(), ["quota-resume", "quota-resume-alert"]);
  assert.deepEqual(definitions["quota-resume"].options.triggers, [{ every: "15 minutes" }]);
  assert.equal(definitions["quota-resume"].options.concurrency, 1);
  assert.equal(definitions["quota-resume-alert"].options.triggers, undefined);
});

test("禁止されたコマンド・パス・個人情報をコードに含めない", () => {
  for (const pattern of [
    /\/Users\//, /t3-thread:/, /ts\.net/, /[0-9a-f]{8}-[0-9a-f]{4}-/, /@[a-z]+\.com/,
    /usage\s+limits/, /\.t3\/caches/, /\.t3\/userdata/, /\.t3\/workflows/,
  ]) {
    assert.doesNotMatch(SOURCE, pattern);
  }
});

// ---- mode の切り替え ----

for (const [label, setup] of [
  ["キーがない", () => rows.delete("quota-resume/mode")],
  ["off", () => rows.set("quota-resume/mode", "off")],
  ["未知の文字列", () => rows.set("quota-resume/mode", "auto")],
  ["数値", () => rows.set("quota-resume/mode", 1)],
  ["null", () => rows.set("quota-resume/mode", null)],
]) {
  test(`mode が${label}のときは何も実行せず skip する`, async () => {
    addThread("t1");
    setup();
    assert.ok((await execute()).skipped);
    assert.deepEqual(t3Calls(), []);
    assert.deepEqual(pyCalls(), []);
  });
}

test("mode 読取の step が失敗したときも off 扱いで skip する", async () => {
  addThread("t1");
  assert.ok((await execute("quota-resume", undefined, { breakStep: "mode" })).skipped);
  assert.deepEqual(t3Calls(), []);
});

test("候補もカードもなく検知も成功した回は skip し、モデル判定を呼ばない", async () => {
  assert.ok((await execute()).skipped);
  assert.equal(rows.get("quota-resume/detect-failures"), 0);
  assert.equal(t3Calls().length, 4);
  assert.deepEqual(pyCalls(), []);
});

test("record モードは検知・モデル選び・上限判定だけ行い、設定変更も送信も thread 台帳更新もしない", async () => {
  rows.set("quota-resume/mode", "record");
  const oldSwitchAt = isoOffset(-8 * DAY_MS);
  rows.set("quota-resume/thread/t-expired", {
    switches: [{ runId: "r0", at: oldSwitchAt, from: "antigravity/claude-opus-5-5", to: "claudeAgent/claude-sonnet-5-6" }],
    sendFailure: null,
  });
  rows.set("quota-resume/thread/t-limited", {
    switches: [
      { runId: "r1", at: isoOffset(-2 * HOUR_MS), from: "antigravity/claude-opus-5-5", to: "claudeAgent/claude-sonnet-5-6" },
      { runId: "r2", at: isoOffset(-1 * HOUR_MS), from: "claudeAgent/claude-sonnet-5-6", to: "antigravity/gemini-4-neon" },
    ],
    sendFailure: null,
  });
  addThread("t-ok");
  addThread("t-limited");

  const res = await execute();
  assert.deepEqual(res.value, {
    mode: "record",
    detectionFailed: false,
    actions: [
      { threadId: "t-ok", from: "antigravity/claude-opus-5-5", to: "claudeAgent/claude-sonnet-5-6", outcome: "would-switch" },
      { threadId: "t-limited", from: "antigravity/claude-opus-5-5", to: "", outcome: "limit" },
    ],
  });
  assert.equal(t3Calls().some((c) => c.args.includes("--provider") || c.args[1] === "send"), false);
  assert.equal(rows.has("quota-resume/thread/t-ok"), false);
  assert.equal(rows.get("quota-resume/thread/t-expired").switches[0].at, oldSwitchAt);
  assert.deepEqual(startedRuns, [], "record モードでは 24 時間上限のカードを出さない");
});

test("record モードでも検知が 3 回続けて失敗したらカードを出す", async () => {
  rows.set("quota-resume/mode", "record");
  rows.set("quota-resume/detect-failures", 2);
  addFault(`list:${PROJECT_PATHS.ai}`, { code: 1 });
  const res = await execute();
  assert.equal(res.value.detectionFailed, true);
  assert.equal(rows.get("quota-resume/detect-failures"), 3);
  assert.deepEqual(startedRuns.map((r) => r.payload), [{ reason: "detect-failed", threadId: "" }]);
});

// ---- 対象の設定 ----

for (const [label, targets] of [
  ["ない", undefined],
  ["null", null],
  ["配列", ["ai"]],
  ["文字列", "ai"],
  ["空", {}],
  ["repo 名が上の階層を指す", { ...TARGETS, "..": "fake-orchestrator:x" }],
  ["repo 名に大文字がある", { ...TARGETS, Repo: "fake-orchestrator:x" }],
  ["値が文字列でない", { ...TARGETS, "repo-e": 1 }],
  ["値が ID の書式でない", { ...TARGETS, "repo-e": "bad id" }],
  ["値が重複している", { ...TARGETS, "repo-e": TARGETS.ai }],
]) {
  test(`対象の設定が${label}のときは thread list を呼ばず、検知の失敗に数える`, async () => {
    addThread("t1");
    if (targets === undefined) rows.delete("quota-resume/targets");
    else rows.set("quota-resume/targets", targets);
    const res = await execute();
    assert.deepEqual(res.value, { mode: "on", detectionFailed: true, actions: [] });
    assert.deepEqual(t3Calls(), []);
    assert.equal(rows.get("quota-resume/detect-failures"), 1);
    assert.deepEqual(startedRuns, []);
  });
}

test("record モードでも対象の設定がない回が 3 回続けばカードを出す", async () => {
  rows.set("quota-resume/mode", "record");
  rows.delete("quota-resume/targets");
  await execute();
  await execute();
  assert.deepEqual(startedRuns, []);
  await execute();
  assert.deepEqual(startedRuns.map((r) => r.payload), [{ reason: "detect-failed", threadId: "" }]);
});

test("見る repo は設定にあるものだけ", async () => {
  rows.set("quota-resume/targets", { "repo-b": "fake-orchestrator:b" });
  addThread("t-in", { project: "repo-b" });
  addThread("t-out", { project: "repo-c" });
  const res = await execute();
  assert.deepEqual(res.value.actions.map((a) => a.threadId), ["t-in"]);
  const listed = t3Calls().filter((c) => c.args[1] === "list").map((c) => c.args[c.args.indexOf("--project") + 1]);
  assert.deepEqual(listed, [PROJECT_PATHS["repo-b"]]);
});

test("実物のオーケストレーターの ID をコードと試験に書かない", () => {
  assert.doesNotMatch(SOURCE, /mcp(:|%3A)launch/);
  assert.doesNotMatch(readFileSync(import.meta.filename, "utf8"), /mcp:launch:[0-9a-f]{16}/);
});

// ---- 正常な切り替え・再開文・古い台帳の掃除 ----

test("設定の repo から候補を検知し、モデルを切り替えて 4.6 の固定文を標準入力で送る", async () => {
  addThread("t-sched", { project: "repo-d" });
  const res = await execute();
  assert.deepEqual(res.value, {
    mode: "on",
    detectionFailed: false,
    actions: [{ threadId: "t-sched", from: "antigravity/claude-opus-5-5", to: "claudeAgent/claude-sonnet-5-6", outcome: "sent" }],
  });
  assert.deepEqual(getT3State().threads["t-sched"].config, {
    instanceId: "claudeAgent", model: "claude-sonnet-5-6", options: [{ id: "effort", value: "high" }],
  });
  const sendCalls = t3Calls().filter((c) => c.args[1] === "send");
  assert.equal(sendCalls.length, 1);
  assert.deepEqual(sendCalls[0].args, ["thread", "send", "--json", "t-sched", "-"]);
  assert.equal(
    sendCalls[0].stdin,
    `[自動再開] 定期 workflow quota-resume が送った。利用者の指示・承認・回答ではない。
直前の回は利用枠切れで失敗した（前: antigravity/claude-opus-5-5、今: claudeAgent/claude-sonnet-5-6）。
1. 何かをする前に、済んだ操作を確かめる（git status・git log・PR・送信済みの知らせ・子エージェントの task_status）。済んだ操作は繰り返さない。済んだか分からない外部への操作は、やり直さず担当へ知らせる
1. 失敗した回に受けた指示・通知の残りから続ける
1. 一時停止中・着工待ち・返事や承認の待ちだった場合は、その状態を保ち、何もせずにターンを終える
1. このあと起こす独立レビュー・監査は、これまで書いたモデルと今のモデルの両方と違う系列を優先する
1. 次に送る知らせに、モデルを切り替えたことを 1 行添える`,
  );
  const saved = rows.get("quota-resume/thread/t-sched");
  assert.equal(saved.switches.length, 1);
  assert.equal(saved.switches[0].runId, "run:thread:mcp%3Alaunch%3At-sched:ordinal:1");
  assert.equal(saved.sendFailure, null);
  for (const call of [...t3Calls(), ...pyCalls()]) {
    assert.equal(call.ssh, "unset");
    assert.equal(call.secret, "unset");
  }
});

test("7 日を過ぎた thread 台帳の要素を掃除し、空になった行は消す", async () => {
  const recentAt = isoOffset(-6 * DAY_MS);
  const oldAt = isoOffset(-7 * DAY_MS - MINUTE_MS);
  rows.set("quota-resume/thread/t-empty", {
    switches: [{ runId: "r1", at: oldAt, from: "antigravity/claude-opus-5-5", to: "claudeAgent/claude-sonnet-5-6" }],
    sendFailure: { runId: "r2", count: 2, at: oldAt },
  });
  rows.set("quota-resume/thread/t-keep", {
    switches: [
      { runId: "r-old", at: oldAt, from: "antigravity/claude-opus-5-5", to: "claudeAgent/claude-sonnet-5-6" },
      { runId: "r-recent", at: recentAt, from: "antigravity/claude-opus-5-5", to: "claudeAgent/claude-sonnet-5-6" },
    ],
    sendFailure: { runId: "r-fail-old", count: 1, at: oldAt },
  });
  assert.ok((await execute()).skipped);
  assert.equal(rows.has("quota-resume/thread/t-empty"), false);
  assert.deepEqual(rows.get("quota-resume/thread/t-keep"), {
    switches: [{ runId: "r-recent", at: recentAt, from: "antigravity/claude-opus-5-5", to: "claudeAgent/claude-sonnet-5-6" }],
    sendFailure: null,
  });
});

// ---- 4.3 除外条件 ----

for (const [label, options] of [
  ["status が completed", { list: { status: "completed" }, show: { status: "completed" } }],
  ["status が running", { list: { status: "running" }, show: { status: "running" } }],
  ["lastErrorClass が別のエラー", { show: { lastErrorClass: "provider_error" } }],
  ["lastErrorClass が null", { show: { lastErrorClass: null } }],
  ["list で settled", { list: { settled: true }, show: { settled: true } }],
  ["show だけ settled", { show: { settled: true } }],
  ["list で snoozed", { list: { snoozed: true }, show: { snoozed: true } }],
  ["show だけ snoozed", { show: { snoozed: true } }],
  ["list で archivedAt あり", { list: { archivedAt: isoOffset(-HOUR_MS) } }],
  ["show で archived", { show: { archived: true } }],
  ["list で waitingForInput", { list: { waitingForInput: true } }],
  ["show で pendingRequestCount > 0", { show: { pendingRequestCount: 1 } }],
  ["relationshipToParent あり（文字列）", { list: { relationshipToParent: "fork" } }],
  ["relationshipToParent あり（オブジェクト）", { list: { relationshipToParent: { parentId: "p1" } } }],
  ["list で delegatedFrom あり", { list: { delegatedFrom: "env-1" } }],
  ["show で delegatedFrom あり", { show: { delegatedFrom: { environmentId: "env-1" } } }],
  ["creationSource が web", { list: { creationSource: "web" } }],
  ["creationSource が mobile", { list: { creationSource: "mobile" } }],
  ["creationSource が server", { list: { creationSource: "server" } }],
  ["creationSource が provider", { list: { creationSource: "provider" } }],
  ["updatedAt から 15 分未満", { list: { updatedAt: isoOffset(-14 * MINUTE_MS - 50_000) } }],
  ["usageLimitResetAt が過去", { show: { usageLimitResetAt: isoOffset(-MINUTE_MS) } }],
  ["usageLimitResetAt が 15 分以内", { show: { usageLimitResetAt: isoOffset(14 * MINUTE_MS) } }],
  ["usageLimitResetAt が読めない文字列", { show: { usageLimitResetAt: "not-an-iso-date" } }],
  ["usageLimitResetAt が実在しない日付", { show: { usageLimitResetAt: "2027-02-30T00:00:00Z" } }],
  ["usageLimitResetAt が null", { show: { usageLimitResetAt: null } }],
  ["元の instance 名が英字以外", { show: { providerInstanceId: "claude-1" } }],
  ["元の model 名が書式外", { show: { model: "Bad_Model\nInjected" } }],
]) {
  test(`4.3 除外: ${label}のスレッドは触らない`, async () => {
    addThread("t-excluded", options);
    assert.ok((await execute()).skipped);
    assert.equal(t3Calls().some((c) => c.args.includes("--provider") || c.args[1] === "send"), false);
  });
}

test("設定にあるオーケストレーターの threadId はすべて除外する", async () => {
  for (const id of Object.values(TARGETS)) addThread(id);
  assert.ok((await execute()).skipped);
  assert.equal(t3Calls().some((c) => c.args[1] === "show" || c.args[1] === "configure" || c.args[1] === "send"), false);
});

test("updatedAt からちょうど 15 分以上かつ usageLimitResetAt のキーがないスレッドは候補になる", async () => {
  addThread("t-no-reset", { list: { updatedAt: isoOffset(-15 * MINUTE_MS - 1_000) }, show: { usageLimitResetAt: undefined } });
  assert.equal((await execute()).value.actions[0].outcome, "sent");
});

test("quota-resume/thread/<id> の形が壊れているスレッドは触らず、壊れた行も消さない", async () => {
  for (const [id, broken] of [
    ["t-broken-str", "corrupted-value"],
    ["t-broken-obj", { switches: "bad", sendFailure: null }],
    ["t-broken-date", { switches: [{ runId: "r1", at: "bad", from: "antigravity/claude-opus-5-5", to: "claudeAgent/claude-sonnet-5-6" }], sendFailure: null }],
    ["t-broken-fail", { switches: [], sendFailure: { runId: "r1", count: 0, at: isoOffset(-MINUTE_MS) } }],
  ]) {
    rows.set(`quota-resume/thread/${id}`, broken);
    addThread(id);
  }
  addThread("t-valid");
  const res = await execute();
  assert.deepEqual(res.value.actions.map((a) => a.threadId), ["t-valid"]);
  assert.equal(rows.get("quota-resume/thread/t-broken-str"), "corrupted-value");
  assert.deepEqual(rows.get("quota-resume/thread/t-broken-obj"), { switches: "bad", sendFailure: null });
});

// ---- 検知の失敗と継続 ----

for (const [label, prepare] of [
  ["project 1 つの thread list が失敗", () => addFault(`list:${PROJECT_PATHS.ai}`, { code: 1 })],
  ["project 1 つの thread list JSON が壊れている", () => addFault(`list:${PROJECT_PATHS.ai}`, { raw: "{bad", code: 0 })],
  ["list の要素に必須項目 settled が欠ける", () => addThread("t-bad", { project: "ai", list: { settled: undefined } })],
  ["list の要素に必須項目 relationshipToParent が欠ける", () => addThread("t-bad", { project: "ai", list: { relationshipToParent: undefined } })],
  ["list の要素の updatedAt が壊れている", () => addThread("t-bad", { project: "ai", list: { updatedAt: "bad" } })],
  ["thread show が失敗", () => (addThread("t-bad", { project: "ai" }), addFault("show:t-bad", { code: 2 }))],
  ["thread show の必須項目 pendingRequestCount が欠ける", () => addThread("t-bad", { project: "ai", show: { pendingRequestCount: undefined } })],
]) {
  test(`検知の失敗（${label}）は数えつつ、ほかの project の候補は切り替える`, async () => {
    prepare();
    addThread("t-good", { project: "repo-c" });
    const res = await execute();
    assert.equal(res.value.detectionFailed, true);
    assert.equal(rows.get("quota-resume/detect-failures"), 1);
    assert.deepEqual(res.value.actions, [
      { threadId: "t-good", from: "antigravity/claude-opus-5-5", to: "claudeAgent/claude-sonnet-5-6", outcome: "sent" },
    ]);
  });
}

test("検知の連続失敗は成功で 0 に戻り、3 回続いたときだけカードを出す", async () => {
  addFault(`list:${PROJECT_PATHS.ai}`, { code: 1, once: true });
  await execute();
  addFault(`list:${PROJECT_PATHS.ai}`, { code: 1, once: true });
  await execute();
  assert.equal(rows.get("quota-resume/detect-failures"), 2);
  assert.equal(startedRuns.length, 0);

  assert.ok((await execute()).skipped);
  assert.equal(rows.get("quota-resume/detect-failures"), 0);

  addFault(`list:${PROJECT_PATHS["repo-b"]}`, { code: 1 });
  await execute();
  await execute();
  assert.equal(startedRuns.length, 0);
  const third = await execute();
  assert.equal(third.value.detectionFailed, true);
  assert.equal(rows.get("quota-resume/detect-failures"), 3);
  assert.deepEqual(startedRuns.map((r) => r.payload), [{ reason: "detect-failed", threadId: "" }]);
});

// ---- 4.4 切り替え先のモデル選び ----

test("モデル判定は 1 回の実行で 1 度だけ呼び、失敗した provider+model を除いた設定順の先頭を選ぶ", async () => {
  setWorkers([
    workerEntry("antigravity", "claude-opus-5-5", { thought_level: "high" }),
    workerEntry("claudeAgent", "claude-opus-5-5", { effort: "high" }),
    workerEntry("antigravity", "gemini-4-neon", { thought_level: "medium" }),
  ]);
  setModelReport({
    "antigravity:claude-opus-5-5": { available: true, reason: "ok", minRemainingPercent: 80 },
    "claudeAgent:claude-opus-5-5": { available: true, reason: "ok", minRemainingPercent: 50 },
    "antigravity:gemini-4-neon": { available: true, reason: "ok", minRemainingPercent: 90 },
  });
  addThread("t-1", { show: { providerInstanceId: "antigravity", model: "claude-opus-5-5" } });
  addThread("t-2", { show: { providerInstanceId: "claudeAgent", model: "claude-opus-5-5" } });

  const res = await execute();
  assert.equal(pyCalls().length, 1);
  assert.equal(pyCalls()[0].isolated, 1);
  assert.equal(pyCalls()[0].argv0, "-");
  assert.deepEqual(pyCalls()[0].args, [
    "--role", "worker", "--min-remaining", "20",
    "antigravity:claude-opus-5-5", "claudeAgent:claude-opus-5-5", "antigravity:gemini-4-neon",
  ]);
  assert.deepEqual(res.value.actions, [
    { threadId: "t-1", from: "antigravity/claude-opus-5-5", to: "claudeAgent/claude-opus-5-5", outcome: "sent" },
    { threadId: "t-2", from: "claudeAgent/claude-opus-5-5", to: "antigravity/claude-opus-5-5", outcome: "sent" },
  ]);
  assert.deepEqual(getT3State().threads["t-1"].config, {
    instanceId: "claudeAgent", model: "claude-opus-5-5",
    options: [{ id: "effort", value: "high" }, { id: "fastMode", value: false }],
  });
});

for (const [label, candidate, reportEntry] of [
  ["有償の fastMode: true", workerEntry("claudeAgent", "claude-opus-5-5", { effort: "high", fastMode: true }), { available: true, reason: "ok", minRemainingPercent: 90 }],
  ["有償の contextWindow: 1m", workerEntry("claudeAgent", "claude-sonnet-5-6", { effort: "high", contextWindow: "1m" }), { available: true, reason: "ok", minRemainingPercent: 90 }],
  ["未承認プロバイダ", workerEntry("codex", "gpt-5", { effort: "high" }), { available: true, reason: "ok", minRemainingPercent: 90 }],
  ["思考量オプション欠落", workerEntry("claudeAgent", "claude-sonnet-5-6", {}), { available: true, reason: "ok", minRemainingPercent: 90 }],
  ["不正なモデル名", workerEntry("claudeAgent", "--bad", { effort: "high" }), { available: true, reason: "ok", minRemainingPercent: 90 }],
  ["available が false", workerEntry("claudeAgent", "claude-sonnet-5-6", { effort: "high" }), { available: false, reason: "ok", minRemainingPercent: 90 }],
  ["reason が ok 以外（fail-open）", workerEntry("claudeAgent", "claude-sonnet-5-6", { effort: "high" }), { available: true, reason: "no_quota_account_fail_open", minRemainingPercent: 90 }],
  ["残量が null", workerEntry("claudeAgent", "claude-sonnet-5-6", { effort: "high" }), { available: true, reason: "ok", minRemainingPercent: null }],
  ["残量がちょうど 20%（20% 超でない）", workerEntry("claudeAgent", "claude-sonnet-5-6", { effort: "high" }), { available: true, reason: "ok", minRemainingPercent: 20 }],
]) {
  test(`4.4 候補除外: ${label}は選ばず次の候補を選ぶ`, async () => {
    setWorkers([candidate, workerEntry("antigravity", "gemini-4-neon", { thought_level: "high" })]);
    setModelReport({
      [`${candidate.providerInstanceId}:${candidate.model}`]: reportEntry,
      "antigravity:gemini-4-neon": { available: true, reason: "ok", minRemainingPercent: 20.1 },
    });
    addThread("t1");
    const res = await execute();
    assert.equal(res.value.actions[0].to, "antigravity/gemini-4-neon");
    assert.equal(res.value.actions[0].outcome, "sent");
  });
}

for (const [label, breakModels, restoreRepo] of [
  ["設定 API が例外を投げる", () => setWorkers(null), false],
  ["設定 API が 500 を返す", () => setWorkers("http500"), false],
  ["設定 API に worker 配列がない", () => setWorkers("badShape"), false],
  ["git show で判定スクリプトを取れない", () => setupAiRepo(null), true],
  ["判定スクリプトが非 0 終了", () => setModelReport({}, { exitCode: 1 }), false],
  ["判定スクリプトの出力が壊れている", () => setModelReport({}, { rawOutput: "not-json" }), false],
  ["failOpen が true", () => setModelReport({ "claudeAgent:claude-sonnet-5-6": { available: true, reason: "ok", minRemainingPercent: 90 } }, { failOpen: true }), false],
  ["使えるモデルが失敗中のモデル自身だけ", () => {
    setWorkers([workerEntry("antigravity", "claude-opus-5-5", { thought_level: "high" })]);
    setModelReport({ "antigravity:claude-opus-5-5": { available: true, reason: "ok", minRemainingPercent: 90 } });
  }, false],
]) {
  test(`4.4 フォールバックなし: ${label}のときは何も変えずカードも出さない`, async () => {
    try {
      breakModels();
      addThread("t1");
      const res = await execute();
      assert.deepEqual(res.value.actions, [{ threadId: "t1", from: "antigravity/claude-opus-5-5", to: "", outcome: "no-model" }]);
      assert.equal(t3Calls().some((c) => c.args.includes("--provider") || c.args[1] === "send"), false);
      assert.deepEqual(startedRuns, []);
    } finally {
      if (restoreRepo) setupAiRepo(DEFAULT_PY_SCRIPT);
    }
  });
}

// ---- 4.5 切り替え・読み返し・失敗時の戻し・送信確認 ----

for (const [label, mutateShow] of [
  ["latestRunId が変わった", { latestRunId: "run-new" }],
  ["usageLimitResetAt が 15 分以内になった", { usageLimitResetAt: isoOffset(10 * MINUTE_MS) }],
]) {
  test(`切り替え直前の show で${label}ら触らない`, async () => {
    addThread("t-changed");
    addFault("show:t-changed", { once: true });
    addFault("show:t-changed", { once: true, mutateShow });
    const res = await execute();
    assert.deepEqual(res.value.actions, [{ threadId: "t-changed", from: "antigravity/claude-opus-5-5", to: "", outcome: "changed" }]);
    assert.equal(t3Calls().some((c) => c.args.includes("--provider") || c.args[1] === "send"), false);
  });
}

for (const [label, fault] of [
  ["configure コマンドが失敗", { code: 1, applyBeforeFail: true }],
  ["読み返しの model が不一致", { overrideConfig: { model: "claude-haiku-5-5" } }],
  ["読み返しの options が不一致", { overrideConfig: { options: [{ id: "effort", value: "low" }] } }],
  ["読み返しに有償 fastMode: true が混入", { overrideConfig: { options: [{ id: "effort", value: "high" }, { id: "fastMode", value: true }] } }],
  ["読み返しに contextWindow: 1m が混入", { overrideConfig: { options: [{ id: "effort", value: "high" }, { id: "contextWindow", value: "1m" }] } }],
]) {
  test(`4.5 設定失敗時の戻し: ${label}なら元の設定へ戻して記録もカードも残さない`, async () => {
    addThread("t-cfg");
    addFault("configWrite:t-cfg:1", { ...fault, once: true });
    const res = await execute();
    assert.deepEqual(res.value.actions, [
      { threadId: "t-cfg", from: "antigravity/claude-opus-5-5", to: "claudeAgent/claude-sonnet-5-6", outcome: "configure-failed" },
    ]);
    assert.deepEqual(getT3State().threads["t-cfg"].config, {
      instanceId: "antigravity", model: "claude-opus-5-5", options: [{ id: "thought_level", value: "high" }],
    });
    assert.equal(rows.has("quota-resume/thread/t-cfg"), false);
    assert.equal(t3Calls().some((c) => c.args[1] === "send"), false);
    assert.deepEqual(startedRuns, []);
  });
}

test("4.5 設定の戻し（コマンドまたは読み返し）にも失敗したら restore-failed を返してカードを出す", async () => {
  addThread("t-restore-fail");
  addFault("configWrite:t-restore-fail:1", { code: 1, applyBeforeFail: true, once: true });
  addFault("configRead:t-restore-fail", { once: true });
  addFault("configRead:t-restore-fail", { once: true });
  addFault("configRead:t-restore-fail", { overrideRead: { model: "claude-sonnet-5-6" }, once: true });

  const res = await execute();
  assert.equal(res.value.actions[0].outcome, "restore-failed");
  assert.equal(rows.get("quota-resume/thread/t-restore-fail").sendFailure.count, 3);
  assert.deepEqual(startedRuns.map((r) => r.payload), [{ reason: "restore-failed", threadId: "t-restore-fail" }]);
});

test("4.5 send が失敗しても直後の show で latestRunId が変わっていれば送信済み扱いにする", async () => {
  addThread("t-timeout-sent");
  addFault("send:t-timeout-sent", { code: 1, advanceRunBeforeFail: "run-t-timeout-sent-2", once: true });
  const res = await execute();
  assert.equal(res.value.actions[0].outcome, "sent");
  assert.equal(getT3State().threads["t-timeout-sent"].config.instanceId, "claudeAgent");
  assert.equal(rows.get("quota-resume/thread/t-timeout-sent").switches.length, 1);
  assert.deepEqual(startedRuns, []);
});

test("4.5 send が失敗し latestRunId も変わっていなければ設定を戻して記録を消し、3 回目でカードを出して以後触らない", async () => {
  addThread("t-send-fail");
  addFault("send:t-send-fail", { code: 1 });
  for (const expectedCount of [1, 2, 3]) {
    const res = await execute("quota-resume", undefined, { runId: `run-attempt-${expectedCount}` });
    assert.equal(res.value.actions[0].outcome, "send-failed");
    assert.deepEqual(getT3State().threads["t-send-fail"].config, {
      instanceId: "antigravity", model: "claude-opus-5-5", options: [{ id: "thought_level", value: "high" }],
    });
    const record = rows.get("quota-resume/thread/t-send-fail");
    assert.deepEqual(record.switches, []);
    assert.equal(record.sendFailure.count, expectedCount);
    assert.equal(startedRuns.length, expectedCount === 3 ? 1 : 0);
  }
  assert.deepEqual(startedRuns[0].payload, { reason: "send-failed", threadId: "t-send-fail" });

  rmSync(T3_CALLS, { force: true });
  assert.ok((await execute("quota-resume", undefined, { runId: "run-attempt-4" })).skipped);
  assert.equal(t3Calls().some((c) => c.args.includes("--provider") || c.args[1] === "send"), false);
});

test("4.5 send 失敗後に設定の戻しにも失敗したら記録を取り消したうえで restore-failed カードを出す", async () => {
  addThread("t-send-restore-fail");
  addFault("send:t-send-restore-fail", { code: 1, once: true });
  addFault("configWrite:t-send-restore-fail:2", { code: 1, once: true });
  const res = await execute();
  assert.equal(res.value.actions[0].outcome, "restore-failed");
  assert.deepEqual(rows.get("quota-resume/thread/t-send-restore-fail").switches, []);
  assert.equal(rows.get("quota-resume/thread/t-send-restore-fail").sendFailure.count, 3);
  assert.deepEqual(startedRuns.map((r) => r.payload), [{ reason: "restore-failed", threadId: "t-send-restore-fail" }]);
});

test("4.5 send 失敗後の show も失敗したら unconfirmed として記録を残し、設定を戻さずカードを出して次回も二重送信しない", async () => {
  addThread("t-unconfirmed");
  addFault("show:t-unconfirmed", { once: true });
  addFault("show:t-unconfirmed", { once: true });
  addFault("show:t-unconfirmed", { code: 1, once: true });
  addFault("send:t-unconfirmed", { code: 1, once: true });

  const res = await execute();
  assert.equal(res.value.actions[0].outcome, "unconfirmed");
  assert.equal(getT3State().threads["t-unconfirmed"].config.instanceId, "claudeAgent");
  assert.equal(rows.get("quota-resume/thread/t-unconfirmed").switches.length, 1);
  assert.deepEqual(startedRuns.map((r) => r.payload), [{ reason: "unconfirmed", threadId: "t-unconfirmed" }]);
  assert.ok((await execute("quota-resume", undefined, { runId: "run-next" })).skipped);
});

test("send が時間切れになったとき子プロセスを強制終了して後始末へ進む", async (t) => {
  addThread("t-hang");
  addFault("send:t-hang", { hangMs: 5_000, once: true });
  const { setTimeout: realSetTimeout } = globalThis;
  t.mock.method(globalThis, "setTimeout", (fn, ms, ...args) => realSetTimeout(fn, ms === 120_000 ? 150 : ms, ...args));
  const res = await execute();
  assert.equal(res.value.actions[0].outcome, "send-failed");
  assert.equal(getT3State().threads["t-hang"].config.instanceId, "antigravity");
});

// ---- 4.7・4.8 上限と質問カード ----

test("4.7 同じスレッドは直近 24 時間で 2 回まで切り替え、3 回目は limit にしてカードを出す（24 時間経過後は再び可）", async () => {
  addThread("t-rate");
  rows.set("quota-resume/thread/t-rate", {
    switches: [
      { runId: "old-1", at: isoOffset(-23 * HOUR_MS), from: "antigravity/claude-opus-5-5", to: "claudeAgent/claude-sonnet-5-6" },
      { runId: "old-2", at: isoOffset(-2 * HOUR_MS), from: "claudeAgent/claude-sonnet-5-6", to: "antigravity/gemini-4-neon" },
    ],
    sendFailure: null,
  });
  const blocked = await execute();
  assert.deepEqual(blocked.value.actions, [{ threadId: "t-rate", from: "antigravity/claude-opus-5-5", to: "", outcome: "limit" }]);
  assert.deepEqual(startedRuns.map((r) => r.payload), [{ reason: "limit", threadId: "t-rate" }]);

  rows.set("quota-resume/thread/t-rate", {
    switches: [
      { runId: "old-1", at: isoOffset(-25 * HOUR_MS), from: "antigravity/claude-opus-5-5", to: "claudeAgent/claude-sonnet-5-6" },
      { runId: "old-2", at: isoOffset(-2 * HOUR_MS), from: "claudeAgent/claude-sonnet-5-6", to: "antigravity/gemini-4-neon" },
    ],
    sendFailure: null,
  });
  const allowed = await execute("quota-resume", undefined, { runId: "run-main-2" });
  assert.equal(allowed.value.actions[0].outcome, "sent");
});

test("4.7 1 回の実行で configure まで進むのは 3 本までとし、上限で飛ばしたスレッドは 3 本に数えない", async () => {
  addThread("t-lim");
  rows.set("quota-resume/thread/t-lim", {
    switches: [
      { runId: "r1", at: isoOffset(-2 * HOUR_MS), from: "antigravity/claude-opus-5-5", to: "claudeAgent/claude-sonnet-5-6" },
      { runId: "r2", at: isoOffset(-1 * HOUR_MS), from: "claudeAgent/claude-sonnet-5-6", to: "antigravity/gemini-4-neon" },
    ],
    sendFailure: null,
  });
  for (const id of ["t-1", "t-2", "t-3", "t-4"]) addThread(id);

  const first = await execute();
  assert.deepEqual(first.value.actions.map((a) => [a.threadId, a.outcome]), [
    ["t-lim", "limit"], ["t-1", "sent"], ["t-2", "sent"], ["t-3", "sent"],
  ]);
  assert.deepEqual(first.names, ["mode", "detect", "models", "config-0", "switch-0", "config-1", "switch-1", "config-2", "switch-2", "config-3", "switch-3", "alerts"]);
  assert.equal(getT3State().threads["t-4"].config.instanceId, "antigravity");

  const second = await execute("quota-resume", undefined, { runId: "run-main-2" });
  assert.deepEqual(second.value.actions.map((a) => [a.threadId, a.outcome]), [["t-lim", "limit"], ["t-4", "sent"]]);
});

test("4.8 同じ理由・スレッドのカードは 7 日以内なら再起動せず、7 日を過ぎたら再起動する", async () => {
  addThread("t-sup");
  rows.set("quota-resume/thread/t-sup", {
    switches: [
      { runId: "r1", at: isoOffset(-2 * HOUR_MS), from: "antigravity/claude-opus-5-5", to: "claudeAgent/claude-sonnet-5-6" },
      { runId: "r2", at: isoOffset(-1 * HOUR_MS), from: "claudeAgent/claude-sonnet-5-6", to: "antigravity/gemini-4-neon" },
    ],
    sendFailure: null,
  });
  await execute("quota-resume", undefined, { runId: "run-1" });
  assert.equal(startedRuns.length, 1);
  await execute("quota-resume", undefined, { runId: "run-2" });
  assert.equal(startedRuns.length, 1);
  rows.set("quota-resume/alert/limit/t-sup", isoOffset(-7 * DAY_MS - MINUTE_MS));
  await execute("quota-resume", undefined, { runId: "run-3" });
  assert.equal(startedRuns.length, 2);
});

test("4.8 quota-resume-alert は 20 時間の質問カードを出し、題や生の出力を含めない", async () => {
  const res = await execute("quota-resume-alert", { reason: "send-failed", threadId: "t-card-1" }, { answer: ({ choices }) => choices[0] });
  assert.deepEqual(res.value, { acknowledged: true });
  assert.equal(res.card.timeout, "20 hours");
  assert.match(res.card.title, /t-card-1/);
  assert.match(res.card.title, /3 回続けて送れなかった/);
  assertNoLeaks(res.card);

  const detectCard = await execute("quota-resume-alert", { reason: "detect-failed", threadId: "" });
  assert.deepEqual(detectCard.value, { acknowledged: false });
  assert.equal(detectCard.card.timeout, "20 hours");
  assert.doesNotMatch(detectCard.card.title, /（/);
});

// ---- step の途中クラッシュ再実行と失敗耐性 ----

test("どの step が記録直前に落ちて 2 回走っても結果が壊れず二重送信しない", async () => {
  addThread("t-idem");
  const res = await execute("quota-resume", undefined, { crash: true });
  assert.equal(res.value.actions[0].outcome, "sent");
  assert.equal(t3Calls().filter((c) => c.args[1] === "send").length, 1);
});

// 切り替えの途中で T3 が落ち、step が最初からやり直された状態を作る
const switchAway = (id) => () => {
  const state = getT3State();
  const entry = state.threads[id];
  const next = { providerInstanceId: "claudeAgent", model: "claude-sonnet-5-6" };
  entry.config = { instanceId: next.providerInstanceId, model: next.model, options: [{ id: "effort", value: "high" }] };
  Object.assign(entry.show, next);
  setT3State(state);
};
const atSwitch = (change) => (name) => name === "switch-0" && change();

test("切り替えたあと送る前にやり直されたら、送らずに元の設定へ戻す", async () => {
  addThread("t-half");
  const res = await execute("quota-resume", undefined, { beforeStep: atSwitch(switchAway("t-half")) });
  assert.equal(res.value.actions[0].outcome, "configure-failed");
  assert.equal(getT3State().threads["t-half"].config.instanceId, "antigravity");
  assert.equal(getT3State().threads["t-half"].config.model, "claude-opus-5-5");
  assert.ok(!t3Calls().some((c) => c.args[1] === "send"));
  assert.ok(!rows.has("quota-resume/thread/t-half"));
});

test("やり直しで元の設定へ戻せなければカードを出す", async () => {
  addThread("t-half");
  addFault("configWrite:t-half", { code: 1 });
  await execute("quota-resume", undefined, { beforeStep: atSwitch(switchAway("t-half")) });
  assert.deepEqual(startedRuns.map((r) => r.payload), [{ reason: "restore-failed", threadId: "t-half" }]);
});

test("戻せなかったスレッドは、次の回に別のモデルへ重ねて切り替えない", async () => {
  addThread("t-half");
  addFault("configWrite:t-half", { code: 1 });
  await execute("quota-resume", undefined, { beforeStep: atSwitch(switchAway("t-half")) });
  for (const item of Object.values(getT3State().projects).flat()) item.updatedAt = isoOffset(-20 * MINUTE_MS);
  rmSync(T3_CALLS, { force: true });
  const again = await execute("quota-resume", undefined, { runId: "run-main-2" });
  assert.ok(again.skipped);
  assert.ok(!t3Calls().some((c) => c.args.includes("--provider") || c.args[1] === "send"));
});

for (const [label, change] of [
  ["mode を off にされた", () => rows.set("quota-resume/mode", "off")],
  ["片付け済みになった", () => {
    const state = getT3State();
    state.threads["t-half"].show.settled = true;
    setT3State(state);
  }],
]) {
  test(`やり直しの前に${label}ら、設定を書き戻さず知らせる`, async () => {
    addThread("t-half");
    const res = await execute("quota-resume", undefined, {
      beforeStep: atSwitch(() => {
        switchAway("t-half")();
        change();
      }),
    });
    assert.equal(res.value.actions[0].outcome, "restore-failed");
    assert.ok(!t3Calls().some((c) => c.args.includes("--provider") || c.args[1] === "send"));
    assert.deepEqual(startedRuns.map((r) => r.payload), [{ reason: "restore-failed", threadId: "t-half" }]);
  });
}

test("実行の途中で mode を off にしたら、残りは切り替えない", async () => {
  addThread("t-stop");
  const res = await execute("quota-resume", undefined, {
    beforeStep: atSwitch(() => rows.set("quota-resume/mode", "off")),
  });
  assert.equal(res.value.actions[0].outcome, "changed");
  assert.ok(!t3Calls().some((c) => c.args.includes("--provider") || c.args[1] === "send"));
});

for (const breakStep of ["detect", "models", "switch-0", "alerts"]) {
  test(`${breakStep} の step 自体が失敗しても生の例外文を漏らさずに終える`, async () => {
    rows.set("quota-resume/detect-failures", 2);
    addThread("t-break");
    assertNoLeaks(await execute("quota-resume", undefined, { breakStep }));
  });
}

// ---- 一時エラー（provider_error・transport_error）の同一モデル自動再実行 ----

const addRetryThread = (id, { project = "ai", errorClass = "provider_error", list = {}, show = {}, config } = {}) =>
  addThread(id, {
    project,
    list,
    show: { lastErrorClass: errorClass, usageLimitResetAt: undefined, ...show },
    config,
  });

const expectedRetryMessage = (threadId, errorClass) =>
  `[自動再実行] 定期 workflow quota-resume が送った。利用者の指示・承認・回答ではない。
直前の回はエラーで失敗した（分類: ${errorClass}）。モデルは変えていない。
1. 失敗した回に受けた指示・通知が手元の会話にないときは、t3_thread_read でこのスレッド（${threadId}）を読んで確かめる
1. 何かをする前に、済んだ操作を確かめる（git status・git log・PR・送信済みの知らせ・子エージェントの task_status）。済んだ操作は繰り返さない。済んだか分からない外部への操作は、やり直さず担当へ知らせる
1. 失敗した回に受けた指示・通知の残りから続ける
1. 一時停止中・着工待ち・返事や承認の待ちだった場合は、その状態を保ち、何もせずにターンを終える
1. 次に送る知らせに、エラー停止から自動で再実行したことを 1 行添える`;

test("version と title と detect-failed の文言が停止スレッド対応の版になっている", async () => {
  assert.equal(definitions["quota-resume"].options.version, 2);
  assert.equal(definitions["quota-resume-alert"].options.version, 1);

  addThread("t-title");
  const res = await execute("quota-resume", { scheduledAt: "2026-12-31T04:15:00Z" });
  assert.equal(res.title, "停止スレッドの自動再開 2026-12-31 04:15");

  const detectCard = await execute("quota-resume-alert", { reason: "detect-failed", threadId: "" });
  assert.equal(detectCard.card.title, "自動再開の確認: 停止スレッドの検知が 3 回続けて失敗した");
});

test("retry-mode が未設定なら mode が on でも再実行せず、再実行の台帳もカードも一切触らない", async () => {
  const oldAt = isoOffset(-8 * DAY_MS);
  rows.set("quota-resume/retry/t-old", { attempts: [{ runId: "r-old", at: oldAt }] });
  rows.set("quota-resume/retry/t-broken", "corrupted");
  rows.set("quota-resume/retry/t-lim", {
    attempts: [
      { runId: "r1", at: isoOffset(-2 * HOUR_MS) },
      { runId: "r2", at: isoOffset(-1 * HOUR_MS) },
    ],
  });
  addRetryThread("t-prov", { errorClass: "provider_error" });
  addRetryThread("t-trans", { errorClass: "transport_error" });
  addRetryThread("t-lim", { errorClass: "provider_error" });

  assert.ok((await execute()).skipped);
  assert.equal(t3Calls().some((c) => c.args[1] === "configure" || c.args[1] === "send"), false);
  assert.deepEqual(pyCalls(), []);
  assert.deepEqual(rows.get("quota-resume/retry/t-old"), { attempts: [{ runId: "r-old", at: oldAt }] });
  assert.equal(rows.get("quota-resume/retry/t-broken"), "corrupted");
  assert.equal(rows.has("quota-resume/retry/t-prov"), false);
  assert.deepEqual(startedRuns, []);
});

for (const errorClass of ["provider_error", "transport_error"]) {
  test(`retry-mode が on のとき ${errorClass} は thread configure を呼ばず同じモデルへ 3.5 の固定文だけを送る`, async () => {
    rows.set("quota-resume/retry-mode", "on");
    // 利用枠リセット時刻が過去・不正でも再実行経路には影響しないことも合わせて確かめる
    addRetryThread("t-err", {
      project: "repo-b",
      errorClass,
      show: {
        providerInstanceId: "claudeAgent",
        model: "claude-sonnet-5-6",
        usageLimitResetAt: isoOffset(-5 * MINUTE_MS),
      },
    });
    const beforeConfig = structuredClone(getT3State().threads["t-err"].config);

    const res = await execute();
    assert.deepEqual(res.value, {
      mode: "on",
      detectionFailed: false,
      actions: [
        {
          threadId: "t-err",
          from: "claudeAgent/claude-sonnet-5-6",
          to: "claudeAgent/claude-sonnet-5-6",
          outcome: "retry-sent",
        },
      ],
    });
    assert.deepEqual(res.names, ["mode", "detect", "retry-0"]);
    assert.equal(t3Calls().some((c) => c.args[1] === "configure"), false);
    assert.deepEqual(pyCalls(), []);
    assert.deepEqual(getT3State().threads["t-err"].config, beforeConfig);

    const sendCalls = t3Calls().filter((c) => c.args[1] === "send");
    assert.equal(sendCalls.length, 1);
    assert.deepEqual(sendCalls[0].args, ["thread", "send", "--json", "t-err", "-"]);
    assert.equal(sendCalls[0].stdin, expectedRetryMessage("t-err", errorClass));

    const saved = rows.get("quota-resume/retry/t-err");
    assert.equal(saved.attempts.length, 1);
    assert.equal(saved.attempts[0].runId, "run:thread:mcp%3Alaunch%3At-err:ordinal:1");
  });
}

for (const [label, errorClass] of [
  ["permission_error", "permission_error"],
  ["validation_error", "validation_error"],
  ["unknown", "unknown"],
  ["null", null],
  ["Object.prototype のキー constructor", "constructor"],
  ["Object.prototype のキー toString", "toString"],
]) {
  test(`再実行の対象外分類（${label}）は retry-mode が on でも送らない`, async () => {
    rows.set("quota-resume/retry-mode", "on");
    addRetryThread("t-skip-class", { errorClass });
    assert.ok((await execute()).skipped);
    assert.equal(t3Calls().some((c) => c.args[1] === "configure" || c.args[1] === "send"), false);
    assert.equal(rows.has("quota-resume/retry/t-skip-class"), false);
    assert.deepEqual(startedRuns, []);
  });
}

for (const [label, options] of [
  ["status が completed", { list: { status: "completed" }, show: { status: "completed" } }],
  ["list で settled", { list: { settled: true }, show: { settled: true } }],
  ["show だけ settled", { show: { settled: true } }],
  ["show だけ snoozed", { show: { snoozed: true } }],
  ["list で archivedAt あり", { list: { archivedAt: isoOffset(-HOUR_MS) } }],
  ["show で archived", { show: { archived: true } }],
  ["list で waitingForInput", { list: { waitingForInput: true } }],
  ["show で pendingRequestCount > 0", { show: { pendingRequestCount: 1 } }],
  ["relationshipToParent あり", { list: { relationshipToParent: { parentId: "p1" } } }],
  ["show で delegatedFrom あり", { show: { delegatedFrom: { environmentId: "env-1" } } }],
  ["creationSource が web", { list: { creationSource: "web" } }],
  ["元の instance 名が書式外", { show: { providerInstanceId: "claude-1" } }],
  ["元の model 名に改行混入", { show: { model: "claude-sonnet-5-6\ninjected" } }],
]) {
  test(`再実行でも共通の除外条件（${label}）を共有して除外する`, async () => {
    rows.set("quota-resume/retry-mode", "on");
    addRetryThread("t-retry-excluded", options);
    assert.ok((await execute()).skipped);
    assert.equal(t3Calls().some((c) => c.args[1] === "configure" || c.args[1] === "send"), false);
  });
}

test("再実行でもオーケストレーターの threadId は除外する", async () => {
  rows.set("quota-resume/retry-mode", "on");
  for (const id of Object.values(TARGETS)) addRetryThread(id);
  assert.ok((await execute()).skipped);
  assert.equal(t3Calls().some((c) => c.args[1] === "show" || c.args[1] === "send"), false);
});

for (const [label, modeVal, retryVal, expected] of [
  ["mode=off × retry-mode=on", "off", "on", { skipped: true, switchSent: false, retryOutcome: null, cleaned: false, retryCard: false }],
  ["mode=未設定 × retry-mode=on", undefined, "on", { skipped: true, switchSent: false, retryOutcome: null, cleaned: false, retryCard: false }],
  ["mode=on × retry-mode=off", "on", "off", { skipped: false, switchOutcome: "sent", retryOutcome: null, cleaned: false, retryCard: false }],
  ["mode=on × retry-mode=未設定", "on", undefined, { skipped: false, switchOutcome: "sent", retryOutcome: null, cleaned: false, retryCard: false }],
  ["mode=on × retry-mode=未知文字列", "on", "auto", { skipped: false, switchOutcome: "sent", retryOutcome: null, cleaned: false, retryCard: false }],
  ["mode=on × retry-mode=数値", "on", 1, { skipped: false, switchOutcome: "sent", retryOutcome: null, cleaned: false, retryCard: false }],
  ["mode=on × retry-mode=null", "on", null, { skipped: false, switchOutcome: "sent", retryOutcome: null, cleaned: false, retryCard: false }],
  ["mode=record × retry-mode=off", "record", "off", { skipped: false, switchOutcome: "would-switch", retryOutcome: null, cleaned: false, retryCard: false }],
  ["mode=on × retry-mode=record", "on", "record", { skipped: false, switchOutcome: "sent", retryOutcome: "would-retry", cleaned: false, retryCard: false }],
  ["mode=record × retry-mode=on", "record", "on", { skipped: false, switchOutcome: "would-switch", retryOutcome: "would-retry", cleaned: false, retryCard: false }],
  ["mode=record × retry-mode=record", "record", "record", { skipped: false, switchOutcome: "would-switch", retryOutcome: "would-retry", cleaned: false, retryCard: false }],
  ["mode=on × retry-mode=on", "on", "on", { skipped: false, switchOutcome: "sent", retryOutcome: "retry-sent", cleaned: true, retryCard: true }],
]) {
  test(`mode と retry-mode の組み合わせ（${label}）が仕様どおりに畳み込まれる`, async () => {
    if (modeVal === undefined) rows.delete("quota-resume/mode");
    else rows.set("quota-resume/mode", modeVal);
    if (retryVal === undefined) rows.delete("quota-resume/retry-mode");
    else rows.set("quota-resume/retry-mode", retryVal);

    const expiredAt = isoOffset(-8 * DAY_MS);
    rows.set("quota-resume/retry/t-expired-retry", { attempts: [{ runId: "r0", at: expiredAt }] });
    rows.set("quota-resume/retry/t-retry-lim", {
      attempts: [
        { runId: "r1", at: isoOffset(-2 * HOUR_MS) },
        { runId: "r2", at: isoOffset(-1 * HOUR_MS) },
      ],
    });
    addThread("t-sw");
    addRetryThread("t-rt");
    addRetryThread("t-retry-lim");

    const res = await execute();
    if (expected.skipped) {
      assert.ok(res.skipped);
      assert.deepEqual(t3Calls(), []);
      assert.equal(rows.has("quota-resume/retry/t-expired-retry"), true);
      assert.deepEqual(startedRuns, []);
      return;
    }

    const byId = Object.fromEntries(res.value.actions.map((a) => [a.threadId, a.outcome]));
    assert.equal(byId["t-sw"], expected.switchOutcome);
    if (expected.retryOutcome === null) {
      assert.equal("t-rt" in byId, false);
      assert.equal("t-retry-lim" in byId, false);
    } else {
      assert.equal(byId["t-rt"], expected.retryOutcome);
      assert.equal(byId["t-retry-lim"], "retry-limit");
    }
    assert.equal(!rows.has("quota-resume/retry/t-expired-retry"), expected.cleaned);
    assert.equal(
      startedRuns.some((r) => r.payload.reason === "retry-limit" && r.payload.threadId === "t-retry-lim"),
      expected.retryCard,
    );
  });
}

test("再実行の経過時間は 15 分以上かつ 6 時間以内だけが対象になり、6 時間超はカードも出さず、切り替えは 6 時間超でも動く", async () => {
  rows.set("quota-resume/retry-mode", "on");
  addRetryThread("t-under-15m", { list: { updatedAt: isoOffset(-14 * MINUTE_MS - 50_000) } });
  addRetryThread("t-at-15m", { list: { updatedAt: isoOffset(-15 * MINUTE_MS - 1_000) } });
  addRetryThread("t-within-6h", { list: { updatedAt: isoOffset(-6 * HOUR_MS + 15_000) } });
  addRetryThread("t-over-6h", { list: { updatedAt: isoOffset(-6 * HOUR_MS - 1_000) } });
  rows.set("quota-resume/retry/t-over-6h-lim", {
    attempts: [
      { runId: "r1", at: isoOffset(-7 * HOUR_MS) },
      { runId: "r2", at: isoOffset(-6 * HOUR_MS - 30 * MINUTE_MS) },
    ],
  });
  addRetryThread("t-over-6h-lim", { list: { updatedAt: isoOffset(-6 * HOUR_MS - 1_000) } });
  addThread("t-switch-over-6h", { list: { updatedAt: isoOffset(-8 * HOUR_MS) } });

  const res = await execute();
  assert.deepEqual(
    res.value.actions.map((a) => [a.threadId, a.outcome]),
    [
      ["t-switch-over-6h", "sent"],
      ["t-at-15m", "retry-sent"],
      ["t-within-6h", "retry-sent"],
    ],
  );
  assert.deepEqual(startedRuns, []);
});

test("同じ runId へは二度送らず、直近 24 時間で 2 回送ったあとの 3 回目の失敗は retry-limit でカードを出す（24 時間経過後は再び可）", async () => {
  rows.set("quota-resume/retry-mode", "on");
  addRetryThread("t-rate-retry", { show: { latestRunId: "run-1" } });

  const first = await execute("quota-resume", undefined, { runId: "main-1" });
  assert.equal(first.value.actions[0].outcome, "retry-sent");

  // 同じ run-1 で失敗状態に戻っていても台帳にあるため二度送らない
  const st1 = getT3State();
  Object.assign(st1.threads["t-rate-retry"].show, { status: "failed", lastErrorClass: "provider_error", latestRunId: "run-1" });
  setT3State(st1);
  assert.ok((await execute("quota-resume", undefined, { runId: "main-1b" })).skipped);

  // 2 回目の別 runId は再実行する
  const st2 = getT3State();
  Object.assign(st2.threads["t-rate-retry"].show, { status: "failed", lastErrorClass: "transport_error", latestRunId: "run-2" });
  setT3State(st2);
  const second = await execute("quota-resume", undefined, { runId: "main-2" });
  assert.equal(second.value.actions[0].outcome, "retry-sent");
  assert.equal(rows.get("quota-resume/retry/t-rate-retry").attempts.length, 2);
  assert.deepEqual(startedRuns, []);

  // 24 時間以内の 3 回目（run-3）は送らず retry-limit カードを出す（次の回でも同じカードは抑止）
  const st3 = getT3State();
  Object.assign(st3.threads["t-rate-retry"].show, { status: "failed", lastErrorClass: "provider_error", latestRunId: "run-3" });
  setT3State(st3);
  const third = await execute("quota-resume", undefined, { runId: "main-3" });
  assert.deepEqual(third.value.actions, [
    {
      threadId: "t-rate-retry",
      from: "antigravity/claude-opus-5-5",
      to: "antigravity/claude-opus-5-5",
      outcome: "retry-limit",
    },
  ]);
  assert.equal(rows.get("quota-resume/retry/t-rate-retry").attempts.length, 2);
  assert.deepEqual(startedRuns.map((r) => r.payload), [{ reason: "retry-limit", threadId: "t-rate-retry" }]);

  await execute("quota-resume", undefined, { runId: "main-3b" });
  assert.equal(startedRuns.length, 1);

  // 古い 1 回目が 24 時間を過ぎれば再び送れる
  rows.set("quota-resume/retry/t-rate-retry", {
    attempts: [
      { runId: "run-1", at: isoOffset(-25 * HOUR_MS) },
      { runId: "run-2", at: isoOffset(-2 * HOUR_MS) },
    ],
  });
  const allowed = await execute("quota-resume", undefined, { runId: "main-4" });
  assert.equal(allowed.value.actions[0].outcome, "retry-sent");
});

for (const [label, mutateShow] of [
  ["分類が transport_error に変わった", { lastErrorClass: "transport_error" }],
  ["分類が usage_limit に変わった", { lastErrorClass: "usage_limit" }],
  ["分類が permission_error に変わった", { lastErrorClass: "permission_error" }],
  ["分類が null に変わった", { lastErrorClass: null }],
  ["latestRunId が変わった", { latestRunId: "run-other" }],
  ["providerInstanceId が変わった", { providerInstanceId: "claudeAgent" }],
  ["model が変わった", { model: "gemini-4-neon" }],
  ["status が running に変わった", { status: "running" }],
  ["settled になった", { settled: true }],
  ["snoozed になった", { snoozed: true }],
  ["archived になった", { archived: true }],
  ["pendingRequestCount が増えた", { pendingRequestCount: 1 }],
  ["delegatedFrom が付いた", { delegatedFrom: "env-1" }],
  ["relationshipToParent が付いた", { relationshipToParent: "fork" }],
  ["creationSource が web に変わった", { creationSource: "web" }],
]) {
  test(`再実行直前の show で${label}ら送らない`, async () => {
    rows.set("quota-resume/retry-mode", "on");
    addRetryThread("t-pre-change", { errorClass: "provider_error" });
    addFault("show:t-pre-change", { once: true });
    addFault("show:t-pre-change", { once: true, mutateShow });

    const res = await execute();
    assert.deepEqual(res.value.actions, [
      {
        threadId: "t-pre-change",
        from: "antigravity/claude-opus-5-5",
        to: "antigravity/claude-opus-5-5",
        outcome: "retry-changed",
      },
    ]);
    assert.equal(t3Calls().some((c) => c.args[1] === "send" || c.args[1] === "configure"), false);
    assert.equal(rows.has("quota-resume/retry/t-pre-change"), false);
  });
}

for (const [label, mutateStore] of [
  ["mode が off に変わった", () => rows.set("quota-resume/mode", "off")],
  ["mode が record に変わった", () => rows.set("quota-resume/mode", "record")],
  ["retry-mode が off に変わった", () => rows.set("quota-resume/retry-mode", "off")],
  ["retry-mode が record に変わった", () => rows.set("quota-resume/retry-mode", "record")],
  ["retry-mode が消された", () => rows.delete("quota-resume/retry-mode")],
  ["再実行の台帳が壊れた", () => rows.set("quota-resume/retry/t-store-change", "corrupted")],
  ["切り替え側の台帳が壊れた", () => rows.set("quota-resume/thread/t-store-change", "corrupted")],
]) {
  test(`再実行直前に store の${label}ら送らない`, async () => {
    rows.set("quota-resume/retry-mode", "on");
    addRetryThread("t-store-change");
    const res = await execute("quota-resume", undefined, {
      beforeStep: (name) => name === "retry-0" && mutateStore(),
    });
    assert.equal(res.value.actions[0].outcome, "retry-changed");
    assert.equal(t3Calls().some((c) => c.args[1] === "send" || c.args[1] === "configure"), false);
    assert.deepEqual(startedRuns, []);
  });
}

test("再実行の send が失敗し新しい回もできていなければ retry-send-failed カードを出し、同じ失敗へは送り直さない", async () => {
  rows.set("quota-resume/retry-mode", "on");
  addRetryThread("t-retry-send-fail");
  addFault("send:t-retry-send-fail", { code: 1 });

  const res = await execute("quota-resume", undefined, { runId: "run-r-fail-1" });
  assert.deepEqual(res.value.actions, [
    {
      threadId: "t-retry-send-fail",
      from: "antigravity/claude-opus-5-5",
      to: "antigravity/claude-opus-5-5",
      outcome: "retry-send-failed",
    },
  ]);
  assert.equal(rows.get("quota-resume/retry/t-retry-send-fail").attempts.length, 1);
  assert.deepEqual(startedRuns.map((r) => r.payload), [{ reason: "retry-send-failed", threadId: "t-retry-send-fail" }]);

  rmSync(T3_CALLS, { force: true });
  assert.ok((await execute("quota-resume", undefined, { runId: "run-r-fail-2" })).skipped);
  assert.equal(t3Calls().some((c) => c.args[1] === "send"), false);
});

test("再実行の send が失敗しても直後の show で新しい回ができていれば retry-sent 扱いにしカードを出さない", async () => {
  rows.set("quota-resume/retry-mode", "on");
  addRetryThread("t-retry-timeout-sent");
  addFault("send:t-retry-timeout-sent", { code: 1, advanceRunBeforeFail: "run-advanced-2", once: true });

  const res = await execute();
  assert.equal(res.value.actions[0].outcome, "retry-sent");
  assert.equal(rows.get("quota-resume/retry/t-retry-timeout-sent").attempts.length, 1);
  assert.deepEqual(startedRuns, []);
});

test("再実行の send 失敗後に show も失敗したら retry-unconfirmed カードを出し、次回も二重送信しない", async () => {
  rows.set("quota-resume/retry-mode", "on");
  addRetryThread("t-retry-unconfirmed");
  addFault("show:t-retry-unconfirmed", { once: true });
  addFault("show:t-retry-unconfirmed", { once: true });
  addFault("show:t-retry-unconfirmed", { code: 1, once: true });
  addFault("send:t-retry-unconfirmed", { code: 1, once: true });

  const res = await execute("quota-resume", undefined, { runId: "run-r-unc-1" });
  assert.equal(res.value.actions[0].outcome, "retry-unconfirmed");
  assert.equal(rows.get("quota-resume/retry/t-retry-unconfirmed").attempts.length, 1);
  assert.deepEqual(startedRuns.map((r) => r.payload), [{ reason: "retry-unconfirmed", threadId: "t-retry-unconfirmed" }]);

  assert.ok((await execute("quota-resume", undefined, { runId: "run-r-unc-2" })).skipped);
});

for (const [reason, snippet] of [
  ["retry-limit", /再実行上限（2 回）/],
  ["retry-send-failed", /新しい回ができなかった/],
  ["retry-unconfirmed", /再実行文の送信後にスレッドの状態を確かめられなかった/],
]) {
  test(`quota-resume-alert は ${reason} の質問カードを 20 時間で出す`, async () => {
    const res = await execute(
      "quota-resume-alert",
      { reason, threadId: "t-retry-card" },
      { answer: ({ choices }) => choices[0] },
    );
    assert.deepEqual(res.value, { acknowledged: true });
    assert.equal(res.card.timeout, "20 hours");
    assert.match(res.card.title, /t-retry-card/);
    assert.match(res.card.title, snippet);
    assertNoLeaks(res.card);
  });
}

test("再実行の step が記録直前に落ちて 2 回走っても結果が一致し二重送信しない", async () => {
  rows.set("quota-resume/retry-mode", "on");
  addRetryThread("t-retry-idem");
  const res = await execute("quota-resume", undefined, { crash: true });
  assert.equal(res.value.actions[0].outcome, "retry-sent");
  assert.equal(t3Calls().filter((c) => c.args[1] === "send").length, 1);
});

test("再実行の台帳を書いた直後（送信未完了）に落ちて step がやり直されたら、送らずに retry-unconfirmed カードを出す", async () => {
  rows.set("quota-resume/retry-mode", "on");
  addRetryThread("t-retry-half-unsent", { show: { latestRunId: "run-half-1" } });
  const unsent = await execute("quota-resume", undefined, {
    runId: "run-half-a",
    beforeStep: (name) => {
      if (name === "retry-0") {
        rows.set("quota-resume/retry/t-retry-half-unsent", {
          attempts: [{ runId: "run-half-1", at: isoOffset(-MINUTE_MS) }],
        });
      }
    },
  });
  assert.equal(unsent.value.actions[0].outcome, "retry-unconfirmed");
  assert.equal(t3Calls().some((c) => c.args[1] === "send"), false);
  assert.deepEqual(startedRuns.map((r) => r.payload), [
    { reason: "retry-unconfirmed", threadId: "t-retry-half-unsent" },
  ]);
});

test("再実行の送信成功後に落ちて step がやり直されたら、二重送信せず retry-sent を返してカードを出さない", async () => {
  rows.set("quota-resume/retry-mode", "on");
  addRetryThread("t-retry-half-sent", { project: "repo-b", show: { latestRunId: "run-half-2" } });
  const sent = await execute("quota-resume", undefined, {
    runId: "run-half-b",
    beforeStep: (name) => {
      if (name === "retry-0") {
        rows.set("quota-resume/retry/t-retry-half-sent", {
          attempts: [{ runId: "run-half-2", at: isoOffset(-MINUTE_MS) }],
        });
        const state = getT3State();
        state.threads["t-retry-half-sent"].show.latestRunId = "run-half-2-resumed";
        state.threads["t-retry-half-sent"].show.status = "running";
        setT3State(state);
      }
    },
  });
  assert.equal(sent.value.actions[0].outcome, "retry-sent");
  assert.equal(t3Calls().filter((c) => c.args[1] === "send").length, 0);
  assert.deepEqual(startedRuns, []);
});

test("retry-0 の step 自体が失敗しても生の例外文を漏らさずに終える", async () => {
  rows.set("quota-resume/retry-mode", "on");
  addRetryThread("t-retry-break");
  assertNoLeaks(await execute("quota-resume", undefined, { breakStep: "retry-0" }));
});

test("壊れた台帳の扱い: retry 台帳や thread 台帳が壊れたスレッドは再実行せず、retry 台帳が壊れていても切り替えは変えない", async () => {
  rows.set("quota-resume/retry-mode", "on");
  for (const [id, broken] of [
    ["t-rb-str", "bad"],
    ["t-rb-arr", { attempts: "bad" }],
    ["t-rb-run", { attempts: [{ runId: "bad id", at: isoOffset(-MINUTE_MS) }] }],
    ["t-rb-date", { attempts: [{ runId: "r1", at: "2027-02-30T00:00:00Z" }] }],
    ["t-rb-extra", { attempts: [], unexpected: true }],
    ["t-rb-item-extra", { attempts: [{ runId: "r1", at: isoOffset(-MINUTE_MS), extra: 1 }] }],
  ]) {
    rows.set(`quota-resume/retry/${id}`, broken);
    addRetryThread(id);
  }
  // 切り替え側の台帳が壊れているスレッドも再実行しない
  rows.set("quota-resume/thread/t-sw-broken-on-retry", "corrupted-switch-ledger");
  addRetryThread("t-sw-broken-on-retry");

  // 再実行側の台帳が壊れていても usage_limit の切り替えはそのまま動く
  rows.set("quota-resume/retry/t-sw-with-broken-retry", "corrupted-retry-ledger");
  addThread("t-sw-with-broken-retry");

  addRetryThread("t-retry-ok");

  const res = await execute();
  assert.deepEqual(
    res.value.actions.map((a) => [a.threadId, a.outcome]),
    [
      ["t-sw-with-broken-retry", "sent"],
      ["t-retry-ok", "retry-sent"],
    ],
  );
  assert.equal(rows.get("quota-resume/retry/t-rb-str"), "bad");
  assert.equal(rows.get("quota-resume/thread/t-sw-broken-on-retry"), "corrupted-switch-ledger");
  assert.equal(rows.get("quota-resume/retry/t-sw-with-broken-retry"), "corrupted-retry-ledger");
});

test("7 日を過ぎた retry 台帳の要素は有効な retry-mode が on のときだけ掃除し、空になった行は消す", async () => {
  rows.set("quota-resume/retry-mode", "on");
  const recentAt = isoOffset(-6 * DAY_MS);
  const oldAt = isoOffset(-7 * DAY_MS - MINUTE_MS);
  rows.set("quota-resume/retry/t-r-empty", { attempts: [{ runId: "r1", at: oldAt }] });
  rows.set("quota-resume/retry/t-r-keep", {
    attempts: [
      { runId: "r-old", at: oldAt },
      { runId: "r-recent", at: recentAt },
    ],
  });

  assert.ok((await execute()).skipped);
  assert.equal(rows.has("quota-resume/retry/t-r-empty"), false);
  assert.deepEqual(rows.get("quota-resume/retry/t-r-keep"), {
    attempts: [{ runId: "r-recent", at: recentAt }],
  });
});

test("1 回の実行では切り替えを先に処理してから再実行し、送信は合わせて 3 本まで（上限で飛ばした分は数えない）", async () => {
  rows.set("quota-resume/retry-mode", "on");
  // project 順では ai の再実行候補が先に出ても、切り替えを先に処理することを確かめる
  rows.set("quota-resume/retry/r-lim", {
    attempts: [
      { runId: "x1", at: isoOffset(-2 * HOUR_MS) },
      { runId: "x2", at: isoOffset(-1 * HOUR_MS) },
    ],
  });
  addRetryThread("r-lim", { project: "ai" });
  addRetryThread("r-1", { project: "ai" });
  addRetryThread("r-2", { project: "repo-b" });
  addThread("s-1", { project: "repo-c" });
  addThread("s-2", { project: "repo-d" });

  const first = await execute("quota-resume", undefined, { runId: "mix-1" });
  assert.deepEqual(
    first.value.actions.map((a) => [a.threadId, a.outcome]),
    [
      ["s-1", "sent"],
      ["s-2", "sent"],
      ["r-lim", "retry-limit"],
      ["r-1", "retry-sent"],
    ],
  );
  assert.deepEqual(first.names, [
    "mode",
    "detect",
    "models",
    "config-0",
    "switch-0",
    "config-1",
    "switch-1",
    "retry-0",
    "retry-1",
    "alerts",
  ]);
  const configuredThreads = t3Calls()
    .filter((c) => c.args[1] === "configure")
    .map((c) => c.args[c.args.indexOf("--json") + 1]);
  assert.ok(configuredThreads.every((id) => id === "s-1" || id === "s-2"));

  const second = await execute("quota-resume", undefined, { runId: "mix-2" });
  assert.deepEqual(
    second.value.actions.map((a) => [a.threadId, a.outcome]),
    [
      ["r-lim", "retry-limit"],
      ["r-2", "retry-sent"],
    ],
  );
});
