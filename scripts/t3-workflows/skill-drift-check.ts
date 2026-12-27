import { execFile } from "node:child_process";
import { homedir } from "node:os";
import { join } from "node:path";

const { workflow, step, sleep, ask, title, stop, daily, Tick } = T3;

const HOME = homedir();
const REPO = join(HOME, "projects/ai");
const CHECK_SCRIPT = "scripts/sync-global-skills-for-home.sh";
const COMMAND_TIMEOUT_MS = 120_000;
const MAX_LINES = 20;
const MAX_LINE_LENGTH = 200;

const RECHECK = "直した。もう一度検査する";
const CLOSE = "確認した。今日は閉じる";

const CheckResult = Schema.Struct({
  status: Schema.Literals(["ok", "drift", "failed"]),
  // failed のときの決まった理由。コマンドの出力は入れない
  reason: Schema.String,
  // NG: と WARN: の行だけ。total は切り詰める前の件数
  lines: Schema.Array(Schema.String),
  total: Schema.Number,
});

// T3 サーバーの環境変数にある秘密の値を子プロセスへ渡さないため、要るものだけを写す
const ENV_NAMES = ["HOME", "PATH", "USER", "LOGNAME", "TMPDIR", "SSH_AUTH_SOCK", "LANG", "LC_ALL"];

type Check = {
  status: "ok" | "drift" | "failed";
  reason: string;
  lines: string[];
  total: number;
};

type CommandResult = { code: number | null; timedOut: boolean; stdout: string; stderr: string };

// 失敗しても reject しない。例外に含まれる生の出力を workflow の記録に残さないため
function run(file: string, args: string[]): Promise<CommandResult> {
  return new Promise((resolve) => {
    execFile(
      file,
      args,
      {
        cwd: REPO,
        timeout: COMMAND_TIMEOUT_MS,
        killSignal: "SIGKILL",
        env: {
          ...Object.fromEntries(ENV_NAMES.map((name) => [name, process.env[name]])),
          GIT_TERMINAL_PROMPT: "0",
          GIT_SSH_COMMAND: "ssh -o BatchMode=yes",
        },
      },
      (error, stdout, stderr) => {
        const code = error === null ? 0 : typeof error.code === "number" ? error.code : null;
        resolve({ code, timedOut: error?.killed === true, stdout, stderr });
      },
    );
  });
}

function failed(reason: string, result?: CommandResult): Check {
  const cause = result?.timedOut ? "時間切れ" : reason;
  const code = result === undefined ? "" : `（終了コード ${result.code ?? "なし"}）`;
  return { status: "failed", reason: `${cause}${code}`, lines: [], total: 0 };
}

async function checkDrift(): Promise<Check> {
  const fetched = await run("git", ["fetch", "-q", "origin", "main"]);
  if (fetched.code !== 0) return failed("fetch 失敗", fetched);

  const compared = await run("git", ["diff", "--quiet", "origin/main", "--", CHECK_SCRIPT]);
  if (compared.code === 1) return failed("検査スクリプトが古い、または編集中");
  if (compared.code !== 0) return failed("検査スクリプトを比べられない", compared);

  const checked = await run("/bin/bash", [join(REPO, CHECK_SCRIPT), "--check"]);
  const found = checked.stderr.split("\n").filter((line) => /^(NG|WARN):/.test(line));
  const matched = checked.code === 0 && /^OK:/m.test(checked.stdout);
  const mismatched = checked.code === 1 && /^\d+ 件の不一致/m.test(checked.stderr);
  if (!matched && !mismatched) return failed("想定外の出力", checked);
  if (matched && found.length === 0) return { status: "ok", reason: "", lines: [], total: 0 };
  return {
    status: "drift",
    reason: "",
    lines: found
      .slice(0, MAX_LINES)
      .map((line) => line.replaceAll(HOME, "~").slice(0, MAX_LINE_LENGTH)),
    total: found.length,
  };
}

const check = Effect.fn(function* (name: string) {
  const result = yield* step.try(name, { returns: CheckResult }, Effect.promise(checkDrift));
  return result.outcome === "done" ? result.value : failed("検査の step が失敗");
});

export default workflow(
  "skill-drift-check",
  { version: 1, payload: Tick, triggers: [daily("09:30")], concurrency: 1 },
  Effect.fn(function* (tick) {
    yield* title(`配布 skill のずれ検査 ${tick.scheduledAt.slice(0, 10)}`);

    const first = yield* check("check-1");
    if (first.status === "ok") return first;

    // マージ直後で配布が終わっていないだけの時間差と、一時的な通信失敗を除く
    yield* sleep("recheck-wait", "15 minutes");
    const second = yield* check("check-2");
    if (second.status === "ok") return second;

    const answer = yield* ask("report", {
      title:
        second.status === "drift"
          ? `配布 skill のずれ ${second.total} 件`
          : `配布 skill のずれ検査ができなかった: ${second.reason}`,
      choices: [RECHECK, CLOSE],
      data: second,
      timeout: "20 hours",
    });
    if (Option.isNone(answer)) return yield* stop("20 時間答えがなかった");
    if (answer.value.choice !== RECHECK) return yield* stop("確認済み");
    return yield* check("check-3");
  }),
);
