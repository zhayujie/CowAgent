import { test } from 'node:test'
import assert from 'node:assert/strict'
import { build } from 'esbuild'
import { fileURLToPath } from 'node:url'

const { outputFiles } = await build({
  entryPoints: [fileURLToPath(new URL('../src/renderer/src/lib/promptOptimize.ts', import.meta.url))],
  bundle: true, platform: 'node', format: 'esm', write: false,
})
const { promptContext, isSlashCommand, splitAddress } = await import(
  `data:text/javascript;base64,${Buffer.from(outputFiles[0].text).toString('base64')}`
)

const user = (content, rest = {}) => ({ role: 'user', content, ...rest })
const roster = [{ id: 'main', name: 'CowAgent' }, { id: 'hermes', name: 'Hermes' }]

test('the context is the last six messages, cut to 200 characters', () => {
  const context = promptContext(Array.from({ length: 9 }, (_, i) => user(`${i}`.repeat(300))))
  assert.deepEqual(context.map((m) => m.content), [3, 4, 5, 6, 7, 8].map((i) => `${i}`.repeat(200)))
})

test('the context shows what the user saw and skips messages without text', () => {
  const context = promptContext([
    user('expanded for the agent', { display: 'as typed' }),
    user('  '),
    { role: 'assistant', content: 'learned something', kind: 'evolution' },
    { role: 'assistant', content: 'answer' },
  ])
  assert.deepEqual(context, [{ role: 'user', content: 'as typed' }, { role: 'assistant', content: 'answer' }])
})

test('clearing the context drops what came before, compacting it does not', () => {
  const divider = (content) => ({ role: 'assistant', content, kind: 'divider' })
  assert.deepEqual(promptContext([user('old'), divider(''), user('new')]).map((m) => m.content), ['new'])
  assert.deepEqual(promptContext([user('old'), divider('Compacted'), user('new')]).map((m) => m.content), ['old', 'new'])
})

test('a slash command is told apart from a path', () => {
  for (const text of ['/clear', ' /steer be brief', '/skill list', '/install-browser']) assert.ok(isSlashCommand(text), text)
  for (const text of ['/etc/hosts is wrong', 'run /clear', '//', 'hello']) assert.ok(!isSlashCommand(text), text)
})

test('leading mentions are kept out of the rewrite', () => {
  assert.deepEqual(splitAddress('@Hermes, @CowAgent: fix it', roster), { address: '@Hermes, @CowAgent: ', body: 'fix it' })
  assert.deepEqual(splitAddress('@Hermes', roster), { address: '@Hermes', body: '' })
  assert.deepEqual(splitAddress('ask @Hermes', roster), { address: '', body: 'ask @Hermes' })
  assert.deepEqual(splitAddress('@Hermes fix it', []), { address: '', body: '@Hermes fix it' })
})
