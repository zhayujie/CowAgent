import React, { useEffect, useMemo, useState } from 'react'
import apiClient from '../../../api/client'
import { t, localizedLabel } from '../../../i18n'
import RichSelect, { type RichOption } from './RichSelect'
import type { TaskModelGroup } from '../../../taskTypes'

/** What a task runs on; an empty model is the Agent's own. */
export interface TaskModelChoice {
  provider: string
  model: string
}

let providersPromise: Promise<TaskModelGroup[]> | null = null
const loadProviders = (): Promise<TaskModelGroup[]> => {
  if (!providersPromise) {
    providersPromise = apiClient
      .getTaskModels()
      .catch((err) => {
        providersPromise = null
        throw err
      })
  }
  return providersPromise
}

interface ModelPickerProps {
  value: TaskModelChoice
  onChange: (value: TaskModelChoice) => void
  disabled?: boolean
  /** The Agent's own model, shown next to the default option. */
  agentModel?: string
}

const ModelPicker: React.FC<ModelPickerProps> = ({ value, onChange, disabled, agentModel }) => {
  const [providers, setProviders] = useState<TaskModelGroup[]>([])

  useEffect(() => {
    let alive = true
    loadProviders()
      .then((list) => alive && setProviders(list))
      .catch(() => {})
    return () => {
      alive = false
    }
  }, [])

  const options = useMemo<RichOption[]>(() => {
    const out: RichOption[] = [{ value: '', label: t('board_model_agent'), hint: agentModel || '' }]
    for (const p of providers) {
      const group = localizedLabel(p.label) || p.id
      for (const m of p.models || []) {
        const alias = p.labels?.[m]
        out.push({ value: `${p.id}\n${m}`, label: alias || m, title: alias ? m : undefined, group })
      }
    }
    const current = value.model ? `${value.provider}\n${value.model}` : ''
    // A model the catalog no longer lists stays shown as picked.
    if (current && !out.some((o) => o.value === current)) out.push({ value: current, label: value.model })
    return out
  }, [providers, agentModel, value.provider, value.model])

  return (
    <RichSelect
      value={value.model ? `${value.provider}\n${value.model}` : ''}
      options={options}
      disabled={disabled}
      onChange={(v) => {
        const [provider = '', model = ''] = v ? v.split('\n') : []
        onChange({ provider: model ? provider : '', model })
      }}
    />
  )
}

export default ModelPicker
