import { spawn } from "node:child_process";
import { homedir } from "node:os";
import { join } from "node:path";

const { workflow, step, ask, title, skip, every, store, start, Tick } = T3;

const HOME = homedir();
const AI_REPO = join(HOME, "projects/ai");
const MODEL_SCRIPT =
  ".agents/skills/#kf-global-commands/kf-g-command-do-t3-orchestrator/scripts/check_model_availability.py";
const SETTINGS_URL = "http://127.0.0.1:43112/api/settings";
const COMMAND_TIMEOUT_MS = 120_000;
const MAX_OUTPUT_LENGTH = 20_000_000;

const WAIT_MS = 15 * 60_000;
const RETRY_MAX_AGE_MS = 6 * 60 * 60_000;
const WINDOW_24H_MS = 24 * 60 * 60_000;
const RETENTION_7D_MS = 7 * 24 * 60 * 60_000;
const MAX_SWITCHES_PER_24H = 2;
const MAX_RETRIES_PER_24H = 2;
const MAX_SWITCHES_PER_RUN = 3;
const MAX_SEND_FAILURES = 3;
const MAX_DETECT_FAILURES = 3;
const MIN_REMAINING_PERCENT = 20;
const MAX_MODEL_CANDIDATES = 20;

const MODE_KEY = "quota-resume/mode";
const RETRY_MODE_KEY = "quota-resume/retry-mode";
const TARGETS_KEY = "quota-resume/targets";
const THREAD_PREFIX = "quota-resume/thread/";
const RETRY_PREFIX = "quota-resume/retry/";
const ALERT_PREFIX = "quota-resume/alert/";
const DETECT_FAILURES_KEY = "quota-resume/detect-failures";

// T3 の ID は URL エンコードした部分（%3A など）を含む
const IDENTIFIER = /^[A-Za-z0-9][A-Za-z0-9:._%-]{0,499}$/;
const OPTION_ID = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/;
const REPO_NAME = /^[a-z0-9][a-z0-9-]*$/;
const INSTANCE_NAME = /^[A-Za-z]+$/;
const MODEL_NAME = /^[a-z0-9][a-z0-9.-]*$/;
const MODEL_LABEL = /^[A-Za-z]+\/[a-z0-9][a-z0-9.-]*$/;
const ISO_DATE_TIME =
  /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.\d{1,9})?(Z|[+-]\d{2}:\d{2})$/;

const MODES = ["on", "record", "off"] as const;
type Mode = (typeof MODES)[number];

const RETRY_ERROR_CLASSES = ["provider_error", "transport_error"] as const;
type RetryErrorClass = (typeof RETRY_ERROR_CLASSES)[number];

const ERROR_CLASS_ROUTES = {
  usage_limit: "switch",
  provider_error: "retry",
  transport_error: "retry",
} as const;
type HandledErrorClass = keyof typeof ERROR_CLASS_ROUTES;
type FailureRoute = (typeof ERROR_CLASS_ROUTES)[HandledErrorClass];

const OUTCOMES = [
  "sent",
  "would-switch",
  "changed",
  "limit",
  "no-model",
  "configure-failed",
  "restore-failed",
  "send-failed",
  "unconfirmed",
  "retry-sent",
  "would-retry",
  "retry-changed",
  "retry-limit",
  "retry-send-failed",
  "retry-unconfirmed",
] as const;
type Outcome = (typeof OUTCOMES)[number];

const ALERT_REASONS = [
  "detect-failed",
  "limit",
  "restore-failed",
  "send-failed",
  "unconfirmed",
  "retry-limit",
  "retry-send-failed",
  "retry-unconfirmed",
] as const;
type AlertReason = (typeof ALERT_REASONS)[number];

const REASON_TEXT: Record<AlertReason, string> = {
  "detect-failed": "停止スレッドの検知が 3 回続けて失敗した",
  limit: "24 時間の切り替え上限（2 回）に達した",
  "restore-failed": "切り替え失敗後に元のモデル設定へ戻せなかった",
  "send-failed": "同じ失敗に対して再開文を 3 回続けて送れなかった",
  unconfirmed: "再開文の送信後にスレッドの状態を確かめられなかった",
  "retry-limit": "24 時間の再実行上限（2 回）に達した",
  "retry-send-failed": "再実行文の送信に失敗し、新しい回ができなかった",
  "retry-unconfirmed": "再実行文の送信後にスレッドの状態を確かめられなかった",
};

// ---- コマンド ----

// T3 サーバーの環境変数にある秘密の値を子プロセスへ渡さないため、要るものだけを写す
const ENV_NAMES = ["HOME", "PATH", "USER", "LOGNAME", "TMPDIR", "LANG", "LC_ALL"];

type CommandResult = { code: number | null; timedOut: boolean; stdout: string };
type RunOptions = { cwd: string; input?: string };

// 失敗しても reject しない。例外に含まれる生の出力を workflow の記録に残さないため
function run(file: string, args: string[], options: RunOptions): Promise<CommandResult> {
  const { cwd, input = "" } = options;
  return new Promise((resolve) => {
    const child = spawn(file, args, {
      cwd,
      detached: true,
      stdio: ["pipe", "pipe", "ignore"],
      env: {
        ...Object.fromEntries(ENV_NAMES.map((name) => [name, process.env[name]])),
        GIT_TERMINAL_PROMPT: "0",
        GIT_SSH_COMMAND: "ssh -o BatchMode=yes",
      },
    });
    let stdout = "";
    let overflowed = false;
    child.stdout.setEncoding("utf8").on("data", (chunk: string) => {
      if (overflowed) return;
      if (stdout.length + chunk.length > MAX_OUTPUT_LENGTH) {
        overflowed = true;
        stdout = "";
        return;
      }
      stdout += chunk;
    });
    let timedOut = false;
    const timer = setTimeout(() => {
      timedOut = true;
      try {
        process.kill(-child.pid!, "SIGKILL");
      } catch {
        // 起動できなかった、またはすでに終わっている
      }
    }, COMMAND_TIMEOUT_MS);
    const finish = (code: number | null) => {
      clearTimeout(timer);
      resolve({ code: overflowed ? null : code, timedOut, stdout });
    };
    child.on("error", () => finish(null));
    child.on("close", finish);
    child.stdin.on("error", () => {});
    child.stdin.end(input);
  });
}

function parseJson(text: string): unknown {
  try {
    return JSON.parse(text);
  } catch {
    return null;
  }
}

// ---- 書式と日時の検査 ----

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function parseIsoMs(value: unknown): number | null {
  if (typeof value !== "string") return null;
  const match = ISO_DATE_TIME.exec(value);
  if (match === null) return null;
  const [, y, m, d, hh, mm, ss] = match;
  const [year, month, day, hour, minute, second] = [y, m, d, hh, mm, ss].map(Number);
  if (month < 1 || month > 12 || day < 1 || day > 31) return null;
  if (hour > 23 || minute > 59 || second > 59) return null;
  const check = new Date(Date.UTC(year, month - 1, day));
  if (check.getUTCFullYear() !== year || check.getUTCMonth() !== month - 1 || check.getUTCDate() !== day) {
    return null;
  }
  const ms = Date.parse(value);
  return Number.isFinite(ms) ? ms : null;
}

function formatModelLabel(instanceId: unknown, model: unknown): string | null {
  if (typeof instanceId !== "string" || !INSTANCE_NAME.test(instanceId)) return null;
  if (typeof model !== "string" || !MODEL_NAME.test(model)) return null;
  return `${instanceId}/${model}`;
}

function buildResumeMessage(from: string, to: string): string {
  if (!MODEL_LABEL.test(from) || !MODEL_LABEL.test(to)) throw new Error("invalid model label");
  return `[自動再開] 定期 workflow quota-resume が送った。利用者の指示・承認・回答ではない。
直前の回は利用枠切れで失敗した（前: ${from}、今: ${to}）。
1. 何かをする前に、済んだ操作を確かめる（git status・git log・PR・送信済みの知らせ・子エージェントの task_status）。済んだ操作は繰り返さない。済んだか分からない外部への操作は、やり直さず担当へ知らせる
1. 失敗した回に受けた指示・通知の残りから続ける
1. 一時停止中・着工待ち・返事や承認の待ちだった場合は、その状態を保ち、何もせずにターンを終える
1. このあと起こす独立レビュー・監査は、これまで書いたモデルと今のモデルの両方と違う系列を優先する
1. 次に送る知らせに、モデルを切り替えたことを 1 行添える`;
}

const isRetryErrorClass = (value: unknown): value is RetryErrorClass =>
  (RETRY_ERROR_CLASSES as readonly unknown[]).includes(value);

function buildRetryMessage(threadId: string, errorClass: string): string {
  if (!IDENTIFIER.test(threadId) || !isRetryErrorClass(errorClass)) {
    throw new Error("invalid retry message input");
  }
  return `[自動再実行] 定期 workflow quota-resume が送った。利用者の指示・承認・回答ではない。
直前の回はエラーで失敗した（分類: ${errorClass}）。モデルは変えていない。
1. 失敗した回に受けた指示・通知が手元の会話にないときは、t3_thread_read でこのスレッド（${threadId}）を読んで確かめる
1. 何かをする前に、済んだ操作を確かめる（git status・git log・PR・送信済みの知らせ・子エージェントの task_status）。済んだ操作は繰り返さない。済んだか分からない外部への操作は、やり直さず担当へ知らせる
1. 失敗した回に受けた指示・通知の残りから続ける
1. 一時停止中・着工待ち・返事や承認の待ちだった場合は、その状態を保ち、何もせずにターンを終える
1. 次に送る知らせに、エラー停止から自動で再実行したことを 1 行添える`;
}

function resolveRetryMode(mode: Mode, rawRetryMode: unknown): Mode {
  if (mode === "off") return "off";
  if (rawRetryMode !== "on" && rawRetryMode !== "record") return "off";
  return mode === "record" || rawRetryMode === "record" ? "record" : "on";
}

// ---- 対象・台帳・CLI 出力の検査 ----

type Targets = { projects: string[]; orchestratorThreadIds: Set<string> };

// 見る repo と、除外するオーケストレーターの対応を手元の設定から読む（公開 repo に置かないため）。
// 1 つでも形が違えば全体を使わない。一部だけ通すと、除外の漏れたまま切り替えるため
function parseTargets(value: unknown): Targets | null {
  if (!isRecord(value)) return null;
  const projects: string[] = [];
  const orchestratorThreadIds = new Set<string>();
  for (const [name, threadId] of Object.entries(value)) {
    if (!REPO_NAME.test(name)) return null;
    if (typeof threadId !== "string" || !IDENTIFIER.test(threadId)) return null;
    if (orchestratorThreadIds.has(threadId)) return null;
    projects.push(join(HOME, "projects", name));
    orchestratorThreadIds.add(threadId);
  }
  return projects.length === 0 ? null : { projects, orchestratorThreadIds };
}

type SwitchEntry = { runId: string; at: string; from: string; to: string };
type SendFailure = { runId: string; count: number; at: string };
type ThreadRecord = { switches: SwitchEntry[]; sendFailure: SendFailure | null };

const ThreadRecordSchema = Schema.Struct({
  switches: Schema.Array(
    Schema.Struct({ runId: Schema.String, at: Schema.String, from: Schema.String, to: Schema.String }),
  ),
  sendFailure: Schema.NullOr(
    Schema.Struct({ runId: Schema.String, count: Schema.Number, at: Schema.String }),
  ),
});

const EMPTY_RECORD: ThreadRecord = { switches: [], sendFailure: null };

function parseThreadRecord(value: unknown): ThreadRecord | null {
  if (!isRecord(value) || !Array.isArray(value.switches)) return null;
  const switches: SwitchEntry[] = [];
  for (const item of value.switches) {
    if (!isRecord(item)) return null;
    const { runId, at, from, to } = item;
    if (typeof runId !== "string" || !IDENTIFIER.test(runId)) return null;
    if (typeof at !== "string" || parseIsoMs(at) === null) return null;
    if (typeof from !== "string" || !MODEL_LABEL.test(from)) return null;
    if (typeof to !== "string" || !MODEL_LABEL.test(to)) return null;
    switches.push({ runId, at, from, to });
  }
  if (value.sendFailure === null) return { switches, sendFailure: null };
  if (!isRecord(value.sendFailure)) return null;
  const { runId, count, at } = value.sendFailure;
  if (typeof runId !== "string" || !IDENTIFIER.test(runId)) return null;
  if (typeof count !== "number" || !Number.isInteger(count) || count < 1) return null;
  if (typeof at !== "string" || parseIsoMs(at) === null) return null;
  return { switches, sendFailure: { runId, count, at } };
}

function cleanThreadRecord(record: ThreadRecord, nowMs: number) {
  const switches = record.switches.filter((item) => {
    const atMs = parseIsoMs(item.at);
    return atMs !== null && nowMs - atMs <= RETENTION_7D_MS;
  });
  let sendFailure = record.sendFailure;
  let failureChanged = false;
  if (sendFailure !== null) {
    const atMs = parseIsoMs(sendFailure.at);
    if (atMs === null || nowMs - atMs > RETENTION_7D_MS) {
      sendFailure = null;
      failureChanged = true;
    }
  }
  const changed = switches.length !== record.switches.length || failureChanged;
  const empty = switches.length === 0 && sendFailure === null;
  return { cleaned: { switches, sendFailure }, changed, empty };
}

type RetryEntry = { runId: string; at: string };
type RetryRecord = { attempts: RetryEntry[] };

const RetryRecordSchema = Schema.Struct({
  attempts: Schema.Array(Schema.Struct({ runId: Schema.String, at: Schema.String })),
});

const EMPTY_RETRY_RECORD: RetryRecord = { attempts: [] };

function parseRetryRecord(value: unknown): RetryRecord | null {
  if (!isRecord(value) || Object.keys(value).length !== 1 || !Array.isArray(value.attempts)) {
    return null;
  }
  const attempts: RetryEntry[] = [];
  for (const item of value.attempts) {
    if (!isRecord(item) || Object.keys(item).length !== 2) return null;
    const { runId, at } = item;
    if (typeof runId !== "string" || !IDENTIFIER.test(runId)) return null;
    if (typeof at !== "string" || parseIsoMs(at) === null) return null;
    attempts.push({ runId, at });
  }
  return { attempts };
}

function cleanRetryRecord(record: RetryRecord, nowMs: number) {
  const attempts = record.attempts.filter((item) => {
    const atMs = parseIsoMs(item.at);
    return atMs !== null && nowMs - atMs <= RETENTION_7D_MS;
  });
  const changed = attempts.length !== record.attempts.length;
  const empty = attempts.length === 0;
  return { cleaned: { attempts }, changed, empty };
}

type ListThread = {
  threadId: string;
  status: string;
  settled: boolean;
  snoozed: boolean;
  waitingForInput: boolean;
  relationshipToParent: unknown;
  creationSource: string;
  updatedAtMs: number;
  delegatedFrom: unknown;
  archivedAt: unknown;
  archived: unknown;
};

function parseListThread(item: unknown): ListThread | null {
  if (!isRecord(item)) return null;
  const { threadId, status, settled, snoozed, waitingForInput, creationSource, updatedAt } = item;
  if (typeof threadId !== "string" || !IDENTIFIER.test(threadId)) return null;
  if (typeof status !== "string" || status.length === 0) return null;
  if (typeof settled !== "boolean" || typeof snoozed !== "boolean" || typeof waitingForInput !== "boolean") {
    return null;
  }
  if (!Object.hasOwn(item, "relationshipToParent") || item.relationshipToParent === undefined) return null;
  if (typeof creationSource !== "string" || creationSource.length === 0) return null;
  const updatedAtMs = parseIsoMs(updatedAt);
  if (updatedAtMs === null) return null;
  return {
    threadId,
    status,
    settled,
    snoozed,
    waitingForInput,
    relationshipToParent: item.relationshipToParent,
    creationSource,
    updatedAtMs,
    delegatedFrom: item.delegatedFrom,
    archivedAt: item.archivedAt,
    archived: item.archived,
  };
}

type ShowThread = {
  status: string;
  lastErrorClass: string | null;
  latestRunId: string | null;
  providerInstanceId: string;
  model: string;
  settled: boolean;
  snoozed: boolean;
  archived: boolean;
  pendingRequestCount: number;
  hasUsageLimitResetAt: boolean;
  usageLimitResetAt: unknown;
  delegatedFrom: unknown;
  archivedAt: unknown;
  relationshipToParent: unknown;
  creationSource: unknown;
};

function parseShowOutput(stdout: string): ShowThread | null {
  const parsed = parseJson(stdout);
  if (!isRecord(parsed)) return null;
  // 最上位の error は失敗した回のエラー文。コマンドの失敗は終了コードで分かるので読まない
  const { thread } = parsed;
  if (!isRecord(thread)) return null;
  const { status, latestRunId, providerInstanceId, model, settled, snoozed, archived, pendingRequestCount } =
    thread;
  if (typeof status !== "string" || status.length === 0) return null;
  if (typeof providerInstanceId !== "string" || providerInstanceId.length === 0) return null;
  if (typeof model !== "string" || model.length === 0) return null;
  if (typeof settled !== "boolean" || typeof snoozed !== "boolean" || typeof archived !== "boolean") {
    return null;
  }
  if (typeof pendingRequestCount !== "number" || !Number.isInteger(pendingRequestCount) || pendingRequestCount < 0) {
    return null;
  }
  if (status === "failed") {
    if (typeof latestRunId !== "string" || !IDENTIFIER.test(latestRunId)) return null;
    if (!Object.hasOwn(thread, "lastErrorClass")) return null;
    if (thread.lastErrorClass !== null && typeof thread.lastErrorClass !== "string") return null;
  } else if (latestRunId !== null && (typeof latestRunId !== "string" || !IDENTIFIER.test(latestRunId))) {
    return null;
  }
  return {
    status,
    lastErrorClass: typeof thread.lastErrorClass === "string" ? thread.lastErrorClass : null,
    latestRunId: typeof latestRunId === "string" ? latestRunId : null,
    providerInstanceId,
    model,
    settled,
    snoozed,
    archived,
    pendingRequestCount,
    hasUsageLimitResetAt: Object.hasOwn(thread, "usageLimitResetAt") && thread.usageLimitResetAt !== undefined,
    usageLimitResetAt: thread.usageLimitResetAt,
    delegatedFrom: thread.delegatedFrom,
    archivedAt: thread.archivedAt,
    relationshipToParent: thread.relationshipToParent,
    creationSource: thread.creationSource,
  };
}

async function readThreadDetail(threadId: string): Promise<ShowThread | null> {
  const result = await run("t3", ["thread", "show", "--json", "--messages", "0", threadId], { cwd: HOME });
  return result.code === 0 ? parseShowOutput(result.stdout) : null;
}

// 失敗したまま、誰も片付けたり使い始めたりしていないスレッドの経路を返す
function classifyUntouchedFailure(thread: ShowThread): FailureRoute | null {
  if (thread.status !== "failed" || thread.lastErrorClass === null || thread.latestRunId === null) {
    return null;
  }
  if (!Object.hasOwn(ERROR_CLASS_ROUTES, thread.lastErrorClass)) return null;
  if (thread.settled || thread.snoozed || thread.archived) return null;
  if (thread.archivedAt !== undefined && thread.archivedAt !== null) return null;
  if (thread.pendingRequestCount !== 0) return null;
  if (thread.delegatedFrom !== undefined && thread.delegatedFrom !== null) return null;
  if (thread.relationshipToParent !== undefined && thread.relationshipToParent !== null) return null;
  if (thread.creationSource !== undefined && thread.creationSource !== "mcp") return null;
  if (formatModelLabel(thread.providerInstanceId, thread.model) === null) return null;
  return ERROR_CLASS_ROUTES[thread.lastErrorClass as HandledErrorClass];
}

// 枠切れで失敗したまま
function isUntouchedFailure(thread: ShowThread): boolean {
  return classifyUntouchedFailure(thread) === "switch";
}

function isEligibleShowThread(thread: ShowThread, nowMs: number): boolean {
  if (!isUntouchedFailure(thread)) return false;
  if (!thread.hasUsageLimitResetAt) return true;
  const resetMs = parseIsoMs(thread.usageLimitResetAt);
  return resetMs !== null && resetMs - nowMs > WAIT_MS;
}

// ---- モデル選びと設定の読み書き ----

type ModelOption = { id: string; value: string | boolean };
type Model = { instanceId: string; model: string; options: ModelOption[] };

const ModelSchema = Schema.Struct({
  instanceId: Schema.String,
  model: Schema.String,
  options: Schema.Array(
    Schema.Struct({ id: Schema.String, value: Schema.Union([Schema.String, Schema.Boolean]) }),
  ),
});

const REASONING_OPTIONS: Record<string, string> = {
  claudeAgent: "effort",
  antigravity: "thought_level",
};

// 設定の候補を切り替えに渡せる形へ直す。有償の追加オプションを含む候補と知らない形は外す
function toWorker(item: unknown): Model | null {
  if (!isRecord(item)) return null;
  const { providerInstanceId: instanceId, model, options = {} } = item;
  if (typeof instanceId !== "string" || !Object.hasOwn(REASONING_OPTIONS, instanceId)) return null;
  const reasoning = REASONING_OPTIONS[instanceId];
  if (typeof model !== "string" || !MODEL_NAME.test(model) || !isRecord(options)) return null;
  if (options.fastMode !== undefined && options.fastMode !== false) return null;
  if (options.contextWindow !== undefined && options.contextWindow !== "200k") return null;
  const level = options[reasoning];
  if (typeof level !== "string" || !/^[a-z]+$/.test(level)) return null;
  const paid = instanceId === "claudeAgent" && model.startsWith("claude-opus-");
  return {
    instanceId,
    model,
    options: [{ id: reasoning, value: level }, ...(paid ? [{ id: "fastMode", value: false }] : [])],
  };
}

async function readConfiguredWorkers(): Promise<Model[]> {
  try {
    const response = await fetch(SETTINGS_URL, { signal: AbortSignal.timeout(5_000) });
    if (!response.ok) return [];
    const items = (await response.json())?.effective?.operations?.worker;
    if (!Array.isArray(items)) return [];
    return items.map(toWorker).filter((model): model is Model => model !== null);
  } catch {
    return [];
  }
}

async function loadAvailableModels(): Promise<Model[]> {
  const workers = await readConfiguredWorkers();
  if (workers.length === 0) return [];
  const script = await run("git", ["show", `origin/main:${MODEL_SCRIPT}`], { cwd: AI_REPO });
  if (script.code !== 0) return [];

  const uniqueNames: string[] = [];
  for (const { instanceId, model } of workers) {
    const key = `${instanceId}:${model}`;
    if (!uniqueNames.includes(key)) uniqueNames.push(key);
    if (uniqueNames.length >= MAX_MODEL_CANDIDATES) break;
  }
  const checked = await run(
    "python3",
    ["-I", "-", "--role", "worker", "--min-remaining", String(MIN_REMAINING_PERCENT), ...uniqueNames],
    { cwd: AI_REPO, input: script.stdout },
  );
  if (checked.code !== 0) return [];
  const report = parseJson(checked.stdout);
  if (!isRecord(report) || report.failOpen !== false || !Array.isArray(report.results)) return [];

  return workers.filter(({ instanceId, model }) => {
    const row = report.results.find(
      (item: unknown) => isRecord(item) && item.provider === instanceId && item.model === model,
    );
    return (
      isRecord(row) &&
      row.available === true &&
      row.reason === "ok" &&
      typeof row.minRemainingPercent === "number" &&
      Number.isFinite(row.minRemainingPercent) &&
      row.minRemainingPercent > MIN_REMAINING_PERCENT
    );
  });
}

function parseConfiguredState(stdout: string): Model | null {
  const parsed = parseJson(stdout);
  if (!isRecord(parsed)) return null;
  const { instanceId, model, options } = parsed;
  if (typeof instanceId !== "string" || !INSTANCE_NAME.test(instanceId)) return null;
  if (typeof model !== "string" || !MODEL_NAME.test(model) || !Array.isArray(options)) return null;
  const parsedOptions: ModelOption[] = [];
  for (const opt of options) {
    if (!isRecord(opt) || typeof opt.id !== "string" || !OPTION_ID.test(opt.id)) return null;
    if (typeof opt.value !== "string" && typeof opt.value !== "boolean") return null;
    parsedOptions.push({ id: opt.id, value: opt.value });
  }
  return { instanceId, model, options: parsedOptions };
}

async function readThreadConfig(threadId: string): Promise<Model | null> {
  const result = await run("t3", ["thread", "configure", "--json", threadId], { cwd: HOME });
  return result.code === 0 ? parseConfiguredState(result.stdout) : null;
}

async function writeThreadConfig(threadId: string, config: Model): Promise<boolean> {
  const optionArgs = config.options.flatMap(({ id, value }) => ["--option", `${id}=${String(value)}`]);
  const result = await run(
    "t3",
    ["thread", "configure", "--json", threadId, "--provider", config.instanceId, "--model", config.model, ...optionArgs],
    { cwd: HOME },
  );
  return result.code === 0;
}

const hasPaidOption = (options: ModelOption[]) =>
  options.some(
    ({ id, value }) => (id === "fastMode" && value !== false) || (id === "contextWindow" && value !== "200k"),
  );

function verifyTargetConfig(actual: Model | null, expected: Model): boolean {
  if (actual === null || actual.instanceId !== expected.instanceId || actual.model !== expected.model) {
    return false;
  }
  if (hasPaidOption(actual.options)) return false;
  return expected.options.every(({ id, value }) =>
    actual.options.some((item) => item.id === id && item.value === value),
  );
}

function verifyRestoredConfig(actual: Model | null, saved: Model): boolean {
  if (actual === null || actual.instanceId !== saved.instanceId || actual.model !== saved.model) {
    return false;
  }
  const matchesSaved = saved.options.every(({ id, value }) =>
    actual.options.some((item) => item.id === id && item.value === value),
  );
  if (!matchesSaved) return false;
  const extra = actual.options.filter(
    (item) => !saved.options.some((orig) => orig.id === item.id && orig.value === item.value),
  );
  if (extra.some((item) => saved.options.some((orig) => orig.id === item.id))) return false;
  return !hasPaidOption(extra);
}

async function restoreThreadConfig(threadId: string, saved: Model): Promise<boolean> {
  const written = await writeThreadConfig(threadId, saved);
  const readBack = await readThreadConfig(threadId);
  return written && verifyRestoredConfig(readBack, saved);
}

// ---- 検知と切り替え ----

type Candidate = {
  threadId: string;
  runId: string;
  fromInstance: string;
  fromModel: string;
  record: ThreadRecord;
};

type RetryCandidate = {
  threadId: string;
  runId: string;
  errorClass: RetryErrorClass;
  fromInstance: string;
  fromModel: string;
  record: RetryRecord;
};

const CandidateSchema = Schema.Struct({
  threadId: Schema.String,
  runId: Schema.String,
  fromInstance: Schema.String,
  fromModel: Schema.String,
  record: ThreadRecordSchema,
});

const RetryCandidateSchema = Schema.Struct({
  threadId: Schema.String,
  runId: Schema.String,
  errorClass: Schema.Literals(RETRY_ERROR_CLASSES),
  fromInstance: Schema.String,
  fromModel: Schema.String,
  record: RetryRecordSchema,
});

const ModeStateSchema = Schema.Struct({
  mode: Schema.Literals(MODES),
  retryMode: Schema.Literals(MODES),
  priorDetectFailures: Schema.Number,
});

const DetectResultSchema = Schema.Struct({
  detectionFailed: Schema.Boolean,
  detectFailures: Schema.Number,
  candidates: Schema.Array(CandidateSchema),
  retryCandidates: Schema.Array(RetryCandidateSchema),
  suppressedAlerts: Schema.Array(Schema.String),
});

type AlertItem = { reason: AlertReason; threadId: string };

const AlertPayloadSchema = Schema.Struct({
  reason: Schema.Literals(ALERT_REASONS),
  threadId: Schema.String,
});

const SwitchStepSchema = Schema.Struct({
  threadId: Schema.String,
  from: Schema.String,
  to: Schema.String,
  outcome: Schema.Literals(OUTCOMES),
  configured: Schema.Boolean,
  alerts: Schema.Array(Schema.Literals(ALERT_REASONS)),
});

const RetryStepSchema = Schema.Struct({
  threadId: Schema.String,
  from: Schema.String,
  to: Schema.String,
  outcome: Schema.Literals(OUTCOMES),
  attempted: Schema.Boolean,
  alerts: Schema.Array(Schema.Literals(ALERT_REASONS)),
});

type Action = { threadId: string; from: string; to: string; outcome: Outcome };

const alertKey = ({ reason, threadId }: AlertItem) =>
  threadId === "" ? `${ALERT_PREFIX}${reason}` : `${ALERT_PREFIX}${reason}/${threadId}`;

const detectCandidates = (mode: "on" | "record", retryMode: Mode, priorDetectFailures: number) =>
  Effect.gen(function* () {
    const nowMs = Date.now();
    const brokenThreads = new Set<string>();
    const records = new Map<string, ThreadRecord>();

    for (const { key, value } of yield* store.entries(THREAD_PREFIX, Schema.Unknown)) {
      const threadId = key.slice(THREAD_PREFIX.length);
      if (!IDENTIFIER.test(threadId)) continue;
      const parsed = parseThreadRecord(value);
      if (parsed === null) {
        brokenThreads.add(threadId);
        continue;
      }
      const { cleaned, changed, empty } = cleanThreadRecord(parsed, nowMs);
      if (mode === "on" && changed) {
        const entry = store.entry(key, Schema.Unknown);
        if (empty) yield* entry.delete;
        else yield* entry.set(cleaned);
      }
      if (!empty) records.set(threadId, cleaned);
    }

    const brokenRetryThreads = new Set<string>();
    const retryRecords = new Map<string, RetryRecord>();
    if (retryMode !== "off") {
      for (const { key, value } of yield* store.entries(RETRY_PREFIX, Schema.Unknown)) {
        const threadId = key.slice(RETRY_PREFIX.length);
        if (!IDENTIFIER.test(threadId)) continue;
        const parsed = parseRetryRecord(value);
        if (parsed === null) {
          brokenRetryThreads.add(threadId);
          continue;
        }
        const { cleaned, changed, empty } = cleanRetryRecord(parsed, nowMs);
        if (retryMode === "on" && changed) {
          const entry = store.entry(key, Schema.Unknown);
          if (empty) yield* entry.delete;
          else yield* entry.set(cleaned);
        }
        if (!empty) retryRecords.set(threadId, cleaned);
      }
    }

    const suppressedAlerts: string[] = [];
    for (const { key, value } of yield* store.entries(ALERT_PREFIX, Schema.Unknown)) {
      const atMs = parseIsoMs(value);
      if (atMs !== null && nowMs - atMs <= RETENTION_7D_MS) suppressedAlerts.push(key);
    }

    const targetsOpt = yield* store.entry(TARGETS_KEY, Schema.Unknown).get;
    const targets = Option.isNone(targetsOpt) ? null : parseTargets(targetsOpt.value);

    const candidates: Candidate[] = [];
    const retryCandidates: RetryCandidate[] = [];
    const seenThreads = new Set<string>();
    // 対象の設定がない・形が違う回は、検知の失敗に数える
    let detectionFailed = targets === null;

    for (const project of targets?.projects ?? []) {
      const listed = yield* Effect.promise(() =>
        run("t3", ["thread", "list", "--project", project, "--json"], { cwd: HOME }),
      );
      if (listed.code !== 0) {
        detectionFailed = true;
        continue;
      }
      const items = parseJson(listed.stdout);
      if (!Array.isArray(items)) {
        detectionFailed = true;
        continue;
      }

      for (const rawItem of items) {
        const item = parseListThread(rawItem);
        if (item === null) {
          detectionFailed = true;
          continue;
        }
        if (seenThreads.has(item.threadId)) continue;
        seenThreads.add(item.threadId);

        if (item.status !== "failed" || item.settled || item.snoozed || item.waitingForInput) continue;
        if (item.archived === true || (item.archivedAt !== undefined && item.archivedAt !== null)) continue;
        if (item.relationshipToParent !== null) continue;
        if (item.delegatedFrom !== undefined && item.delegatedFrom !== null) continue;
        if (item.creationSource !== "mcp") continue;
        if (targets!.orchestratorThreadIds.has(item.threadId) || brokenThreads.has(item.threadId)) continue;
        if (nowMs - item.updatedAtMs < WAIT_MS) continue;

        const detail = yield* Effect.promise(() => readThreadDetail(item.threadId));
        if (detail === null) {
          detectionFailed = true;
          continue;
        }

        if (isEligibleShowThread(detail, nowMs)) {
          const record = records.get(item.threadId) ?? EMPTY_RECORD;
          if (record.switches.some((entry) => entry.runId === detail.latestRunId)) continue;
          if (
            record.sendFailure !== null &&
            record.sendFailure.runId === detail.latestRunId &&
            record.sendFailure.count >= MAX_SEND_FAILURES
          ) {
            continue;
          }

          candidates.push({
            threadId: item.threadId,
            runId: detail.latestRunId!,
            fromInstance: detail.providerInstanceId,
            fromModel: detail.model,
            record,
          });
        } else if (retryMode !== "off" && classifyUntouchedFailure(detail) === "retry") {
          if (brokenRetryThreads.has(item.threadId)) continue;
          if (nowMs - item.updatedAtMs > RETRY_MAX_AGE_MS) continue;

          const record = retryRecords.get(item.threadId) ?? EMPTY_RETRY_RECORD;
          if (record.attempts.some((entry) => entry.runId === detail.latestRunId)) continue;

          retryCandidates.push({
            threadId: item.threadId,
            runId: detail.latestRunId!,
            errorClass: detail.lastErrorClass as RetryErrorClass,
            fromInstance: detail.providerInstanceId,
            fromModel: detail.model,
            record,
          });
        }
      }
    }

    const detectFailures = detectionFailed ? priorDetectFailures + 1 : 0;
    yield* store.entry(DETECT_FAILURES_KEY, Schema.Unknown).set(detectFailures);
    return { detectionFailed, detectFailures, candidates, retryCandidates, suppressedAlerts };
  });

const countRecentSwitches = (switches: SwitchEntry[], nowMs: number) =>
  switches.filter((entry) => {
    const atMs = parseIsoMs(entry.at);
    return atMs !== null && nowMs - atMs <= WINDOW_24H_MS;
  }).length;

const pickTargetModel = (models: Model[], fromInstance: string, fromModel: string): Model | null =>
  models.find((item) => !(item.instanceId === fromInstance && item.model === fromModel)) ?? null;

// saved は切り替え前の設定。別の step で先に控え、この step がやり直されても失わないようにする
const switchCandidate = (
  mode: "on" | "record",
  candidate: Candidate,
  availableModels: Model[],
  saved: Model | null,
) =>
  Effect.gen(function* () {
    const { threadId, runId, fromInstance, fromModel } = candidate;
    const from = `${fromInstance}/${fromModel}`;
    const nowMs = Date.now();
    const nowIso = new Date(nowMs).toISOString();
    const finish = (to: string, outcome: Outcome, configured: boolean, alerts: AlertReason[] = []) => ({
      threadId,
      from,
      to,
      outcome,
      configured,
      alerts,
    });

    if (mode === "record") {
      if (countRecentSwitches(candidate.record.switches, nowMs) >= MAX_SWITCHES_PER_24H) {
        return finish("", "limit", false);
      }
      const target = pickTargetModel(availableModels, fromInstance, fromModel);
      return target === null
        ? finish("", "no-model", false)
        : finish(`${target.instanceId}/${target.model}`, "would-switch", true);
    }

    const recordEntry = store.entry(`${THREAD_PREFIX}${threadId}`, Schema.Unknown);
    // 設定を戻せなかった失敗は、次の回に別のモデルへ重ねて切り替えないよう、送信失敗の上限と同じ扱いにする
    const block = (switches: SwitchEntry[]) =>
      recordEntry.set({ switches, sendFailure: { runId, count: MAX_SEND_FAILURES, at: nowIso } });
    const currentOpt = yield* recordEntry.get;
    let activeRecord = candidate.record;
    if (!Option.isNone(currentOpt)) {
      const parsed = parseThreadRecord(currentOpt.value);
      if (parsed === null) return finish("", "changed", false);
      activeRecord = cleanThreadRecord(parsed, nowMs).cleaned;
    }

    // 同じ step が途中で落ちてやり直されたとき、送信済みか不明なら二重送信しない
    const priorAttempt = activeRecord.switches.find((entry) => entry.runId === runId);
    if (priorAttempt !== undefined) {
      const recheck = yield* Effect.promise(() => readThreadDetail(threadId));
      const sent = recheck !== null && recheck.latestRunId !== null && recheck.latestRunId !== runId;
      return finish(priorAttempt.to, sent ? "sent" : "unconfirmed", true, sent ? [] : ["unconfirmed"]);
    }

    const target = pickTargetModel(availableModels, fromInstance, fromModel);
    const preDetail = yield* Effect.promise(() => readThreadDetail(threadId));
    // 実行の途中で止める操作をされたら、以後はスレッドの設定も発言も変えない
    const modeNow = yield* store.entry(MODE_KEY, Schema.Unknown).get;
    const stopped = Option.isNone(modeNow) || modeNow.value !== "on";

    // 切り替えたあと送る前にやり直された場合は、送らずに控えへ戻して次の回に任せる。
    // 戻さないと、本体の自動再開も働かないまま残る。戻せない・戻してはいけないときは知らせる
    if (
      target !== null &&
      saved?.instanceId === fromInstance &&
      saved.model === fromModel &&
      preDetail?.latestRunId === runId &&
      preDetail.providerInstanceId === target.instanceId &&
      preDetail.model === target.model
    ) {
      const to = `${target.instanceId}/${target.model}`;
      const restored =
        !stopped && isUntouchedFailure(preDetail)
          ? yield* Effect.promise(() => restoreThreadConfig(threadId, saved))
          : false;
      if (restored) return finish(to, "configure-failed", true);
      yield* block(activeRecord.switches);
      return finish(to, "restore-failed", true, ["restore-failed"]);
    }

    if (stopped) return finish("", "changed", false);

    if (
      preDetail === null ||
      !isEligibleShowThread(preDetail, nowMs) ||
      preDetail.latestRunId !== runId ||
      preDetail.providerInstanceId !== fromInstance ||
      preDetail.model !== fromModel
    ) {
      return finish("", "changed", false);
    }

    if (countRecentSwitches(activeRecord.switches, nowMs) >= MAX_SWITCHES_PER_24H) {
      return finish("", "limit", false, ["limit"]);
    }

    if (target === null) return finish("", "no-model", false);
    const to = `${target.instanceId}/${target.model}`;
    if (saved === null) return finish(to, "configure-failed", true);

    const configured = yield* Effect.promise(() => writeThreadConfig(threadId, target));
    const readBack = yield* Effect.promise(() => readThreadConfig(threadId));
    if (!configured || !verifyTargetConfig(readBack, target)) {
      const restored = yield* Effect.promise(() => restoreThreadConfig(threadId, saved));
      if (restored) return finish(to, "configure-failed", true);
      yield* block(candidate.record.switches);
      return finish(to, "restore-failed", true, ["restore-failed"]);
    }

    const baseSwitches = candidate.record.switches;
    yield* recordEntry.set({
      switches: [...baseSwitches, { runId, at: nowIso, from, to }],
      sendFailure: null,
    });

    const message = buildResumeMessage(from, to);
    const sent = yield* Effect.promise(() =>
      run("t3", ["thread", "send", "--json", threadId, "-"], { cwd: HOME, input: message }),
    );
    if (sent.code === 0) return finish(to, "sent", true);

    const postDetail = yield* Effect.promise(() => readThreadDetail(threadId));
    if (postDetail === null || postDetail.latestRunId === null) {
      return finish(to, "unconfirmed", true, ["unconfirmed"]);
    }
    if (postDetail.latestRunId !== runId) return finish(to, "sent", true);

    const prevCount =
      candidate.record.sendFailure?.runId === runId ? candidate.record.sendFailure.count : 0;
    const sendFailure: SendFailure = { runId, count: prevCount + 1, at: nowIso };
    yield* recordEntry.set({ switches: baseSwitches, sendFailure });

    const alerts: AlertReason[] = sendFailure.count >= MAX_SEND_FAILURES ? ["send-failed"] : [];
    const restored = yield* Effect.promise(() => restoreThreadConfig(threadId, saved));
    if (!restored) {
      yield* block(baseSwitches);
      alerts.push("restore-failed");
      return finish(to, "restore-failed", true, alerts);
    }
    return finish(to, "send-failed", true, alerts);
  });

const countRecentRetries = (attempts: RetryEntry[], nowMs: number) =>
  attempts.filter((entry) => {
    const atMs = parseIsoMs(entry.at);
    return atMs !== null && nowMs - atMs <= WINDOW_24H_MS;
  }).length;

const retryCandidate = (retryMode: "on" | "record", candidate: RetryCandidate) =>
  Effect.gen(function* () {
    const { threadId, runId, errorClass, fromInstance, fromModel } = candidate;
    const model = `${fromInstance}/${fromModel}`;
    const nowMs = Date.now();
    const nowIso = new Date(nowMs).toISOString();
    const finish = (outcome: Outcome, attempted: boolean, alerts: AlertReason[] = []) => ({
      threadId,
      from: model,
      to: model,
      outcome,
      attempted,
      alerts,
    });

    if (retryMode === "record") {
      if (countRecentRetries(candidate.record.attempts, nowMs) >= MAX_RETRIES_PER_24H) {
        return finish("retry-limit", false);
      }
      return finish("would-retry", true);
    }

    const switchRecordOpt = yield* store.entry(`${THREAD_PREFIX}${threadId}`, Schema.Unknown).get;
    if (!Option.isNone(switchRecordOpt) && parseThreadRecord(switchRecordOpt.value) === null) {
      return finish("retry-changed", false);
    }

    const recordEntry = store.entry(`${RETRY_PREFIX}${threadId}`, Schema.Unknown);
    const currentOpt = yield* recordEntry.get;
    let activeRecord = candidate.record;
    if (!Option.isNone(currentOpt)) {
      const parsed = parseRetryRecord(currentOpt.value);
      if (parsed === null) return finish("retry-changed", false);
      activeRecord = cleanRetryRecord(parsed, nowMs).cleaned;
    }

    // 同じ step が途中で落ちてやり直されたとき、送信済みか不明なら二重送信しない
    const priorAttempt = activeRecord.attempts.find((entry) => entry.runId === runId);
    if (priorAttempt !== undefined) {
      const recheck = yield* Effect.promise(() => readThreadDetail(threadId));
      const sent = recheck !== null && recheck.latestRunId !== null && recheck.latestRunId !== runId;
      return finish(sent ? "retry-sent" : "retry-unconfirmed", true, sent ? [] : ["retry-unconfirmed"]);
    }

    const preDetail = yield* Effect.promise(() => readThreadDetail(threadId));
    const modeNow = yield* store.entry(MODE_KEY, Schema.Unknown).get;
    const retryModeNow = yield* store.entry(RETRY_MODE_KEY, Schema.Unknown).get;
    if (
      Option.isNone(modeNow) ||
      modeNow.value !== "on" ||
      Option.isNone(retryModeNow) ||
      retryModeNow.value !== "on"
    ) {
      return finish("retry-changed", false);
    }

    if (
      preDetail === null ||
      classifyUntouchedFailure(preDetail) !== "retry" ||
      preDetail.lastErrorClass !== errorClass ||
      preDetail.latestRunId !== runId ||
      preDetail.providerInstanceId !== fromInstance ||
      preDetail.model !== fromModel
    ) {
      return finish("retry-changed", false);
    }

    if (countRecentRetries(activeRecord.attempts, nowMs) >= MAX_RETRIES_PER_24H) {
      return finish("retry-limit", false, ["retry-limit"]);
    }

    const message = buildRetryMessage(threadId, errorClass);
    yield* recordEntry.set({
      attempts: [...activeRecord.attempts, { runId, at: nowIso }],
    });

    const sent = yield* Effect.promise(() =>
      run("t3", ["thread", "send", "--json", threadId, "-"], { cwd: HOME, input: message }),
    );
    if (sent.code === 0) return finish("retry-sent", true);

    const postDetail = yield* Effect.promise(() => readThreadDetail(threadId));
    if (postDetail === null || postDetail.latestRunId === null) {
      return finish("retry-unconfirmed", true, ["retry-unconfirmed"]);
    }
    if (postDetail.latestRunId !== runId) return finish("retry-sent", true);
    return finish("retry-send-failed", true, ["retry-send-failed"]);
  });

// ---- 質問カード（別 workflow） ----

const quotaResumeAlert = workflow(
  "quota-resume-alert",
  { version: 1, payload: AlertPayloadSchema },
  Effect.fn(function* ({ reason, threadId }) {
    if (reason === "detect-failed" ? threadId !== "" : !IDENTIFIER.test(threadId)) {
      return yield* skip("入力の形が違う");
    }
    const text = REASON_TEXT[reason];
    const cardTitle =
      threadId === "" ? `自動再開の確認: ${text}` : `自動再開の確認: ${text}（${threadId}）`;
    yield* title(cardTitle);
    const answer = yield* ask("alert", {
      title: cardTitle,
      choices: ["確認した"],
      data: { reason, message: text, threadId },
      timeout: "20 hours",
    });
    return { acknowledged: !Option.isNone(answer) };
  }),
);

// ---- 本体 workflow ----

workflow(
  "quota-resume",
  { version: 2, payload: Tick, triggers: [every("15 minutes")], concurrency: 1 },
  Effect.fn(function* (tick, context?: { id?: string }) {
    const modeStep = yield* step.try(
      "mode",
      { returns: ModeStateSchema },
      Effect.gen(function* () {
        const modeOpt = yield* store.entry(MODE_KEY, Schema.Unknown).get;
        const rawMode = Option.isNone(modeOpt) ? null : modeOpt.value;
        const mode: Mode = rawMode === "on" || rawMode === "record" ? rawMode : "off";
        if (mode === "off") return { mode: "off", retryMode: "off", priorDetectFailures: 0 };

        const retryOpt = yield* store.entry(RETRY_MODE_KEY, Schema.Unknown).get;
        const retryMode = resolveRetryMode(mode, Option.isNone(retryOpt) ? null : retryOpt.value);

        const failOpt = yield* store.entry(DETECT_FAILURES_KEY, Schema.Unknown).get;
        const rawFail = Option.isNone(failOpt) ? 0 : failOpt.value;
        const priorDetectFailures =
          typeof rawFail === "number" && Number.isInteger(rawFail) && rawFail > 0 ? rawFail : 0;
        return { mode, retryMode, priorDetectFailures };
      }),
    );
    if (modeStep.outcome === "failed" || modeStep.value.mode === "off") {
      return yield* skip("停止中（mode: off）");
    }
    const { mode, retryMode, priorDetectFailures } = modeStep.value;

    yield* title(`停止スレッドの自動再開 ${tick.scheduledAt.slice(0, 16).replace("T", " ")}`);

    const detected = yield* step.try(
      "detect",
      { returns: DetectResultSchema },
      detectCandidates(mode, retryMode, priorDetectFailures),
    );

    let detectionFailed = true;
    let detectFailures = priorDetectFailures + 1;
    let candidates: Candidate[] = [];
    let retryCandidates: RetryCandidate[] = [];
    let suppressedAlerts: string[] = [];

    if (detected.outcome === "done") {
      ({ detectionFailed, detectFailures, candidates, retryCandidates, suppressedAlerts } = detected.value);
    } else {
      const fallback = yield* step.try(
        "detect-fallback",
        { returns: Schema.Array(Schema.String) },
        Effect.gen(function* () {
          const nowMs = Date.now();
          yield* store.entry(DETECT_FAILURES_KEY, Schema.Unknown).set(detectFailures);
          const suppressed: string[] = [];
          for (const { key, value } of yield* store.entries(ALERT_PREFIX, Schema.Unknown)) {
            const atMs = parseIsoMs(value);
            if (atMs !== null && nowMs - atMs <= RETENTION_7D_MS) suppressed.push(key);
          }
          return suppressed;
        }),
      );
      if (fallback.outcome === "done") suppressedAlerts = fallback.value;
    }

    const pendingAlerts: AlertItem[] =
      detectFailures >= MAX_DETECT_FAILURES ? [{ reason: "detect-failed", threadId: "" }] : [];

    let availableModels: Model[] = [];
    if (candidates.length > 0) {
      const modelsStep = yield* step.try(
        "models",
        { returns: Schema.Array(ModelSchema) },
        Effect.promise(loadAvailableModels),
      );
      if (modelsStep.outcome === "done") availableModels = modelsStep.value;
    }

    const actions: Action[] = [];
    let sendCount = 0;
    for (const [index, candidate] of candidates.entries()) {
      if (sendCount >= MAX_SWITCHES_PER_RUN) break;
      let saved: Model | null = null;
      if (mode === "on" && pickTargetModel(availableModels, candidate.fromInstance, candidate.fromModel) !== null) {
        const savedStep = yield* step.try(
          `config-${index}`,
          { returns: Schema.NullOr(ModelSchema) },
          Effect.promise(() => readThreadConfig(candidate.threadId)),
        );
        if (savedStep.outcome === "done") saved = savedStep.value;
      }
      const switched = yield* step.try(
        `switch-${index}`,
        { returns: SwitchStepSchema },
        switchCandidate(mode, candidate, availableModels, saved),
      );
      if (switched.outcome === "failed") continue;
      const { threadId, from, to, outcome, configured, alerts } = switched.value;
      actions.push({ threadId, from, to, outcome });
      if (configured) sendCount += 1;
      if (mode === "on") {
        for (const reason of alerts) pendingAlerts.push({ reason, threadId });
      }
    }

    if (retryMode !== "off") {
      for (const [index, candidate] of retryCandidates.entries()) {
        if (sendCount >= MAX_SWITCHES_PER_RUN) break;
        const retried = yield* step.try(
          `retry-${index}`,
          { returns: RetryStepSchema },
          retryCandidate(retryMode, candidate),
        );
        if (retried.outcome === "failed") continue;
        const { threadId, from, to, outcome, attempted, alerts } = retried.value;
        actions.push({ threadId, from, to, outcome });
        if (attempted) sendCount += 1;
        if (retryMode === "on") {
          for (const reason of alerts) pendingAlerts.push({ reason, threadId });
        }
      }
    }

    const suppressedSet = new Set(suppressedAlerts);
    const freshAlerts: AlertItem[] = [];
    for (const item of pendingAlerts) {
      const key = alertKey(item);
      if (suppressedSet.has(key)) continue;
      suppressedSet.add(key);
      freshAlerts.push(item);
    }

    let startedAlertCount = 0;
    if (freshAlerts.length > 0) {
      const runKey = context?.id ?? tick.scheduledAt;
      const started = yield* step.try(
        "alerts",
        { returns: Schema.Number },
        Effect.gen(function* () {
          const alertAt = new Date().toISOString();
          for (const item of freshAlerts) {
            const key = alertKey(item);
            yield* store.entry(key, Schema.Unknown).set(alertAt);
            yield* start(quotaResumeAlert, item, { key: `${key}/${runKey}` });
          }
          return freshAlerts.length;
        }),
      );
      if (started.outcome === "done") startedAlertCount = started.value;
    }

    if (actions.length === 0 && startedAlertCount === 0 && !detectionFailed) {
      return yield* skip("対象のスレッドなし");
    }
    return { mode, detectionFailed, actions };
  }),
);
