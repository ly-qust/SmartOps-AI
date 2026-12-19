export type Check = 'live' | 'ready'
export type Result = 'ok' | 'unavailable' | 'error'

export async function check(endpoint: Check): Promise<Result> {
  try {
    const response = await fetch('/health/' + endpoint, {
      signal: AbortSignal.timeout(5000), cache: 'no-store',
    })
    const data = await response.json()
    if (response.status === 503 && data.status === 'unavailable') return 'unavailable'
    const expected = endpoint === 'live' ? 'alive' : 'ready'
    return response.status === 200 && data.status === expected ? 'ok' : 'error'
  } catch {
    return 'error'
  }
}
