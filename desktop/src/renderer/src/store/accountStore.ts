import { create } from 'zustand'
import type { AccountUser } from '../types'

const LAST_KEY = 'cow_account_id:'
// Pages for someone who is not an admin of the instance; the server refuses
// the rest anyway. The team is managed in the web console.
const MEMBER_VIEWS = new Set(['chat', 'tasks', 'artifacts', 'memory', 'knowledge'])

interface AccountState {
  /** Who this client is signed in as; null for a backend that has no accounts. */
  user: AccountUser | null
  setUser: (user: AccountUser | null) => void
}

export const useAccountStore = create<AccountState>((set) => ({
  user: null,
  setUser: (user) => set({ user }),
}))

export const useIsMember = () => useAccountStore((s) => s.user?.role === 'member')

export function memberMayOpen(view: string | undefined): boolean {
  return !!view && MEMBER_VIEWS.has(view)
}

/** Whether somebody else used this client last, whose open conversation this
 *  person cannot read. Remembers the new one. */
export function accountChanged(user: AccountUser, instanceId: string): boolean {
  try {
    const last = localStorage.getItem(LAST_KEY + instanceId)
    localStorage.setItem(LAST_KEY + instanceId, user.id)
    return last ? last !== user.id : user.role === 'member'
  } catch {
    return false
  }
}
