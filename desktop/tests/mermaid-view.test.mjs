import { test } from 'node:test'
import assert from 'node:assert/strict'
import { build } from 'esbuild'
import { mkdtemp, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

// The mermaid view logic is DOM-bound, but its state decisions are pure:
// zoom clamping and the Preview-click state transition. Pin those here; the
// click wiring itself is exercised by hand in the Electron shell.
const dir = await mkdtemp(path.join(tmpdir(), 'cow-mermaid-view-'))
const outfile = path.join(dir, 'view.mjs')
await build({
  stdin: { contents: `export { clampZoom, zoomStep, previewTargetState } from './src/renderer/src/components/mermaidView.ts';`, resolveDir: path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..') },
  outfile, bundle: true, platform: 'node', format: 'esm', external: ['mermaid'],
})
// i18n.ts (pulled in by mermaidView.ts) reads the saved language and the OS
// locale while it loads. Minimal browser globals let it evaluate under Node;
// the helpers under test never touch the DOM.
globalThis.window = globalThis.window || {}
globalThis.localStorage = globalThis.localStorage || { getItem: () => null, setItem: () => {} }
const { clampZoom, zoomStep, previewTargetState } = await import(pathToFileURL(outfile))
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
