import type { Attempt } from './api'

export type ReferenceTab = 'files' | 'notes' | 'evidence'

// Navigation belongs to one browser tab, attempt and phase. Answers and evidence come from the server.
export function locationKey(state: Attempt, phase = state.current_phase.id) {
  if (state.current_stage.key !== 'column-statistics') return null
  return ['vibeeval', 'answer-view', state.attempt_id, state.current_stage.id, phase].map(encodeURIComponent).join(':')
}

export function recall(key: string | null, field: string) {
  try { return key ? sessionStorage.getItem(key + ':' + field) ?? '' : '' }
  catch { return '' }
}

export function remember(key: string | null, field: string, value: string) {
  try { if (key) sessionStorage.setItem(key + ':' + field, value) }
  catch { /* Browsers that block storage still support navigation within the page. */ }
}
