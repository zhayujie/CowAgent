// SPDX-License-Identifier: Apache-2.0
// Compile against the pinned Claude-Mem source. This is a dedicated local
// database. Never point it at a shared Claude-Mem service or user transcript DB.
import { lstatSync, mkdirSync, realpathSync } from "node:fs";
import { join } from "node:path";
import { Database } from "bun:sqlite";
import { createHash } from "node:crypto";
import { SessionStore } from "./src/services/sqlite/SessionStore.ts";
import { loadRedactionConfig, redactSensitive } from "./src/utils/redaction.ts";
import { parseDecision, permittedText, selectDecisionWindow } from "./decision-window.ts";

export const digest = (v: unknown) => createHash("sha256").update(JSON.stringify(v)).digest("hex");
const redaction = loadRedactionConfig({
  CLAUDE_MEM_REDACT_ENABLED: "true",
  CLAUDE_MEM_REDACT_GENERIC_ENABLED: "true",
});
const clean = (s: unknown): s is string =>
  permittedText(s) && redactSensitive(s, redaction).redacted === s;
const empty = () => ({ notes: [] as string[], saved: false });
export type Action =
  | { op: "turn"; id: string; text: string; capture: boolean; recall: boolean }
  | { op: "status" }
  | { op: "clear"; confirm: boolean };

// Keep the one-shot child below the host deadline, including schema checks.
// Do not change the regular worker's five-second policy.
class ShortConnection extends Database {
  override run(...args: Parameters<Database["run"]>) {
    if (/^PRAGMA busy_timeout\s*=/i.test(args[0])) return super.run("PRAGMA busy_timeout=160");
    return super.run(...args);
  }
}
export function runScoped(file: string, scope: string, days: number, action: Action) {
  const start = performance.now();
  for (let i = 0; ; i++) {
    try {
      return attempt(file, scope, days, action);
    } catch (error) {
      if (
        !(error instanceof Error) ||
        !/database (?:table )?is locked|SQLITE_BUSY/iu.test(error.message) ||
        i === 3 ||
        performance.now() - start > 360
      )
        throw error;
      // In this disposable child only. The gateway event loop never sleeps.
      Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 20 * (i + 1));
    }
  }
}
function attempt(file: string, scope: string, days: number, action: Action) {
  if (!/^[0-9a-f]{64}$/u.test(scope) || !Number.isInteger(days) || days < 1 || days > 30)
    throw Error("Invalid scope or retention");
  if (action.op === "clear" && action.confirm !== true) throw Error("Confirm clearing this scope");
  if (action.op === "turn" && (!clean(action.text) || !(action.capture || action.recall)))
    return empty();
  const decision = action.op === "turn" && parseDecision(action.text);
  if (action.op === "turn" && (decision ? !action.capture : !action.recall)) return empty();
  const db = new ShortConnection(file);
  try {
    const store = new SessionStore(db, { syncOpsEnabled: false });
    db.run("PRAGMA secure_delete=ON");
    const work = db.transaction(() => {
      // Operate only on the designated host ledger. Never modify other observations.
      const filter =
        "project=? AND (title LIKE 'Host decision v1 %' OR title='OpenClaw preference or decision')";
      const remove = (suffix: string, ...params: (string | number)[]) =>
        Number(
          db.prepare("DELETE FROM observations WHERE " + filter + suffix).run(scope, ...params)
            .changes,
        );
      const expired = remove(" AND created_at_epoch<=?", Date.now() - days * 86400000);
      if (action.op === "clear") return { ...empty(), expired, deleted: remove("") };
      if (action.op === "status") {
        const row = db
          .prepare("SELECT COUNT(*) AS n FROM observations WHERE " + filter)
          .get(scope) as { n: number };
        return { ...empty(), expired, count: Number(row.n), retentionDays: days };
      }
      if (action.op !== "turn") throw Error("Unknown action");
      if (decision) {
        const title = "Host decision v1 " + digest([scope, action.id]);
        if (db.prepare("SELECT 1 FROM observations WHERE project=? AND title=?").get(scope, title))
          return empty();
        const session = store.getOrCreateManualSession(scope);
        const saved = store.storeObservation(
          session,
          scope,
          {
            type: "decision",
            title,
            subtitle: null,
            narrative: action.text.trim(),
            facts: [],
            concepts: [],
            files_read: [],
            files_modified: [],
          },
          0,
          0,
          undefined,
          undefined,
          { skipTitleDedup: true },
        );
        remove(
          " AND id IN (SELECT id FROM observations WHERE " +
            filter +
            " ORDER BY id DESC LIMIT -1 OFFSET 512)",
          scope,
        );
        return { ...empty(), saved: saved.inserted };
      }
      const rows = db
        .prepare(
          "SELECT id,narrative AS text FROM observations WHERE " +
            filter +
            " ORDER BY id DESC LIMIT 512",
        )
        .all(scope) as { id: number; text: string }[];
      const notes = selectDecisionWindow(
        rows.reverse().filter((r) => clean(r.text)),
        action.text,
      ).map((e) => e.text);
      return { ...empty(), notes };
    });
    return work.immediate();
  } finally {
    db.close();
  }
}

export function ownedFile(dir: string, name: "claude-mem.db" | "host.sqlite") {
  mkdirSync(dir, { mode: 0o700, recursive: true });
  const s = lstatSync(dir);
  if (
    !s.isDirectory() ||
    s.isSymbolicLink() ||
    (s.mode & 0o077) !== 0 ||
    s.uid !== process.getuid?.()
  )
    throw Error("Require owner-only state");
  const file = join(realpathSync(dir), name);
  for (const ext of ["", "-shm", "-wal", "-journal"]) {
    const st = lstatSync(file + ext, { throwIfNoEntry: false });
    if (st && (!st.isFile() || st.nlink !== 1 || (st.mode & 0o077) !== 0 || st.uid !== s.uid))
      throw Error("Unsafe storage");
  }
  return file;
}
