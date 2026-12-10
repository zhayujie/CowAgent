import React, { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { useLocation, useNavigate } from 'react-router-dom'
import { Inbox } from 'lucide-react'
import { t } from '../../i18n'
import { useTaskStore } from '../../store/taskStore'
import { useAssetsStore } from '../../store/assetsStore'
import InboxPanel from './InboxPanel'

interface InboxButtonProps {
  /** The titlebar's button style, given whether the button is active. */
  buttonClass: (active: boolean) => string
}

const PANEL_GAP = 6
const EDGE_MARGIN = 12

const InboxButton: React.FC<InboxButtonProps> = ({ buttonClass }) => {
  const enabled = useTaskStore((s) => s.enabled)
  const total = useTaskStore((s) => s.pendingApprovals + s.unreadResults)
  const navigate = useNavigate()
  const location = useLocation()
  const [open, setOpen] = useState(false)
  const [anchor, setAnchor] = useState<{ top: number; right: number } | null>(null)
  const btnRef = useRef<HTMLButtonElement>(null)
  // Set by any mousedown inside the button or the panel, including dialogs the
  // panel portals elsewhere (React events follow the component tree).
  const insideRef = useRef(false)

  const close = useCallback(() => setOpen(false), [])

  useEffect(() => {
    setOpen(false)
  }, [location.pathname, location.search])

  useEffect(() => {
    if (!enabled) setOpen(false)
  }, [enabled])

  // Asked to open from elsewhere, e.g. the data sync card's pending conflicts.
  const inboxRequest = useAssetsStore((s) => s.inboxRequest)
  const seenRequest = useRef(inboxRequest)
  useEffect(() => {
    if (inboxRequest === seenRequest.current) return
    seenRequest.current = inboxRequest
    setOpen(true)
  }, [inboxRequest])

  // The panel is portaled to <body> so no titlebar or themed panel can clip or
  // cover it; keep it pinned under the button.
  useLayoutEffect(() => {
    if (!open) return
    const place = () => {
      const rect = btnRef.current?.getBoundingClientRect()
      if (!rect) return
      setAnchor({
        top: rect.bottom + PANEL_GAP,
        right: Math.max(EDGE_MARGIN, window.innerWidth - rect.right),
      })
    }
    place()
    window.addEventListener('resize', place)
    return () => window.removeEventListener('resize', place)
  }, [open])

  useEffect(() => {
    if (!open) return
    insideRef.current = false
    const onMouseDown = () => {
      if (!insideRef.current) setOpen(false)
      insideRef.current = false
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false)
    }
    document.addEventListener('mousedown', onMouseDown)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('mousedown', onMouseDown)
      document.removeEventListener('keydown', onKey)
    }
  }, [open])

  if (!enabled) return null

  const markInside = () => {
    insideRef.current = true
  }

  return (
    <div className="titlebar-no-drag relative flex items-center" onMouseDown={markInside}>
      <button
        ref={btnRef}
        type="button"
        onClick={() => setOpen((v) => !v)}
        // The tooltip would sit on top of the panel's own header.
        title={open ? undefined : t('inbox_title')}
        className={`relative ${buttonClass(open)}`}
      >
        <Inbox size={16} />
        {total > 0 && (
          <span className="absolute top-[3px] right-[2px] min-w-[13px] h-[13px] px-[3px] rounded-full bg-danger text-white text-[9px] font-semibold leading-[13px] text-center shadow-[0_0_0_1.5px_var(--bg-base)]">
            {total > 99 ? '99+' : total}
          </span>
        )}
      </button>
      {open &&
        anchor &&
        createPortal(
          <div
            onMouseDown={markInside}
            style={{ top: anchor.top, right: anchor.right, maxWidth: `calc(100vw - ${EDGE_MARGIN * 2}px)` }}
            className="titlebar-no-drag fixed z-50 w-[380px] max-h-[72vh] flex flex-col rounded-card border border-default bg-elevated shadow-lg overflow-hidden"
          >
            <InboxPanel
              onClose={close}
              onOpenBoard={() => {
                close()
                navigate('/tasks?tab=board')
              }}
            />
          </div>,
          document.body
        )}
    </div>
  )
}

export default InboxButton
