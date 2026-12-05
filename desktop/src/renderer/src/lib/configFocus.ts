// Deep link into one field of the basic settings: the caller names the field,
// navigates to /settings, and BasicSettings scrolls to and highlights it once
// the config has loaded.
export const FOCUS_FIELD_KEY = 'cow_focus_config_field'

export const CONFIG_FIELD_MAX_TOKENS = 'cfg-max-tokens'
export const CONFIG_FIELD_MAX_STEPS = 'cfg-max-steps'

export function focusConfigField(navigate: (path: string) => void, fieldId: string): void {
  sessionStorage.setItem(FOCUS_FIELD_KEY, fieldId)
  navigate('/settings')
}
