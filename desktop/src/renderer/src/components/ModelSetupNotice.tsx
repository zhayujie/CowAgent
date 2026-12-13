import React, { useEffect, useState } from 'react'
import { ArrowRight } from 'lucide-react'
import { t } from '../i18n'
import apiClient from '../api/client'
import { isChatConfigured, useOnboardingStore } from '../store/onboardingStore'
import { product } from '@product'

// Shown above the composer once the first-run guide was skipped without a
// chat model, since chat can't work yet; the action reopens the guide. The
// chat page remounts after settings or the guide, so checking on mount is enough.
const ModelSetupNotice: React.FC = () => {
  const openWizard = useOnboardingStore((s) => s.openWizard)
  const [missing, setMissing] = useState(false)

  // Same reach as the guide itself: not for a product without it, nor an instance driven from here.
  const enabled = product.onboarding?.enabled !== false && !apiClient.getInstance()

  useEffect(() => {
    if (!enabled) return
    let cancelled = false
    apiClient
      .getModels()
      .then((data) => !cancelled && setMissing(!isChatConfigured(data)))
      .catch(() => {})
    return () => {
      cancelled = true
    }
  }, [enabled])

  if (!missing) return null
  return (
    <div className="max-w-3xl mx-auto mb-2 flex items-center justify-center gap-2 text-xs text-content-tertiary">
      <span>{t('onboarding_notice_text')}</span>
      <button
        type="button"
        onClick={openWizard}
        className="inline-flex items-center gap-1 font-medium text-accent hover:underline cursor-pointer"
      >
        {t('onboarding_notice_action')}
        <ArrowRight size={12} />
      </button>
    </div>
  )
}

export default ModelSetupNotice
