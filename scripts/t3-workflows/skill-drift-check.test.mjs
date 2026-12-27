import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import {
  copyFileSync, cpSync, mkdirSync, mkdtempSync, realpathSync, rmSync, symlinkSync, writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, beforeEach, test } from "node:test";

const SCRIPT = "scripts/sync-global-skills-for-home.sh";
const SOURCE_ROOT = join(import.meta.dirname, "../..");
const HOME = realpathSync(mkdtempSync(join(tmpdir(), "skill-drift-")));
const REPO = join(HOME, "projects/ai");
const CANONICAL = join(HOME, ".agents/skills");
const ANTIGRAVITY = join(HOME, ".gemini/config/skills");
const PROFILE = join(HOME, ".t3/userdata/providers/antigravity/abc/config");
const REMOTE = join(HOME, "remote.git");

process.env.HOME = HOME;
process.env.GIT_CONFIG_NOSYSTEM = "1";
after(() => rmSync(HOME, { recursive: true, force: true }));

const git = (...args) =>
  execFileSync("git", ["-c", "user.name=t", "-c", "user.email=t@example.com", ...args], { cwd: REPO, stdio: "pipe" });

beforeEach(() => {
  for (const dir of ["projects", ".agents", ".claude", ".gemini", ".t3", "remote.git"]) {
    rmSync(join(HOME, dir), { recursive: true, force: true });
  }
  const skill = join(REPO, ".agents/skills/#kf-global/demo");
  mkdirSync(skill, { recursive: true });
  mkdirSync(join(REPO, "scripts"));
  writeFileSync(join(skill, "SKILL.md"), "demo\n");
  copyFileSync(join(SOURCE_ROOT, SCRIPT), join(REPO, SCRIPT));
  execFileSync("git", ["init", "-q", "--bare", REMOTE]);
  git("init", "-q", "-b", "main");
  git("add", ".");
  git("commit", "-q", "-m", "init");
  git("remote", "add", "origin", REMOTE);
  git("push", "-q", "origin", "main");

  cpSync(skill, join(CANONICAL, "demo"), { recursive: true });
  for (const dir of [join(HOME, ".claude/skills"), ANTIGRAVITY]) {
    mkdirSync(dir, { recursive: true });
    symlinkSync(join(CANONICAL, "demo"), join(dir, "demo"));
  }
  mkdirSync(PROFILE, { recursive: true });
  writeSkillsJson({ entries: [{ path: ANTIGRAVITY }] });
});

const writeSkillsJson = (value) =>
  writeFileSync(join(PROFILE, "skills.json"), typeof value === "string" ? value : JSON.stringify(value));
const removeSkillsJson = () => rmSync(join(PROFILE, "skills.json"));
const drift = () => writeFileSync(join(CANONICAL, "demo/SKILL.md"), "old\n");
const repair = () => writeFileSync(join(CANONICAL, "demo/SKILL.md"), "demo\n");
const runCheck = () => spawnSync("/bin/bash", [join(REPO, SCRIPT), "--check"], { encoding: "utf8" });

// 同期スクリプト: T3 の Antigravity プロファイルの合否

test("skills.json が Antigravity の skill 置き場を指せば合格する", () => {
  const result = runCheck();
  assert.equal(result.status, 0, result.stderr);
  assert.match(result.stdout, /^OK:/m);
});

test("skills.json がなくても symlink が正しければ合格する", () => {
  removeSkillsJson();
  symlinkSync(ANTIGRAVITY, join(PROFILE, "skills"));
  assert.equal(runCheck().status, 0);
});

test("複数の entries のどれかが正しければ合格する", () => {
  writeSkillsJson({ entries: [{ path: "/nonexistent" }, { path: ANTIGRAVITY }] });
  assert.equal(runCheck().status, 0);
});

for (const [name, content] of [
  ["壊れている", "{"],
  ["別の場所だけを指す", { entries: [{ path: "/tmp" }] }],
  ["改行の後ろだけ正しい path を指す", { entries: [{ path: `/nonexistent\n${ANTIGRAVITY}` }] }],
  ["path が空", { entries: [{ path: "" }] }],
  ["path が文字列でない", { entries: [{ path: 1 }] }],
  ["entries が配列でない", { entries: { path: ANTIGRAVITY } }],
  ["entries がない", {}],
]) {
  test(`skills.json が${name}なら NG になる`, () => {
    writeSkillsJson(content);
    const result = runCheck();
    assert.equal(result.status, 1);
    assert.match(result.stderr, /T3 の Antigravity プロファイル/);
  });
}

test("skills.json も symlink もなければ NG になる", () => {
  removeSkillsJson();
  assert.equal(runCheck().status, 1);
});

// workflow: T3 の実行役を小さな代用品に置き換え、実物の同期スクリプトで流す

let definition;
// yield* された呼び出しを runWorkflow へ渡し、その結果を戻す
const call = (kind, build) =>
  function* (...args) {
    return yield { kind, ...build(...args) };
  };
globalThis.Schema = new Proxy({}, { get: () => () => ({}) });
globalThis.Option = { isNone: (option) => option === undefined };
globalThis.Effect = { fn: (body) => body, promise: (run) => ({ run }) };
globalThis.T3 = {
  Tick: {},
  daily: (time) => ({ daily: time }),
  workflow: (name, options, body) => (definition = { name, options, body }),
  step: { try: call("step", (name, _options, effect) => ({ name, effect })) },
  sleep: call("sleep", (name, duration) => ({ name, duration })),
  ask: call("ask", (name, options) => ({ name, options })),
  title: call("title", (text) => ({ text })),
  stop: call("stop", (reason) => ({ reason })),
};
await import("./skill-drift-check.ts");

// 本体の yield* を 1 つずつ実行し、呼ばれた部品と終わり方を返す
async function runWorkflow({ onSleep = () => {}, answer, breakStep } = {}) {
  const calls = [];
  const perform = async (call) => {
    calls.push(call);
    if (call.kind === "step") {
      if (call.name === breakStep) return { outcome: "failed", reason: "secret output" };
      return { outcome: "done", value: await call.effect.run() };
    }
    if (call.kind === "sleep") return onSleep();
    if (call.kind === "ask") return answer?.(call.options);
  };
  const body = definition.body({ scheduledAt: "2026-12-27T00:30:00.000Z" });
  let next = body.next();
  while (!next.done) {
    if (next.value.kind === "stop") return { calls, stopped: next.value.reason };
    next = body.next(await perform(next.value));
  }
  return { calls, value: next.value };
}
const names = (calls) => calls.filter((call) => call.name).map((call) => call.name);
const question = (calls) => calls.find((call) => call.kind === "ask")?.options;

test("毎日 9:30 に 1 つずつ動く", () => {
  assert.deepEqual(definition.options.triggers, [{ daily: "09:30" }]);
  assert.equal(definition.options.concurrency, 1);
});

test("一致なら質問を出さずに終わる", async () => {
  const { calls, value } = await runWorkflow();
  assert.equal(value.status, "ok");
  assert.deepEqual(names(calls), ["check-1"]);
});

test("15 分のあいだに直れば質問を出さない", async () => {
  drift();
  const { calls, value } = await runWorkflow({ onSleep: repair });
  assert.equal(value.status, "ok");
  assert.deepEqual(names(calls), ["check-1", "recheck-wait", "check-2"]);
});

test("ずれたままなら内容を付けて質問し、答えがなければ終わる", async () => {
  drift();
  const { calls, stopped } = await runWorkflow();
  const asked = question(calls);
  assert.match(asked.title, /ずれ 1 件/);
  assert.match(asked.data.lines[0], /^NG: ~\/\.agents\/skills\/demo /);
  assert.ok(!JSON.stringify(asked).includes(HOME));
  assert.ok(stopped);
});

test("再検査を選ぶと検査し直した結果で終わる", async () => {
  drift();
  const { value } = await runWorkflow({
    answer: ({ choices }) => (repair(), { value: { choice: choices[0] } }),
  });
  assert.equal(value.status, "ok");
});

test("今日は閉じるを選ぶと再検査せずに終わる", async () => {
  drift();
  const { calls, stopped } = await runWorkflow({ answer: ({ choices }) => ({ value: { choice: choices[1] } }) });
  assert.ok(stopped);
  assert.ok(!names(calls).includes("check-3"));
});

test("main から消えた skill の残りもずれとして知らせる", async () => {
  mkdirSync(join(CANONICAL, "removed"));
  const { calls } = await runWorkflow();
  assert.match(question(calls).data.lines[0], /^WARN: removed /);
});

test("知らせる行は 20 行・200 字までに切り、件数は全部を数える", async () => {
  for (let i = 0; i < 25; i++) mkdirSync(join(CANONICAL, `${"x".repeat(220)}${i}`));
  const { data } = question((await runWorkflow()).calls);
  assert.equal(data.lines.length, 20);
  assert.ok(data.lines.every((line) => line.length <= 200));
  assert.equal(data.total, 25);
});

for (const [name, breakIt, reason] of [
  ["fetch できない", () => rmSync(REMOTE, { recursive: true }), /fetch 失敗/],
  ["検査スクリプトが編集中", () => writeFileSync(join(REPO, SCRIPT), "echo OK: fake\n"), /古い、または編集中/],
  [
    "検査が途中で落ちる",
    () => {
      writeFileSync(join(REPO, SCRIPT), "echo secret output >&2; exit 1\n");
      git("commit", "-qam", "break");
      git("push", "-q", "origin", "main");
    },
    /想定外の出力（終了コード 1）/,
  ],
]) {
  test(`${name}ときは一致とみなさず、理由だけを知らせる`, async () => {
    breakIt();
    const { calls } = await runWorkflow();
    const asked = question(calls);
    assert.equal(asked.data.status, "failed");
    assert.match(asked.title, reason);
    assert.doesNotMatch(JSON.stringify(asked), /secret output|fake/);
  });
}

test("T3 サーバーの環境変数を検査スクリプトへ渡さない", async () => {
  process.env.T3_TEST_SECRET = "leaked";
  writeFileSync(
    join(REPO, SCRIPT),
    'echo "NG: [${T3_TEST_SECRET:-unset}] [${HOME:+home}]" >&2; echo "1 件の不一致" >&2; exit 1\n',
  );
  git("commit", "-qam", "print env");
  git("push", "-q", "origin", "main");
  const { calls } = await runWorkflow();
  delete process.env.T3_TEST_SECRET;
  assert.deepEqual(question(calls).data.lines, ["NG: [unset] [home]"]);
});

test("step 自体の失敗も検査失敗として知らせる", async () => {
  drift();
  const asked = question((await runWorkflow({ breakStep: "check-2" })).calls);
  assert.equal(asked.data.status, "failed");
  assert.doesNotMatch(JSON.stringify(asked), /secret output/);
});
