/**
 * Shows over the screen what the agent is doing while it operates an app:
 * a glow around the window it works in, a ring where it clicks, and a pill
 * naming the step with a Stop button. Esc stops it too.
 *
 * Follows the backend's /api/computer/activity by long-polling it; the window
 * never takes focus or clicks, so the app underneath is operated as usual.
 */
import { app, BrowserWindow, globalShortcut, ipcMain, screen } from 'electron'
import os from 'os'
import path from 'path'

interface Activity {
  seq: number
  active: boolean
  app?: string
  action?: string
  target?: string
  point?: number[] | null
  frame?: number[] | null
}

interface Backend {
  isReady: () => boolean
  getPort: () => number
  getToken: () => string
  /** Bring the chat back to the front once the agent is done or stopped. */
  showChat: () => void
}

const POLL_WAIT_S = 25
const PILL_HEIGHT = 44
// How long "Done" stays up before the chat, where the answer is, comes back to the front.
const DONE_SHOW_MS = 1200

let overlay: BrowserWindow | null = null
let overlayLoaded = false
let lastPayload: unknown = null
let lastActive: Activity | null = null
let doneTimer: NodeJS.Timeout | null = null
let escapeHeld = false
let onEscape: () => void = () => {}
let showChat: () => void = () => {}

export function startComputerOverlay(backend: Backend): void {
  if (!overlaySupported()) return
  onEscape = () => void stop(backend)
  showChat = backend.showChat
  const fromOverlay = (event: Electron.IpcMainEvent) => !!overlay && event.sender === overlay.webContents
  ipcMain.on('computer-overlay-stop', (event) => {
    if (fromOverlay(event)) void stop(backend)
  })
  ipcMain.on('computer-overlay-interactive', (event, on: boolean) => {
    if (fromOverlay(event)) overlay?.setIgnoreMouseEvents(!on, { forward: true })
  })
  void follow(backend)
}

async function follow(backend: Backend): Promise<void> {
  let since = -1
  for (;;) {
    if (!backend.isReady()) {
      hide()
      await sleep(1000)
      continue
    }
    try {
      const res = await fetch(
        `http://127.0.0.1:${backend.getPort()}/api/computer/activity?since=${since}&wait=${POLL_WAIT_S}`,
        { headers: { 'X-Cow-Desktop-Token': backend.getToken() }, signal: AbortSignal.timeout((POLL_WAIT_S + 10) * 1000) },
      )
      if (!res.ok) {
        hide()
        await sleep(5000)
        continue
      }
      const body = (await res.json()) as { activity?: Activity }
      if (!body.activity) continue
      since = body.activity.seq
      show(body.activity)
    } catch {
      hide()
      await sleep(1000)
    }
  }
}

async function stop(backend: Backend): Promise<void> {
  lastActive = null
  hide()
  showChat()
  try {
    await fetch(`http://127.0.0.1:${backend.getPort()}/api/computer/stop`, {
      method: 'POST',
      headers: { 'X-Cow-Desktop-Token': backend.getToken() },
    })
  } catch {
    // The backend is gone, and with it the run.
  }
}

function show(activity: Activity): void {
  if (!activity.active) {
    const finished = lastActive
    lastActive = null
    if (finished) showDone(finished)
    else if (!doneTimer) hide()
    return
  }
  clearDone()
  lastActive = activity
  render(activity, false)
  holdEscape(true)
}

/** The run is over: say so where the user is looking, then take them back to the chat. */
function showDone(finished: Activity): void {
  holdEscape(false)
  render({ ...finished, action: 'done', point: null }, true)
  clearDone()
  doneTimer = setTimeout(() => {
    doneTimer = null
    hide()
    showChat()
  }, DONE_SHOW_MS)
}

function clearDone(): void {
  if (doneTimer) clearTimeout(doneTimer)
  doneTimer = null
}

/**
 * The overlay has to stay out of the agent's screenshots. Windows keeps a window out of captures
 * only from Windows 10 2004 (build 19041); before that it captures it as a black box instead.
 */
function overlaySupported(): boolean {
  if (process.platform === 'darwin') return true
  if (process.platform !== 'win32') return false
  const [major, , build] = os.release().split('.').map(Number)
  return major > 10 || (major === 10 && build >= 19041)
}

/** The backend reports physical pixels on Windows; windows are placed in DIPs. */
function toDip(activity: Activity): Activity {
  if (process.platform !== 'win32') return activity
  const frame = rect(activity.frame)
  const point = activity.point && activity.point.length >= 2 ? activity.point : null
  const dipFrame = frame ? screen.screenToDipRect(null, frame) : null
  const dipPoint = point ? screen.screenToDipPoint({ x: point[0], y: point[1] }) : null
  return {
    ...activity,
    frame: dipFrame ? [dipFrame.x, dipFrame.y, dipFrame.width, dipFrame.height] : activity.frame,
    point: dipPoint ? [dipPoint.x, dipPoint.y] : activity.point,
  }
}

function render(raw: Activity, done: boolean): void {
  const activity = toDip(raw)
  const anchor = rect(activity.frame) ?? (activity.point ? { x: activity.point[0], y: activity.point[1], width: 1, height: 1 } : null)
  const display = anchor ? screen.getDisplayMatching(anchor) : screen.getPrimaryDisplay()
  const win = ensureWindow()
  if (!sameBounds(win.getBounds(), display.bounds)) win.setBounds(display.bounds)
  // Where macOS actually put the window: it may keep it below the menu bar.
  const { x: ox, y: oy, width, height } = win.getBounds()

  const frame = rect(activity.frame)
  const area = frame ?? display.workArea
  const pillY = Math.min(area.y + area.height, display.workArea.y + display.workArea.height) - PILL_HEIGHT - 16
  send({
    active: true,
    done,
    seq: activity.seq,
    action: activity.action,
    ...labels(activity),
    frame: frame ? { x: frame.x - ox, y: frame.y - oy, width: frame.width, height: frame.height } : null,
    point: activity.point ? { x: activity.point[0] - ox, y: activity.point[1] - oy } : null,
    pill: { x: area.x + area.width / 2 - ox, y: Math.max(pillY, area.y + 8) - oy },
    size: { width, height },
  })
  if (!win.isVisible()) win.showInactive()
}

function hide(): void {
  clearDone()
  holdEscape(false)
  if (overlay && !overlay.isDestroyed() && overlay.isVisible()) {
    send({ active: false })
    overlay.hide()
  }
}

/** The page may still be loading on the first step; it gets the latest state once it has. */
function send(payload: unknown): void {
  lastPayload = payload
  if (overlay && !overlay.isDestroyed() && overlayLoaded) overlay.webContents.send('computer-activity', payload)
}

/** While the agent works, Esc anywhere stops it instead of reaching the app in front. */
function holdEscape(on: boolean): void {
  if (on === escapeHeld) return
  if (on) {
    escapeHeld = globalShortcut.register('Escape', () => onEscape())
  } else {
    globalShortcut.unregister('Escape')
    escapeHeld = false
  }
}

function ensureWindow(): BrowserWindow {
  if (overlay && !overlay.isDestroyed()) return overlay
  overlay = new BrowserWindow({
    show: false,
    frame: false,
    transparent: true,
    hasShadow: false,
    resizable: false,
    movable: false,
    minimizable: false,
    maximizable: false,
    fullscreenable: false,
    focusable: false,
    skipTaskbar: true,
    // Lets the window cover the menu bar too, so it lines up with the whole display.
    enableLargerThanScreen: true,
    webPreferences: {
      preload: path.join(__dirname, 'computer-overlay-preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  })
  overlay.setAlwaysOnTop(true, 'screen-saver')
  // Without skipTransformProcessType, Electron turns the whole app into an accessory
  // process to reach full-screen spaces, which drops it from the Dock and the app switcher.
  overlay.setVisibleOnAllWorkspaces(true, { skipTransformProcessType: true })
  overlay.setIgnoreMouseEvents(true, { forward: true })
  // Kept out of screenshots, so the agent never sees its own overlay.
  overlay.setContentProtection(true)
  overlayLoaded = false
  overlay.webContents.on('did-finish-load', () => {
    overlayLoaded = true
    if (lastPayload) overlay?.webContents.send('computer-activity', lastPayload)
  })
  overlay.loadURL('data:text/html;charset=utf-8,' + encodeURIComponent(PAGE))
  overlay.on('closed', () => {
    overlay = null
    overlayLoaded = false
  })
  return overlay
}

function labels(activity: Activity): { title: string; step: string; button: string } {
  const zh = app.getLocale().toLowerCase().startsWith('zh')
  const name = app.getName()
  const appName = activity.app || ''
  const target = clip(activity.target || '', 28)
  if (activity.action === 'done') {
    return { title: zh ? `${name} 已完成` : `${name} is done`, step: zh ? '返回对话' : 'Back to the chat', button: '' }
  }
  const title = zh
    ? `${name} 正在操作${appName ? `「${appName}」` : '电脑'}`
    : `${name} is using ${appName || 'your computer'}`
  let step = ''
  switch (activity.action) {
    case 'open':
      step = zh ? `打开「${target}」` : `Opening ${target}`
      break
    case 'look':
      step = zh ? '查看界面' : 'Reading the screen'
      break
    case 'click':
      step = target ? (zh ? `点击「${target}」` : `Clicking “${target}”`) : (zh ? '点击' : 'Clicking')
      break
    case 'type':
      step = zh ? `输入「${target}」` : `Typing “${target}”`
      break
    case 'key':
      step = zh ? `按下 ${target}` : `Pressing ${target}`
      break
    case 'scroll':
      step = target === 'up' ? (zh ? '向上滚动' : 'Scrolling up') : (zh ? '向下滚动' : 'Scrolling down')
      break
  }
  return { title, step, button: zh ? '停止' : 'Stop' }
}

function rect(frame?: number[] | null): Electron.Rectangle | null {
  if (!frame || frame.length < 4 || frame[2] <= 0 || frame[3] <= 0) return null
  return { x: Math.round(frame[0]), y: Math.round(frame[1]), width: Math.round(frame[2]), height: Math.round(frame[3]) }
}

function sameBounds(a: Electron.Rectangle, b: Electron.Rectangle): boolean {
  return a.x === b.x && a.y === b.y && a.width === b.width && a.height === b.height
}

function clip(text: string, limit: number): string {
  const chars = Array.from(text.replace(/\s+/g, ' ').trim())
  return chars.length <= limit ? chars.join('') : chars.slice(0, limit - 1).join('') + '…'
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

const PAGE = `<!doctype html><html><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<style>
html,body{margin:0;width:100%;height:100%;overflow:hidden;background:transparent;
  font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Segoe UI",sans-serif;-webkit-user-select:none;cursor:default}
#frame{position:absolute;border-radius:12px;opacity:0;pointer-events:none;
  transition:left .35s ease,top .35s ease,width .35s ease,height .35s ease,opacity .25s ease;
  animation:breathe 2.4s ease-in-out infinite}
@keyframes breathe{
  0%,100%{box-shadow:0 0 0 2px rgba(74,190,110,.9),0 0 22px 2px rgba(74,190,110,.3)}
  50%{box-shadow:0 0 0 2px rgba(74,190,110,1),0 0 38px 8px rgba(74,190,110,.5)}}
#pill{position:absolute;transform:translateX(-50%);display:flex;align-items:center;gap:10px;
  height:${PILL_HEIGHT}px;box-sizing:border-box;padding:0 7px 0 16px;border-radius:999px;
  background:rgba(24,24,27,.88);backdrop-filter:blur(14px);color:#f4f4f5;font-size:13px;
  box-shadow:0 10px 30px rgba(0,0,0,.35),0 0 0 1px rgba(255,255,255,.08);opacity:0;white-space:nowrap;
  max-width:620px;transition:opacity .25s ease,left .35s ease,top .35s ease}
#dot{flex:none;width:8px;height:8px;border-radius:50%;background:#4abe6e;animation:pulse 1.4s infinite}
@keyframes pulse{0%{box-shadow:0 0 0 0 rgba(74,190,110,.7)}70%{box-shadow:0 0 0 8px rgba(74,190,110,0)}
  100%{box-shadow:0 0 0 0 rgba(74,190,110,0)}}
#text{overflow:hidden;text-overflow:ellipsis}
#title{font-weight:600}
#step{color:#a1a1aa;margin-left:8px}
#stop{flex:none;display:flex;align-items:center;gap:6px;border:0;border-radius:999px;height:30px;padding:0 8px 0 12px;
  background:rgba(255,255,255,.12);color:#fff;font:inherit;font-size:12px;cursor:pointer;transition:background .15s}
#stop:hover{background:rgba(239,68,68,.9)}
#pill.done{padding-right:16px}
#pill.done #dot{animation:none}
#pill.done #stop{display:none}
kbd{font-family:inherit;font-size:11px;padding:1px 6px;border-radius:5px;background:rgba(255,255,255,.16);color:#e4e4e7}
#cursor{position:absolute;width:24px;height:24px;margin:-12px 0 0 -12px;border-radius:50%;border:2px solid #4abe6e;
  background:rgba(74,190,110,.2);box-shadow:0 0 12px rgba(74,190,110,.6);opacity:0;pointer-events:none;
  transition:left .3s cubic-bezier(.2,.8,.2,1),top .3s cubic-bezier(.2,.8,.2,1),opacity .2s}
.ripple{position:absolute;width:24px;height:24px;margin:-14px 0 0 -14px;border-radius:50%;border:2px solid #4abe6e;
  pointer-events:none;animation:ripple .7s ease-out forwards}
@keyframes ripple{from{transform:scale(1);opacity:.9}to{transform:scale(2.8);opacity:0}}
</style></head><body>
<div id="frame"></div><div id="cursor"></div>
<div id="pill"><span id="dot"></span><span id="text"><span id="title"></span><span id="step"></span></span>
<button id="stop"><span id="stopLabel"></span><kbd>Esc</kbd></button></div>
<script>
const $ = (id) => document.getElementById(id)
let rippled = -1
let inside = false
let done = false
function place(el, box) {
  el.style.left = box.x + 'px'; el.style.top = box.y + 'px'
  if (box.width !== undefined) { el.style.width = box.width + 'px'; el.style.height = box.height + 'px' }
}
window.cowOverlay.onActivity((a) => {
  if (!a.active) {
    for (const id of ['frame', 'cursor', 'pill']) $(id).style.opacity = 0
    return
  }
  done = !!a.done
  $('pill').classList.toggle('done', done)
  $('title').textContent = a.title
  $('step').textContent = a.step ? '· ' + a.step : ''
  $('stopLabel').textContent = a.button
  if (a.frame && !done) { place($('frame'), a.frame); $('frame').style.opacity = 1 } else { $('frame').style.opacity = 0 }
  place($('pill'), a.pill); $('pill').style.opacity = 1
  const pointing = a.point && ['click', 'type', 'scroll'].includes(a.action)
  if (pointing) {
    place($('cursor'), a.point); $('cursor').style.opacity = 1
    if (a.action === 'click' && rippled !== a.seq) {
      rippled = a.seq
      const ring = document.createElement('div')
      ring.className = 'ripple'; place(ring, a.point)
      document.body.appendChild(ring)
      setTimeout(() => ring.remove(), 800)
    }
  } else if (a.action !== 'look') {
    $('cursor').style.opacity = 0
  }
})
document.addEventListener('mousemove', (e) => {
  const r = $('pill').getBoundingClientRect()
  const now = $('pill').style.opacity === '1' && e.clientX >= r.left && e.clientX <= r.right && e.clientY >= r.top && e.clientY <= r.bottom
  if (now !== inside) { inside = now; window.cowOverlay.setInteractive(now) }
})
$('stop').addEventListener('click', () => window.cowOverlay.stop())
</script></body></html>`
