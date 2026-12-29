// Dictation over /api/voice/live. The web console's copy runs through the same
// cases, so the two can't drift apart.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { build } from 'esbuild'
import fs from 'node:fs'
import path from 'node:path'
import vm from 'node:vm'
import { fileURLToPath } from 'node:url'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const { outputFiles } = await build({
  stdin: {
    contents: `export * from './liveDictation'; export { createSpokenText } from './dictation'`,
    resolveDir: path.join(root, 'src/renderer/src/lib'),
    loader: 'ts',
  },
  bundle: true,
  format: 'esm',
  write: false,
})
const desktop = await import(`data:text/javascript;base64,${Buffer.from(outputFiles[0].contents).toString('base64')}`)

// Losing the session is part of these tests.
console.warn = () => {}

const settle = (ms = 5) => new Promise((resolve) => setTimeout(resolve, ms))

let worklet = null
let silent = false // the microphone is open but no sound arrives yet
class FakeContext {
  state = 'running'
  audioWorklet = { addModule: async () => {} }
  createMediaStreamSource = () => ({
    connect() {
      const port = worklet
      if (!silent) setTimeout(() => port.onmessage({ data: new ArrayBuffer(0) }), 0)
    },
  })
  resume = async () => {}
  close = async () => {}
}
class FakeNode {
  constructor() {
    const port = { onmessage: null, postMessage: () => port.onmessage({ data: null }) }
    this.port = port
    worklet = port
  }
}
Object.assign(globalThis, {
  AudioContext: FakeContext,
  AudioWorkletNode: FakeNode,
  window: { AudioContext: FakeContext, AudioWorkletNode: FakeNode },
})

const js = path.join(root, '../channel/web/static/js/chat')
const web = vm.runInThisContext(`(() => {
  const document = { getElementById: () => null }
  const chatInput = { addEventListener() {} }
  ${fs.readFileSync(path.join(js, 'voice-input.js'), 'utf8')}
  ${fs.readFileSync(path.join(js, 'voice-live.js'), 'utf8')}
  return { LiveDictation, openLiveSession, createSpokenText }
})()`)

for (const [name, lib] of Object.entries({ desktop, web })) {
  /** A dictation whose server answers are given by `reply(body)`. */
  const dictate = async (reply, opening = Promise.resolve('abc')) => {
    const env = { posts: [], states: [], files: [], errors: [], stopped: 0, value: '', text: lib.createSpokenText('', 0) }
    const post = async (url, body) => {
      env.posts.push({ url, ...body })
      return { status: 'success', settled: 0, sentences: [], ...(await reply(body, env)) }
    }
    env.run = await lib.LiveDictation.open({ getTracks: () => [{ stop: () => env.stopped++ }] }, opening, post, {
      transcribe: async (blob) => {
        env.files.push(blob)
        return env.fileText ?? 'from the file'
      },
      onText: (id, text, final) => {
        env.value = env.text.put(id, text, final)?.value ?? env.value
      },
      onState: (state) => env.states.push(state),
      onError: (e) => env.errors.push(e.message),
    })
    env.hear = async (ms = 100) => {
      worklet.onmessage({ data: new Uint8Array(ms * 32).buffer })
      await settle()
    }
    return env
  }
  const says = (...sentences) => ({ sentences: sentences.map(([text, final]) => ({ text, final: !!final })) })

  test(`${name}: the text follows the speech, and is corrected`, async () => {
    let answer = says(['coagent这个。'])
    const env = await dictate(() => answer)
    await env.hear()
    assert.equal(env.value, 'coagent这个', 'an unfinished sentence has no full stop yet')
    answer = says(['CowAgent 这个项目。', true], ['它'])
    await env.hear()
    assert.equal(env.value, 'CowAgent 这个项目。它')
    answer = says(['CowAgent 这个项目。', true], ['它的语音？', true])
    await env.hear(200)
    const result = await env.run.finish()
    assert.equal(env.value, 'CowAgent 这个项目。它的语音？')
    assert.deepEqual({ ...result }, { heard: true, wrote: true, failed: false })
    assert.deepEqual(env.states, ['recording', 'idle', 'idle'], 'never busy when the last words come at once')
    assert.deepEqual(env.posts.map((p) => p.offset), [0, 3200, 6400, 12800])
    assert.equal(env.posts.at(-1).end, true)
    assert.equal(env.stopped, 1)
  })

  test(`${name}: audio recorded during a request goes out with the next one`, async () => {
    let answer
    const env = await dictate(() => new Promise((resolve) => { answer = resolve }))
    await env.hear()
    await env.hear()
    await env.hear()
    assert.equal(env.posts.length, 1)
    answer()
    await settle()
    assert.equal(env.posts[1].offset, 3200)
    assert.equal(atob(env.posts[1].audio).length, 6400)
  })

  test(`${name}: a sentence the user edits only gets the words after it`, async () => {
    let answer = says(['今天天气'])
    const env = await dictate(() => answer)
    await env.hear()
    env.text.sync('今日天气')
    assert.ok(env.text.isFrozen(env.run.currentId))
    env.run.split()
    answer = says(['今天天气不错'])
    await env.hear()
    assert.equal(env.value, '今日天气不错')
    answer = says(['今天天气不错。', true], ['走吧'])
    await env.hear()
    assert.equal(env.value, '今日天气不错。走吧')
  })

  test(`${name}: a sentence that turns out to be nothing is taken back`, async () => {
    let answer = says(['呃'])
    const env = await dictate(() => answer)
    await env.hear()
    assert.equal(env.value, '呃')
    answer = says()
    await env.hear()
    assert.equal(env.value, '')
  })

  test(`${name}: a lost answer is asked for again`, async () => {
    let lost = 1
    const env = await dictate(() => {
      if (lost-- > 0) throw new Error('offline')
      return says(['hi'])
    })
    await env.hear()
    await settle(600)
    assert.deepEqual(env.posts.map((p) => p.offset), [0, 0])
    assert.equal(env.value, 'hi')
  })

  test(`${name}: when the session is gone, the rest is recognised as a file`, async () => {
    let answer = { ...says(['one.', true], ['tw']), settled: 6400 }
    const env = await dictate(() => answer)
    await env.hear(200)
    await env.hear(200)
    answer = { status: 'error', message: 'no such recording' }
    await env.hear(200)
    await env.hear(200)
    const result = await env.run.finish()
    assert.equal(env.files.length, 1)
    assert.equal(env.files[0].size, 44 + 600 * 32, 'what is settled is not recognised again')
    assert.equal(env.value, 'one. from the file')
    assert.equal(result.failed, false)
  })

  test(`${name}: nothing is lost while the session is still being opened`, async () => {
    let open
    const env = await dictate(() => says(['hi']), new Promise((resolve) => { open = resolve }))
    await env.hear()
    await env.hear()
    assert.deepEqual([env.states, env.posts], [['recording'], []])
    open('abc')
    await settle()
    assert.equal(atob(env.posts[0].audio).length, 6400)
    assert.equal(env.value, 'hi')
  })

  test(`${name}: a session refused that late leaves a recording to recognise`, async () => {
    const env = await dictate(() => says(), settle(600).then(() => null))
    await env.hear(400)
    await env.run.finish()
    assert.equal(env.value, 'from the file')
  })

  test(`${name}: without a session the stream is left to the other recorder`, async () => {
    const env = await dictate(() => says(), Promise.resolve(null))
    assert.equal(env.run, null)
    assert.deepEqual([env.states, env.stopped], [[], 0])
  })

  test(`${name}: recording is announced once sound comes in`, async () => {
    const states = []
    silent = true
    const opening = lib.LiveDictation.open({ getTracks: () => [] }, Promise.resolve('abc'), async () => says(), {
      onText: () => {},
      onState: (state) => states.push(state),
    })
    await settle(30)
    assert.deepEqual(states, [])
    worklet.onmessage({ data: new Uint8Array(3200).buffer })
    await opening
    silent = false
    assert.deepEqual(states, ['recording'])
  })

  test(`${name}: only a provider that streams gets a session`, async () => {
    const open = (answer) => lib.openLiveSession(async () => answer)
    assert.equal(await open({ status: 'success', id: 'x', live: true }), 'x')
    assert.equal(await open({ status: 'success', id: 'x', live: false }), null)
    assert.equal(await open({ status: 'error' }), null)
    assert.equal(await lib.openLiveSession(async () => { throw new Error('404') }), null)
  })
}
