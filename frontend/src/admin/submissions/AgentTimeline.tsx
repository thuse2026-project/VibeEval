import { useEffect, useState } from 'react';
import { ApiError } from '../../shared/api';
import { request, time } from './roomModel';

type Event = { id: string; actor: string; kind: string; text?: string; occurred_at: number; conversation_id: string; status?: string; approval?: string; path?: string; diff_id?: string; exit_code?: number; tool?: string };
const eventLabel = (event: Event) => {
  if (event.kind === 'approval') return event.status === 'approved' ? '批准执行' : event.status === 'rejected' ? '拒绝执行' : '审批结束';
  if (event.kind === 'tool') return event.tool ?? '工具操作';
  if (event.kind === 'file_edit') return event.status === 'succeeded' ? '已写入' : '文件操作';
  return '命令';
};
type Timeline = { items: Event[]; next_cursor: number | null; conversations: { id: string; title: string }[] };
type Diff = { diff: string; truncated: boolean; next_cursor: number | null };

type Props = { endpoint: string; onExpired: () => void };

// Open diffs have their own cursor. A slow page must never block the conversation
// filter or overwrite a later selection after the examiner changes tabs.
function EventDiff({ endpoint, onExpired, event }: Props & { event: Event }) {
  const [page, setPage] = useState<{ cursor: number } | null>(null);
  const [diff, setDiff] = useState<Diff | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!page) return;
    let active = true;
    setError('');
    setBusy(true);
    void request<Diff>(endpoint + '/diffs/' + encodeURIComponent(event.diff_id!) + '?cursor=' + page.cursor)
      .then(value => {
        if (active) setDiff(old => ({ ...value, diff: (page.cursor ? old?.diff ?? '' : '') + value.diff }));
      }).catch(e => {
        if (!active) return;
        if (e instanceof ApiError && e.status === 401) onExpired();
        else setError(e instanceof Error ? e.message : '无法读取差异');
      }).finally(() => { if (active) setBusy(false); });
    return () => { active = false; };
  }, [endpoint, event.diff_id, onExpired, page]);

  return <details onToggle={e => { if (e.currentTarget.open && !page) setPage({ cursor: 0 }); }}>
    <summary>查看差异 · {event.path}</summary>
    {diff && <pre>{diff.diff}</pre>}
    {diff?.truncated && <p>仅存历史预览</p>}
    {busy && <p role="status">正在读取差异…</p>}
    {error && <p role="alert">{error}</p>}
    {error ? <button onClick={() => setPage({ cursor: page?.cursor ?? 0 })}>重新读取差异</button>
      : diff?.next_cursor != null && <button disabled={busy} onClick={() => setPage({ cursor: diff.next_cursor! })}>加载下一段差异</button>}
  </details>;
}

export default function AgentTimeline({ endpoint, onExpired }: Props) {
  const [page, setPage] = useState({ cursor: 0, conversation: '' });
  const [timeline, setTimeline] = useState<Timeline | null>(null);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState('');
  useEffect(() => {
    let active = true;
    setError('');
    setBusy(true);
    const query = new URLSearchParams({ cursor: String(page.cursor), conversation_id: page.conversation });
    void request<Timeline>(endpoint + '/timeline?' + query)
      .then(value => {
        if (active) setTimeline(old => page.cursor && old
          ? { ...value, items: [...old.items, ...value.items] } : value);
      }).catch(e => {
        if (!active) return;
        if (e instanceof ApiError && e.status === 401) onExpired();
        else setError(e instanceof Error ? e.message : '无法读取作答过程');
      }).finally(() => { if (active) setBusy(false); });
    return () => { active = false; };
  }, [endpoint, onExpired, page]);

  return <>
    {timeline && <label>对话
      <select value={page.conversation} onChange={event => {
        setTimeline({ ...timeline, items: [], next_cursor: null });
        setPage({ cursor: 0, conversation: event.target.value });
      }}>
        <option value="">全部对话</option>
        {timeline.conversations.map(item => <option key={item.id} value={item.id}>{item.title}</option>)}
      </select>
    </label>}
    {!busy && !error && !timeline?.items.length && <p>没有可回放的 Agent 记录。</p>}
    {!!timeline?.items.length && <ol className="examiner-timeline">
      {timeline.items.map(event => <li key={event.id}>
        <strong>{event.actor === 'candidate' ? '考生' : event.actor === 'system' ? '系统' : 'Agent'}</strong>
        <small>{time(event.occurred_at)}</small>
        {event.text ? <p className="examiner-preserve">{event.text}</p>
          : <p>{eventLabel(event)} · {event.status}{event.approval && ' · ' + event.approval}{event.exit_code != null && ' · 退出码 ' + event.exit_code}</p>}
        {event.diff_id && <EventDiff endpoint={endpoint} onExpired={onExpired} event={event} />}
      </li>)}
    </ol>}
    {busy && <p role="status">正在读取作答过程…</p>}
    {error && <div className="room-error">
      <p role="alert">{error}</p>
      <button onClick={() => setPage({ ...page })}>重新读取作答过程</button>
    </div>}
    {timeline?.next_cursor != null && !error && <button disabled={busy}
      onClick={() => setPage({ ...page, cursor: timeline.next_cursor! })}>加载更多</button>}
  </>;
}
