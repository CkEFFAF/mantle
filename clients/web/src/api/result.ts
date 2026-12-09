export function responseData<T>(result: { data?: T; error?: unknown }): T {
  if (result.data === undefined) throw result.error ?? new Error('Response data unavailable')
  return result.data
}

export function requireOk(result: { response: Response; error?: unknown }): void {
  if (!result.response.ok) throw result.error ?? new Error('Request failed')
}
