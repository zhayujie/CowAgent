/**
 * Mermaid fences in the desktop app. Behavior matches the web console
 * (channel/web/static/js/core/markdown.js): code is the default view, and the
 * diagram library is only pulled in when Preview is clicked. The console
 * fetches mermaid@11.17.2 from a version-pinned CDN URL; the desktop renderer
 * CSP does not allow that script host, so the same version is bundled with
 * the app and loaded on demand with a dynamic import (Vite code-splits it
 * into its own lazy chunk).
 *
 * mermaid is deliberately a devDependency: electron-builder ships only
 * production dependencies into app.asar, so packaging mermaid through the
 * Vite build keeps the installed size to the built chunk instead of
 * mermaid's whole dependency tree (review feedback on #4336).
 *
 * Message content is untrusted agent output. securityLevel 'strict' disables
 * HTML labels and click callbacks, so a diagram cannot run script or call
 * out — the same setting the console uses.
 */

import { t } from '../i18n'

const ZOOM_MIN = 0.4
const ZOOM_MAX = 3

/** Zoom level after clamping to the allowed range; non-finite input resets. */
export function clampZoom(zoom: number): number {
  if (!Number.isFinite(zoom)) return 1
  return Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, zoom))
}

/** Next zoom level for a toolbar action ('in' | 'out' | 'reset'). */
export function zoomStep(current: number, action: string): number {
  if (action === 'in') return clampZoom(current * 1.25)
  if (action === 'out') return clampZoom(current / 1.25)
  return 1
}

/**
 * State a Preview click moves an idle or failed block to. A block that is
 * already pending/rendering (or done) needs no restart; an 'invalid' block
 * retries, so a second click after a failed load can succeed.
 */
export function previewTargetState(state: string | undefined): 'pending' | null {
  return state === 'idle' || state === 'invalid' ? 'pending' : null
}

type MermaidApi = typeof import('mermaid').default

let loadPromise: Promise<MermaidApi> | null = null
let seq = 0
let themeWatchStarted = false
let escBound = false

function themeName(): 'dark' | 'default' {
  // useTheme.ts toggles the `dark` class on <html>; mermaid's built-in themes
  // are named 'default' (light) and 'dark'.
  return document.documentElement.classList.contains('dark') ? 'dark' : 'default'
}

function ensureMermaid(): Promise<MermaidApi> {
  if (!loadPromise) {
    loadPromise = import('mermaid')
      .then((mod) => mod.default)
      .catch((err) => {
        // Clear the memo so the next Preview click can retry.
        loadPromise = null
        throw err
      })
  }
  return loadPromise
}

function syncToolbar(block: HTMLElement) {
  const mode = block.dataset.mermaidMode || 'code'
  const state = block.dataset.mermaid
  block.querySelectorAll<HTMLElement>('.mermaid-mode-btn').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.mermaidView === mode)
  })
  const preview = block.querySelector<HTMLElement>('.mermaid-mode-btn[data-mermaid-view="chart"]')
  if (!preview) return
  preview.classList.toggle('loading', state === 'pending' || state === 'rendering')
  preview.classList.toggle('failed', state === 'invalid')
  preview.title = state === 'invalid' ? t('mermaid_preview_failed') : ''
}

function setZoom(block: HTMLElement, zoom: number) {
  const next = clampZoom(zoom)
  block.dataset.mermaidZoomLevel = String(next)
  const svg = block.querySelector<SVGElement>('.mermaid-figure svg')
  if (!svg) return
  // Resize by width, not transform: the figure keeps its overflow-x scroller,
  // so an oversized diagram scrolls instead of overflowing the bubble.
  svg.style.width = `${next * 100}%`
  svg.style.maxWidth = next > 1 ? 'none' : ''
}

function syncFullscreenIcons() {
  const active =
    !!document.fullscreenElement || !!document.querySelector('.mermaid-block.mermaid-fullscreen')
  document.querySelectorAll('.mermaid-fullscreen-btn i').forEach((icon) => {
    icon.className = active ? 'fas fa-compress' : 'fas fa-expand'
  })
}

// Windows where the Fullscreen API is refused: a fixed, full-viewport class
// on the block is the poor man's fullscreen. Esc or the same button leaves
// it, mirroring native behavior.
function toggleFallbackFullscreen(block: HTMLElement) {
  block.classList.toggle('mermaid-fullscreen')
  syncFullscreenIcons()
  if (!block.classList.contains('mermaid-fullscreen') || escBound) return
  escBound = true
  document.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape') return
    document.querySelectorAll('.mermaid-block.mermaid-fullscreen').forEach((el) => {
      el.classList.remove('mermaid-fullscreen')
    })
    syncFullscreenIcons()
  })
}

function toggleFullscreen(block: HTMLElement) {
  const wrapper = block.querySelector<HTMLElement>('.code-block-wrapper')
  if (!wrapper) return
  if (block.classList.contains('mermaid-fullscreen')) {
    block.classList.remove('mermaid-fullscreen')
    syncFullscreenIcons()
    return
  }
  if (document.fullscreenElement) {
    document.exitFullscreen?.()
    return
  }
  if (wrapper.requestFullscreen) {
    wrapper.requestFullscreen().catch(() => toggleFallbackFullscreen(block))
  } else {
    toggleFallbackFullscreen(block)
  }
}

function markInvalid(block: HTMLElement) {
  // Invalid syntax or a failed library load: fall back to the code view.
  if (!block.isConnected) return
  block.dataset.mermaid = 'invalid'
  block.dataset.mermaidMode = 'code'
  syncToolbar(block)
}

async function renderBlock(mermaid: MermaidApi, block: HTMLElement) {
  const pre = block.querySelector('pre')
  const codeEl = pre?.querySelector('code')
  const source = codeEl?.textContent || ''
  const theme = themeName()
  // render() needs a fresh id per call.
  const id = `mermaid-svg-${++seq}`
  mermaid.initialize({
    startOnLoad: false,
    securityLevel: 'strict',
    theme,
    // Parse failures must reject quietly; without this mermaid paints its own
    // error graphic into the page.
    suppressErrorRendering: true,
  })
  try {
    const { svg } = await mermaid.render(id, source)
    // The node may have been replaced while a newer chunk streamed in, or
    // re-marked pending by a theme switch; a stale SVG must not land.
    if (!block.isConnected || block.dataset.mermaid !== 'rendering') return
    if (themeName() !== theme) {
      block.dataset.mermaid = 'pending'
      void loadAndRender([block])
      return
    }
    block.querySelectorAll('.mermaid-figure').forEach((el) => el.remove())
    const figure = document.createElement('div')
    figure.className = 'mermaid-figure'
    figure.innerHTML = svg
    // The source <pre> stays in the DOM: code view and theme re-renders read it.
    pre?.parentNode?.insertBefore(figure, pre)
    block.dataset.mermaid = 'done'
    syncToolbar(block)
    const savedZoom = parseFloat(block.dataset.mermaidZoomLevel || '1')
    if (savedZoom !== 1) setZoom(block, savedZoom)
  } catch {
    if (block.dataset.mermaid === 'rendering') markInvalid(block)
  }
}

function loadAndRender(blocks: HTMLElement[]) {
  ensureMermaid()
    .then((mermaid) => {
      blocks.forEach((block) => {
        // Skip nodes a re-render swapped out while the chunk was loading.
        if (!block.isConnected || block.dataset.mermaid !== 'pending') return
        block.dataset.mermaid = 'rendering'
        syncToolbar(block)
        void renderBlock(mermaid, block)
      })
    })
    .catch(() => blocks.forEach(markInvalid))
}

function preview(block: HTMLElement) {
  block.dataset.mermaidMode = 'chart'
  const next = previewTargetState(block.dataset.mermaid)
  if (next) block.dataset.mermaid = next
  syncToolbar(block)
  if (block.dataset.mermaid === 'pending') loadAndRender([block])
}

function watchTheme() {
  if (themeWatchStarted || typeof document === 'undefined') return
  themeWatchStarted = true
  let last = themeName()
  // Mermaid bakes the theme colors into the rendered SVG, so a theme switch
  // re-renders diagrams the user already previewed (the web console does the
  // same in its theme module). Never-previewed blocks are left alone, so
  // this never pulls in the diagram library by itself.
  const observer = new MutationObserver(() => {
    const next = themeName()
    if (next === last) return
    last = next
    const pending: HTMLElement[] = []
    document.querySelectorAll<HTMLElement>('.mermaid-block[data-mermaid="done"]').forEach((block) => {
      block.dataset.mermaid = 'pending'
      pending.push(block)
    })
    if (pending.length) loadAndRender(pending)
  })
  observer.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] })
  // The button icon must track reality even when the user leaves fullscreen
  // with Esc (the browser exits without telling the toolbar).
  document.addEventListener('fullscreenchange', syncFullscreenIcons)
}

watchTheme()

/** Toolbar clicks inside a rendered mermaid fence. Returns true when handled. */
export function handleMermaidClick(target: HTMLElement): boolean {
  const toolbar = target.closest('.mermaid-toolbar')
  if (!toolbar) return false
  const block = toolbar.closest('.mermaid-block') as HTMLElement | null
  if (!block) return false

  const modeBtn = target.closest('[data-mermaid-view]') as HTMLElement | null
  if (modeBtn) {
    if (modeBtn.dataset.mermaidView === 'chart') preview(block)
    else {
      block.dataset.mermaidMode = 'code'
      syncToolbar(block)
    }
    return true
  }

  const zoomBtn = target.closest('[data-mermaid-zoom]') as HTMLElement | null
  if (zoomBtn) {
    const current = parseFloat(block.dataset.mermaidZoomLevel || '1')
    setZoom(block, zoomStep(current, zoomBtn.dataset.mermaidZoom || 'reset'))
    return true
  }

  if (target.closest('.mermaid-fullscreen-btn')) {
    toggleFullscreen(block)
    return true
  }
  return true
}