import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import {
  copyFileSync, cpSync, existsSync, mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, symlinkSync,
  writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { beforeEach, test } from "node:test";

const SCRIPT = "scripts/sync-global-skills-for-home.sh";
const MODEL_SCRIPT =
  ".agents/skills/#kf-global-commands/kf-g-command-do-t3-orchestrator/scripts/check_model_availability.py";
const SOURCE_ROOT = join(import.meta.dirname, "../..");
const HOME = realpathSync(mkdtempSync(join(tmpdir(), "skill-drift-")));
const REPO = join(HOME, "projects/ai");
const CANONICAL = join(HOME, ".agents/skills");
const ANTIGRAVITY = join(HOME, ".gemini/config/skills");
const PROFILE = join(HOME, ".t3/userdata/providers/antigravity/abc/config");
const REMOTE = join(HOME, "remote.git");
const BIN = join(HOME, "bin");
const NPX_LOG = join(HOME, "npx.log");

process.env.HOME = HOME;
process.env.PATH = `${BIN}:${process.env.PATH}`;
process.env.SSH_AUTH_SOCK = "agent-socket";
process.env.GIT_CONFIG_NOSYSTEM = "1";
// after() は、テストを名前で絞ると、下の await import の間に先に走ることがある
process.on("exit", () => rmSync(HOME, { recursive: true, force: true }));

const git = (...args) =>
  execFileSync("git", ["-c", "user.name=t", "-c", "user.email=t@example.com", ...args], { cwd: REPO, stdio: "pipe" });

beforeEach(() => {
  for (const dir of ["projects", ".agents", ".claude", ".gemini", ".t3", "remote.git", "bin", "npx.log", ".local"]) {
    rmSync(join(HOME, dir), { recursive: true, force: true });
  }
  const skill = join(REPO, ".agents/skills/#kf-global/demo");
  mkdirSync(skill, { recursive: true });
  mkdirSync(join(REPO, "scripts"));
  writeFileSync(join(skill, "SKILL.md"), "demo\n");
  copyFileSync(join(SOURCE_ROOT, SCRIPT), join(REPO, SCRIPT));
  mkdirSync(join(REPO, MODEL_SCRIPT, ".."), { recursive: true });
  writeFileSync(join(REPO, MODEL_SCRIPT), modelScript());
  // 既定の npx は何も直さない
  mkdirSync(BIN);
  fakeNpx("exit 0");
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
const fakeNpx = (body) =>
  writeFileSync(
    join(BIN, "npx"),
    `#!/bin/bash\necho "$* ssh=\${SSH_AUTH_SOCK:-unset}" >> "${NPX_LOG}"\n${body}\n`,
    { mode: 0o755 },
  );
const npxRepairs = () => fakeNpx(`printf 'demo\\n' > "${CANONICAL}/demo/SKILL.md"`);
const row = (provider, model, weeklyRemainingPercent, available = true) => ({
  provider, model, weeklyRemainingPercent, available,
});
const claude = (...args) => row("claudeAgent", "claude-haiku-5-5", ...args);
const gemini = (...args) => row("antigravity", "gemini-helium", ...args);
function modelScript(report = { failOpen: false, results: [claude(31), gemini(24)] }) {
  return `print(${JSON.stringify(JSON.stringify(report))})\n`;
}
// main のモデル確認スクリプトだけを替える。手元の checkout には残さない
const pushModelScript = (body) => {
  writeFileSync(join(REPO, MODEL_SCRIPT), body);
  git("commit", "-qam", "model script");
  git("push", "-q", "origin", "main");
  git("reset", "-q", "--hard", "HEAD~1");
};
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
  agent: { try: call("agent", (name, options) => ({ name, options })) },
  sleep: call("sleep", (name, duration) => ({ name, duration })),
  ask: call("ask", (name, options) => ({ name, options })),
  title: call("title", (text) => ({ text })),
  stop: call("stop", (reason) => ({ reason })),
};
await import("./skill-drift-check.ts");

// 本体の yield* を 1 つずつ実行し、呼ばれた部品と終わり方を返す
async function runWorkflow({ onSleep = () => {}, onAgent = () => {}, answer, breakStep } = {}) {
  const calls = [];
  const perform = async (call) => {
    calls.push(call);
    if (call.kind === "step") {
      if (call.name === breakStep) return { outcome: "failed", reason: "secret output" };
      call.value = await call.effect.run();
      return { outcome: "done", value: call.value };
    }
    if (call.kind === "sleep") return onSleep();
    if (call.kind === "agent") {
      return onAgent(call.options) ?? { outcome: "failed", reason: "secret output" };
    }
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
const started = (calls) => calls.find((call) => call.kind === "agent")?.options;
const TO_MODEL = ["check-1", "recheck-wait", "check-2", "sync", "pick-model"];
const TO_REPAIR = [...TO_MODEL, "repair", "check-3"];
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

test("同期スクリプトで直れば AI を起動しない", async () => {
  drift();
  npxRepairs();
  const { calls, value } = await runWorkflow();
  assert.equal(value.status, "ok");
  assert.deepEqual(names(calls), ["check-1", "recheck-wait", "check-2", "sync"]);
  assert.equal(
    readFileSync(NPX_LOG, "utf8"),
    "-y skills@1.12.2 add melumuccu/ai -g -a claude-code antigravity -s * -y ssh=unset\n",
  );
});

test("同期で直らなければ AI を 1 回起動し、AI の返事によらず検査し直す", async () => {
  drift();
  const { calls, value } = await runWorkflow({ onAgent: repair });
  assert.equal(value.status, "ok");
  assert.deepEqual(names(calls), TO_REPAIR);
  const { project, runtimeMode, timeout, brief } = started(calls);
  assert.deepEqual({ project, runtimeMode, timeout }, {
    project: join(HOME, "hq"),
    runtimeMode: "full-access",
    timeout: "30 minutes",
  });
  assert.doesNotMatch(brief, /demo|undefined|\\`/);
});

test("AI でも直らなければ内容を付けて質問し、答えがなければ終わる", async () => {
  drift();
  const { calls, stopped } = await runWorkflow();
  assert.deepEqual(names(calls), [...TO_REPAIR, "report"]);
  const asked = question(calls);
  assert.match(asked.title, /ずれ 1 件/);
  assert.match(asked.data.lines[0], /^NG: ~\/\.agents\/skills\/demo /);
  assert.equal(asked.data.repairModel, "claude-haiku-5-5");
  assert.doesNotMatch(JSON.stringify(asked), /secret output/);
  assert.ok(!JSON.stringify(asked).includes(HOME));
  assert.ok(stopped);
});

test("AI が直ったと返しても、ずれが残っていれば質問する", async () => {
  drift();
  const onAgent = () => ({ outcome: "done", value: { fixed: true, reported: false } });
  const { calls } = await runWorkflow({ onAgent });
  assert.deepEqual(names(calls), [...TO_REPAIR, "report"]);
  assert.match(question(calls).title, /ずれ 1 件/);
});

test("再検査を選ぶと検査し直した結果で終わる", async () => {
  drift();
  const { calls, value } = await runWorkflow({
    answer: ({ choices }) => (repair(), { value: { choice: choices[0] } }),
  });
  assert.equal(value.status, "ok");
  assert.equal(names(calls).at(-1), "check-after-ask");
  assert.equal(new Set(names(calls)).size, names(calls).length);
});

test("今日は閉じるを選ぶと再検査せずに終わる", async () => {
  drift();
  const { calls, stopped } = await runWorkflow({ answer: ({ choices }) => ({ value: { choice: choices[1] } }) });
  assert.ok(stopped);
  assert.ok(!names(calls).includes("check-after-ask"));
});

for (const [name, results, expected] of [
  ["週の残量が多いほう", [claude(20), gemini(60)], "gemini-helium"],
  ["同じ残量なら Claude", [claude(40), gemini(40)], "claude-haiku-5-5"],
  ["残量が多くても使えないモデルは外す", [claude(90, false), gemini(10)], "gemini-helium"],
  ["残量が分からないモデルは後ろに回す", [claude(null), gemini(1)], "gemini-helium"],
  ["リセット済み（100%）", [claude(100), gemini(99)], "claude-haiku-5-5"],
]) {
  test(`モデル選び: ${name}`, async () => {
    drift();
    pushModelScript(modelScript({ failOpen: false, results }));
    assert.equal(started((await runWorkflow()).calls).model.model, expected);
  });
}

test("同じモデル名でも、別のサービスの残量は使わない", async () => {
  drift();
  pushModelScript(
    modelScript({ failOpen: false, results: [row("antigravity", "claude-haiku-5-5", 90), claude(10), gemini(20)] }),
  );
  assert.equal(started((await runWorkflow()).calls).model.model, "gemini-helium");
});

for (const [name, body] of [
  ["両方使えない", modelScript({ failOpen: false, results: [claude(3, false), gemini(0, false)] })],
  ["両方とも残量が分からない", modelScript({ failOpen: false, results: [claude(null), gemini(null)] })],
  ["残量を取れなかった", modelScript({ failOpen: true, results: [claude(50), gemini(50)] })],
  ["スクリプトが失敗した", "import sys; print('secret output'); sys.exit(1)\n"],
  ["結果が壊れている", "print('secret output')\n"],
]) {
  test(`${name}ときは AI を起動せず質問する`, async () => {
    drift();
    pushModelScript(body);
    const { calls } = await runWorkflow();
    assert.deepEqual(names(calls), [...TO_MODEL, "report"]);
    assert.equal(question(calls).data.repairModel, "使える AI なし");
    assert.doesNotMatch(JSON.stringify(question(calls)), /secret output/);
  });
}

test("モデル確認には候補だけを渡し、SSH の鍵を渡さない", async () => {
  drift();
  const log = join(HOME, "remote.git/args");
  pushModelScript(
    `import os, sys\nopen(${JSON.stringify(log)}, "w").write(" ".join(sys.argv[1:]) + " ssh=" + os.environ.get("SSH_AUTH_SOCK", "unset"))\n`,
  );
  await runWorkflow();
  assert.equal(
    readFileSync(log, "utf8"),
    "--role worker claudeAgent:claude-haiku-5-5 antigravity:gemini-helium ssh=unset",
  );
});

test("選ぶ Claude は、許可一覧にある最新の Haiku", async () => {
  drift();
  const allowed = readFileSync(join(SOURCE_ROOT, MODEL_SCRIPT), "utf8").matchAll(/"claude-haiku-(\d+)-(\d+)"/g);
  const [latest] = [...allowed].sort((a, b) => b[1] - a[1] || b[2] - a[2]);
  assert.equal(`"${started((await runWorkflow()).calls).model.model}"`, latest[0]);
});

test("実物のモデル確認スクリプトの出力から、週の残量が多いほうを選ぶ", async () => {
  drift();
  pushModelScript(readFileSync(join(SOURCE_ROOT, MODEL_SCRIPT), "utf8"));
  const now = Date.now();
  const window = (id, kind, usedPercent) => ({
    id, kind, usedPercent, resetsAt: new Date(now + 3_600_000).toISOString(),
  });
  const account = (driver, windows) => ({
    id: `x:${driver}`, driver, limits: { checkedAt: new Date(now).toISOString(), windows },
  });
  const usage = {
    accounts: [
      account("claudeAgent", [window("five_hour", "session", 0), window("seven_day", "weekly", 70)]),
      account("antigravity", [window("gemini-5h", "session", 50), window("gemini-weekly", "weekly", 45)]),
    ],
  };
  mkdirSync(join(HOME, ".local/bin"), { recursive: true });
  writeFileSync(join(HOME, ".local/bin/t3"), `#!/bin/sh\necho '${JSON.stringify(usage)}'\n`, { mode: 0o755 });
  const { calls } = await runWorkflow();
  assert.equal(started(calls).model.model, "gemini-helium");
  assert.deepEqual(calls.find((call) => call.name === "pick-model").value, {
    key: "gemini",
    weeklyRemainingPercent: 55,
  });
});

test("skills の版は、同期スクリプトと AI への指示文でそろっている", async () => {
  drift();
  const [, pinned] = readFileSync(join(SOURCE_ROOT, SCRIPT), "utf8").match(/^SKILLS_CLI="(skills@[\d.]+)"$/m);
  const { brief } = started((await runWorkflow()).calls);
  assert.deepEqual([...new Set(brief.match(/skills@[\d.]+/g))], [pinned]);
});

test("AI への指示文は、同期スクリプトを動かす前に origin/main と照合させる", async () => {
  drift();
  const { brief } = started((await runWorkflow()).calls);
  const steps = [
    "`git -C ~/projects/ai fetch -q origin main`",
    `\`git -C ~/projects/ai diff --quiet origin/main -- ${SCRIPT}\``,
    `\`bash ~/projects/ai/${SCRIPT} --check\``,
    `だったときだけ、同期する: \`bash ~/projects/ai/${SCRIPT}\``,
  ];
  const positions = steps.map((step) => brief.indexOf(step));
  assert.ok(!positions.includes(-1), JSON.stringify(positions));
  assert.deepEqual(positions, positions.toSorted((a, b) => a - b));
  // 同期スクリプトを動かす指示は、照合のあとの 2 か所だけ
  assert.equal(brief.split(`bash ~/projects/ai/${SCRIPT}`).length - 1, 2);
  // npx には SSH の鍵の窓口を渡さない
  assert.doesNotMatch(brief, /(?<!env -u SSH_AUTH_SOCK )npx /);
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
  test(`${name}とき、一致とみなさず、理由だけを知らせる`, async () => {
    breakIt();
    const { calls } = await runWorkflow();
    const asked = question(calls);
    assert.equal(asked.data.status, "failed");
    assert.match(asked.title, reason);
    // 同期は試さず、AI は起動する
    assert.deepEqual(names(calls), [...TO_REPAIR.filter((step) => step !== "sync"), "report"]);
    assert.doesNotMatch(JSON.stringify(asked), /secret output|fake/);
  });
}

test("T3 サーバーの環境変数を検査スクリプトへ渡さない", async () => {
  process.env.T3_TEST_SECRET = "leaked";
  writeFileSync(
    join(REPO, SCRIPT),
    'echo "NG: [${T3_TEST_SECRET:-unset}] [${HOME:+home}] [${SSH_AUTH_SOCK}]" >&2; echo "1 件の不一致" >&2; exit 1\n',
  );
  git("commit", "-qam", "print env");
  git("push", "-q", "origin", "main");
  const { calls } = await runWorkflow();
  delete process.env.T3_TEST_SECRET;
  assert.deepEqual(question(calls).data.lines, ["NG: [unset] [home] [agent-socket]"]);
});

for (const [step, expected] of [
  ["check-2", [...TO_REPAIR.filter((name) => name !== "sync"), "report"]],
  ["sync", [...TO_REPAIR, "report"]],
  ["pick-model", [...TO_MODEL, "report"]],
  ["check-3", [...TO_REPAIR, "report"]],
]) {
  test(`${step} の step 自体が失敗しても止まらず、質問まで進む`, async () => {
    drift();
    const { calls } = await runWorkflow({ breakStep: step });
    assert.deepEqual(names(calls), expected);
    assert.doesNotMatch(JSON.stringify(question(calls)), /secret output/);
  });
}

test("同期が時間切れなら、孫プロセスごと止める", async (t) => {
  drift();
  const late = join(HOME, "remote.git/late");
  fakeNpx(`sleep 3; touch "${late}"`);
  const { setTimeout: realSetTimeout } = globalThis;
  // 5 分の制限時間だけを縮める
  t.mock.method(globalThis, "setTimeout", (fn, ms, ...args) => realSetTimeout(fn, ms === 300_000 ? 1000 : ms, ...args));
  pushModelScript("raise SystemExit(1)\n");
  const { calls } = await runWorkflow();
  assert.equal(question(calls).data.reason, "時間切れ（終了コード なし）");
  await new Promise((resolve) => realSetTimeout(resolve, 2500));
  assert.equal(existsSync(late), false);
});
