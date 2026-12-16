import { test } from 'node:test'
import assert from 'node:assert/strict'
import { build } from 'esbuild'
import { mkdtemp, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

const dir = await mkdtemp(path.join(tmpdir(), 'cow-schedule-link-'))
const outfile = path.join(dir, 'link.mjs')
await build({
  stdin: { contents: `export { scheduleLinkOf, scheduleLinksOf } from './src/renderer/src/lib/scheduleLink.ts';`, resolveDir: path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..') },
  outfile, bundle: true, platform: 'node', format: 'esm',
})
const { scheduleLinkOf, scheduleLinksOf } = await import(pathToFileURL(outfile))
test.after(() => rm(dir, { recursive: true, force: true }))

const step = (display, extra = {}) => ({ type: 'tool', name: 'scheduler', display, ...extra })

test('a scheduler step with the card link becomes a card', () => {
  assert.deepEqual(scheduleLinkOf(step('已创建定时任务：[每日简报](#schedule-a1B2)')), { id: 'a1B2', name: '每日简报' })
  assert.deepEqual(scheduleLinkOf(step('Scheduled task updated: [Brief](#schedule-x9)')), { id: 'x9', name: 'Brief' })
})

test('other steps keep their display', () => {
  assert.equal(scheduleLinkOf(step('plain text')), null)
  assert.equal(scheduleLinkOf(step('[x](#schedule-a1)', { is_error: true })), null)
  assert.equal(scheduleLinkOf(step('[x](#schedule-a1)', { name: 'bash' })), null)
  assert.equal(scheduleLinkOf({ type: 'thinking', content: '[x](#schedule-a1)' }), null)
})

test('one card per task, the sending task last', () => {
  const steps = [step('[A](#schedule-a1)'), step('[A2](#schedule-a1)'), step('[B](#schedule-b2)')]
  assert.deepEqual(scheduleLinksOf(steps, 'c3').map((l) => l.id), ['a1', 'b2', 'c3'])
  assert.deepEqual(scheduleLinksOf(steps, 'b2').map((l) => l.id), ['a1', 'b2'])
  assert.deepEqual(scheduleLinksOf(undefined, 'c3'), [{ id: 'c3', name: '', sent: true }])
  assert.equal(scheduleLinksOf(steps, 'c3')[0].sent, undefined)
  assert.deepEqual(scheduleLinksOf(undefined, undefined), [])
})
