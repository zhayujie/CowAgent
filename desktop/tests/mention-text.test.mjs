import { runInNewContext } from 'node:vm'
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { build } from 'esbuild'
import { fileURLToPath } from 'node:url'

const { outputFiles } = await build({
  stdin: {
    contents: `
      import React from 'react'
      import { renderToStaticMarkup } from 'react-dom/server.browser'
      import MentionText from './components/MentionText'
      export const render = (text) => renderToStaticMarkup(React.createElement(MentionText, { text }))
    `,
    resolveDir: fileURLToPath(new URL('../src/renderer/src/', import.meta.url)),
  },
  bundle: true, platform: 'node', format: 'cjs', write: false,
  plugins: [{
    // A group chat of CowAgent (owner) and Hermes, without the real stores.
    name: 'group-chat',
    setup(b) {
      b.onResolve({ filter: /(agentStore|sessionSettingsStore|AgentAvatar)$/ }, ({ path }) => ({
        path, namespace: 'group-chat',
      }))
      b.onLoad({ filter: /.*/, namespace: 'group-chat' }, () => ({
        contents: `
          const state = {
            agents: [{ id: 'main', name: 'CowAgent' }],
            activeAgentId: 'main',
            cfg: { team: { members: [{ id: 'hermes', name: 'Hermes' }] } },
          }
          export const useAgentStore = (select) => select(state)
          export const useSessionSettingsStore = useAgentStore
          export const selectMultiAgent = () => true
          export const selectSharedConversation = () => true
          export default () => null
        `,
      }))
    },
  }],
})
const mod = { exports: {} }
runInNewContext(outputFiles[0].text, { module: mod, process: { env: {} }, TextEncoder })

/** The message as shown, with every chip written as [name]. */
const shown = (text) =>
  mod.exports.render(text).replace(/<span class="inline-flex[^>]*><span[^>]*>(.*?)<\/span><\/span>/g, '[$1]')

test('only the mentions that receive the message become chips', () => {
  assert.equal(shown('@CowAgent say hi @Hermes hello'), '[CowAgent] say hi @Hermes hello')
  assert.equal(shown('@Hermes @CowAgent hello'), '[Hermes] [CowAgent] hello')
  assert.equal(shown('@Hermes, @CowAgent: please review'), '[Hermes], [CowAgent]: please review')
  assert.equal(shown('@Hermes: @CowAgent is down'), '[Hermes]: @CowAgent is down')
})

test('a message that names somebody mid-sentence shows no chip', () => {
  assert.equal(shown('ask @Hermes about it'), 'ask @Hermes about it')
})

test('a chip ends where the routing rule says the name ends', () => {
  assert.equal(shown('@Hermes！stop'), '[Hermes]！stop')
  assert.equal(shown('@Hermes.com is down'), '@Hermes.com is down')
})

test('the text around a leading mention is kept as typed', () => {
  assert.equal(shown('  @hermes\nhello'), '  [Hermes]\nhello')
})
