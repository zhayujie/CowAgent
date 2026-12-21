// SPDX-License-Identifier: Apache-2.0
// One JSON request over private stdio. The parent supplies authenticated
// scope, consent and the raw user turn, never a tool argument from an LLM.
import { existsSync } from "node:fs";
import { isAbsolute } from "node:path";
import { digest, ownedFile, runScoped, type Action } from "./store.ts";

process.umask(0o077);
function id(x: unknown): x is string {
  return (
    typeof x === "string" &&
    x.length >= 1 &&
    x.length <= 256 &&
    !/[\p{Cc}\p{Cf}]/u.test(x) &&
    x === x.trim()
  );
}
function localDir() {
  const dir = process.env.CLAUDE_MEM_DATA_DIR;
  if (!dir || !isAbsolute(dir) || !dir.endsWith("/claude-mem-host-v1"))
    throw Error("Require dedicated directory");
  return ownedFile(dir, "host.sqlite");
}

async function main() {
  let raw = "";
  process.stdin.setEncoding("utf8");
  for await (const part of process.stdin) {
    raw += part;
    if (raw.length > 8192) throw Error("Too large");
  }
  const r = JSON.parse(raw);
  const scope = [r.host, r.user, r.agent, r.workspace];
  if (r.v !== 1 || !scope.every(id)) throw Error("Missing identity");
  if (
    r.op === "turn" &&
    (r.enabled !== true ||
      r.origin !== "user" ||
      r.sensitive !== false ||
      r.read !== true ||
      typeof r.write !== "boolean" ||
      !id(r.id) ||
      typeof r.text !== "string")
  )
    return { saved: false, notes: [] };
  let action: Action;
  if (r.op === "turn")
    action = { op: "turn", text: r.text, id: r.id, recall: r.read, capture: r.write };
  else if (r.op === "clear" && r.confirm === true && r.operator === true)
    action = { op: "clear", confirm: true };
  else if (r.op === "status" && r.operator === true) action = { op: "status" };
  else throw Error("Operator action required");
  const file = localDir();
  if (action.op !== "turn" && !existsSync(file))
    return { saved: false, notes: [], count: 0, deleted: 0 };
  return runScoped(file, digest(["host-v1", ...scope]), r.days ?? 7, action);
}
try {
  const result = await main();
  process.stdout.write(JSON.stringify({ ok: true, ...result }) + "\n");
} catch {
  // Do not emit an exception, prompt or filesystem path across this boundary.
  process.stdout.write('{"ok":false,"saved":false,"notes":[]}\n');
  process.exitCode = 1;
}
