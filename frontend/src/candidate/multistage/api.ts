export type Receipt = { id: string; close_reason: string }
export type QuestionKind = 'repository_understanding' | 'code_review' | 'feature_extension' | 'bug_fix'
export type Stage = {
  id: string; key?: string; kind?: QuestionKind; ordinal?: number; title: string; status: string; receipt: Receipt | null
}
export type CurrentStage = Omit<Stage, 'receipt'> & { workspace_id?: string | null }

const legacyKinds: Record<string, QuestionKind> = {
  'tinydb-understanding': 'repository_understanding',
  'tinydb-review': 'code_review',
  'column-statistics': 'feature_extension',
  'facet-pagination': 'bug_fix',
  practice: 'feature_extension',
}

export function questionKind(stage: Pick<Stage, 'kind' | 'key'>): QuestionKind | null {
  return stage.kind ?? (stage.key ? legacyKinds[stage.key] ?? null : null)
}

export function isReadingKind(kind: QuestionKind | null) {
  return kind === 'repository_understanding' || kind === 'code_review'
}

export function isProgrammingKind(kind: QuestionKind | null) {
  return kind === 'feature_extension' || kind === 'bug_fix'
}
export type Attempt = {
  attempt_id: string; status: string; server_now: number; state_version: number
  transition_deadline_at: number | null; error_code: string | null
  next_action: 'finish_phase' | 'submit_stage' | 'submit_exam' | null
  current_stage: CurrentStage
  current_phase: { id: string; key: string; title: string; status: string; deadline_at: number | null; public_test_profile?: 'datasette_unittest_v1' | 'python_calls_v1' | 'curated_unittest_v1' | null }
  capabilities: string[]; stages: Stage[]
}

export function stageTitle(state: Attempt) {
  const ordinal = state.current_stage.ordinal ?? state.stages.findIndex(item => item.id === state.current_stage.id) + 1
  return ordinal > 0 ? `第 ${ordinal} / ${state.stages.length} 题 · ${state.current_stage.title}` : state.current_stage.title
}

export class RequestError extends Error {
  constructor(public status: number, public code: string) { super(code) }
}

export async function examRequest<T>(path: string, method = 'GET', body?: unknown, signal?: AbortSignal): Promise<T> {
  const response = await fetch(path, {
    method, credentials: 'same-origin',
    headers: { 'X-VibeEval-Request': '1', 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
    signal: signal ?? AbortSignal.timeout(120000),
  })
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}))
    throw new RequestError(response.status, typeof payload.detail === 'string'
      ? payload.detail : payload.detail?.code ?? `HTTP ${response.status}`)
  }
  return response.json()
}

export const v2 = '/api/v2'
export const current = () => examRequest<Attempt>(v2 + '/attempts/current')
export const command = <T>(path: string, state: Attempt, extra = {}, key: string = crypto.randomUUID()) =>
  examRequest<T>(v2 + path, 'POST', { request_key: key, expected_state_version: state.state_version, ...extra })
