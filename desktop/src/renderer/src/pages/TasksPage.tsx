import React, { useEffect, useState } from 'react'
import { CalendarClock, Plus, RefreshCw, History, Columns3, Settings2 } from 'lucide-react'
import { useSearchParams } from 'react-router-dom'
import BoardTab, { type BoardTabHandle } from './tasks/BoardTab'
import ScheduledTab, { type ScheduledTabHandle } from './tasks/schedule/ScheduledTab'
import RecordsView from './tasks/schedule/RecordsView'
import { useTaskStore } from '../store/taskStore'
import { t } from '../i18n'
import apiClient from '../api/client'

interface TasksPageProps {
  baseUrl: string
}

type TabKey = 'board' | 'tasks' | 'records'

// The board or the list, whichever was picked last, is where the page opens
// when nothing names a tab. Records is only passed through, so not remembered.
const TASKS_TAB_KEY = 'cow_tasks_tab'

const rememberedTab = (): TabKey | '' => {
  try {
    const tab = localStorage.getItem(TASKS_TAB_KEY)
    return tab === 'board' || tab === 'tasks' ? tab : ''
  } catch {
    return ''
  }
}

const TasksPage: React.FC<TasksPageProps> = ({ baseUrl }) => {
  const [searchParams, setSearchParams] = useSearchParams()
  const boardEnabled = useTaskStore((s) => s.enabled)
  const askedTab = searchParams.get('tab') as TabKey | null
  const wantedTab: TabKey =
    askedTab === 'board' || askedTab === 'tasks' || askedTab === 'records' ? askedTab : rememberedTab() || 'board'
  // The board only exists while background tasks are on.
  const tab: TabKey = wantedTab === 'board' && !boardEnabled ? 'tasks' : wantedTab
  const setTab = (next: TabKey) => {
    if (next !== 'records') {
      try {
        localStorage.setItem(TASKS_TAB_KEY, next)
      } catch {
        /* storage unavailable */
      }
    }
    setSearchParams({ tab: next }, { replace: true })
  }
  const boardRef = React.useRef<BoardTabHandle | null>(null)
  const [boardLoading, setBoardLoading] = useState(false)
  const scheduledRef = React.useRef<ScheduledTabHandle | null>(null)
  const [loading, setLoading] = useState(false)
  // The History tab owns its own data; it registers a reload fn here so the
  // shared refresh control on the tab row can drive it (saving a header row).
  const recordsReloadRef = React.useRef<(() => void) | null>(null)
  const [recordsLoading, setRecordsLoading] = useState(false)

  useEffect(() => {
    apiClient.setBaseUrl(baseUrl)
  }, [baseUrl])

  return (
    <div className="flex-1 flex flex-col min-h-0">
      <div className="px-6 pt-5 pb-3 flex-shrink-0 flex items-start gap-3">
        <div className="min-w-0">
          <h2 className="text-xl font-bold text-content">{t(boardEnabled ? 'tasks_title_all' : 'tasks_title')}</h2>
          <p className="text-xs text-content-tertiary mt-1">
            {t(tab === 'board' ? 'board_desc' : tab === 'tasks' ? 'tasks_desc' : 'records_desc')}
          </p>
        </div>
        <div className="flex-1" />
        {tab === 'board' && (
          <>
            <button
              onClick={() => boardRef.current?.reload()}
              className="p-2 rounded-btn border border-strong text-content-secondary hover:bg-surface-2 cursor-pointer transition-colors"
              title={t('tasks_refresh')}
            >
              <RefreshCw size={14} className={boardLoading ? 'animate-spin' : ''} />
            </button>
            <button
              onClick={() => boardRef.current?.openSettings()}
              className="p-2 rounded-btn border border-strong text-content-secondary hover:bg-surface-2 cursor-pointer transition-colors"
              title={t('board_settings_title')}
            >
              <Settings2 size={14} />
            </button>
            <button
              onClick={() => boardRef.current?.openCreate()}
              className="inline-flex items-center gap-1.5 px-3 py-2 rounded-btn bg-accent text-accent-contrast hover:bg-accent-hover text-sm font-medium cursor-pointer transition-colors"
            >
              <Plus size={15} />
              {t('board_add_btn')}
            </button>
          </>
        )}
        {tab === 'tasks' && (
          <>
            <button
              onClick={() => scheduledRef.current?.reload()}
              className="p-2 rounded-btn border border-strong text-content-secondary hover:bg-surface-2 cursor-pointer transition-colors"
              title={t('tasks_refresh')}
            >
              <RefreshCw size={14} className={loading ? 'animate-spin' : ''} />
            </button>
            <button
              onClick={() => scheduledRef.current?.openCreate()}
              className="inline-flex items-center gap-1.5 px-3 py-2 rounded-btn bg-accent text-accent-contrast hover:bg-accent-hover text-sm font-medium cursor-pointer transition-colors"
            >
              <Plus size={15} />
              {t('tasks_new')}
            </button>
          </>
        )}
      </div>

      {/* Tab switcher: Tasks | History. Sits on the header's bottom border so the
          active tab reads as a selected segment, matching the settings tabs. */}
      <div className="px-6 flex-shrink-0 flex items-center gap-1 border-b border-default">
        {((boardEnabled ? ['board', 'tasks', 'records'] : ['tasks', 'records']) as TabKey[]).map((key) => (
          <button
            key={key}
            onClick={() => setTab(key)}
            className={`relative px-3 py-2 text-sm font-medium cursor-pointer transition-colors ${
              tab === key
                ? 'text-content'
                : 'text-content-tertiary hover:text-content-secondary'
            }`}
          >
            <span className="inline-flex items-center gap-1.5">
              {key === 'board' ? <Columns3 size={14} /> : key === 'tasks' ? <CalendarClock size={14} /> : <History size={14} />}
              {key === 'board'
                ? t('tasks_tab_board')
                : key === 'tasks'
                  ? t(boardEnabled ? 'tasks_tab_scheduled' : 'tasks_tab_tasks')
                  : t('tasks_tab_records')}
            </span>
            {tab === key && (
              <span className="absolute left-0 right-0 -bottom-px h-0.5 bg-accent rounded-full" />
            )}
          </button>
        ))}
        <div className="flex-1" />
        {/* History tab: refresh lives here on the tab row rather than in its own
            body header, so it costs no vertical space. */}
        {tab === 'records' && (
          <button
            onClick={() => recordsReloadRef.current?.()}
            className="p-1.5 rounded-btn text-content-tertiary hover:text-content-secondary hover:bg-surface-2 cursor-pointer transition-colors"
            title={t('records_refresh')}
          >
            <RefreshCw size={14} className={recordsLoading ? 'animate-spin' : ''} />
          </button>
        )}
      </div>

      {tab === 'board' ? (
        <BoardTab registerHandle={(h) => (boardRef.current = h)} onLoadingChange={setBoardLoading} />
      ) : tab === 'records' ? (
        <RecordsView
          registerReload={(fn) => (recordsReloadRef.current = fn)}
          onLoadingChange={setRecordsLoading}
        />
      ) : (
        <ScheduledTab
          registerHandle={(h) => (scheduledRef.current = h)}
          onLoadingChange={setLoading}
          onShowRecords={() => setTab('records')}
        />
      )}
    </div>
  )
}

export default TasksPage
