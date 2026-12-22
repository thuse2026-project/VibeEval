import { useEffect, useRef, useState } from 'react';
import { ApiError } from '../../shared/api';
import { WorkspaceIcon } from '../../shared/components/WorkspaceIcon';
import { composeUrl, recentDraft, roomsPath } from './paperDraft';
import { archivePath, gradeFilters, minute, readRoomView, request, resultUrl, reviewUrl, roomFilters, saveRoomView, states, time,
  type Creation, type Listing, type Room, type RoomMeta, type RoomProps } from './roomModel';
import RoomCredential from './RoomCredential';

function GradeProgress({ grading }: { grading: Room['grading'] }) {
  if (!grading) return <span className="room-na">—</span>;
  if (grading.published) return <span className="room-grade">
    <span className="room-published"><WorkspaceIcon name="lock" />已发布</span>
    {grading.published_total != null && <small>总分 {grading.published_total} 分</small>}
  </span>;
  const state = grading.graded === grading.total ? '待发布' : grading.needs_review ? '有待复核' : '待评定';
  return <span className="room-grade" data-review={grading.needs_review}>
    <span>{state}</span> <small>已评 {grading.graded}/{grading.total}</small>
  </span>;
}

type Props = RoomProps & {
  onStart: (custom: boolean, meta: RoomMeta) => void;
  notice: string; storageError: string; created: Creation | null; onDismiss: () => void;
};

export default function RoomList({ account, onNavigate, onExpired, onStart, created, onDismiss, notice, storageError }: Props) {
  const params = new URLSearchParams(location.search);
  const queue = params.get('view') === 'review';
  const requestedStatus = params.get('status') ?? '';
  const [view] = useState(() => {
    const allowed = queue ? gradeFilters : roomFilters;
    if (requestedStatus === 'all' || Object.hasOwn(allowed, requestedStatus)) {
      return { query: '', filter: requestedStatus === 'all' ? '' : requestedStatus, shown: 0, anchor: undefined };
    }
    return readRoomView(account, queue);
  });
  const [recent] = useState(() => recentDraft(account));
  const [query, setQuery] = useState(view.query);
  const [filter, setFilter] = useState(queue && !Object.hasOwn(gradeFilters, view.filter) ? 'completed' : view.filter);
  const [list, setList] = useState<Listing | null>(null);
  const [meta, setMeta] = useState<RoomMeta | null>(null);
  const [credential, setCredential] = useState<Creation | null>(null);
  const [error, setError] = useState('');
  const [pending, setPending] = useState('');
  const [revision, setRevision] = useState(0);
  const generation = useRef(0);
  const restore = useRef({ shown: view.shown, anchor: view.anchor });
  const anchorRow = useRef<HTMLLIElement>(null);
  const canCreate = !!(meta?.can_create_paper || meta?.current_template?.can_create);

  function reset(text = query, status = filter, refresh = false) {
    generation.current++;
    const url = new URL(location.href);
    if (url.searchParams.has('status')) {
      url.searchParams.delete('status');
      history.replaceState(history.state, '', url);
    }
    setError('');
    setPending('');
    setCredential(null);
    onDismiss();
    restore.current = { shown: refresh ? list?.items.length ?? 0 : 0, anchor: undefined };
    if (text !== query || status !== filter) setList(null);
    if (status !== filter && params.has('status')) {
      if (status) params.set('status', status);
      else params.delete('status');
      const search = params.toString();
      onNavigate(location.pathname + (search ? '?' + search : ''), true);
    }
    setQuery(text);
    setFilter(status);
    setRevision(v => v + 1);
    saveRoomView(account, { query: text, filter: status, shown: restore.current.shown }, queue);
  }

  useEffect(() => {
    let active = true;
    const sequence = ++generation.current;
    async function read() {
      const params = new URLSearchParams({ status: filter, q: query.trim() });
      const result = await request<Listing>('rooms?' + params);
      // Re-read the previously viewed pages. Cursors may have moved since grading.
      const visited = new Set<string>();
      while (active && result.items.length < restore.current.shown && result.next_cursor && !visited.has(result.next_cursor)) {
        visited.add(result.next_cursor);
        params.set('cursor', result.next_cursor);
        const next = await request<Listing>('rooms?' + params);
        result.items.push(...next.items);
        result.next_cursor = next.next_cursor;
      }
      if (active && sequence === generation.current) {
        setList(result);
        setMeta(result.meta);
      }
    }
    setPending('list');
    void read().catch(e => {
      if (!active || sequence !== generation.current) return;
      if (e instanceof ApiError && e.status === 401) onExpired();
      else setError((e as Error).message);
    }).finally(() => { if (active && sequence === generation.current) setPending(''); });
    return () => { active = false; };
  }, [query, filter, revision, onExpired]);

  useEffect(() => {
    if (!list) return;
    if (restore.current.anchor) {
      anchorRow.current?.scrollIntoView({ block: 'nearest' });
      anchorRow.current?.querySelector('button')?.focus({ preventScroll: true });
      restore.current.anchor = undefined;
    }
    saveRoomView(account, { query, filter, shown: list.items.length }, queue);
  }, [account, query, filter, list, queue]);

  async function moreOrToken(room?: Room) {
    if (!list || pending) return;
    if (room) {
      setCredential(null);
      onDismiss();
      if (credential?.room.id === room.id || created?.room.id === room.id) return;
    }
    const sequence = generation.current;
    setError('');
    setPending(room?.id ?? 'more');
    try {
      if (room) {
        const token = await request<Pick<Creation, 'token' | 'entry_url'>>('rooms/' + room.id + '/token', {});
        if (generation.current === sequence) setCredential({ room, ...token });
      } else if (list.next_cursor) {
        const params = new URLSearchParams({ status: filter, q: query.trim(), cursor: list.next_cursor });
        const next = await request<Listing>('rooms?' + params);
        if (generation.current === sequence) setList({ ...next, items: [...list.items, ...next.items] });
      }
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) onExpired();
      else if (generation.current === sequence) setError((e as Error).message);
    } finally { if (generation.current === sequence) setPending(''); }
  }

  function review(item: Room) {
    saveRoomView(account, { query, filter, shown: list?.items.length ?? 0, anchor: item.id }, queue);
    onNavigate(item.grading?.review_submission_id
      ? reviewUrl(item.grading.review_submission_id, item.id) : resultUrl(item.id));
  }

  const names = new Set<string>();
  const duplicates = new Set<string>();
  for (const item of list?.items ?? []) {
    if (names.has(item.candidate_name)) duplicates.add(item.candidate_name);
    names.add(item.candidate_name);
  }
  const filtered = !!(query || (queue ? filter !== 'completed' : filter));
  return <section className="examiner-rooms rooms-home">
    <header className="examiner-heading room-page-heading">
      <h1>{queue ? '阅卷' : '考试房间'}</h1>
      {queue && <a className="back-trail" href={roomsPath}>返回考试房间</a>}
      {!queue && <div className="room-page-actions" role="group" aria-label="考试管理">
        <a className="review-queue-link" href={roomsPath + '?view=review'}><WorkspaceIcon name="clipboard" />阅卷</a>
        <button className="flow-primary" disabled={!canCreate} onClick={() => meta && onStart(!!meta.can_create_paper, meta)}>
          <WorkspaceIcon name="add" />创建房间
        </button>
      </div>}
    </header>
    {storageError && <p role="alert">{storageError}</p>}
    {notice && <p role="status">{notice}</p>}
    {recent && !queue && !created && <div className="resume-draft">
      <span>未完成的{recent.draft.fixed ? '房间' : '组卷'}草稿{recent.draft.name && ' · ' + recent.draft.name}
        {!recent.draft.fixed && ' · ' + recent.draft.selection.items.length + ' 题'}</span>
      <a href={composeUrl(recent.id, recent.draft.scope ?? 'public')}>继续编辑 <WorkspaceIcon name="forward" /></a>
    </div>}
    {created && <RoomCredential value={created} onClose={onDismiss} created />}
    <div className="examiner-toolbar examiner-filters">
      <label className="search-field"><WorkspaceIcon name="search" />
        <input type="search" maxLength={80} aria-label="搜索考生" placeholder="搜索考生姓名" value={query}
          onChange={e => reset(e.target.value, filter)} />
      </label>
      <select aria-label={queue ? '阅卷状态' : '考试状态'} value={filter} onChange={e => reset(query, e.target.value)}>
        <option value={queue ? 'completed' : ''}>{queue ? '全部已交卷' : '全部状态'}</option>
        {Object.entries(queue ? gradeFilters : roomFilters).map(([value, name]) => <option key={value} value={value}>{name}</option>)}
      </select>
      <button className="tool-action" aria-label="刷新房间" title="刷新房间" disabled={!!pending} onClick={() => reset(query, filter, true)}><WorkspaceIcon name="refresh" /></button>
      {filtered && <button className="text-action reset-filter" onClick={() => reset('', queue ? 'completed' : '')}>清除筛选</button>}
      <a className="archive-link" href={archivePath}>历史答卷与评分 <WorkspaceIcon name="forward" /></a>
    </div>
    {list && !queue && !canCreate && <p className="flow-note">房间创建需要启用试卷与凭证配置。</p>}
    {error && <div className="room-error"><p role="alert">{error}</p>
      <button onClick={() => reset(query, filter, true)} disabled={!!pending}>重新读取房间</button>
    </div>}
    {!list && !error && <p className="empty-state" role="status">正在读取房间…</p>}
    {list && !list.items.length && <div className="empty-state" role="status">
      <strong>{filtered ? '没有符合条件的房间' : queue ? '尚无已交卷的房间' : '还没有考试房间'}</strong>
      <p>{filtered ? '换一个姓名或清除筛选条件。' : queue ? '考生交卷后，可在这里查看作答并评定成绩。' : canCreate ? '创建房间后，在这里查看入场凭证和考试进度。' : '暂时没有可查看的考试。'}</p>
    </div>}
    {!!list?.items.length && <ul className="room-cards" aria-label={queue ? '待阅答卷列表' : '考试房间列表'} aria-busy={pending === 'list'}>
      {list.items.map(item => {
        const expanded = credential?.room.id === item.id;
        return <li key={item.id} ref={view.anchor === item.id ? anchorRow : undefined} className="room-card">
          <div className="room-card-heading">
            <div>
              <h2>{item.candidate_name}</h2>
              {duplicates.has(item.candidate_name) && <small title={(item.created_at ? '创建于 ' + time(item.created_at) + ' · ' : '') + item.id}>房间 {item.id.slice(-6)}</small>}
              <p>{item.exam_title} <small>{item.stage_count} 题</small></p>
            </div>
            <span className="examiner-badge" data-status={item.exam_status}>{states[item.exam_status] ?? item.exam_status}</span>
          </div>
          <div className="room-card-footer">
            <div>
              <span className="room-card-deadline">入场截止 <time dateTime={new Date(item.admission_expires_at * 1000).toISOString()}>{minute(item.admission_expires_at)}</time></span>
              {item.grading && <GradeProgress grading={item.grading} />}
            </div>
            <div className="room-row-actions">
              {(item.exam_status === 'completed' || item.exam_status === 'blank') && <button onClick={() => review(item)}>{item.grading?.published ? '查看成绩' : item.grading ? '阅卷' : '查看结果'}</button>}
              {item.token_available && <button disabled={!!pending} aria-expanded={expanded || created?.room.id === item.id}
                onClick={() => void moreOrToken(item)}>{pending === item.id ? '读取中…' : '入场凭证'}</button>}
            </div>
          </div>
          {expanded && credential && <RoomCredential value={credential} onClose={() => setCredential(null)} created={false} />}
        </li>;
      })}
    </ul>}
    {!!list?.items.length && <div className="list-end"><span>已显示 {list.items.length} 间房</span>
      {list.next_cursor && <button disabled={!!pending} onClick={() => void moreOrToken()}>{pending === 'more' ? '正在读取…' : '加载更多'}</button>}
    </div>}
  </section>;
}
