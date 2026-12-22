export type Question = {
  question_version_id: string;
  question_id?: string;
  title: string;
  kind: string;
  repository_id: string;
  repository_name?: string;
  source_commit: string;
  import_status: string;
  message?: string;
};

export type Scope = 'public' | 'mine';
export type PaperSelection = { items: Question[]; sameRepository: boolean | null };
export type PaperDraft = {
  selection: PaperSelection; name: string; expiry: string; requestKey: string;
  fixed?: boolean; scope?: Scope; templateVersion?: string; pendingCreation?: boolean;
};

export const bankPath = '/admin/r2/questions';
export const roomsPath = '/admin/r2/rooms';
const draftKey = (account: string, id: string) => `vibeeval:paper:${encodeURIComponent(account)}:${id}`;

const recentKey = (account: string) => 'vibeeval:last-paper:' + encodeURIComponent(account);

export function startDraft(account: string, custom: boolean, templateVersion?: string, seed?: { question: Question; scope: Scope }) {
  if (seed && (!custom || seed.question.import_status !== 'ready')) throw new Error('请先核对当前版本的组卷状态。');
  const id = crypto.randomUUID();
  saveDraft(account, id, {
    name: '', expiry: '', requestKey: crypto.randomUUID(), fixed: !custom, templateVersion,
    selection: { items: seed ? [seed.question] : [], sameRepository: null },
    ...(seed && { scope: seed.scope }),
  });
  return composeUrl(id, seed?.scope ?? 'public');
}

export function recentDraft(account: string) {
  try {
    const id = sessionStorage.getItem(recentKey(account));
    const draft = loadDraft(account, id);
    return id && draft ? { id, draft } : null;
  } catch { return null; }
}

export function saveDraft(account: string, id: string, draft: PaperDraft) {
  try {
    sessionStorage.setItem(draftKey(account, id), JSON.stringify({
      ...draft, customPaper: draft.fixed === undefined ? undefined : !draft.fixed,
    }));
    if (draft.selection.items.length || draft.name || draft.expiry || draft.selection.sameRepository !== null) {
      sessionStorage.setItem(recentKey(account), id);
    } else if (sessionStorage.getItem(recentKey(account)) === id) {
      sessionStorage.removeItem(recentKey(account));
    }
    if (typeof window !== 'undefined') window.dispatchEvent(new Event('vibeeval:paper-change'));
  } catch {
    throw new Error('当前浏览器无法保存组卷草稿，请允许此站点使用标签页存储后重试。');
  }
}

export function loadDraft(account: string, id: string | null): PaperDraft | null {
  if (!id) return null;
  try {
    const raw = sessionStorage.getItem(draftKey(account, id));
    if (!raw) return null;
    const draft = JSON.parse(raw);
    if (!Array.isArray(draft?.selection?.items) || draft.selection.items.length > 16
      || typeof draft.requestKey !== 'string' || !draft.requestKey
      || (draft.pendingCreation != null && typeof draft.pendingCreation !== 'boolean')
      || (draft.fixed !== undefined && typeof draft.fixed !== 'boolean')
      || (draft.customPaper !== undefined && typeof draft.customPaper !== 'boolean')
      || (draft.fixed !== undefined && draft.fixed === draft.customPaper)
      || (draft.scope != null && !['public', 'mine'].includes(draft.scope))
      || (draft.templateVersion != null && typeof draft.templateVersion !== 'string')
      || typeof draft.name !== 'string' || typeof draft.expiry !== 'string'
      || ![true, false, null].includes(draft.selection.sameRepository)
      || !draft.selection.items.every((q: Question) => q && typeof q.question_version_id === 'string'
        && typeof q.title === 'string' && typeof q.kind === 'string' && typeof q.import_status === 'string'
        && (q.repository_name == null || typeof q.repository_name === 'string')
        && typeof q.repository_id === 'string' && typeof q.source_commit === 'string')) return null;
    // Keep the PR #18 flag at the storage boundary. Earlier drafts omitted both flags.
    const { customPaper, ...rest } = draft;
    return customPaper === undefined ? rest : { ...rest, fixed: !customPaper };
  } catch { return null; }
}

export function removeDraft(account: string, id: string | null) {
  if (!id) return;
  try {
    sessionStorage.removeItem(draftKey(account, id));
    if (sessionStorage.getItem(recentKey(account)) === id) sessionStorage.removeItem(recentKey(account));
  } catch { /* The tab may have disabled storage since the draft was opened. */ }
}

export type CatalogueFilter = { search: string; kind: string; status: string };
const filterKey = (account: string, scope: Scope, picker: boolean) =>
  'vibeeval:catalogue:' + encodeURIComponent(account) + ':' + scope + (picker ? ':picker' : ':bank');

export function readFilter(account: string, scope: Scope, picker: boolean, draftId: string | null) {
  try {
    const last = JSON.parse(sessionStorage.getItem(filterKey(account, scope, picker)) ?? 'null');
    if (last && last.draftId === draftId && typeof last.search === 'string' && typeof last.kind === 'string'
        && typeof last.status === 'string') return last as CatalogueFilter;
  } catch { /* A private browser can deny access to tab storage. */ }
  return { search: '', kind: '', status: '' };
}

export function saveFilter(account: string, scope: Scope, picker: boolean, draftId: string | null, filters: CatalogueFilter) {
  try {
    const key = filterKey(account, scope, picker);
    if (filters.search || filters.kind || filters.status) sessionStorage.setItem(key, JSON.stringify({ ...filters, draftId }));
    else sessionStorage.removeItem(key);
  } catch { /* Filtering does not depend on storage. */ }
}

export function clearFilters(account: string) {
  for (const scope of ['public', 'mine'] as const) {
    for (const picker of [true, false]) saveFilter(account, scope, picker, null, { search: '', kind: '', status: '' });
  }
}

export function bankUrl(scope: Scope, draft: string | null) {
  const params = new URLSearchParams({ scope });
  if (draft) params.set('draft', draft);
  return bankPath + '?' + params;
}

export function composeUrl(draft: string, scope: Scope) {
  return roomsPath + '?' + new URLSearchParams({ draft, scope });
}

export function authoringUrl(returnTo: string, version?: string) {
  // Local and container builds share the built-in route. An explicit
  // empty value still disables this shortcut for split deployments.
  const path = import.meta.env.VITE_QUESTION_AUTHORING_PATH ?? '/admin/r2/authoring';
  if (!path?.startsWith('/') || path.startsWith('//')) return null;
  try {
    const url = new URL(path, window.location.origin);
    if (url.origin !== window.location.origin) return null;
    url.searchParams.set('return_to', returnTo);
    if (version) {
      url.searchParams.set('view', 'imports');
      url.searchParams.set('locate', version);
    }
    return url.pathname + url.search + url.hash;
  } catch { return null; }
}
