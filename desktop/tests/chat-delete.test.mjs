import { runInNewContext } from 'node:vm'
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { build } from 'esbuild'
import { fileURLToPath } from 'node:url'

const { outputFiles } = await build({
  stdin: {
    contents: `
      export { useChatStore } from './store/chatStore'
      export { useConfirmStore } from './store/confirmStore'
      export { default as api } from './api/client'
    `,
    resolveDir: fileURLToPath(new URL('../src/renderer/src/', import.meta.url)),
  },
  bundle: true, platform: 'node', format: 'cjs', write: false,
})
const mod = { exports: {} }
runInNewContext(outputFiles[0].text, {
  module: mod,
  process: { env: {} },
  localStorage: { getItem: () => null },
  navigator: { language: 'en' },
  window: { addEventListener() {} },
  document: { addEventListener() {} },
})
const { useChatStore, useConfirmStore, api } = mod.exports

test('Delete asks first and never cascades into later turns', async (t) => {
  const remove = t.mock.method(api, 'deleteMessage', async () => ({}))
  const reload = t.mock.fn(async () => true)
  useChatStore.setState({ loadHistory: reload })
  const { deleteMessage } = useChatStore.getState()
  const cancelled = deleteMessage('session', 5)
  useConfirmStore.getState().answer(false)
  await cancelled
  assert.equal(remove.mock.callCount(), 0)
  assert.equal(reload.mock.callCount(), 0)

  const confirmed = deleteMessage('session', 5)
  assert.equal(remove.mock.callCount(), 0)
  useConfirmStore.getState().answer(true)
  await confirmed
  assert.equal(remove.mock.callCount(), 1)
  const [opts] = remove.mock.calls[0].arguments
  assert.equal(opts.sessionId, 'session')
  assert.equal(opts.userSeq, 5)
  assert.equal(opts.deleteUser, true)
  assert.equal(opts.cascade, false)
  assert.deepEqual([...reload.mock.calls[0].arguments], ['session', 1])
})
