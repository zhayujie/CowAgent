import { test } from 'node:test'
import assert from 'node:assert/strict'
import { build } from 'esbuild'
import { mkdtemp, rm, readFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const dir = await mkdtemp(path.join(tmpdir(), 'cow-mermaid-view-'))

// The view logic is DOM-bound, but its state decisions are pure; the fence
// markup is checked through the real renderer. Bundle both modules once and
// drive them under Node with minimal browser globals.
const outfile = path.join(dir, 'view.mjs')
await build({
  stdin: {
    contents: `export { clampZoom, zoomStep, previewTargetState } from './src/renderer/src/components/mermaidView.ts';
export { markdownToHtml } from './src/renderer/src/components/Markdown.tsx';`,
    resolveDir: root,
  },
  outfile,
  bundle: true,
  platform: 'node',
  format: 'esm',
  jsx: 'automatic',
  external: ['mermaid'],
  logLevel: 'silent',
})

// i18n.ts (pulled in by the renderer) and the workspace store read the saved
// language and localStorage while they load. Minimal browser globals let them
// evaluate under Node; the helpers under test never touch a real DOM.
globalThis.window = globalThis.window || {}
globalThis.localStorage = globalThis.localStorage || { getItem: () => null, setItem: () => {}, removeItem: () => {} }
const { clampZoom, zoomStep, previewTargetState, markdownToHtml } = await import(pathToFileURL(outfile))
test.after(() => rm(dir, { recursive: true, force: true }))

test('zoom clamps to the allowed range', () => {
  assert.equal(clampZoom(0.1), 0.4)
  assert.equal(clampZoom(10), 3)
  assert.equal(clampZoom(1.5), 1.5)
  // Non-finite input (a corrupt dataset attribute) resets instead of sticking.
  assert.equal(clampZoom(NaN), 1)
  assert.equal(clampZoom(Infinity), 1)
})

test('zoom steps move by 25% and clamp at the ends', () => {
  assert.equal(zoomStep(1, 'in'), 1.25)
  assert.equal(zoomStep(1.25, 'out'), 1)
  assert.equal(zoomStep(2.9, 'in'), 3) // 3.625 clamps to max
  assert.equal(zoomStep(0.4, 'out'), 0.4) // 0.32 clamps to min
  assert.equal(zoomStep(3, 'reset'), 1)
  assert.equal(zoomStep(2, 'sideways'), 1) // unknown action resets
})

test('a Preview click only restarts idle or failed blocks', () => {
  assert.equal(previewTargetState('idle'), 'pending')
  // An invalid block retries, so a second click after a failed load can succeed.
  assert.equal(previewTargetState('invalid'), 'pending')
  assert.equal(previewTargetState('done'), null)
  assert.equal(previewTargetState('pending'), null)
  assert.equal(previewTargetState('rendering'), null)
  assert.equal(previewTargetState(undefined), null)
})

test('a mermaid fence renders as a code block with a Code/Preview switch', () => {
  const html = markdownToHtml('```mermaid\ngraph TD;\n  A-->B\n```\n')
  // Starts in the code view; the diagram library is not pulled in until Preview.
  assert.match(html, /class="mermaid-block" data-mermaid="idle" data-mermaid-mode="code"/)
  assert.match(html, /data-mermaid-view="code"/)
  assert.match(html, /data-mermaid-view="chart"/)
  // The source stays in a real <pre><code> for the copy button and re-renders.
  assert.match(html, /<pre><code class="language-mermaid">graph TD;\n {2}A--&gt;B\n<\/code><\/pre>/)
  // The usual code-block header (language label + copy button) is intact.
  assert.match(html, /code-block-header/)
  assert.match(html, /code-copy-btn/)
})

test('the mermaid fence match is case-insensitive and other fences are untouched', () => {
  const mixed = markdownToHtml('```Mermaid\ngraph LR;\n```\n')
  assert.match(mixed, /class="mermaid-block"/)
  const plain = markdownToHtml('```python\nprint("hi")\n```\n')
  assert.doesNotMatch(plain, /mermaid-block/)
  assert.match(plain, /code-block-wrapper/)
})

test('mermaid stays a dev dependency so electron-builder does not ship its tree', () => {
  // Review feedback on #4336: with mermaid in "dependencies", electron-builder
  // packs its whole dependency tree into app.asar (~125 MB unpacked). As a
  // devDependency it is only used by the Vite build, which emits one lazy
  // chunk into dist/ — the packaged app grows by that chunk, not the tree.
  return readFile(path.join(root, 'package.json'), 'utf8').then((raw) => {
    const pkg = JSON.parse(raw)
    assert.equal(pkg.dependencies?.mermaid, undefined, 'mermaid must not be a production dependency')
    assert.ok(pkg.devDependencies?.mermaid, 'mermaid must be a devDependency for the Vite build')
  })
})