import { test, beforeEach } from 'node:test'
import assert from 'node:assert/strict'
import { build } from 'esbuild'
import { mkdtemp, realpath, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

// The queue store is tested against a stand-in chat store: it only needs the
// per-session streaming flag, send, cancel and the turn-end notification.
const CHAT_STUB = `
const listeners = new Set()
export const sessions = {}
export const sent = []
export const cancelled = []
export function onTurnEnd(fn) { listeners.add(fn); return () => listeners.delete(fn) }
export function endTurn(sid, outcome) {
  sessions[sid] = { isStreaming: false }
  listeners.forEach((fn) => fn(sid, outcome))
}
export const useChatStore = {
  getState: () => ({
    sessions,
    send: async (sid, text, attachments) => {
      sent.push({ sid, text, attachments })
      sessions[sid] = { isStreaming: true }
    },
    cancel: async (sid) => {
      cancelled.push(sid)
      endTurn(sid, 'stopped')
    },
  }),
}
`

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
// macOS hands out /var/... for a path esbuild resolves as /private/var/...; one
// spelling keeps the stub a single module for the test and the store alike.
const dir = await realpath(await mkdtemp(path.join(tmpdir(), 'cow-message-queue-')))
const stubFile = path.join(dir, 'chatStore.stub.mjs')
await writeFile(stubFile, CHAT_STUB)
const outfile = path.join(dir, 'queue.mjs')
await build({
  stdin: {
    contents: `export { useMessageQueueStore, MESSAGE_QUEUE_MAX } from './src/renderer/src/store/messageQueueStore.ts'; export * as chat from ${JSON.stringify(stubFile)};`,
    resolveDir: root,
  },
  outfile,
  bundle: true,
  platform: 'node',
  format: 'esm',
  plugins: [
    {
      name: 'chat-store-stub',
      setup(b) {
        b.onResolve({ filter: /\/chatStore$/ }, () => ({ path: stubFile }))
      },
    },
  ],
})
// The store reads its saved lists when the module loads; importing the bundle
// again under a new URL is a fresh start over the same storage.
const storage = new Map()
Object.defineProperty(globalThis, 'localStorage', {
  configurable: true,
  writable: true,
  value: {
    getItem: (k) => (storage.has(k) ? storage.get(k) : null),
    setItem: (k, v) => storage.set(k, String(v)),
    removeItem: (k) => storage.delete(k),
  },
})
let launches = 0
const launch = () => import(`${pathToFileURL(outfile).href}?launch=${++launches}`)

const { useMessageQueueStore, MESSAGE_QUEUE_MAX, chat } = await launch()
test.after(() => rm(dir, { recursive: true, force: true }))

const store = () => useMessageQueueStore.getState()
const tick = () => new Promise((resolve) => setTimeout(resolve, 0))
const texts = (sid) => (store().queues[sid]?.items || []).map((i) => i.text)
const busy = (sid) => {
  chat.sessions[sid] = { isStreaming: true }
}

beforeEach(() => {
  storage.clear()
  useMessageQueueStore.setState({ queues: {}, viewing: 'a' })
  for (const k of Object.keys(chat.sessions)) delete chat.sessions[k]
  chat.sent.length = 0
  chat.cancelled.length = 0
})

test('a normal finish posts the waiting messages one at a time, in order', async () => {
  busy('a')
  assert.equal(store().enqueue('a', 'first', []), true)
  assert.equal(store().enqueue('a', 'second', [{ file_path: '/tmp/x.png', file_name: 'x.png', file_type: 'image' }]), true)

  chat.endTurn('a', 'done')
  await tick()
  assert.deepEqual(chat.sent.map((s) => s.text), ['first'])
  assert.deepEqual(texts('a'), ['second'])

  chat.endTurn('a', 'done')
  await tick()
  assert.deepEqual(chat.sent.map((s) => s.text), ['first', 'second'])
  assert.equal(chat.sent[1].attachments[0].file_path, '/tmp/x.png')
  assert.equal(store().queues.a, undefined)
})

for (const outcome of ['stopped', 'failed']) {
  test(`a ${outcome} reply pauses the list until the user resumes`, async () => {
    busy('a')
    store().enqueue('a', 'next', [])
    chat.endTurn('a', outcome)
    await tick()
    assert.equal(chat.sent.length, 0)
    assert.equal(store().queues.a.paused, true)

    store().resume('a')
    assert.deepEqual(chat.sent.map((s) => s.text), ['next'])
  })
}

test('a reply that ends while its conversation is not on screen pauses its list', async () => {
  busy('a')
  store().enqueue('a', 'later', [])
  store().setViewing('b')
  chat.endTurn('a', 'done')
  await tick()
  assert.equal(chat.sent.length, 0)
  assert.equal(store().queues.a.paused, true)
})

test('leaving the conversation right after its reply ends still pauses the list', async () => {
  busy('a')
  store().enqueue('a', 'later', [])
  chat.endTurn('a', 'done')
  store().setViewing(null)
  await tick()
  assert.equal(chat.sent.length, 0)
  assert.equal(store().queues.a.paused, true)
})

test('a manual pause holds the list after a normal finish', async () => {
  busy('a')
  store().enqueue('a', 'held', [])
  store().pause('a')
  chat.endTurn('a', 'done')
  await tick()
  assert.equal(chat.sent.length, 0)
})

test('send now stops the reply, then posts that message first without pausing', async () => {
  busy('a')
  store().enqueue('a', 'one', [])
  store().enqueue('a', 'two', [])
  const two = store().queues.a.items[1].id

  await store().sendNow('a', two)
  assert.deepEqual(chat.cancelled, ['a'])
  assert.deepEqual(chat.sent.map((s) => s.text), ['two'])
  assert.deepEqual(texts('a'), ['one'])
  assert.equal(store().queues.a.paused, false)
})

test('send now on an idle conversation posts without stopping anything', async () => {
  busy('a')
  store().enqueue('a', 'only', [])
  chat.endTurn('a', 'stopped')
  assert.equal(store().queues.a.paused, true)

  await store().sendNow('a', store().queues.a.items[0].id)
  assert.equal(chat.cancelled.length, 0)
  assert.deepEqual(chat.sent.map((s) => s.text), ['only'])
})

test('the list is capped; take, remove and clear empty it', () => {
  busy('a')
  for (let i = 0; i < MESSAGE_QUEUE_MAX; i++) assert.equal(store().enqueue('a', `m${i}`, []), true)
  assert.equal(store().enqueue('a', 'overflow', []), false)

  const first = store().queues.a.items[0]
  assert.equal(store().take('a', first.id).text, 'm0')
  store().remove('a', store().queues.a.items[0].id)
  assert.deepEqual(texts('a'), ['m2', 'm3', 'm4'])
  store().clear('a')
  assert.equal(store().queues.a, undefined)
})

test('waiting lists survive a restart, paused until the user resumes them', async () => {
  busy('a')
  store().enqueue('a', 'first', [{ file_path: '/tmp/x.png', file_name: 'x.png', file_type: 'image' }])
  store().enqueue('a', 'second', [])

  const next = await launch()
  const restored = () => next.useMessageQueueStore.getState()
  assert.deepEqual(restored().queues.a.items.map((i) => i.text), ['first', 'second'])
  assert.equal(restored().queues.a.items[0].attachments[0].file_path, '/tmp/x.png')
  assert.equal(restored().queues.a.paused, true)

  // Even a reply that finishes normally does not send a restored list.
  restored().setViewing('a')
  next.chat.sessions.a = { isStreaming: true }
  next.chat.endTurn('a', 'done')
  await tick()
  assert.equal(next.chat.sent.length, 0)

  restored().resume('a')
  assert.deepEqual(next.chat.sent.map((s) => s.text), ['first'])
})

test('an emptied list leaves nothing saved, and bad saved data is ignored', async () => {
  busy('a')
  store().enqueue('a', 'only', [])
  assert.ok(storage.has('cow_message_queues'))
  store().clear('a')
  assert.equal(storage.has('cow_message_queues'), false)

  storage.set('cow_message_queues', '{not json')
  assert.deepEqual((await launch()).useMessageQueueStore.getState().queues, {})
  storage.set('cow_message_queues', JSON.stringify({ a: { items: [{ id: 1 }, null] }, b: 'x' }))
  assert.deepEqual((await launch()).useMessageQueueStore.getState().queues, {})
})

test('waiting lists are kept per conversation', async () => {
  busy('a')
  busy('b')
  store().enqueue('a', 'for a', [])
  store().enqueue('b', 'for b', [])
  chat.endTurn('a', 'done')
  await tick()
  assert.deepEqual(chat.sent.map((s) => s.text), ['for a'])
  assert.deepEqual(texts('b'), ['for b'])
})
