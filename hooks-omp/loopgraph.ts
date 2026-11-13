/**
 * loopgraph for OMP. The other hooks are Claude Code hooks, which OMP does not
 * run.
 *
 * This file is the adapter and holds no gate logic. It runs the two hooks in
 * `../hooks` as subprocesses, with the same JSON on stdin that Claude Code
 * sends, and maps their answer onto OMP events:
 *
 *   a user prompt   -> hooks/spec_prompt.py  -> the contract, placed in context
 *   session_stop    -> hooks/loop_gate.py    -> `continue`, or the turn ends
 *
 * Three facts about OMP shape it.
 *
 * 1. One session is many requests. Each real prompt gets a turn id, and the
 *    hooks scope the goal and its criteria to that turn. A continuation is not
 *    a prompt: OMP delivers it as `before_agent_start` with the gate's own
 *    text, so every continuation text starts with RESUME_MARKER and the prompt
 *    handler skips it. Other gates on this machine use the same marker.
 * 2. `session_stop` never fires for a subagent, and a subagent prompt is not a
 *    user goal. Only the first session of the process is gated.
 * 3. A step in a main session costs a model round trip over the whole context.
 *    A turn that changed nothing is not asked for an end-state: the adapter
 *    reports `turn_mutated`, and the gate drops the demand for a quiet turn.
 *    "Changed nothing" is measured, not read off the tool names. The first live
 *    run wrote its file with `printf 'done' > hello.txt`; a detector that knew
 *    `edit` and `write` called that turn quiet and let it end unjudged. So the
 *    working tree is fingerprinted at the prompt, after each tool call and at
 *    the stop, and any difference is a change. Tool names and shell patterns
 *    cover what git cannot: a directory that is no repository, and a system
 *    outside the tree.
 *
 * It fails open. A missing interpreter, a hook error, a timeout or output that
 * does not parse ends the turn as if the extension were absent. The log says
 * so: one row per prompt and per stop in ~/.loopgraph/omp-gate.jsonl.
 * A slow check is not such an error. The gate runs under a time budget, a check
 * that does not fit is named and not run, and a pass it could not re-run counts
 * only while it is recent. A slow check holds the turn. It does not pass it.
 *
 * Install: copy or link this file into ~/.omp/agent/extensions/ and set
 * LOOPGRAPH_HOME when the repository is not at the default path.
 * Turn off: `disabledExtensions: [extension-module:loopgraph]` in config.yml.
 */

import { execFile, spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { appendFileSync, existsSync, mkdirSync, realpathSync, statSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

type Rec = Record<string, unknown>;
type StopOutcome = { continue: true; additionalContext: string } | undefined;
type ContextOutcome = { messages: unknown[] } | undefined;
type API = {
  on(event: "session_start", handler: (event: unknown, ctx: unknown) => Promise<undefined>): void;
  on(event: "input" | "before_agent_start", handler: (event: Rec, ctx: unknown) => Promise<undefined>): void;
  on(event: "tool_result", handler: (event: Rec, ctx: unknown) => Promise<undefined>): void;
  on(event: "context", handler: (event: Rec, ctx: unknown) => Promise<ContextOutcome>): void;
  on(event: "session_stop", handler: (event: unknown, ctx: unknown) => Promise<StopOutcome>): void;
};

/** Shared with ~/.omp/agent/lib/resume.ts. A prompt that carries it is a continuation. */
export const RESUME_MARKER = "[gate continuation]";

const HOME = process.env.HOME ?? "";
const LOG = process.env.LOOPGRAPH_OMP_GATE_LOG ?? `${HOME}/.loopgraph/omp-gate.jsonl`;
/** The prompt hook only reads and writes one SQLite file. */
const PROMPT_TIMEOUT_MS = 10_000;
/**
 * OMP discards the answer of an extension handler after 30 s (runner.ts,
 * EXTENSION_HANDLER_TIMEOUT_MS). A verdict that arrives later is lost and the
 * turn ends unjudged, so the stop hook gets a budget below that cap and the
 * child dies before the host stops waiting. The gate names every check it had
 * no time to run, and the agent runs those itself with `loopgraph run <id>`.
 */
const STOP_TIMEOUT_MS = Number(process.env.LOOPGRAPH_OMP_STOP_MS) || 27_000;
const STOP_BUDGET_S = Number(process.env.LOOPGRAPH_GATE_BUDGET_S) || 16;
/** One fingerprint of the working tree may take this long. Past it the answer is "unknown". */
const SNAPSHOT_MS = Number(process.env.LOOPGRAPH_OMP_SNAPSHOT_MS) || 4_000;
/** A stop waits this long for the looks in flight, then assumes a change. */
const SETTLE_MS = Number(process.env.LOOPGRAPH_OMP_SETTLE_MS) || 6_000;

/** Paths the harness treats as a scratchpad. Work there is not work. */
const SCRATCH = /^(\/private)?\/tmp\/|^\/var\/folders\//;

/** A command that changes a system outside the working tree. */
const EXTERNAL =
  /\b(git\s+(push|merge|rebase|commit)|glab\s+mr\s+(merge|create)|gh\s+pr\s+(merge|create)|kubectl\s+(apply|delete|patch|scale|rollout|create|replace|annotate|label|cordon|drain|set)|helm\s+(install|upgrade|uninstall|rollback)|argocd\s+app\s+(sync|set|delete)|terraform\s+(apply|destroy|import)|tofu\s+(apply|destroy)|aws\s+\S+\s+(create|put|delete|update|modify|run|start|stop|terminate|attach|detach|register|deregister|tag|untag|enable|disable)\S*|az\s+.*\b(create|delete|update|set)\b|wrangler\s+(deploy|publish)|npm\s+publish|docker\s+push)\b/;

/** An eval cell that writes: a mutating SDK call, an HTTP write, or a file opened for writing. */
const EVAL_WRITES =
  /\.\s*(?:create|delete|update|put|modify|attach|detach|terminate|register|deregister|tag|untag|enable|disable|patch|replace|remove)_[a-z0-9_]*\s*\(|requests\.(?:post|put|patch|delete)\s*\(|httpx\.(?:post|put|patch|delete)\s*\(|\bopen\s*\([^)]*,\s*["'][wax]|\bwrite(?:_text|_bytes|File|FileSync)?\s*\(|Bun\.write\s*\(/;

/**
 * A shell command that writes a file. Used where no repository can be
 * fingerprinted. A redirect counts unless it goes to a descriptor, /dev/null
 * or the scratchpad; a false hit costs one end-state question, a miss ends a
 * turn unjudged.
 */
const SHELL_WRITES =
  /(?<![0-9&<>])>>?\s*(?![&>])(?!\/dev\/)(?!(?:\/private)?\/tmp\/)(?!\/var\/folders\/)["']?[\w.~$/-]|\b(tee|rm|mv|cp|mkdir|rmdir|touch|chmod|chown|ln|truncate|install|patch|dd)\s+(?!-{1,2}help\b)\S|\bsed\s+(-\w*i|--in-place)|\bgit\s+(add|apply|checkout|restore|reset|stash|clean|rm|mv|cherry-pick|revert|am)\b|\b(npm|pnpm|yarn|bun)\s+(install|add|remove|i)\b|\buv\s+(add|remove|sync|pip\s+install)\b|\bpip3?\s+install\b/;

/**
 * A trial needs a control. With LOOPGRAPH_OMP_CONTROL_PCT set, that share of
 * sessions runs with the gate silent: no contract, no question, no
 * continuation. The adapter still measures whether each turn changed anything
 * and logs the stop, so the two arms can be compared on the same count.
 *
 * The arm belongs to the session, not the turn. A gated turn leaves its
 * `loopgraph add` calls in the conversation and its criteria in the graph, and
 * a later control turn in that session would inherit both. The arm is a hash
 * of the session id: a person cannot pick it and a resume cannot move it.
 */
const CONTROL_PCT = Number(process.env.LOOPGRAPH_OMP_CONTROL_PCT) || 0;

function armOf(session: string): "gate" | "control" {
  if (CONTROL_PCT <= 0) return "gate";
  const draw = Number.parseInt(createHash("sha256").update(session).digest("hex").slice(0, 8), 16) % 100;
  return draw < CONTROL_PCT ? "control" : "gate";
}

type Turn = {
  /** Unique per real user prompt. A continuation keeps it. */
  id: string;
  arm: "gate" | "control";
  text: string;
  /** The contract the prompt hook returned, placed after the user message. */
  contract: string | null;
  mutated: boolean;
  /** When the newest change of the turn landed. A pass older than this proves nothing. */
  lastMutationAt: string | null;
  /** The working tree at the last look: a fingerprint, no repository, or null for unknown. */
  snap: Snap;
  /** The one look in flight, if any. */
  looking: Promise<void> | null;
  /** A tool call ended while a look was in flight. One more look follows it. */
  lookAgain: boolean;
  /** True from this gate's first `continue` until a stop passes. */
  continuing: boolean;
  /** False once a stop passed. The next prompt event is then a new turn. */
  open: boolean;
};

/** Module scope: the factory runs once per session runner, the module once per process. */
const turns = new Map<string, Turn>();
let parent: string | undefined;
let counter = 0;

function loopgraphHome(): string {
  if (process.env.LOOPGRAPH_HOME) return process.env.LOOPGRAPH_HOME;
  try {
    // A linked install resolves to the repository. A copied one does not.
    const here = dirname(realpathSync(fileURLToPath(import.meta.url)));
    if (existsSync(join(here, "..", "hooks", "loop_gate.py"))) return join(here, "..");
  } catch {
    // fall through to the default path
  }
  return `${HOME}/src/loopgraph`;
}

function python(home: string): string {
  if (process.env.LOOPGRAPH_PYTHON) return process.env.LOOPGRAPH_PYTHON;
  const venv = join(home, ".venv", "bin", "python");
  return existsSync(venv) ? venv : "python3";
}

function sessionId(ctx: unknown): string | undefined {
  const manager = ctx && typeof ctx === "object" ? (ctx as Rec).sessionManager : undefined;
  const getter = manager && typeof manager === "object" ? (manager as Rec).getSessionId : undefined;
  if (typeof getter !== "function") return undefined;
  try {
    const id = getter.call(manager);
    return typeof id === "string" && id ? id : undefined;
  } catch {
    return undefined;
  }
}

function cwdOf(ctx: unknown): string {
  const cwd = ctx && typeof ctx === "object" ? (ctx as Rec).cwd : undefined;
  return typeof cwd === "string" && cwd ? cwd : process.cwd();
}

/** The user's words, from whichever key this build of the event uses. */
function promptText(event: Rec): string {
  for (const key of ["text", "content", "prompt", "message", "input"]) {
    const value = event[key];
    if (typeof value === "string" && value.length > 0) return value;
  }
  return "";
}

function toolOf(event: Rec): { name: string; input: Rec } {
  const name = event.toolName ?? event.name ?? event.tool;
  const raw = event.input ?? event.args ?? event.arguments ?? event.params ?? {};
  let input: Rec = {};
  if (typeof raw === "string") {
    try {
      input = JSON.parse(raw) as Rec;
    } catch {
      input = {};
    }
  } else if (raw && typeof raw === "object") {
    input = raw as Rec;
  }
  return { name: typeof name === "string" ? name : "", input };
}

/** True when the call, by its name and arguments alone, changed a real file or an outside system. */
function mutates(name: string, input: Rec): boolean {
  if (name === "bash") {
    const command = typeof input.command === "string" ? input.command : "";
    return EXTERNAL.test(command) || SHELL_WRITES.test(command);
  }
  if (name === "eval") {
    const code = typeof input.code === "string" ? input.code : "";
    return EXTERNAL.test(code) || EVAL_WRITES.test(code);
  }
  if (!["edit", "write", "ast_edit", "apply_patch", "notebook_edit"].includes(name)) return false;
  // An OMP `edit` names its files in `[path#TAG]` headers inside `input.input`.
  const paths: string[] = [];
  for (const key of ["path", "file_path", "filePath"]) if (typeof input[key] === "string") paths.push(input[key] as string);
  if (Array.isArray(input.paths)) for (const path of input.paths) if (typeof path === "string") paths.push(path);
  const body = typeof input.input === "string" ? input.input : "";
  for (const match of body.matchAll(/^\[(.+?)#[0-9A-Fa-f]{4}\]/gm)) paths.push(match[1]);
  return paths.some((path) => path && !SCRATCH.test(path) && !/^[a-z][a-z0-9+.-]+:\/\//.test(path));
}

const NOT_A_REPOSITORY = Symbol("not a repository");
/** A fingerprint, a definite "no repository here", or null: git gave no answer. */
type Snap = string | typeof NOT_A_REPOSITORY | null;
const REFUSED = Symbol("git exited non-zero");

/** stdout, REFUSED when git ran and said no, null when it did not finish. */
function git(cwd: string, args: string[]): Promise<string | typeof REFUSED | null> {
  const { promise, resolve } = Promise.withResolvers<string | typeof REFUSED | null>();
  execFile("git", ["-C", cwd, ...args], { timeout: SNAPSHOT_MS, maxBuffer: 256 * 1024 * 1024 }, (error, stdout) => {
    if (!error) return resolve(stdout);
    // An exit code is an answer. A kill, a timeout or a spawn failure is not.
    const answered = typeof (error as { code?: unknown }).code === "number" && !error.killed;
    resolve(answered ? REFUSED : null);
  });
  return promise;
}

/**
 * A fingerprint of the working tree: the commit, the tracked changes and the
 * untracked files. It is compared, never read. "No repository" is said only
 * when git itself says so: a git that is merely slow is "unknown", and
 * unknown must never read as "nothing here to watch".
 */
async function fingerprint(cwd: string): Promise<Snap> {
  const top = await git(cwd, ["rev-parse", "--show-toplevel"]);
  if (top === REFUSED) return NOT_A_REPOSITORY;
  if (top === null) return null;
  // A repository before its first commit has no HEAD and is still a
  // repository. Asked for both at once, git refused, and the tree of a new
  // project went unwatched. With no commit there is nothing to diff against,
  // so every file is listed and its size and time stand in for its content.
  const commit = await git(cwd, ["rev-parse", "--verify", "-q", "HEAD"]);
  if (commit === null) return null;
  const born = commit !== REFUSED;
  const [diff, untracked] = await Promise.all([
    born ? git(cwd, ["diff", "HEAD", "--no-ext-diff", "--binary"]) : Promise.resolve(""),
    git(cwd, ["ls-files", "--others", ...(born ? [] : ["--cached"]), "--exclude-standard", "-z"]),
  ]);
  if (typeof diff !== "string" || typeof untracked !== "string") return null;
  const head = `${top}${born ? commit : "unborn"}`;
  const hash = createHash("sha1").update(head).update("\0").update(diff);
  const root = top.trim();
  for (const file of untracked.split("\0")) {
    if (!file) continue;
    hash.update(`\0${file}`);
    try {
      const stat = statSync(join(root, file));
      hash.update(`:${stat.size}:${stat.mtimeMs}`);
    } catch {
      hash.update(":gone");
    }
  }
  return hash.digest("hex");
}

function after(ms: number): Promise<null> {
  const { promise, resolve } = Promise.withResolvers<null>();
  setTimeout(() => resolve(null), ms).unref?.();
  return promise;
}

function snapshot(cwd: string): Promise<Snap> {
  return Promise.race([fingerprint(cwd), after(SNAPSHOT_MS)]);
}

/** The turn changed something, no later than `at`. */
function changed(turn: Turn, at: string): void {
  turn.mutated = true;
  if (turn.lastMutationAt === null || at > turn.lastMutationAt) turn.lastMutationAt = at;
}

/**
 * Look at the tree again. At most one look runs and at most one waits, however
 * many tool calls end: a queue of them would outlast the 30 s a stop handler
 * has, and a stop that times out ends the turn unjudged. A difference is a
 * change no later than the moment this look began. So is any look with no
 * answer, and any look from a baseline that was never established: unknown is
 * not "unchanged". Only a definite "no repository" leaves it to the commands.
 */
function look(turn: Turn, cwd: string): void {
  if (turn.snap === NOT_A_REPOSITORY) return;
  if (turn.looking !== null) {
    turn.lookAgain = true;
    return;
  }
  const began = new Date().toISOString();
  turn.looking = snapshot(cwd)
    .then((now) => {
      if (typeof now !== "string" || typeof turn.snap !== "string" || now !== turn.snap) changed(turn, began);
      if (typeof now === "string") turn.snap = now;
    })
    .catch(() => changed(turn, began))
    .finally(() => {
      turn.looking = null;
      if (turn.lookAgain) {
        turn.lookAgain = false;
        look(turn, cwd);
      }
    });
}

/** Wait for the looks in flight, but not past `ms`. False when they did not finish. */
async function settled(turn: Turn, ms: number): Promise<boolean> {
  const deadline = Date.now() + ms;
  while (turn.looking !== null) {
    const left = deadline - Date.now();
    if (left <= 0) return false;
    await Promise.race([turn.looking, after(left)]);
  }
  return true;
}

function record(row: Rec): void {
  try {
    mkdirSync(dirname(LOG), { recursive: true, mode: 0o700 });
    appendFileSync(LOG, `${JSON.stringify({ ts: new Date().toISOString(), ...row })}\n`, { mode: 0o600 });
  } catch {
    // A ledger write must never take down a session.
  }
}

/**
 * Stop the hook. One SIGTERM, sent once: the evidence runner traps it, kills
 * the process group of the check it is running, and exits. A hook that is not
 * running a check dies of the signal itself.
 */
function stop(child: { pid?: number; kill(signal: NodeJS.Signals): boolean }): void {
  try {
    child.kill("SIGTERM");
  } catch {
    // already gone
  }
}

/** Run one hook the way Claude Code does: JSON on stdin, JSON or nothing on stdout. */
function runHook(
  hook: string,
  event: Rec,
  session: string,
  timeoutMs: number,
  extraEnv: Record<string, string> = {},
  signal?: AbortSignal,
): Promise<{ out: Rec; error?: string }> {
  const { promise, resolve } = Promise.withResolvers<{ out: Rec; error?: string }>();
  const home = loopgraphHome();
  const script = join(home, "hooks", hook);
  if (!existsSync(script)) {
    resolve({ out: {}, error: `no hook at ${script}` });
    return promise;
  }
  let stdout = "";
  try {
    const child = spawn(python(home), [script], {
      // Evidence commands are written relative to the project, as the agent's
      // shell sees it. The host process may have started somewhere else.
      cwd: typeof event.cwd === "string" && existsSync(event.cwd) ? event.cwd : undefined,
      env: { ...process.env, ...extraEnv, LOOPGRAPH_SESSION: session },
      stdio: ["pipe", "pipe", "ignore"],
    });
    // Every exit goes through `settle`, once. A timer or listener left armed
    // would signal the child again later, when the pid may belong to an
    // unrelated process.
    let settled = false;
    const settle = (result: { out: Rec; error?: string }, kill = false) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      signal?.removeEventListener("abort", abort);
      if (kill) stop(child);
      resolve(result);
    };
    const abort = () => settle({ out: {}, error: "aborted by the host" }, true);
    const timer = setTimeout(() => settle({ out: {}, error: `timeout after ${timeoutMs} ms` }, true), timeoutMs);
    if (signal?.aborted) abort();
    else signal?.addEventListener("abort", abort, { once: true });
    child.stdout.on("data", (chunk) => {
      stdout += String(chunk);
    });
    child.on("error", (error) => settle({ out: {}, error: String(error) }));
    child.on("close", () => {
      const text = stdout.trim();
      if (!text) return settle({ out: {} });
      try {
        settle({ out: JSON.parse(text) as Rec });
      } catch {
        settle({ out: {}, error: `unparseable hook output: ${text.slice(0, 120)}` });
      }
    });
    child.stdin.on("error", () => undefined);
    child.stdin.end(JSON.stringify(event));
  } catch (error) {
    resolve({ out: {}, error: String(error) });
  }
  return promise;
}

function signalOf(ctx: unknown): AbortSignal | undefined {
  const signal = ctx && typeof ctx === "object" ? (ctx as Rec).signal : undefined;
  return signal instanceof AbortSignal ? signal : undefined;
}

/** After the newest user message, never at the tail: the provider prefix cache needs a stable position. */
function afterLastUser(messages: unknown[], block: Rec): unknown[] {
  for (let index = messages.length - 1; index >= 0; index -= 1) {
    const message = messages[index];
    if (message && typeof message === "object" && (message as Rec).role === "user") {
      return [...messages.slice(0, index + 1), block, ...messages.slice(index + 1)];
    }
  }
  return [...messages, block];
}

function notify(ctx: unknown, text: string): void {
  const ui = ctx && typeof ctx === "object" ? (ctx as Rec).ui : undefined;
  const fn = ui && typeof ui === "object" ? (ui as Rec).notify : undefined;
  if (typeof fn !== "function") return;
  try {
    fn.call(ui, text, "warning");
  } catch {
    // The note is in the log either way.
  }
}

export default function (pi: API): void {
  pi.on("session_start", async (_event, ctx) => {
    parent ??= sessionId(ctx);
    return undefined;
  });

  // `input` fires in interactive mode only and `before_agent_start` in both, so
  // one prompt can arrive twice. An open turn with the same words is that prompt.
  for (const event of ["input", "before_agent_start"] as const) {
    pi.on(event, async (payload, ctx) => {
      const id = sessionId(ctx);
      if (id === undefined || id !== parent) return undefined;
      const text = promptText(payload);
      if (!text || text.includes(RESUME_MARKER)) return undefined;
      const current = turns.get(id);
      if (current && current.open && current.text === text) return undefined;
      counter += 1;
      const turnId = `${Date.now().toString(36)}-${counter}`;
      const turn: Turn = {
        id: turnId,
        arm: armOf(id),
        text,
        contract: null,
        mutated: false,
        lastMutationAt: null,
        snap: null,
        looking: null,
        lookAgain: false,
        continuing: false,
        open: true,
      };
      turns.set(id, turn);
      turn.snap = await snapshot(cwdOf(ctx));
      if (turn.arm === "control") {
        record({ event: "prompt", session: id, turn: turn.id, arm: turn.arm, contract: false });
        return undefined;
      }
      const { out, error } = await runHook(
        "spec_prompt.py",
        { hook_event_name: "UserPromptSubmit", prompt: text, cwd: cwdOf(ctx), turn_id: turn.id },
        id,
        PROMPT_TIMEOUT_MS,
        {},
        signalOf(ctx),
      );
      const specific = out.hookSpecificOutput;
      const contract = specific && typeof specific === "object" ? (specific as Rec).additionalContext : undefined;
      if (typeof contract === "string" && contract) turn.contract = contract;
      record({ event: "prompt", session: id, turn: turn.id, arm: turn.arm, contract: turn.contract !== null, error });
      return undefined;
    });
  }

  pi.on("tool_result", async (event, ctx) => {
    const id = sessionId(ctx);
    const turn = id === undefined ? undefined : turns.get(id);
    if (!turn || event.isError === true) return undefined;
    const { name, input } = toolOf(event);
    if (mutates(name, input)) {
      turn.mutated = true;
      turn.lastMutationAt = new Date().toISOString();
    }
    // Not awaited: a tool call must not wait for git. The stop waits.
    if (!["read", "grep", "glob", "find", "jg", "todo", "wait", "web_search"].includes(name)) look(turn, cwdOf(ctx));
    return undefined;
  });

  pi.on("context", async (event, ctx) => {
    const id = sessionId(ctx);
    const turn = id === undefined ? undefined : turns.get(id);
    const messages = event.messages;
    if (!turn || !turn.open || turn.contract === null || !Array.isArray(messages) || messages.length === 0) {
      return undefined;
    }
    const block: Rec = {
      role: "custom",
      customType: "loopgraph-contract",
      content: `<system-reminder>\n${turn.contract}\n</system-reminder>`,
      display: false,
      attribution: "system",
    };
    return { messages: afterLastUser(messages, block) };
  });

  pi.on("session_stop", async (_event, ctx) => {
    const id = sessionId(ctx);
    const turn = id === undefined ? undefined : turns.get(id);
    if (id === undefined || id !== parent || !turn) return undefined;
    const started = Date.now();
    look(turn, cwdOf(ctx));
    // Looks that do not finish in time leave the question open, and an open
    // question is answered "changed": the turn is asked, not waved through.
    if (!(await settled(turn, SETTLE_MS))) changed(turn, new Date().toISOString());
    if (turn.arm === "control") {
      record({ event: "stop", session: id, turn: turn.id, arm: turn.arm, mutated: turn.mutated, decision: "pass", ms: Date.now() - started });
      turn.open = false;
      return undefined;
    }
    const { out, error } = await runHook(
      "loop_gate.py",
      {
        hook_event_name: "Stop",
        cwd: cwdOf(ctx),
        stop_hook_active: turn.continuing,
        turn_mutated: turn.mutated,
        last_mutation_at: turn.lastMutationAt,
      },
      id,
      // What is left of the handler's time, not a fresh allowance.
      Math.max(1_000, STOP_TIMEOUT_MS - (Date.now() - started)),
      { LOOPGRAPH_GATE_BUDGET_S: String(STOP_BUDGET_S) },
      signalOf(ctx),
    );
    const blocked = out.decision === "block" && typeof out.reason === "string";
    const note = typeof out.systemMessage === "string" ? out.systemMessage : undefined;
    record({
      event: "stop",
      session: id,
      turn: turn.id,
      arm: turn.arm,
      mutated: turn.mutated,
      decision: blocked ? "continue" : "pass",
      note,
      ms: Date.now() - started,
      error,
    });
    if (note) notify(ctx, note);
    if (!blocked) {
      turn.continuing = false;
      turn.open = false;
      return undefined;
    }
    turn.continuing = true;
    return { continue: true, additionalContext: `${RESUME_MARKER} ${out.reason as string}` };
  });
}
