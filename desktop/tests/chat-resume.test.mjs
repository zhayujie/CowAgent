import { runInNewContext } from 'node:vm'
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { build } from 'esbuild'
import { fileURLToPath } from 'node:url'

const { outputFiles } = await build({
  stdin: {
    contents: `
      export { useChatStore } from './store/chatStore'
      export { useUnreadStore } from './store/unreadStore'
      export { default as api } from './api/client'
    `,
    resolveDir: fileURLToPath(new URL('../src/renderer/src/', import.meta.url)),
  },
  bundle: true, platform: 'node', format: 'cjs', write: false,
})

const settle = () => new Promise((resolve) => setImmediate(resolve))
const running = (steps, extra) => ({
  page: 1, has_more: false,
  messages: [
    { role: 'user', content: 'q', _seq: 1 },
    { role: 'assistant', content: '', _seq: 1 + steps, run_id: 'run1', run_state: 'running',
      steps: Array.from({ length: steps }, (_, i) => ({ type: 'tool', id: `t${i}`, name: 'bash' })) },
  ],
  ...extra,
})

function setup(t) {
  const timers = []
  const streams = []
  const mod = { exports: {} }
  runInNewContext(outputFiles[0].text, {
    module: mod,
    setTimeout: (fn) => timers.push(fn), clearTimeout: (id) => { if (id) timers[id - 1] = null },
    process: { env: {} },
    localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
    navigator: { language: 'en' },
    window: { addEventListener() {} },
    document: { addEventListener() {}, hasFocus: () => true },
    requestAnimationFrame: () => 1, cancelAnimationFrame() {},
    console,
  })
  const { useChatStore, useUnreadStore, api } = mod.exports
  t.mock.method(api, 'createSSEStream', (requestId, afterSeq) => {
    const es = { requestId, afterSeq, close() { this.closed = true } }
    es.emit = (data) => es.onmessage({ data: JSON.stringify(data) })
    streams.push(es)
    return es
  })
  const history = t.mock.method(api, 'getHistory', async () => history.page)
  const session = () => useChatStore.getState().sessions.s
  const tick = async () => {
    for (const fn of timers.splice(0)) fn?.()
    await settle()
  }
  const unread = () => Object.keys(useUnreadStore.getState().unread)
  return { api, unread, history, streams, session, tick, chat: useChatStore.getState() }
}

test('a reply running on the backend is streamed on, with its stop control', async (t) => {
  const env = setup(t)
  env.history.page = running(2, { active_request: { request_id: 'r1', after_seq: 7 } })
  await env.chat.loadHistory('s')

  assert.equal(env.streams.length, 1)
  assert.equal(env.streams[0].afterSeq, 7)
  assert.equal(env.session().isStreaming, true)
  assert.equal(env.session().requestId, 'r1')
  assert.equal(env.session().messages.at(-1).runState, undefined)

  env.streams[0].emit({ type: 'tool_start', tool: 'bash', tool_call_id: 't9' })
  assert.equal(env.session().messages.at(-1).steps.length, 3)
  env.streams[0].emit({ type: 'done', content: 'answer' })
  assert.equal(env.session().isStreaming, false)
  assert.equal(env.session().messages.length, 2)
  assert.equal(env.session().messages.at(-1).content, 'answer')
})

test('a stopped reply still winding down is not picked up again', async (t) => {
  const env = setup(t)
  t.mock.method(env.api, 'cancel', async () => ({}))
  env.history.page = running(2, { active_request: { request_id: 'r1', after_seq: 7 } })
  await env.chat.loadHistory('s')
  await env.chat.cancel('s')
  await env.chat.loadHistory('s')

  assert.equal(env.streams.length, 1)
  assert.equal(env.session().isStreaming, false)
})

test('a point the event log has dropped waits for the next stored step', async (t) => {
  const env = setup(t)
  env.history.page = running(2, { active_request: { request_id: 'r1', after_seq: 7 } })
  await env.chat.loadHistory('s')
  env.streams[0].emit({ type: 'resync_required' })
  await settle()
  assert.equal(env.streams.length, 1)
  assert.equal(env.session().isStreaming, false)

  env.history.page = running(4, { active_request: { request_id: 'r1', after_seq: 20 } })
  await env.tick()
  assert.equal(env.streams.length, 2)
  assert.equal(env.streams[1].afterSeq, 20)
})

test('a followed reply stops reading "still running" after a new message is sent', async (t) => {
  const env = setup(t)
  env.history.page = running(2)
  await env.chat.loadHistory('s')
  assert.equal(env.session().messages[1].runState, 'running')

  t.mock.method(env.api, 'sendMessage', async () => ({ status: 'success', stream: true, request_id: 'r2' }))
  await env.chat.send('s', 'continue', [])
  env.history.page = running(5)
  env.history.page.messages[1] = { ...env.history.page.messages[1], content: 'first answer', run_state: undefined }
  await env.tick()

  const { messages, isStreaming } = env.session()
  assert.equal(messages.length, 4)
  assert.equal(messages[1].runState, undefined)
  assert.equal(messages[1].content, 'first answer')
  assert.equal(isStreaming, true, 'the new turn keeps streaming')
})

test('a reply stopped from another client is not marked as a new result', async (t) => {
  for (const stopped of [true, false]) {
    const env = setup(t)
    env.history.page = running(2, { active_request: { request_id: 'r1', after_seq: 7 } })
    await env.chat.loadHistory('s')
    if (stopped) env.streams[0].emit({ type: 'cancelled' })
    env.streams[0].emit({ type: 'done', content: 'answer' })
    assert.deepEqual(env.unread(), stopped ? [] : ['s'])
    t.mock.restoreAll()
  }
})
