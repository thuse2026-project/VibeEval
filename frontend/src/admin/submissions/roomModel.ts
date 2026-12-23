import { api } from '../../shared/api';

export const request = <T,>(path: string, body?: unknown) =>
  api<T>(path, body, '/api/v1/admin/r2', undefined, 'no-store');

export const states: Record<string, string> = {
  invited: '待入场', blank: '已结束 · 空白卷', admitted: '已入场', in_progress: '考试中', completed: '已完成',
};

export const gradeFilters: Record<string, string> = {
  needs_review: '待复核', awaiting_grade: '待评定', awaiting_publish: '待发布', published: '已发布',
};
export const roomFilters = { ...states, ...gradeFilters };

export const time = (seconds: number) => new Date(seconds * 1000).toLocaleString('zh-CN');
const localDate = new Intl.DateTimeFormat('sv-SE', {
  year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false,
});
export const minute = (seconds: number) => localDate.format(seconds * 1000);

export type Room = {
  id: string;
  candidate_name: string;
  exam_title: string;
  exam_status: string;
  admission_expires_at: number;
  created_at?: number;
  token_available: boolean;
  stage_count: number;
  error_code?: string | null;
  grading?: {
    graded: number;
    total: number;
    published: boolean;
    published_total?: number | null;
    needs_review: boolean;
    review_submission_id: string | null;
  };
};
export type RoomMeta = {
  can_create_paper?: boolean;
  current_template: { title: string; version: string; stage_count?: number; can_create: boolean } | null;
};
export type Listing = { items: Room[]; next_cursor: string | null; meta: RoomMeta };
export type Creation = { room: Room; token: string | null; entry_url: string };
export type RoomProps = {
  account: string;
  onNavigate: (path: string, replace?: boolean) => void;
  onExpired: () => void;
};

// Keep names and paging positions out of links. Never store credentials.
type RoomView = { query: string; filter: string; shown: number; anchor?: string };
const viewKey = (user: string, queue: boolean) => (queue ? 'vibeeval:review:' : 'vibeeval:rooms:') + encodeURIComponent(user);

export function readRoomView(user: string, queue = false): RoomView {
  try {
    const v = JSON.parse(sessionStorage.getItem(viewKey(user, queue)) ?? 'null');
    if (v && typeof v.query === 'string' && v.query.length <= 80 &&
        (v.filter === '' || Object.hasOwn(roomFilters, v.filter)) &&
        Number.isSafeInteger(v.shown) && v.shown >= 0) return v;
  } catch { /* Filters are optional when storage is disabled. */ }
  return { query: '', filter: '', shown: 0 };
}

export function saveRoomView(user: string, view: RoomView | null, queue = false) {
  try {
    if (view) sessionStorage.setItem(viewKey(user, queue), JSON.stringify(view));
    else sessionStorage.removeItem(viewKey(user, queue));
  } catch { /* Keep the list usable even without tab storage. */ }
}

export const archivePath = '/admin/r2/submissions';
export function archivePage(search: string, field = 'archive') {
  const page = Number(new URLSearchParams(search).get(field));
  return Number.isSafeInteger(page) && page > 0 ? page : 0;
}
export const archiveUrl = (page: number) => archivePath + (page > 1 ? '?page=' + page : '');

function roomParams() {
  const params = new URLSearchParams();
  if (new URLSearchParams(location.search).get('view') === 'review') params.set('view', 'review');
  return params;
}

export function reviewUrl(receipt: string, room?: string | null, archive?: number, timeline?: boolean) {
  const params = roomParams();
  if (room) params.set('room', room);
  if (timeline) params.set('tab', 'timeline');
  if (archive) params.set('archive', String(archive));
  return '/admin/r2/four/' + encodeURIComponent(receipt) + (params.size ? '?' + params : '');
}

export function resultUrl(room: string, receipt?: string, archive?: number, timeline?: boolean) {
  const params = roomParams();
  if (archive) params.set('archive', String(archive));
  if (timeline) params.set('tab', 'timeline');
  if (receipt) params.set('submission', receipt);
  return '/admin/r2/rooms/' + encodeURIComponent(room) + (params.size ? '?' + params : '');
}
