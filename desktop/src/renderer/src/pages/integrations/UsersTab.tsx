import React, { useEffect, useRef, useState } from 'react'
import { Search } from 'lucide-react'
import { t, tf } from '../../i18n'
import apiClient from '../../api/client'
import type { Contact } from '../../types'
import { relTime } from '../tasks/taskFormat'
import { Btn, Dropdown, FieldTip, Modal, TextInput } from '../settings/primitives'
import { ContactAvatar } from './channelUi'

type Profile = { slug: string; name: string }

// One person or group may have met several bots, under one id or one per bot.
const accountsOf = (c: Contact) => (c.accounts?.length ? c.accounts : [{ instance_id: c.instance_id, id: c.id }])
const hasOneId = (c: Contact) => accountsOf(c).every((a) => a.id === c.id)

// The name a contact falls back to when neither the owner nor the channel named it.
const defaultName = (c: Contact) => (c.channel_type === 'web' ? tf('contacts_web_visitor', { id: c.id.slice(-6) }) : c.id)

/** Everyone the instance has met, across channels and guest pages. */
const UsersTab: React.FC<{
  // Channel types the list knows, for the source filter, and their labels.
  channelSources: string[]
  sourceLabel: (source: string) => string
  onNotice: (text: string) => void
}> = ({ channelSources, sourceLabel, onNotice }) => {
  const [source, setSource] = useState('')
  const [query, setQuery] = useState('')
  const [search, setSearch] = useState('')
  const [rows, setRows] = useState<Contact[] | null>(null)
  const [sources, setSources] = useState<string[]>([])
  const [profiles, setProfiles] = useState<Profile[]>([])
  const [bots, setBots] = useState<Record<string, string>>({})
  const [editing, setEditing] = useState<Contact | null>(null)

  useEffect(() => {
    const timer = setTimeout(() => setSearch(query), 300)
    return () => clearTimeout(timer)
  }, [query])

  const load = async () => {
    try {
      const data = await apiClient.listContacts(source, search)
      if (data.status !== 'success') throw new Error(data.message)
      setRows(data.contacts || [])
      setSources(data.sources || [])
      setProfiles(data.profiles || [])
      setBots(data.bots || {})
    } catch (e) {
      onNotice((e as Error).message || t('channels_save_error'))
    }
  }

  useEffect(() => {
    void load()
  }, [source, search]) // eslint-disable-line react-hooks/exhaustive-deps

  const label = (s: string) => (s === 'web' ? t('contacts_source_web') : sourceLabel(s))
  // Every source there is, not just those in the filtered rows.
  const allSources = Array.from(new Set([...channelSources, ...sources, ...(source ? [source] : [])]))

  const botName = (instanceId: string) => bots[instanceId] || instanceId

  const where = (c: Contact, reported = '') => {
    const web = c.channel_type === 'web'
    const parts = [label(c.channel_type)]
    if (reported) parts.push(reported)
    if (web) parts.push(profiles.find((p) => p.slug === c.instance_id)?.name || c.instance_id)
    else {
      const met = accountsOf(c).map((a) => a.instance_id).filter((id) => id && id !== c.channel_type)
      if (met.length) parts.push(met.map(botName).join(', '))
    }
    return parts.join(' · ')
  }

  const tag = (text: string) => (
    <span className="flex-shrink-0 text-[11px] px-1.5 py-0.5 rounded bg-surface-2 text-content-tertiary">{text}</span>
  )

  return (
    <div>
      <div className="flex items-center gap-3 mb-3">
        <div className="w-44 flex-shrink-0">
          <Dropdown
            value={source}
            options={[{ value: '', label: t('contacts_source_all') }, ...allSources.map((s) => ({ value: s, label: label(s) }))]}
            onChange={setSource}
          />
        </div>
        <div className="relative flex-1 min-w-0">
          <Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-content-tertiary pointer-events-none" />
          <TextInput
            value={query}
            spellCheck={false}
            placeholder={t('contacts_search')}
            onChange={(e) => setQuery(e.target.value)}
            className="pl-8"
          />
        </div>
      </div>
      {rows && !rows.length ? (
        <p className="text-sm text-content-tertiary py-10 text-center">{t('contacts_empty')}</p>
      ) : (
        <div className="rounded-card border border-default bg-surface divide-y divide-subtle overflow-hidden">
          {(rows || []).map((c) => {
            const name = c.name || defaultName(c)
            // Under a name the owner gave, the one the channel reports.
            const reported = c.alias && c.channel_name && c.channel_name !== c.alias ? c.channel_name : ''
            return (
              <div
                key={`${c.instance_id}:${c.kind}:${c.id}`}
                onClick={() => setEditing(c)}
                className="flex items-center gap-3 px-4 py-3 cursor-pointer hover:bg-surface-2 transition-colors"
              >
                <ContactAvatar name={name} avatar={c.avatar} />
                <div className="flex-1 min-w-0">
                  <div className="flex items-center gap-2 min-w-0">
                    <span className="text-sm text-content truncate">{name}</span>
                    {c.role === 'admin' ? tag(t('channel_access_admins')) : c.kind === 'group' ? tag(t('contacts_group')) : null}
                  </div>
                  <div className="text-xs text-content-tertiary truncate">
                    {where(c, reported)}
                    {hasOneId(c) && <> · <span className="font-mono">{c.id}</span></>}
                  </div>
                </div>
                <div className="text-xs text-content-tertiary text-right whitespace-nowrap">
                  <div>{c.messages ? tf('contacts_messages', { n: c.messages }) : ''}</div>
                  <div>{relTime(c.last_seen)}</div>
                </div>
              </div>
            )
          })}
        </div>
      )}
      {editing && (
        <ContactEditor
          contact={editing}
          meta={
            hasOneId(editing)
              ? [`${where(editing)} · ${editing.id}`]
              : accountsOf(editing).map((a) => `${botName(a.instance_id)} · ${a.id}`)
          }
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null)
            void load()
          }}
          onNotice={onNotice}
        />
      )}
    </div>
  )
}

// Crop to a square and shrink to 128px, small enough to keep in the database.
function cropAvatar(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file)
    const img = new Image()
    img.onload = () => {
      URL.revokeObjectURL(url)
      const size = 128
      const side = Math.min(img.naturalWidth, img.naturalHeight)
      const canvas = document.createElement('canvas')
      canvas.width = canvas.height = size
      const ctx = canvas.getContext('2d')
      if (!ctx) return reject(new Error('canvas'))
      ctx.fillStyle = '#fff'
      ctx.fillRect(0, 0, size, size)
      ctx.drawImage(img, (img.naturalWidth - side) / 2, (img.naturalHeight - side) / 2, side, side, 0, 0, size, size)
      resolve(canvas.toDataURL('image/jpeg', 0.86))
    }
    img.onerror = () => {
      URL.revokeObjectURL(url)
      reject(new Error('image'))
    }
    img.src = url
  })
}

/** The owner's own name and avatar for a contact, shown instead of the channel's. */
const ContactEditor: React.FC<{
  contact: Contact
  meta: string[]
  onClose: () => void
  onSaved: () => void
  onNotice: (text: string) => void
}> = ({ contact, meta, onClose, onSaved, onNotice }) => {
  const [alias, setAlias] = useState(contact.alias || '')
  const [avatar, setAvatar] = useState(contact.alias_avatar || '')
  const [busy, setBusy] = useState(false)
  const fileRef = useRef<HTMLInputElement>(null)
  const composingRef = useRef(false)

  const fallbackName = contact.channel_name || defaultName(contact)

  const pick = async (file: File) => {
    if (!/^image\/(png|jpeg|webp)$/.test(file.type)) return onNotice(t('contacts_avatar_type'))
    try {
      setAvatar(await cropAvatar(file))
    } catch {
      onNotice(t('contacts_avatar_type'))
    }
  }

  const save = async () => {
    setBusy(true)
    try {
      const res = await apiClient.setContactAlias(contact, alias.trim(), avatar)
      if (res.status !== 'success') throw new Error(res.message || t('channels_save_error'))
      onSaved()
    } catch (e) {
      onNotice((e as Error).message || t('channels_save_error'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Modal
      open
      title={t('contacts_edit_title')}
      onClose={onClose}
      footer={
        <>
          <Btn onClick={onClose}>{t('cancel')}</Btn>
          <Btn variant="primary" disabled={busy} onClick={() => void save()}>
            {t('config_save')}
          </Btn>
        </>
      }
    >
      <div className="flex items-center gap-4">
        <ContactAvatar name={alias.trim() || fallbackName} avatar={avatar || contact.channel_avatar} size={56} />
        <div className="min-w-0">
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => fileRef.current?.click()}
              className="text-sm font-medium text-accent hover:text-accent-hover cursor-pointer"
            >
              {t('contacts_avatar_upload')}
            </button>
            {avatar && (
              <button
                type="button"
                onClick={() => setAvatar('')}
                className="text-sm text-content-tertiary hover:text-content-secondary cursor-pointer"
              >
                {t('contacts_avatar_reset')}
              </button>
            )}
          </div>
          {meta.map((line) => (
            <p key={line} className="mt-1 text-xs text-content-tertiary break-all">{line}</p>
          ))}
        </div>
        <input
          ref={fileRef}
          type="file"
          accept="image/png,image/jpeg,image/webp"
          className="hidden"
          onChange={(e) => {
            const file = e.target.files?.[0]
            e.target.value = ''
            if (file) void pick(file)
          }}
        />
      </div>
      <div>
        <div className="flex items-center gap-1.5 mb-1.5 text-sm font-medium text-content-secondary">
          {t('contacts_alias')}
          <FieldTip tip={t('contacts_alias_hint')} />
        </div>
        <TextInput
          autoFocus
          value={alias}
          maxLength={40}
          spellCheck={false}
          placeholder={fallbackName}
          onChange={(e) => setAlias(e.target.value)}
          onCompositionStart={() => (composingRef.current = true)}
          onCompositionEnd={() => (composingRef.current = false)}
          onKeyDown={(e) => e.key === 'Enter' && !composingRef.current && void save()}
        />
      </div>
    </Modal>
  )
}

export default UsersTab
