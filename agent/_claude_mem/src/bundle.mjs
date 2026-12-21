// SPDX-License-Identifier: Apache-2.0
import { resolve } from "node:path";
for (const [src, dest] of [
  ["worker.ts", "claude-mem.mjs"],
]) {
  const compiled = await Bun.build({
    entrypoints: ["./" + src],
    target: "node",
    // Bun otherwise embeds the builder's temporary path in Node ESM.
    // Let the pinned core use its fileURLToPath(import.meta.url) fallback.
    define: { __dirname: "undefined" },
    minify: true,
    outdir: "./out",
    naming: dest,
    plugins: [
      {
        name: "sqlite",
        setup(build) {
          build.onResolve({ filter: /^bun:sqlite$/ }, () => ({ path: resolve("sqlite.js") }));
        },
      },
    ],
  });
  if (!compiled.success) throw Error(compiled.logs.map(String).join("\n"));
}
