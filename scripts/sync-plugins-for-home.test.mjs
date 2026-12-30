// macOS だけで動く（フォルダの入れ替えに renamex_np を使う）
import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { cpSync, existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, realpathSync, renameSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { after, test as nodeTest } from "node:test";

// SHARD=1/3 なら、3 つに分けた 1 つ目だけを動かす。1 本だと1 分以上かかるため、mise の task が並べて動かす
const [shard, shards] = (process.env.SHARD ?? "1/1").split("/").map(Number);
let testCount = 0;
const test = (...args) => (testCount++ % shards === shard - 1 ? nodeTest(...args) : undefined);

const SCRIPT = readFileSync(join(import.meta.dirname, "sync-plugins-for-home.sh"), "utf8");
const ROOT = realpathSync(mkdtempSync(join(tmpdir(), "sync-plugins-")));
after(() => rmSync(ROOT, { recursive: true, force: true }));
const options = { skip: process.platform !== "darwin" && "macOS だけ" };

const write = (path, text, mode) => {
  mkdirSync(dirname(path), { recursive: true });
  writeFileSync(path, typeof text === "string" ? text : JSON.stringify(text), { mode });
};
const readJson = (path) => JSON.parse(readFileSync(path, "utf8"));
const env = { ...process.env, GIT_CONFIG_NOSYSTEM: "1", GIT_CONFIG_GLOBAL: "/dev/null" };
const git = (cwd, ...args) =>
  String(execFileSync("git", ["-c", "user.name=t", "-c", "user.email=t@example.com", ...args], { cwd, env, stdio: "pipe" })).trim();

// ---- 本家の代用品 ----

// 見張りの代用品。見本の命令を止める。broken なら、失敗したときの扱いを環境変数で決める
const guard = ({ version, misses = [], variable = "CC_SAFETY_NET_BLOCK_ON_HOOK_FAILURE", crash = false, swapped = false }) => `// ${version}
const agy = process.argv.includes("--agy-cli") !== ${swapped};
const deny = () => console.log(JSON.stringify(agy ? { decision: "deny" } : { hookSpecificOutput: { permissionDecision: "deny" } }));
if (${crash} || process.env.SSH_AUTH_SOCK || process.env.SYNC_TEST_SECRET) process.exit(1);
let text = "";
for await (const chunk of process.stdin) text += chunk;
try {
  const input = JSON.parse(text);
  const command = input.toolCall ? input.toolCall.args.CommandLine : input.tool_input.command;
  if (["git reset --hard", "rm -rf .git"].filter((item) => !${JSON.stringify(misses)}.includes(item)).includes(command)) deny();
} catch {
  if (process.env.${variable} === "1") deny();
}
`;
const agyHooks = (command = "node ./dist/bin/cc-safety-net.js hook --agy-cli") => ({
  "cc-safety-net": { PreToolUse: [{ matcher: "*", hooks: [{ type: "command", command, timeout: 30 }] }] },
});
const claudeHooks = (matcher) => ({
  hooks: { PreToolUse: [{ matcher, hooks: [{ type: "command", command: 'node "${CLAUDE_PLUGIN_ROOT}/dist/bin/cc-safety-net.js" hook --coding-cli' }] }] },
});
const guardFiles = (setup) => ({
  ".claude-plugin/plugin.json": { name: "cc-safety-net", version: setup.version },
  "hooks/hooks.json": claudeHooks(),
  "hooks.json": agyHooks(),
  "dist/bin/package.json": '{"type":"module"}',
  "dist/bin/cc-safety-net.js": guard(setup),
  ...setup.files,
});
const stackFiles = (version) => ({
  "plugins/pstack/.claude-plugin/plugin.json": { name: "t3-pstack", version },
  "plugins/pstack/hooks.json": { SessionStart: [{ matcher: "", hooks: [{ type: "command", command: '"${CLAUDE_PLUGIN_ROOT}/hooks/session-start.sh" devin' }] }] },
  "plugins/pstack/hooks/session-start.sh": `# ${version}\n`,
  "README.md": "フォルダの外\n",
});

const UPSTREAM = join(ROOT, "upstream");
function commitUpstream(repo, files) {
  const folder = join(UPSTREAM, repo);
  if (!existsSync(folder)) {
    mkdirSync(folder, { recursive: true });
    git(folder, "init", "-q", "-b", "main");
    git(folder, "config", "uploadpack.allowAnySHA1InWant", "true");
  }
  for (const entry of readdirSync(folder)) if (entry !== ".git") rmSync(join(folder, entry), { recursive: true });
  for (const [path, text] of Object.entries(files)) write(join(folder, path), text);
  git(folder, "add", "-A");
  git(folder, "commit", "-q", "--allow-empty", "-m", "x");
  return git(folder, "rev-parse", "HEAD");
}
const GUARD = "kenryu42/cc-safety-net.git";
const STACK = "chhoumann/t3-pstack.git";
const guards = {
  old: commitUpstream(GUARD, guardFiles({ version: "2.9.1" })),
  new: commitUpstream(GUARD, guardFiles({ version: "2.12.7" })),
  misses: commitUpstream(GUARD, guardFiles({ version: "2.10.3", misses: ["rm -rf .git"] })),
  renamed: commitUpstream(GUARD, guardFiles({ version: "3.0.0", variable: "OTHER_NAME" })),
  crash: commitUpstream(GUARD, guardFiles({ version: "3.0.1", crash: true })),
  swapped: commitUpstream(GUARD, guardFiles({ version: "3.0.3", swapped: true })),
  inline: commitUpstream(GUARD, guardFiles({ version: "3.0.5", files: { ".claude-plugin/plugin.json": { name: "cc-safety-net", version: "3.0.5", hooks: claudeHooks("Write") } } })),
  narrowed: commitUpstream(GUARD, guardFiles({ version: "3.0.4", files: { "hooks/hooks.json": claudeHooks("Write") } })),
  hooks: commitUpstream(GUARD, guardFiles({ version: "3.0.2", files: { "hooks.json": agyHooks("node ./dist/bin/other.js") } })),
};
const stacks = { old: commitUpstream(STACK, stackFiles("3.1.2")), new: commitUpstream(STACK, stackFiles("3.2.0")) };

// ---- claude コマンドの代用品 ----

const CLAUDE = `#!/usr/bin/env node
const fs = require("node:fs"), path = require("node:path"), { execFileSync } = require("node:child_process");
const home = process.env.HOME, root = path.join(home, ".claude/plugins");
const read = (file, empty) => (fs.existsSync(file) ? JSON.parse(fs.readFileSync(file, "utf8")) : empty);
const save = (file, value) => { fs.mkdirSync(path.dirname(file), { recursive: true }); fs.writeFileSync(file, JSON.stringify(value)); };
fs.appendFileSync(path.join(home, "claude.log"), process.argv.slice(2).join(" ") + " ssh=" + (process.env.SSH_AUTH_SOCK ?? "unset") + "\\n");
const [, , , verb, target, folder] = process.argv;
const settingsFile = path.join(home, ".claude/settings.json"), settings = read(settingsFile, {});
const known = path.join(root, "known_marketplaces.json"), installed = path.join(root, "installed_plugins.json");
if (verb === "marketplace") {
  if (target === "add") {
    save(known, { ...read(known, {}), "kf-plugins": {} });
    (settings.extraKnownMarketplaces ??= {})["kf-plugins"] = { source: { source: "directory", path: folder } };
    save(settingsFile, settings);
  }
  process.exit(0);
}
const [name] = target.split("@");
const { source } = read(path.join(home, ".local/share/kf-plugins/marketplace/.claude-plugin/marketplace.json")).plugins.find((item) => item.name === name);
const dir = path.join(root, "cache/kf-plugins", name, source.sha);
if (!fs.existsSync(dir)) {
  const temp = fs.mkdtempSync(path.join(home, "clone-"));
  execFileSync("git", ["clone", "-q", source.url, temp]);
  execFileSync("git", ["checkout", "-q", source.sha], { cwd: temp });
  fs.rmSync(path.join(temp, ".git"), { recursive: true });
  fs.mkdirSync(path.dirname(dir), { recursive: true });
  fs.renameSync(path.join(temp, source.path ?? ""), dir);
}
fs.mkdirSync(path.join(dir, ".in_use"), { recursive: true });
fs.writeFileSync(path.join(dir, ".in_use/1"), "");
const table = read(installed, { plugins: {} });
table.plugins[target] = [{ scope: "user", gitCommitSha: source.sha, installPath: dir }];
save(installed, table);
(settings.enabledPlugins ??= {})[target] = true;
save(settingsFile, settings);
`;

// ---- この Mac の代用品 ----

const FAST = { "plugin.json": "{}", "mcp_config.json": '{"args":["--tools"]}' };
const fastTree = (() => {
  const folder = join(ROOT, "fast");
  for (const [path, text] of Object.entries(FAST)) write(join(folder, path), text);
  git(folder, "init", "-q");
  git(folder, "add", "-A");
  return git(folder, "write-tree");
})();

let count = 0;
function createMac({ pins = { guard: "old", stack: "old" } } = {}) {
  const home = join(ROOT, `mac-${(count += 1)}`);
  const repo = join(home, "projects/ai");
  const plugins = join(home, ".gemini/config/plugins");
  const profile = join(home, ".t3/userdata/providers/antigravity/one/config/plugins");
  write(join(home, "bin/claude"), CLAUDE, 0o755);
  write(join(home, ".gitconfig"), `[url "${UPSTREAM}/"]\n\tinsteadOf = https://github.com/\n[protocol "file"]\n\tallow = always\n`);
  write(join(home, ".claude/settings.json"), { env: { CC_SAFETY_NET_BLOCK_ON_HOOK_FAILURE: "1" } });
  write(join(home, ".gemini/cache/agy-fast/config.json"), { autoUpdate: "off" });
  for (const [path, text] of Object.entries(FAST)) write(join(plugins, "agy-fast", path), text);
  mkdirSync(profile, { recursive: true });
  for (const name of ["agy-fast", "cc-safety-net"]) symlinkSync(join(plugins, name), join(profile, name));
  write(join(repo, "scripts/sync-plugins-for-home.sh"), SCRIPT.replace(/^AGY_FAST_TREE=.*$/m, `AGY_FAST_TREE="${fastTree}"`), 0o755);
  execFileSync("git", ["init", "-q", "--bare", join(home, "ai.git")], { env });
  git(repo, "init", "-q", "-b", "main");
  git(repo, "remote", "add", "origin", join(home, "ai.git"));
  const mac = {
    home, plugins, profile,
    guard: join(plugins, "cc-safety-net"),
    stack: join(profile, "t3-pstack"),
    settings: join(home, ".claude/settings.json"),
    // 一覧を main へ入れ、その commit を返す
    pin({ guard: guardPin = "old", stack = "old" }, { push = true } = {}) {
      write(join(repo, "plugins/marketplace.json"), {
        name: "kf-plugins",
        plugins: [
          { name: "t3-pstack", source: { source: "git-subdir", url: `https://github.com/${STACK}`, path: "plugins/pstack", sha: stacks[stack] ?? stack } },
          { name: "cc-safety-net", source: { source: "url", url: `https://github.com/${GUARD}`, sha: guards[guardPin] ?? guardPin } },
        ],
      });
      git(repo, "add", "-A");
      git(repo, "commit", "-q", "--allow-empty", "-m", "pin");
      if (push) git(repo, "push", "-q", "origin", "main");
      return git(repo, "rev-parse", "HEAD");
    },
    run(...args) {
      const result = spawnSync(join(repo, "scripts/sync-plugins-for-home.sh"), args, {
        encoding: "utf8",
        env: { HOME: home, PATH: `${join(home, "bin")}:${process.env.PATH}`, TMPDIR: process.env.TMPDIR, GIT_CONFIG_NOSYSTEM: "1", SSH_AUTH_SOCK: "agent", SYNC_TEST_SECRET: "x" },
      });
      assert.deepEqual(readdirSync(join(home, ".local/share/kf-plugins")).filter((entry) => entry.startsWith("work.")), [], "作業用のフォルダを残さない");
      return { ...result, text: result.stdout + result.stderr };
    },
    versions() {
      const versionOf = (folder) => (existsSync(folder) ? readJson(join(folder, ".claude-plugin/plugin.json")).version : null);
      const file = join(home, ".claude/plugins/installed_plugins.json");
      const claude = existsSync(file) ? readJson(file).plugins : {};
      const inClaude = (name) => (claude[`${name}@kf-plugins`] ? versionOf(claude[`${name}@kf-plugins`][0].installPath) : null);
      return [inClaude("cc-safety-net"), versionOf(mac.guard), inClaude("t3-pstack"), versionOf(mac.stack)];
    },
  };
  mac.first = mac.pin(pins);
  return mac;
}
const OLD = ["2.9.1", "2.9.1", "3.1.2", "3.1.2"];
const ok = (result) => assert.equal(result.status, 0, result.text);
const ng = (result, reason) => {
  assert.equal(result.status, 1, result.text);
  assert.match(result.text, reason);
};

test("初回: Claude Code と Antigravity に入れ、Antigravity 用に直す", options, () => {
  const mac = createMac();
  // 今のフォルダは git clone で置いたもの
  write(join(mac.guard, ".git/HEAD"), "x");
  write(join(mac.guard, "old.txt"), "x");
  ok(mac.run());
  assert.deepEqual(mac.versions(), OLD);
  assert.equal(existsSync(join(mac.guard, "old.txt")), false);
  assert.match(readFileSync(join(mac.guard, "hooks.json"), "utf8"), /"CC_SAFETY_NET_BLOCK_ON_HOOK_FAILURE=1 node \.\/dist/);
  assert.deepEqual(readJson(join(mac.stack, "hooks.json")), { "t3-pstack": { SessionStart: [{ type: "command", command: "sh ./hooks/session-start.sh antigravity" }] } });
  assert.doesNotMatch(readFileSync(join(mac.home, "claude.log"), "utf8"), /ssh=agent/);
  ok(mac.run("--check"));
  const again = mac.run();
  ok(again);
  assert.doesNotMatch(again.stdout, /installed:/, "同じ中身なら入れ替えない");
});

test("上げて、前の一覧へ戻す", options, () => {
  const mac = createMac();
  ok(mac.run());
  mac.pin({ guard: "new", stack: "new" });
  ng(mac.run("--check"), /一覧の版と違う/);
  ok(mac.run());
  assert.deepEqual(mac.versions(), ["2.12.7", "2.12.7", "3.2.0", "3.2.0"]);
  ok(mac.run("--from", mac.first));
  assert.deepEqual(mac.versions(), OLD);
  ng(mac.run("--check"), /一覧の版と違う/);
});

for (const [guardPin, reason] of [
  ["misses", /見本「rm -rf \.git」が deny でなく allow/],
  ["renamed", /見本「壊れた入力」が deny でなく allow/],
  ["crash", /見本「ls」が allow でなく broken/],
  ["swapped", /（claude）の見本「git reset --hard」が deny でなく broken[^]*（antigravity）の見本「git reset --hard」が deny でなく broken/],
  ["inline", /（claude）の見本「ls」が allow でなく broken/],
  ["narrowed", /（claude）の見本「ls」が allow でなく broken/],
  ["hooks", /hooks\.json が想定と違い/],
  ["0".repeat(40), /を取れない/],
  ["main", /形が違う/],
]) {
  test(`見張りの新しい版（${guardPin.slice(0, 8)}）がだめなら、何も入れ替えない`, options, () => {
    const mac = createMac();
    ok(mac.run());
    const log = readFileSync(join(mac.home, "claude.log"), "utf8");
    mac.pin({ guard: guardPin, stack: "new" });
    ng(mac.run(), reason);
    assert.deepEqual(mac.versions(), OLD);
    assert.equal(readFileSync(join(mac.home, "claude.log"), "utf8"), log);
  });
}

test("--try は、マージ前の commit を試すだけで入れない", options, () => {
  const mac = createMac();
  ok(mac.run());
  ok(mac.run("--try", mac.pin({ guard: "new" }, { push: false })));
  ng(mac.run("--try", mac.pin({ guard: "misses" }, { push: false })), /何も入れ替えていない/);
  assert.deepEqual(mac.versions(), OLD);
  ok(mac.run("--check"));
});

test("Claude Code だけ新しい途中の状態から、やり直せる", options, () => {
  const mac = createMac();
  ok(mac.run());
  const [guardBackup, stackBackup] = [join(mac.home, "guard"), join(mac.home, "stack")];
  cpSync(mac.guard, guardBackup, { recursive: true });
  cpSync(mac.stack, stackBackup, { recursive: true });
  mac.pin({ guard: "new", stack: "new" });
  ok(mac.run());
  for (const [target, backup] of [[mac.guard, guardBackup], [mac.stack, stackBackup]]) {
    rmSync(target, { recursive: true });
    cpSync(backup, target, { recursive: true });
  }
  ng(mac.run("--check"), /一覧の版と違う/);
  ok(mac.run());
  assert.deepEqual(mac.versions(), ["2.12.7", "2.12.7", "3.2.0", "3.2.0"]);
});

const edit = (path, change) => {
  const value = readJson(path);
  change(value);
  write(path, value);
};
const installedMac = options.skip ? null : createMac();
for (const [name, breakIt, reason] of [
  ["環境変数がない", ({ settings }) => edit(settings, (value) => delete value.env), /CC_SAFETY_NET_BLOCK_ON_HOOK_FAILURE が違う/],
  ["本家の配布元の同じプラグインも有効", ({ settings }) => edit(settings, (value) => (value.enabledPlugins["cc-safety-net@cc-marketplace"] = true)), /プラグインの指定/],
  ["見張りの指定が空", ({ settings }) => edit(settings, (value) => (value.enabledPlugins["cc-safety-net@kf-plugins"] = null)), /プラグインの指定/],
  ["Claude Code の見張りの説明が壊れた", ({ home }) => rmSync(join(home, ".claude/plugins/cache/kf-plugins/cc-safety-net", guards.old, ".claude-plugin/plugin.json")), /Claude Code の cc-safety-net/],
  ["agy-fast が symlink", ({ home, plugins }) => {
    renameSync(join(plugins, "agy-fast"), join(home, ".gemini/fast"));
    symlinkSync(join(home, ".gemini/fast"), join(plugins, "agy-fast"));
  }, /agy-fast の中身/],
  ["T3 のプロファイルが 1 つもない", ({ home }) => renameSync(join(home, ".t3/userdata/providers/antigravity/one"), join(home, ".t3/userdata/providers/two")), /プロファイルが見つからない/],
  ["見張りが無効", ({ settings }) => edit(settings, (value) => (value.enabledPlugins["cc-safety-net@kf-plugins"] = false)), /プラグインの指定/],
  ["配布元が別の場所", ({ settings }) => edit(settings, (value) => (value.extraKnownMarketplaces["kf-plugins"].source.path = "/x")), /プラグインの指定/],
  ["Antigravity の見張りが書き換わった", ({ guard: folder }) => write(join(folder, "dist/bin/cc-safety-net.js"), "x"), /cc-safety-net が、一覧の版と違う/],
  ["Antigravity の見張りにファイルが増えた", ({ guard: folder }) => write(join(folder, "x.js"), "x"), /cc-safety-net が、一覧の版と違う/],
  ["Claude Code の見張りが書き換わった", ({ home }) => write(join(home, ".claude/plugins/cache/kf-plugins/cc-safety-net", guards.old, "dist/bin/cc-safety-net.js"), "x"), /Claude Code の cc-safety-net/],
  ["一覧の写しが書き換わった", ({ home }) => write(join(home, ".local/share/kf-plugins/marketplace/.claude-plugin/marketplace.json"), "{}"), /一覧の写し/],
  ["agy-fast の道具が増えた", ({ plugins }) => write(join(plugins, "agy-fast/mcp_config.json"), "{}"), /agy-fast の中身/],
  ["agy-fast の更新の確認が切れていない", ({ home }) => rmSync(join(home, ".gemini/cache/agy-fast/config.json")), /更新の確認/],
  ["T3 のプロファイルに見張りがない", ({ profile }) => rmSync(join(profile, "cc-safety-net")), /を指していない/],
]) {
  test(`--check: ${name}なら知らせる`, options, () => {
    if (!existsSync(installedMac.guard)) ok(installedMac.run());
    const saved = join(ROOT, "saved");
    const parts = [".claude", ".gemini", ".t3", ".local"];
    for (const part of parts) cpSync(join(installedMac.home, part), join(saved, part), { recursive: true, verbatimSymlinks: true });
    try {
      breakIt(installedMac);
      const result = installedMac.run("--check");
      ng(result, reason);
      assert.match(result.text, /^1 件の不一致/m);
    } finally {
      for (const part of parts) {
        rmSync(join(installedMac.home, part), { recursive: true });
        cpSync(join(saved, part), join(installedMac.home, part), { recursive: true, verbatimSymlinks: true });
      }
      rmSync(saved, { recursive: true });
    }
  });
}

for (const args of [["--try"], ["--from", "main; x"], ["--from", "abcdef1", "--check"], ["--check", "--from", "abcdef1"], ["--other"]]) {
  test(`使い方の違う引数（${args.join(" ")}）は、何もせずに終わる`, options, () => {
    const result = spawnSync(join(import.meta.dirname, "sync-plugins-for-home.sh"), args, { encoding: "utf8", env: { HOME: join(ROOT, "none"), PATH: process.env.PATH } });
    assert.equal(result.status, 2);
    assert.equal(existsSync(join(ROOT, "none")), false);
  });
}
