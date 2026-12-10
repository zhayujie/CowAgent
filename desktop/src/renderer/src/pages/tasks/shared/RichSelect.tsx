import React, { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { Check, ChevronDown } from 'lucide-react'

export interface RichOption {
  value: string
  label: string
  /** Dim text on the right of the row. */
  hint?: string
  icon?: React.ReactNode
  /** Options sharing a group are listed under one heading, in order. */
  group?: string
  /** Hover text, e.g. the real model name behind an alias. */
  title?: string
}

interface RichSelectProps {
  value: string
  options: RichOption[]
  onChange: (value: string) => void
  disabled?: boolean
  placeholder?: string
}

/**
 * The settings `Dropdown`, plus a leading icon (an Agent's face), a right-hand
 * hint and group headings. The menu is portaled and fixed so a modal's scroll
 * container never clips it.
 */
const RichSelect: React.FC<RichSelectProps> = ({ value, options, onChange, disabled, placeholder }) => {
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)
  const menuRef = useRef<HTMLDivElement>(null)
  const [rect, setRect] = useState<{ left: number; width: number; maxHeight: number; top?: number; bottom?: number } | null>(
    null
  )

  const place = () => {
    const el = ref.current
    if (!el) return
    const r = el.getBoundingClientRect()
    const below = window.innerHeight - r.bottom - 12
    const above = r.top - 12
    const flipUp = below < 240 && above > below
    setRect({
      left: r.left,
      width: r.width,
      maxHeight: Math.max(120, Math.min(360, Math.floor(flipUp ? above : below))),
      ...(flipUp ? { bottom: window.innerHeight - r.top + 4 } : { top: r.bottom + 4 }),
    })
  }

  useLayoutEffect(() => {
    if (open) place()
  }, [open])

  // Bring the current option into view once per opening.
  useLayoutEffect(() => {
    if (!open || !rect) return
    const menu = menuRef.current
    const active = menu?.querySelector<HTMLElement>('[data-active]')
    if (menu && active && menu.scrollTop === 0) {
      menu.scrollTop = Math.max(0, active.offsetTop - (menu.clientHeight - active.offsetHeight) / 2)
    }
  }, [open, rect])

  useEffect(() => {
    if (!open) return
    const onDown = (e: MouseEvent) => {
      const target = e.target as Node
      if (ref.current?.contains(target) || menuRef.current?.contains(target)) return
      setOpen(false)
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation()
        setOpen(false)
      }
    }
    document.addEventListener('mousedown', onDown)
    document.addEventListener('keydown', onKey, true)
    window.addEventListener('resize', place, true)
    window.addEventListener('scroll', place, true)
    return () => {
      document.removeEventListener('mousedown', onDown)
      document.removeEventListener('keydown', onKey, true)
      window.removeEventListener('resize', place, true)
      window.removeEventListener('scroll', place, true)
    }
  }, [open])

  const current = options.find((o) => o.value === value)
  return (
    <div ref={ref} className="relative min-w-0">
      <button
        type="button"
        disabled={disabled}
        onClick={() => !disabled && setOpen((v) => !v)}
        className={`w-full flex items-center gap-2 px-3 py-2 rounded-btn border bg-inset text-sm text-left transition-colors ${
          disabled
            ? 'border-default text-content-tertiary cursor-not-allowed opacity-70'
            : 'border-strong text-content cursor-pointer hover:border-accent'
        }`}
      >
        {current?.icon}
        <span className={`flex-1 min-w-0 truncate ${current ? '' : 'text-content-tertiary'}`} title={current?.title}>
          {current?.label || placeholder || '--'}
        </span>
        <ChevronDown
          size={15}
          className={`flex-shrink-0 text-content-tertiary transition-transform ${open ? 'rotate-180' : ''}`}
        />
      </button>
      {open &&
        rect &&
        createPortal(
          <div
            ref={menuRef}
            style={{
              position: 'fixed',
              left: rect.left,
              width: rect.width,
              maxHeight: rect.maxHeight,
              ...(rect.bottom !== undefined ? { bottom: rect.bottom } : { top: rect.top }),
            }}
            className="z-[100] overflow-y-auto rounded-btn border border-default bg-elevated shadow-lg py-1"
          >
            {options.map((o, i) => {
              const active = o.value === value
              const heading = o.group && o.group !== options[i - 1]?.group ? o.group : ''
              return (
                <React.Fragment key={o.value}>
                  {heading && (
                    <div
                      className={`px-3 pt-2 pb-1 text-[11px] font-semibold text-content-tertiary ${
                        i > 0 ? 'mt-1 border-t border-default' : ''
                      }`}
                    >
                      {heading}
                    </div>
                  )}
                  <div
                    data-active={active ? '' : undefined}
                    title={o.title}
                    // Select on mousedown so the outside-close listener can't swallow it.
                    onMouseDown={(e) => {
                      e.preventDefault()
                      e.stopPropagation()
                      onChange(o.value)
                      setOpen(false)
                    }}
                    className={`flex items-center gap-2 px-3 py-2 text-sm cursor-pointer transition-colors ${
                      active ? 'bg-accent-soft text-accent' : 'text-content-secondary hover:bg-surface-2'
                    }`}
                  >
                    {o.icon}
                    <span className="flex-1 min-w-0 truncate">{o.label}</span>
                    {o.hint && <span className="flex-shrink-0 text-xs text-content-tertiary">{o.hint}</span>}
                    {active && <Check size={14} className="flex-shrink-0" />}
                  </div>
                </React.Fragment>
              )
            })}
          </div>,
          document.body
        )}
    </div>
  )
}

export default RichSelect
