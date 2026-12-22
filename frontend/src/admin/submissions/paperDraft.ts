export type Question = {
  question_version_id: string;
  title: string;
  kind: string;
  repository_id: string;
  repository_name?: string;
  source_commit: string;
  import_status: string;
};

export type Scope = 'public' | 'mine';
export type PaperSelection = { items: Question[]; sameRepository: boolean | null };
export type PaperDraft = { customPaper?: boolean; selection: PaperSelection; name: string; expiry: string; requestKey: string };

export const bankPath = '/admin/r2/questions';
export const roomsPath = '/admin/r2/rooms';
const draftKey = (account: string, id: string) => `vibeeval:paper:${encodeURIComponent(account)}:${id}`;

export function saveDraft(account: string, id: string, draft: PaperDraft) {
  try {
    sessionStorage.setItem(draftKey(account, id), JSON.stringify(draft));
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
    if (!Array.isArray(draft?.selection?.items) || typeof draft.requestKey !== 'string'
      || typeof draft.name !== 'string' || typeof draft.expiry !== 'string'
      || ![true, false, null].includes(draft.selection.sameRepository)
      || !draft.selection.items.every((q: Question) => q && typeof q.question_version_id === 'string'
        && typeof q.title === 'string' && typeof q.kind === 'string' && typeof q.import_status === 'string'
        && (q.repository_name == null || typeof q.repository_name === 'string')
        && typeof q.repository_id === 'string' && typeof q.source_commit === 'string')) return null;
    return draft;
  } catch { return null; }
}

export function removeDraft(account: string, id: string | null) {
  if (id) sessionStorage.removeItem(draftKey(account, id));
}

export function bankUrl(scope: Scope, draft: string | null) {
  const params = new URLSearchParams({ scope });
  if (draft) params.set('draft', draft);
  return bankPath + '?' + params;
}

export function composeUrl(draft: string, scope: Scope) {
  return roomsPath + '?' + new URLSearchParams({ draft, scope });
}

export function authoringUrl(returnTo: string) {
  const path = import.meta.env.VITE_QUESTION_AUTHORING_PATH;
  if (!path?.startsWith('/') || path.startsWith('//')) return null;
  try {
    const url = new URL(path, window.location.origin);
    if (url.origin !== window.location.origin) return null;
    url.searchParams.set('return_to', returnTo);
    return url.pathname + url.search + url.hash;
  } catch { return null; }
}
