import { runInNewContext } from 'node:vm'
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { build } from 'esbuild'
import { fileURLToPath } from 'node:url'

const { outputFiles } = await build({
  stdin: {
    contents: `
      export { useChatStore } from './store/chatStore'
      export { useSessionStore } from './store/sessionStore'
      export { useRunningStore } from './store/runningStore'
      export { useUnreadStore } from './store/unreadStore'
      export { default as api } from './api/client'
    `,
    resolveDir: fileURLToPath(new URL('../src/renderer/src/', import.meta.url)),
  },
  bundle: true, platform: 'node', format: 'cjs', write: false,
})

function setup(t) {
  const timers = []
  const mod = { exports: {} }
  runInNewContext(outputFiles[0].text, {
    module: mod,
    setTimeout: (fn) => timers.push(fn), clearTimeout() {},
    process: { env: {} },
    localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
    navigator: { language: 'en' },
    window: { addEventListener() {}, location: { hash: '' } },
    document: { addEventListener() {}, hasFocus: () => true, visibilityState: 'visible' },
    console,
  })
  const { useChatStore, useSessionStore, useRunningStore, useUnreadStore, api } = mod.exports
  useSessionStore.setState({ activeId: 'open', sessions: [{ session_id: 'open' }, { session_id: 'other' }] })
  const live = { sids: [], error: null }
  t.mock.method(api, 'getRunningSessions', async () => {
    if (live.error) throw live.error
    return live.sids.map((session_id) => ({ session_id, agent_id: '', request_id: `r-${session_id}` }))
  })
  return {
    timers, live, useChatStore,
    sync: async () => { timers.length = 0; await useRunningStore.getState().sync() },
    running: () => Object.keys(useRunningStore.getState().running),
    unread: () => Object.keys(useUnreadStore.getState().unread),
  }
}

test('a listed conversation running on the backend is marked until it ends', async (t) => {
  const env = setup(t)
  env.live.sids = ['other', 'not-listed']
  await env.sync()
  assert.deepEqual(env.running(), ['other'])
  assert.equal(env.timers.length, 1)

  env.live.sids = []
  await env.sync()
  assert.deepEqual(env.running(), [])
  assert.deepEqual(env.unread(), ['other'])
  assert.equal(env.timers.length, 0)
})

test('a backend without the endpoint shows no marks and is not polled', async (t) => {
  const env = setup(t)
  env.live.error = new Error('HTTP 404')
  await env.sync()
  assert.deepEqual(env.running(), [])
  assert.equal(env.timers.length, 0)
})

test('a conversation opened meanwhile is left to its own stream', async (t) => {
  const env = setup(t)
  env.live.sids = ['other']
  await env.sync()
  const patch = (isStreaming) => env.useChatStore.setState({ sessions: { other: { messages: [], isStreaming } } })
  patch(true)
  assert.deepEqual(env.running(), [])
  patch(false)
  env.live.sids = []
  await env.sync()
  assert.deepEqual(env.unread(), [])
})
