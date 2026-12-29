import { product } from '@product'
import { getLang } from '../i18n'

/** A docs page for an in-page link; '' when this build has none to offer. */
export function docsPageUrl(path: string): string {
  const lang = getLang()
  const override = product.links?.docsUrl?.(path, lang)
  if (typeof override === 'string') return override
  return `${lang === 'zh' ? 'https://docs.cowagent.ai/zh' : 'https://docs.cowagent.ai'}${path}`
}
