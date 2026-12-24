export interface HealthResponse {
  status: string
  app: string
  version: string
  db: string
  fts5: boolean
  tables: string[]
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(`/api/v1${path}`, {
    headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
    ...init,
  })
  if (!resp.ok) {
    throw new Error(`请求失败：${resp.status} ${resp.statusText}`)
  }
  return (await resp.json()) as T
}

export function fetchHealth(): Promise<HealthResponse> {
  return request<HealthResponse>('/health')
}
