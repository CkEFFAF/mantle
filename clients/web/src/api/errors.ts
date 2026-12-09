import type { TFunction } from 'i18next'

export function errorCode(value: unknown): string | undefined {
  if (typeof value !== 'object' || value === null || !('error' in value)) return
  const envelope = value.error
  if (typeof envelope !== 'object' || envelope === null || !('code' in envelope)) return
  return typeof envelope.code === 'string' ? envelope.code : undefined
}

export function describeError(value: unknown, t: TFunction): string {
  const code = errorCode(value)
  return code ? t(`errors.${code}`, { defaultValue: t('errors.generic') }) : t('errors.generic')
}
