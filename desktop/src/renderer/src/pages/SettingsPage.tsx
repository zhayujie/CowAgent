import React, { useCallback, useEffect, useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { t } from '../i18n'
import { useIsMember } from '../store/accountStore'
import { product } from '@product'
import BasicSettings from './settings/BasicSettings'
import ModelsTab from './settings/ModelsTab'
import DevicesTab from './settings/DevicesTab'

interface SettingsPageProps {
  baseUrl: string
  onLangChange?: () => void
}

type Tab = 'basic' | 'models' | 'devices'

const SettingsPage: React.FC<SettingsPageProps> = ({ baseUrl, onLangChange }) => {
  const location = useLocation()
  const navigate = useNavigate()
  // Of the settings a member gets the devices only.
  const isMember = useIsMember()
  const modelsTabHidden = product.models?.hideModelsTab === true
  const devicesHidden = product.devices?.enabled === false
  // Deep links: /settings?tab=models, /settings?focus=password. The tab also
  // lives in the URL so a remount (e.g. after a backend restart) keeps it.
  const params = new URLSearchParams(location.search)
  const requested = params.get('tab')
  const focus = params.get('focus')
  const initial: Tab =
    requested === 'devices' && !devicesHidden ? requested : !modelsTabHidden && requested === 'models' ? 'models' : 'basic'
  const [tab, setTab] = useState<Tab>(initial)
  const [focusPassword, setFocusPassword] = useState(focus === 'password')
  const [addVendor, setAddVendor] = useState(false)
  const clearAddVendor = useCallback(() => setAddVendor(false), [])
  // A deep link followed while Settings is already open.
  useEffect(() => {
    if (requested) setTab(initial)
  }, [requested]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (focus !== 'password') return
    setTab('basic')
    setFocusPassword(true)
    navigate({ search: '' }, { replace: true })
  }, [focus]) // eslint-disable-line react-hooks/exhaustive-deps
  // The address settings moved to the Integrations page.
  useEffect(() => {
    if (requested === 'integrations') navigate('/integrations?tab=settings', { replace: true })
  }, [requested]) // eslint-disable-line react-hooks/exhaustive-deps

  const switchTab = (next: Tab) => {
    setTab(next)
    navigate({ search: next === 'basic' ? '' : `?tab=${next}` }, { replace: true })
  }

  const clearFocusPassword = useCallback(() => setFocusPassword(false), [])
  const goToPassword = () => {
    switchTab('basic')
    setFocusPassword(true)
  }

  const tabs: { key: Tab; label: string }[] = [
    ...(isMember ? [] : [{ key: 'basic' as Tab, label: t('settings_tab_basic') }]),
    ...(modelsTabHidden || isMember ? [] : [{ key: 'models' as Tab, label: t('settings_tab_models') }]),
    ...(devicesHidden ? [] : [{ key: 'devices' as Tab, label: t('settings_tab_devices') }]),
  ]

  return (
    <div className="flex-1 overflow-y-auto p-6">
      <div className="max-w-3xl mx-auto">
        <div className="mb-5">
          <h2 className="text-xl font-bold text-content">{t('menu_settings')}</h2>
          <p className="text-sm text-content-tertiary mt-1">{t('config_desc')}</p>
        </div>

        {/* Tab bar */}
        <div className="flex items-center gap-1 mb-6 border-b border-default">
          {tabs.map((tb) => (
            <button
              key={tb.key}
              onClick={() => switchTab(tb.key)}
              className={`relative px-4 py-2.5 text-sm font-medium cursor-pointer transition-colors -mb-px border-b-2 ${
                (isMember ? 'devices' : tab) === tb.key
                  ? 'text-accent border-accent'
                  : 'text-content-tertiary border-transparent hover:text-content-secondary'
              }`}
            >
              {tb.label}
            </button>
          ))}
        </div>

        {tab === 'devices' || isMember ? (
          <DevicesTab onGoToPassword={goToPassword} onGoToIntegrations={() => navigate('/integrations?tab=settings')} />
        ) : tab === 'basic' || modelsTabHidden ? (
          <BasicSettings
            baseUrl={baseUrl}
            onLangChange={onLangChange}
            onOpenModels={modelsTabHidden ? undefined : () => switchTab('models')}
            onAddVendor={
              modelsTabHidden
                ? undefined
                : () => {
                    setAddVendor(true)
                    switchTab('models')
                  }
            }
            focusPassword={focusPassword}
            onPasswordFocused={clearFocusPassword}
          />
        ) : (
          <ModelsTab baseUrl={baseUrl} addVendor={addVendor} onAddVendorHandled={clearAddVendor} />
        )}
      </div>
    </div>
  )
}

export default SettingsPage
