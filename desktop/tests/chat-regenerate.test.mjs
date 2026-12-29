import { runInNewContext } from 'node:vm'
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { build } from 'esbuild'
import { fileURLToPath } from 'node:url'

const { outputFiles } = await build({
  stdin: {
    contents: `
      export { useChatStore } from './store/chatStore'
      export { default as api } from './api/client'
    `,
    resolveDir: fileURLToPath(new URL('../src/renderer/src/', import.meta.url)),
  },
  bundle: true, platform: 'node', format: 'cjs', write: false,
})
const mod = { exports: {} }
runInNewContext(outputFiles[0].text, {
  module: mod,
  clearTimeout,
  process: { env: {} },
  localStorage: { getItem: () => null },
  navigator: { language: 'en' },
  window: { addEventListener() {} },
  document: { addEventListener() {} },
})
const { useChatStore, api } = mod.exports

test('task results never regenerate the preceding user turn', async (t) => {
  t.mock.method(api, 'getHistory', async () => ({
    page: 1, has_more: false,
    messages: [
      { role: 'user', content: 'first', _seq: 1 },
      { role: 'assistant', content: 'answer', _seq: 2 },
      { role: 'assistant', content: 'report', _seq: 4, standalone: true },
      { role: 'assistant', content: 'result', _seq: 6, schedule_task_id: 'daily' },
    ],
  }))
  const remove = t.mock.method(api, 'deleteMessage', async () => ({}))
  const send = t.mock.fn()
  useChatStore.setState({ send })
  const chat = useChatStore.getState()
  assert.equal(await chat.loadHistory('s'), true)
  chat.receivePush('s', 'task done', 'task_push_123')
  chat.receivePush('s', 'daily report', 'scheduler_daily_123')
  const { messages } = useChatStore.getState().sessions.s
  assert.equal(messages.length, 6)
  for (const result of messages.slice(2)) {
    assert.equal(result.standalone, true)
    await chat.regenerate('s', result.id)
  }
  assert.equal(remove.mock.callCount(), 0)
  assert.equal(send.mock.callCount(), 0)
  await chat.regenerate('s', messages[1].id)
  assert.equal(remove.mock.callCount(), 1)
  assert.equal(send.mock.callCount(), 1)
})
