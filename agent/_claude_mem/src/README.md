# Rebuild the optional terminal worker

These are the TypeScript sources for the bundled Node worker. Only the reviewed `claude-mem.mjs` runs on user machines. Installation does not run a build or download a dependency. The Python adapter verifies the worker digest when reading a grant.

To reproduce the worker, use Bun 1.4.4 and a fresh scratch directory. From the CowAgent repository root, prepare three pinned public inputs.

```sh
set -eu
src="$PWD/agent/_claude_mem/src"
scratch="$(mktemp -d)"
cd "$scratch"
curl -fLsS https://codeload.github.com/thedotmack/claude-mem/tar.gz/0a6d0e03f802d7c4213a82a9c74e07fb93570575 -o claude-mem.tar.gz
curl -fLsS https://registry.npmjs.org/zod/-/zod-4.6.7.tgz -o zod.tgz
curl -fLsS https://raw.githubusercontent.com/NVIDIA/NemoClaw/27d3306e4bb956862465e199f2975597aa6b258b/image/fabric/claude-mem/sqlite.js -o sqlite.js
```

In the same shell, verify the downloads, unpack only the required sources and compare the generated file with the proposed bundle. No package installation or postinstall scripts are needed.

```sh
set -eu
test "$(bun --version)" = 1.4.4
shasum -a 256 -c <<'HASHES'
8ff3ed2e594a813c6c1f5ad0c0d33ec1a73647823bfa999f8fd33cf555adc20a  claude-mem.tar.gz
84efd155bed93270286e793fc951be270b536cbd5b0eeb111f0fa3967201d698  zod.tgz
9de5e012acb9a80168938c0e0846d04784db2a23f20d1efb552bcc0cb63e12ea  sqlite.js
HASHES
base=claude-mem-0a6d0e03f802d7c4213a82a9c74e07fb93570575
tar -xzf claude-mem.tar.gz "$base/src" "$base/package.json"
mkdir -p "$base/node_modules/zod"
tar -xzf zod.tgz -C "$base/node_modules/zod" --strip-components=1
cp sqlite.js "$src/"*.ts "$src/bundle.mjs" "$base/"
cd "$base"
bun test ./decision-window.test.ts
bun bundle.mjs
cmp out/claude-mem.mjs "$src/../claude-mem.mjs"
```

Keep the licenses and origin notes next to the bundle. An intentional update also requires changing the digest in `../__init__.py`. Existing grants will then stop working until the user approves the new worker.
