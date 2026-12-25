import React, { useState, useCallback, useEffect } from 'react'
import { Routes, Route, Navigate, useLocation, useNavigate } from 'react-router-dom'
import { History, FolderTree, Layers } from 'lucide-react'
import NavRail from './layout/NavRail'
import SessionList from './layout/SessionList'
import WindowControls from './layout/WindowControls'
import StatusScreen from './components/StatusScreen'
import LoginGate from './components/LoginGate'
import { useBackend } from './hooks/useBackend'
import { usePlatform } from './hooks/usePlatform'
import { usePushPoll } from './hooks/usePushPoll'
import { useSchedulerNotifyPoll } from './hooks/useSchedulerNotifyPoll'
import { useTaskSummaryPoll } from './hooks/useTaskSummaryPoll'
import InboxButton from './components/inbox/InboxButton'
import { useUIStore } from './store/uiStore'
import { useSessionStore } from './store/sessionStore'
import { useWorkspaceStore } from './store/workspaceStore'
import { guardDocEditors } from './store/docEditorStore'
import WorkspacePanel from './components/WorkspacePanel'
import Lightbox from './components/Lightbox'
import ConfirmDialog from './components/ConfirmDialog'
import MarkdownEditor from './components/MarkdownEditor'
import { initUpdateListener } from './store/updateStore'
import { isChatConfigured, useOnboardingStore } from './store/onboardingStore'
import OnboardingWizard from './components/OnboardingWizard'
import AddInstanceDialog from './components/instances/AddInstanceDialog'
import AssetsHistoryDialog from './components/assets/AssetsHistoryDialog'
import AssetsConflictDialog from './components/assets/AssetsConflictDialog'
import RemoteProblem, { type RemoteProblemReason } from './components/instances/RemoteProblem'
import { checkRemote, useInstanceStore } from './store/instanceStore'
import apiClient from './api/client'
import type { AuthState } from './types'
import { t } from './i18n'
import ChatPage from './pages/ChatPage'
import { VOICE_TOGGLE_EVENT } from './components/ChatInput'
import SettingsPage from './pages/SettingsPage'
import KnowledgePage from './pages/KnowledgePage'
import SkillsPage from './pages/SkillsPage'
import MemoryPage from './pages/MemoryPage'
import IntegrationsPage from './pages/IntegrationsPage'
import TasksPage from './pages/TasksPage'
import TaskDetailPage from './pages/tasks/TaskDetailPage'
import LogsPage from './pages/LogsPage'
import AgentsPage from './pages/AgentsPage'
import ArtifactsPage from './pages/ArtifactsPage'
import CustomPage, { CustomPageActions } from './pages/CustomPage'
import MenuEditor from './components/MenuEditor'
import { useAgentStore } from './store/agentStore'
import { useMenuStore } from './store/menuStore'
import { accountChanged, useAccountStore } from './store/accountStore'
import { product } from '@product'

const App: React.FC = () => {
  const backend = useBackend()
  const location = useLocation()
  const navigate = useNavigate()
  const { isWin, isMac } = usePlatform()
  const { sessionsCollapsed, toggleSessions, navCollapsed } = useUIStore()
  const toggleWorkspace = useWorkspaceStore((s) => s.togglePanel)
  const workspaceOpen = useWorkspaceStore((s) => s.open)
  // A task page has no workspace of its own; the panel shows there only for a
  // file previewed from that page, not for whatever the chat left open.
  const isTaskDetail = location.pathname.startsWith('/task/')
  const [taskPreview, setTaskPreview] = useState(false)
  useEffect(() => {
    setTaskPreview(false)
    if (!isTaskDetail) return
    return useWorkspaceStore.subscribe((s, prev) => {
      if (s.current && s.current !== prev.current) setTaskPreview(true)
    })
  }, [isTaskDetail, location.pathname])
  const onboardingOpen = useOnboardingStore((s) => s.open)
  const maybeOpenOnboarding = useOnboardingStore((s) => s.maybeOpen)
  const [, forceUpdate] = useState(0)
  // Auth gate for web_password-protected backends. 'checking' until we know
  // whether login is needed; 'need_login' shows the password screen; 'ok' lets
  // the main UI render.
  const [authState, setAuthState] = useState<'checking' | 'need_login' | 'ok'>('checking')
  const [productAuthed, setProductAuthed] = useState(false)
  // Optional gate provided by '@product'. `product.auth` is constant for the
  // whole build, so calling its hook conditionally is stable across renders.
  // eslint-disable-next-line react-hooks/rules-of-hooks
  const productRequiresAuth = product.auth ? product.auth.useRequiresAuth() : false
  // Another computer or server this window drives; its own backend keeps
  // running underneath but isn't waited for.
  const instance = apiClient.getInstance()
  const ready = !!instance || backend.status === 'ready'
  const baseUrl = instance ? instance.url : backend.baseUrl
  const [remoteProblem, setRemoteProblem] = useState<RemoteProblemReason | null>(null)
  const [authAttempt, setAuthAttempt] = useState(0)

  useEffect(() => {
    if (backend.status === 'ready') apiClient.setBaseUrl(backend.baseUrl)
  }, [backend.status, backend.baseUrl])

  // A file dropped where no drop zone handles it makes Chromium navigate to
  // that file, replacing the app. Swallow those at the document level; pages
  // that accept files (chat input, knowledge import) still get the event first.
  useEffect(() => {
    const swallow = (e: DragEvent) => {
      if (e.dataTransfer?.types.includes('Files')) e.preventDefault()
    }
    document.addEventListener('dragover', swallow)
    document.addEventListener('drop', swallow)
    return () => {
      document.removeEventListener('dragover', swallow)
      document.removeEventListener('drop', swallow)
    }
  }, [])

  // Let the signed-in person in. When somebody else used this client last,
  // their open conversation is not this person's to read: start a new one.
  const admit = useCallback(
    (res: AuthState | null) => {
      const user = res?.user || null
      useAccountStore.getState().setUser(user)
      if (user && accountChanged(user, instance?.id || '')) useSessionStore.getState().newSession()
      setAuthState('ok')
    },
    [instance],
  )

  // Once the backend is ready, check whether a web_password is set. If so and
  // this session isn't authenticated, show the login gate before the app.
  useEffect(() => {
    if (!ready) {
      setAuthState('checking')
      return
    }
    let cancelled = false
    if (instance) {
      setAuthState('checking')
      setRemoteProblem(null)
      void checkRemote(instance).then((problem) => {
        if (cancelled) return
        setRemoteProblem(problem)
        if (problem) return
        apiClient
          .authCheck()
          .catch(() => null)
          .then((res) => {
            if (!cancelled) admit(res)
          })
      })
      return () => {
        cancelled = true
      }
    }
    apiClient
      .authCheck()
      .then((res) => {
        if (cancelled) return
        const needLogin = res.auth_required && !res.authenticated
        if (needLogin) setAuthState('need_login')
        else admit(res)
      })
      .catch(() => {
        // If the check itself fails, don't hard-block the user — assume no auth
        // is required (backends without web_password never return errors here).
        if (!cancelled) setAuthState('ok')
      })
    return () => {
      cancelled = true
    }
  }, [ready, baseUrl, instance, authAttempt, admit])

  // A token can stop working while the app is open (the password was changed
  // in a browser, or it expired). Confirm with the backend before showing the
  // login screen: a request sent just before this client changed the password
  // fails with the old token even though the new one is already in place.
  useEffect(() => {
    if (authState !== 'ok') return
    let checking = false
    apiClient.onUnauthorized(() => {
      if (checking) return
      checking = true
      apiClient
        .authCheck()
        .then((res) => {
          if (!(res.auth_required && !res.authenticated)) return
          if (instance) {
            apiClient.setAuthToken(null)
            setRemoteProblem('auth_lost')
            // Stops the pollers, which would keep hitting 401 behind the overlay.
            setAuthState('checking')
          } else setAuthState('need_login')
        })
        .catch(() => {})
        .finally(() => {
          checking = false
        })
    })
    return () => apiClient.onUnauthorized(null)
  }, [authState, instance])

  // The address of the device driven from here now answers as another one:
  // its token has been held back, and the app steps aside.
  useEffect(() => {
    if (!instance || authState !== 'ok') return
    apiClient.onWrongDevice(() => {
      setRemoteProblem('wrong_device')
      setAuthState('checking')
    })
    return () => apiClient.onWrongDevice(null)
  }, [authState, instance])

  // The name the device in use goes by, for the switcher.
  const noteDevice = useInstanceStore((s) => s.noteDevice)
  useEffect(() => {
    if (!ready || authState !== 'ok') return
    apiClient
      .getConfig()
      .then((data) => noteDevice(data.device))
      .catch(() => {})
  }, [ready, authState, baseUrl, noteDevice])

  // First-run check: once the backend is ready, decide whether to show the
  // onboarding wizard. It's config-driven — shown whenever the chat model isn't
  // configured (and not dismissed earlier this session); no persisted flag.
  useEffect(() => {
    if (!ready || authState !== 'ok') return
    // An extension may opt out of the built-in setup wizard.
    if (product.onboarding?.enabled === false) return
    // First-run setup is for this computer, not one driven from here.
    if (instance) return
    let cancelled = false
    apiClient
      .getModels()
      .then((data) => {
        if (cancelled) return
        maybeOpenOnboarding(isChatConfigured(data))
      })
      // Unknown state: a working setup must never be covered by the guide.
      .catch(() => {})
    return () => {
      cancelled = true
    }
  }, [ready, authState, instance, maybeOpenOnboarding])

  // Load the team roster once the backend and auth are settled. This is
  // best-effort: the store swallows every error and degrades to single-Agent,
  // so a legacy backend (no /api/agents) or a transient failure never blocks
  // the app — the team affordances simply stay hidden.
  const refreshRoster = useAgentStore((s) => s.refresh)
  useEffect(() => {
    if (ready && authState === 'ok') void refreshRoster()
  }, [ready, authState, baseUrl, refreshRoster])

  // The menu the user arranged, shared with the web console. Until it answers
  // the rail draws the last copy seen, or the built-in menu.
  const loadMenu = useMenuStore((s) => s.load)
  useEffect(() => {
    if (ready && authState === 'ok') void loadMenu()
  }, [ready, authState, baseUrl, loadMenu])

  // Poll for scheduler/push messages once the backend and auth are settled.
  usePushPoll(ready && authState === 'ok')
  // Independently watch the global runs ledger so a scheduled task firing into a
  // non-active session still notifies (usePushPoll only sees the open session).
  useSchedulerNotifyPoll(ready && authState === 'ok')
  // Background tasks: approvals waiting and results not yet read, for the inbox.
  useTaskSummaryPoll(ready && authState === 'ok')

  // A clicked OS notification asks us to open its session.
  useEffect(() => {
    const off = window.electronAPI?.onOpenSession?.((sessionId) => {
      useSessionStore.getState().setActive(sessionId)
      navigate('/')
    })
    return off
  }, [navigate])

  useEffect(() => {
    const off = window.electronAPI?.onOpenRoute?.(async (route) => {
      if (!route.startsWith('/') || !(await guardDocEditors())) return
      navigate(route)
    })
    return off
  }, [navigate])

  // Subscribe to auto-update status from the main process (no-op in dev).
  useEffect(() => initUpdateListener(), [])

  // Handle app-menu / shortcut actions forwarded from the main process.
  useEffect(() => {
    const off = window.electronAPI?.onMenuAction?.(async (action) => {
      if (action === 'toggle-voice') {
        window.dispatchEvent(new Event(VOICE_TOGGLE_EVENT))
        return
      }
      // Each of these leaves the current page, taking any open editor with it.
      if (!(await guardDocEditors())) return
      if (action === 'new-chat') {
        if (!(await useWorkspaceStore.getState().guardUnsavedEdit())) return
        useSessionStore.getState().newSession()
        navigate('/')
      } else if (action === 'open-settings') {
        navigate('/settings')
      } else if (action === 'view-logs') {
        navigate('/logs')
      }
    })
    return off
  }, [navigate])

  const handleLangChange = useCallback(() => forceUpdate((n) => n + 1), [])

  if (instance && remoteProblem) {
    return (
      <>
        <RemoteProblem
          instance={instance}
          reason={remoteProblem}
          onRetry={() => setAuthAttempt((n) => n + 1)}
        />
        <AddInstanceDialog />
      </>
    )
  }

  if (!ready) {
    return (
      <StatusScreen
        status={backend.status === 'error' ? 'error' : 'connecting'}
        error={backend.error}
        code={backend.code}
        path={backend.path}
        slow={backend.slow}
        reconnecting={backend.reconnecting}
        onRetry={backend.restart}
      />
    )
  }

  // Backend is up but we're still resolving auth — keep the loading screen.
  if (authState === 'checking') {
    return <StatusScreen status="connecting" onRetry={backend.restart} />
  }

  if (authState === 'need_login') {
    return <LoginGate onAuthenticated={() => void apiClient.authCheck().catch(() => null).then(admit)} />
  }

  // Optional gate from '@product', shown after the local auth check passes.
  // Rendered inside the layout (nav rail stays visible) so the app's features
  // are on display while the login card sits in the content area.
  const ProductGate = product.auth?.Gate
  const showProductGate = !!(ProductGate && productRequiresAuth && !productAuthed)

  const isChat = location.pathname === '/'
  const isArtifacts = location.pathname === '/artifacts'
  // The first-run guide takes the chat page's place; the nav rail stays usable.
  const showOnboarding = onboardingOpen && isChat && !showProductGate
  const showSessions = isChat && !sessionsCollapsed && !showProductGate && !showOnboarding
  const titlebarButton = (active: boolean) =>
    `titlebar-no-drag inline-flex items-center justify-center w-7 h-7 rounded-btn cursor-pointer transition-colors ${
      active ? 'text-accent bg-accent-soft' : 'text-content-tertiary hover:text-content hover:bg-surface-2'
    } ${isMac ? 'mt-1' : ''}`
  const toggleArtifacts = async () => {
    if (!(await guardDocEditors())) return
    navigate(isArtifacts ? '/' : '/artifacts')
  }

  return (
    <div className="flex h-screen overflow-hidden bg-base text-content">
      <Lightbox />
      <ConfirmDialog />
      <AddInstanceDialog />
      <AssetsHistoryDialog />
      <AssetsConflictDialog />
      <MenuEditor />
      <NavRail onLangChange={handleLangChange} />

      {showSessions && <SessionList />}

      <div className="flex-1 flex flex-col min-w-0 h-screen">
        {/* Top titlebar strip — drag region + Windows controls */}
        <header className="h-[44px] flex items-center gap-1 px-2 flex-shrink-0 titlebar-drag bg-base border-b border-default">
          {isChat && sessionsCollapsed && !showOnboarding && (
            <button
              onClick={toggleSessions}
              title={t('session_history')}
              // Keep aligned with the SessionList history button: only nudge
              // right of the macOS traffic lights when the nav rail is collapsed
              // (otherwise the lights stay within the rail and don't overlap).
              className={`titlebar-no-drag inline-flex items-center justify-center w-7 h-7 rounded-btn text-content-tertiary hover:text-content hover:bg-surface-2 cursor-pointer transition-colors ${isMac ? 'mt-1' : ''} ${isMac && navCollapsed ? 'ml-2' : ''}`}
            >
              <History size={16} />
            </button>
          )}
          <div className="flex-1 min-w-0" />
          {!showProductGate && (
            <div className={isMac ? 'mt-1' : ''}>
              <CustomPageActions />
            </div>
          )}
          {!showProductGate && <InboxButton buttonClass={titlebarButton} />}
          {(isChat || isArtifacts) && !showProductGate && !showOnboarding && (
            <button onClick={toggleArtifacts} title={t('menu_artifacts')} className={titlebarButton(isArtifacts)}>
              <Layers size={16} />
            </button>
          )}
          {isChat && !showProductGate && !showOnboarding && (
            <button onClick={toggleWorkspace} title={t('ws_toggle')} className={titlebarButton(workspaceOpen)}>
              <FolderTree size={16} />
            </button>
          )}
          {product.slots?.HeaderRight && (
            <div className="titlebar-no-drag flex items-center">
              <product.slots.HeaderRight />
            </div>
          )}
          {isWin && <WindowControls />}
        </header>

        {/* Content */}
        <div className="flex-1 flex min-h-0 overflow-hidden bg-base">
          <div className="flex-1 flex flex-col min-w-0 min-h-0 overflow-hidden">
          {showProductGate && ProductGate ? (
            <ProductGate onAuthenticated={() => setProductAuthed(true)} />
          ) : showOnboarding ? (
            <OnboardingWizard onDone={handleLangChange} />
          ) : (
          <Routes>
            <Route path="/" element={<ChatPage baseUrl={baseUrl} />} />
            <Route path="/artifacts" element={<ArtifactsPage />} />
            <Route path="/knowledge" element={<KnowledgePage baseUrl={baseUrl} />} />
            <Route path="/memory" element={<MemoryPage baseUrl={baseUrl} />} />
            <Route path="/skills" element={<SkillsPage baseUrl={baseUrl} />} />
            <Route path="/integrations" element={<IntegrationsPage baseUrl={baseUrl} />} />
            <Route path="/channels" element={<Navigate to="/integrations" replace />} />
            <Route path="/agents" element={<AgentsPage baseUrl={baseUrl} />} />
            <Route path="/tasks" element={<TasksPage baseUrl={baseUrl} />} />
            <Route path="/task/:id" element={<TaskDetailPage baseUrl={baseUrl} />} />
            <Route path="/settings" element={<SettingsPage baseUrl={baseUrl} onLangChange={handleLangChange} />} />
            {/* Legacy /models route now lives as a tab inside settings */}
            <Route path="/models" element={<SettingsPage baseUrl={baseUrl} onLangChange={handleLangChange} />} />
            <Route path="/logs" element={<LogsPage baseUrl={baseUrl} />} />
            <Route path="/m/:id" element={<CustomPage />} />
            {product.routes?.map((r) => (
              <Route key={r.path} path={r.path} element={r.element} />
            ))}
          </Routes>
          )}
          </div>
          {(isChat || (isTaskDetail && taskPreview)) && !showProductGate && !showOnboarding && <WorkspacePanel />}
        </div>
      </div>
      {/* Last: Electron applies -webkit-app-region in document order, ignoring
          z-index, so the drag strips of the headers underneath would otherwise
          swallow clicks on the editor's own header buttons. */}
      <MarkdownEditor />
    </div>
  )
}

export default App
