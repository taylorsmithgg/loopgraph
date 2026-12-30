// Drives hooks-omp/loopgraph.ts the way OMP does, with a fake host. One JSON
// line per step on stdout. The steps come from argv[2] as a JSON array.
import { spawnSync } from "node:child_process";
import factory from "../hooks-omp/loopgraph.ts";

type Rec = Record<string, unknown>;
const handlers = new Map<string, ((event: Rec, ctx: unknown) => Promise<unknown>)[]>();
factory({
  on(event: string, handler: (event: Rec, ctx: unknown) => Promise<unknown>) {
    handlers.set(event, [...(handlers.get(event) ?? []), handler]);
  },
} as never);

const ctxFor = (session: string, abortMs?: number) => ({
  cwd: process.env.DRIVER_CWD,
  sessionManager: { getSessionId: () => session },
  // The host aborts a handler it stops waiting for.
  signal: abortMs === undefined ? undefined : AbortSignal.timeout(abortMs),
});
/** The main session. Steps that name another session play a subagent. */
const MAIN = process.env.DRIVER_SESSION ?? "omp-main";
type Step = { event: string; payload?: Rec; session?: string; abortMs?: number };
for (const step of JSON.parse(process.argv[2]) as Step[]) {
  let result: unknown;
  if (step.event === "exec") {
    // A tool subprocess: OMP exports the session id to it as PI_SESSION_ID.
    const argv = step.payload?.argv as string[];
    const run = spawnSync(argv[0], argv.slice(1), {
      cwd: process.env.DRIVER_CWD,
      env: { ...process.env, PI_SESSION_ID: step.session ?? MAIN, ...((step.payload?.env as Rec) ?? {}) },
      encoding: "utf8",
    });
    const stdout = step.payload?.capture ? run.stdout.slice(-2000) : undefined;
    console.log(JSON.stringify({ event: "exec", result: { status: run.status, stderr: run.stderr.slice(-400), stdout } }));
    continue;
  }
  for (const handler of handlers.get(step.event) ?? []) {
    result = (await handler(step.payload ?? {}, ctxFor(step.session ?? MAIN, step.abortMs))) ?? result;
  }
  console.log(JSON.stringify({ event: step.event, result: result ?? null }));
}
