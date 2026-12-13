import React, { useEffect, useRef, useState } from 'react'
import { Check, Loader2, Search } from 'lucide-react'
import { getLang, t } from '../../i18n'
import apiClient from '../../api/client'
import type { SkillHubItem, SkillInfo } from '../../types'

const SEARCH_DEBOUNCE_MS = 300

interface SkillHubBrowserProps {
  installed: SkillInfo[]
  onInstalled: (names: string[]) => void
}

/** Browse the skill hub and install a skill with one click, no preview step. */
const SkillHubBrowser: React.FC<SkillHubBrowserProps> = ({ installed, onInstalled }) => {
  const [query, setQuery] = useState('')
  const [items, setItems] = useState<SkillHubItem[]>([])
  const [page, setPage] = useState(1)
  const [hasMore, setHasMore] = useState(false)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState(false)
  const [installing, setInstalling] = useState<Set<string>>(new Set())
  const [done, setDone] = useState<Set<string>>(new Set())
  const [errors, setErrors] = useState<Record<string, string>>({})
  // Bumped per request, so a reply to an older query is dropped.
  const reqRef = useRef(0)
  const lang = getLang()

  const load = (q: string, nextPage: number): void => {
    const req = ++reqRef.current
    setLoading(true)
    setLoadError(false)
    if (nextPage === 1) setItems([])
    apiClient
      .listSkillHub(q, nextPage, lang)
      .then((data) => {
        if (req !== reqRef.current) return
        if (data.status !== 'success') throw new Error(data.message)
        const found = data.skills || []
        setItems((prev) => (nextPage > 1 ? [...prev, ...found] : found))
        setPage(nextPage)
        setHasMore(!!data.has_more)
      })
      .catch(() => {
        if (req === reqRef.current) setLoadError(true)
      })
      .finally(() => {
        if (req === reqRef.current) setLoading(false)
      })
  }

  useEffect(() => {
    const timer = setTimeout(() => load(query.trim(), 1), query ? SEARCH_DEBOUNCE_MS : 0)
    return () => clearTimeout(timer)
  }, [query, lang])

  const installedNames = new Set(installed.map((s) => s.name))

  const install = async (item: SkillHubItem): Promise<void> => {
    const { name } = item
    if (installing.has(name)) return
    setInstalling((prev) => new Set(prev).add(name))
    setErrors(({ [name]: _, ...rest }) => rest)
    try {
      const res = await apiClient.installSkill(name, {
        display_name: item.display_name,
        display_description: item.description,
        version: item.version,
      })
      if (res.status !== 'success') throw new Error(res.message || t('skill_install_error'))
      setDone((prev) => new Set(prev).add(name))
      onInstalled(res.installed?.length ? res.installed : [name])
    } catch (err) {
      setErrors((prev) => ({ ...prev, [name]: (err as Error).message || t('skill_install_error') }))
    } finally {
      setInstalling((prev) => {
        const next = new Set(prev)
        next.delete(name)
        return next
      })
    }
  }

  const status = loading && !items.length
    ? t('skill_hub_loading')
    : loadError && !items.length
      ? t('skill_hub_error')
      : !items.length
        ? t('skill_hub_empty')
        : ''

  return (
    <div>
      <div className="relative">
        <Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-content-tertiary pointer-events-none" />
        <input
          autoFocus
          value={query}
          spellCheck={false}
          placeholder={t('skill_hub_search')}
          onChange={(e) => setQuery(e.target.value)}
          className="w-full pl-9 pr-3 py-2 rounded-btn border border-strong bg-inset text-sm text-content placeholder:text-content-tertiary placeholder:opacity-60 focus:outline-none focus:border-accent transition-colors"
        />
      </div>
      {status ? (
        <p className="py-8 flex items-center justify-center gap-2 text-sm text-content-tertiary">
          {loading && !items.length && <Loader2 size={14} className="animate-spin" />}
          {status}
        </p>
      ) : (
        <div className="mt-3 rounded-card border border-default bg-surface divide-y divide-subtle overflow-hidden">
          {items.map((item) => {
            const title = item.display_name || item.name
            const isInstalled = item.installed || done.has(item.name) || installedNames.has(item.name)
            const busy = installing.has(item.name)
            return (
              <div key={item.name} className="flex items-center gap-3 px-4 py-3">
                <div className="flex-1 min-w-0">
                  <div className="flex items-baseline gap-2 min-w-0">
                    <span className="text-sm font-medium text-content truncate">{title}</span>
                    {title !== item.name && (
                      <span className="text-xs font-mono text-content-tertiary truncate">{item.name}</span>
                    )}
                  </div>
                  <p className="text-xs text-content-tertiary mt-0.5 line-clamp-1">{item.description || '--'}</p>
                  {errors[item.name] && <p className="text-xs text-danger mt-1">{errors[item.name]}</p>}
                </div>
                {isInstalled ? (
                  <span className="flex-shrink-0 inline-flex items-center gap-1 px-2.5 py-1 text-xs text-content-tertiary">
                    <Check size={12} />
                    {t('skill_hub_installed')}
                  </span>
                ) : (
                  <button
                    type="button"
                    onClick={() => void install(item)}
                    disabled={busy}
                    className="flex-shrink-0 inline-flex items-center gap-1 px-3 py-1 rounded-btn text-xs font-medium text-accent bg-accent-soft hover:brightness-95 dark:hover:brightness-110 cursor-pointer transition-all disabled:opacity-60 disabled:cursor-default"
                  >
                    {busy && <Loader2 size={12} className="animate-spin" />}
                    {t(busy ? 'skill_hub_installing' : 'skill_hub_install')}
                  </button>
                )}
              </div>
            )
          })}
          {hasMore && (
            <button
              type="button"
              onClick={() => load(query.trim(), page + 1)}
              disabled={loading}
              className="w-full inline-flex items-center justify-center gap-1.5 px-4 py-2.5 text-xs text-content-tertiary hover:text-content-secondary cursor-pointer transition-colors disabled:cursor-default"
            >
              {loading && <Loader2 size={12} className="animate-spin" />}
              {t(loading ? 'skill_hub_loading' : 'skill_hub_more')}
            </button>
          )}
        </div>
      )}
    </div>
  )
}

export default SkillHubBrowser
