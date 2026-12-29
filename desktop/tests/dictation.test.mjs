import { test } from 'node:test'
import assert from 'node:assert/strict'
import { build } from 'esbuild'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const { outputFiles } = await build({
  entryPoints: [path.join(root, 'src/renderer/src/lib/dictation.ts')],
  bundle: true,
  format: 'esm',
  write: false,
})
const { Dictation, createSpokenText, padSpokenText, spokenRest } = await import(
  `data:text/javascript;base64,${Buffer.from(outputFiles[0].contents).toString('base64')}`
)

const settle = (ms = 5) => new Promise((resolve) => setTimeout(resolve, ms))

/** Runs `body` with a fake microphone, clock and recogniser. */
async function dictate(body) {
  const meter = { level: 0 }
  globalThis.MediaRecorder = class {
    static isTypeSupported = () => true
    state = 'inactive'
    mimeType = 'audio/webm'
    start() {
      this.state = 'recording'
      this.ondataavailable({ data: new Blob(['x'.repeat(1000)]) })
    }
    stop() {
      this.state = 'inactive'
      setTimeout(() => this.onstop(), 0)
    }
  }
  globalThis.window = { MediaRecorder: globalThis.MediaRecorder }
  globalThis.AudioContext = class {
    createAnalyser = () => ({ getFloatTimeDomainData: (samples) => samples.fill(meter.level) })
    createMediaStreamSource = () => ({ connect() {} })
    close = async () => {}
  }
  const real = { now: Date.now, setInterval: globalThis.setInterval }
  let clock = 1000
  let tick
  Date.now = () => clock
  globalThis.setInterval = (fn) => ((tick = fn), 0)
  try {
    const env = { requests: [], texts: [], states: [], errors: [], released: 0 }
    env.run = new Dictation(
      { getTracks: () => [{ stop: () => env.released++ }] },
      {
        transcribe: () => new Promise((resolve, reject) => env.requests.push({ resolve, reject })),
        onText: (id, text, final) => env.texts.push([id, text, final]),
        onState: (state) => env.states.push(state),
        onError: (error) => env.errors.push(error.message),
      }
    )
    env.hear = async (level, ms) => {
      meter.level = level
      for (let i = 0; i < ms / 50; i++) {
        clock += 50
        tick()
      }
      await settle()
    }
    await body(env)
  } finally {
    Date.now = real.now
    globalThis.setInterval = real.setInterval
  }
}

test('results replace each other until a long pause ends the sentence', () =>
  dictate(async (env) => {
    await env.hear(0.1, 1000)
    env.requests[0].resolve('half a.')
    await settle()
    await env.hear(0.1, 1500)
    await env.hear(0, 1000)
    env.requests[1].resolve('half a sentence')
    await settle()
    await env.hear(0, 100)
    env.requests[2].resolve('Half a sentence.')
    await settle()
    await env.hear(0, 2000)
    assert.deepEqual(env.texts, [
      [1, 'half a', false],
      [1, 'half a sentence', false],
      [1, 'Half a sentence', false],
      [1, 'Half a sentence.', true],
    ])
    assert.equal(env.requests.length, 3)
    assert.deepEqual(await env.run.finish(), { heard: true, wrote: true, failed: false })
    assert.deepEqual(env.states, ['recording', 'idle'], 'nothing left to wait for')
    assert.equal(env.released, 1)
  }))

test('unbroken speech is ended at the limit', () =>
  dictate(async (env) => {
    await env.hear(0.1, 24900)
    assert.equal(env.run.currentId, 1)
    await env.hear(0.1, 200)
    assert.equal(env.run.currentId, 2)
  }))

test('silence is dropped only once speech has been heard', () =>
  dictate(async (env) => {
    await env.hear(0.001, 60000)
    assert.equal(env.run.currentId, 1)
    await env.hear(0.1, 1000)
    await env.hear(0, 2500)
    assert.equal(env.run.currentId, 2)
    await env.hear(0, 5000)
    assert.equal(env.run.currentId, 3)
  }))

test('a failed final result is reported', () =>
  dictate(async (env) => {
    await env.hear(0.1, 500)
    const finished = env.run.finish()
    await settle(10)
    env.requests[0].reject(new Error('offline'))
    assert.deepEqual(await finished, { heard: true, wrote: false, failed: true })
    assert.deepEqual(env.errors, ['offline'])
  }))

test('words after an edited sentence are found even if its wording changed', () => {
  assert.equal(spokenRest('我在测试', '我再测试一下。'), '一下。')
  assert.equal(spokenRest('hello word', 'Hello world, again'), ', again')
  assert.equal(spokenRest('一样', '一样。'), '。')
})

test('typing right after a sentence takes it over, typing before it does not', () => {
  const text = createSpokenText('', 0)
  text.put(1, 'one', false)
  text.sync('> one')
  assert.equal(text.isFrozen(1), false)
  assert.equal(text.put(1, 'one two', false).value, '> one two')
  text.sync('> one two!')
  assert.equal(text.isFrozen(1), true)
  assert.equal(text.put(1, 'one three', false), null)
  assert.equal(text.put(1, 'One two.', true), null)
  assert.equal(text.put(2, 'Next', false).value, '> one two! Next')
})

test('spaces are added between words but not around CJK or punctuation', () => {
  assert.equal(padSpokenText('hello', 'world', ''), ' world')
  assert.equal(padSpokenText('你好', '世界', '吗'), '世界')
  assert.equal(padSpokenText('use ', 'React', 'now'), 'React ')
  assert.equal(padSpokenText('see', 'you', '.'), ' you')
})

test('the click that stops the recording is not taken for speech', () =>
  dictate(async (env) => {
    await env.hear(0.1, 900)
    await env.hear(0, 450)
    env.requests[0].resolve('Done.')
    await settle()
    await env.hear(0, 450)
    env.requests[1]?.resolve('Done.')
    await settle()
    const asked = env.requests.length
    await env.hear(0.1, 100)
    assert.deepEqual(await env.run.finish(), { heard: true, wrote: true, failed: false })
    assert.equal(env.requests.length, asked)
    assert.deepEqual(env.states, ['recording', 'idle'])
  }))
