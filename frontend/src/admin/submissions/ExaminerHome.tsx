import { useEffect, useReducer, useState } from 'react';
import { WorkspaceIcon } from '../../shared/components/WorkspaceIcon';
import { authoringUrl, bankUrl, composeUrl, loadDraft, recentDraft, roomsPath } from './paperDraft';
import { ApiError } from '../../shared/api';
import { minute, request, resultUrl, reviewUrl, type Listing } from './roomModel';
import './examiner-home.css';

type MonitorGroup = { label: string; status: string; empty: string; icon: 'activity' | 'clock' | 'check' };
type MonitorReading = { listing?: Listing; failed: boolean };
const monitorGroups: MonitorGroup[] = [
  { label: '考试中', status: 'in_progress', empty: '暂无进行中的考试', icon: 'activity' },
  { label: '待入场', status: 'invited', empty: '暂无待入场考生', icon: 'clock' },
  { label: '已交卷', status: 'completed', empty: '暂无交卷', icon: 'check' },
];

function ExamMonitor({ onExpired }: { onExpired: () => void }) {
  const [snapshot, setSnapshot] = useState<MonitorReading[] | null>(null);
  const [updatedAt, setUpdatedAt] = useState(0);
  const [reading, setReading] = useState(true);
  const [expanded, setExpanded] = useState(false);
  const [revision, refresh] = useReducer((n: number) => n + 1, 0);

  useEffect(() => {
    let active = true;
    let pending = false;
    async function read() {
      if (pending || document.visibilityState === 'hidden') return;
      pending = true;
      setReading(true);
      const results = await Promise.allSettled(monitorGroups.map(group =>
        request<Listing>('rooms?' + new URLSearchParams({ status: group.status, limit: '2' }))
      ));
      pending = false;
      if (!active) return;
      if (results.some(result => result.status === 'rejected' && result.reason instanceof ApiError && result.reason.status === 401)) {
        onExpired();
        return;
      }
      setSnapshot(previous => results.map((result, index) => result.status === 'fulfilled'
        ? { listing: result.value, failed: false }
        : { listing: previous?.[index].listing, failed: true }));
      if (results.some(result => result.status === 'fulfilled')) setUpdatedAt(Date.now());
      setReading(false);
    }
    void read();
    const timer = window.setInterval(() => void read(), 45000);
    const resume = () => { if (document.visibilityState === 'visible') void read(); };
    document.addEventListener('visibilitychange', resume);
    window.addEventListener('focus', resume);
    return () => {
      active = false;
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', resume);
      window.removeEventListener('focus', resume);
    };
  }, [onExpired, revision]);

  return <aside className="desk-monitor" aria-labelledby="desk-monitor-title">
    <header className="desk-monitor-head">
      <h2 id="desk-monitor-title">考试监管</h2>
      <p className="sr-only" role="status">
        {reading ? '正在更新房间状态…' : updatedAt ? '刷新于 ' + new Date(updatedAt).toLocaleTimeString('zh-CN', {
          hour: '2-digit', minute: '2-digit',
        }) : ''}
      </p>
      {snapshot ? <ul className="desk-monitor-summary" aria-label="房间状态摘要">
        {monitorGroups.map((group, index) => {
          const result = snapshot[index];
          const state = result.failed ? 'error' : result.listing?.items.length ? group.status : 'empty';
          return <li key={group.status} data-state={state}>
            <span className="desk-status-icon"><WorkspaceIcon name={state === 'error' ? 'close' : group.icon} /></span>
            {result.failed ? <span role="alert">{group.label}读取失败</span>
              : <>{group.label}{state === 'empty' && <> <small>无</small></>}</>}
          </li>;
        })}
      </ul> : <span className="desk-monitor-loading" aria-hidden="true">读取中</span>}
      <div className="desk-monitor-tools">
        <a className="desk-review-link" href={roomsPath + '?view=review'}>阅卷列表<WorkspaceIcon name="forward" /></a>
        <button className="desk-monitor-refresh" type="button" aria-label="刷新考试监管"
          title={reading ? '正在刷新' : '刷新考试监管'} disabled={reading}
          onClick={refresh}><WorkspaceIcon name="refresh" /></button>
        <button className="desk-monitor-toggle" type="button" aria-expanded={expanded} aria-controls="desk-monitor-rooms"
          onClick={() => setExpanded(!expanded)}>
          {expanded ? '收起明细' : '查看明细'}<WorkspaceIcon name="collapse" />
        </button>
      </div>
    </header>
    <div id="desk-monitor-rooms" className="desk-monitor-body" hidden={!expanded}>
      {expanded && monitorGroups.map((group, index) => {
          const result = snapshot?.[index];
          return <section key={group.status} className="desk-monitor-group">
            <h3><span className="desk-monitor-dot" data-status={group.status} aria-hidden="true" />{group.label}</h3>
            <div className="desk-monitor-rooms">
              {result?.failed && <p>{result.listing ? '上次记录 · 暂时无法更新' : '暂时无法读取，请刷新。'}</p>}
              {result?.listing && (result.listing.items.length ? <ul>{result.listing.items.map(room =>
                <li key={room.id}>
                  <a href={group.status === 'completed' && room.grading?.review_submission_id
                    ? reviewUrl(room.grading.review_submission_id, room.id) : resultUrl(room.id)}>
                    <span>
                      <strong>{room.candidate_name}</strong>
                      <small>{group.status === 'invited' ? '截止 ' + minute(room.admission_expires_at) : room.exam_title}</small>
                      {group.status === 'invited' && <small className="desk-monitor-detail">{room.exam_title}</small>}
                      {group.status === 'in_progress' && room.stage_count > 0 &&
                        <small className="desk-monitor-detail">{room.stage_count} 道题</small>}
                      {group.status === 'completed' && room.grading &&
                        <small className="desk-monitor-detail">{room.grading.published ? '成绩已发布'
                          : `已评 ${room.grading.graded}/${room.grading.total} 题`}</small>}
                    </span>
                    <WorkspaceIcon name="forward" />
                  </a>
                </li>)}</ul> : <p>{group.empty}</p>)}
              {group.status !== 'completed' && result?.listing?.next_cursor &&
                <a className="desk-monitor-more" href={roomsPath + '?status=' + group.status}>查看全部{group.label}房间</a>}
            </div>
          </section>;
        })}
    </div>
  </aside>;
}

export function ExaminerHome({ account, onExpired }: { account: string; onExpired: () => void }) {
  const recent = recentDraft(account);
  return <section className="desk-home">
    <header className="desk-intro">
      <div className="desk-title">
        <h1>考官工作台</h1>
        {recent && <a className="desk-resume" href={composeUrl(recent.id, recent.draft.scope ?? 'public')}>
          <WorkspaceIcon name="clipboard" />
          <span><strong>继续编辑{recent.draft.fixed ? '房间草稿' : '组卷草稿'}</strong>
            {recent.draft.name && <small>{recent.draft.name}</small>}</span>
          <WorkspaceIcon name="forward" />
        </a>}
      </div>
      <nav aria-label="工作台入口" className="desk-actions">
        <a className="desk-primary-action" href={roomsPath}>
          <WorkspaceIcon name="clipboard" />
          考试房间
        </a>
        <a href="/admin/r2/authoring">
          <WorkspaceIcon name="edit" />
          出题
        </a>
        <a className="desk-bank-action" href={bankUrl('public', null)}>
          <WorkspaceIcon name="book" />
          题库
        </a>
      </nav>
    </header>
    <ExamMonitor onExpired={onExpired} />
  </section>;
}

export function ExaminerNav({ account, path, search }: { account: string; path: string; search: string }) {
  // The composer saves mode and pending status without changing the URL.
  const [, refresh] = useReducer((n: number) => n + 1, 0);
  useEffect(() => {
    window.addEventListener('vibeeval:paper-change', refresh);
    return () => window.removeEventListener('vibeeval:paper-change', refresh);
  }, []);
  const params = new URLSearchParams(search);
  const back = params.get('return_to') ?? '';
  const id = params.get('draft') ?? new URLSearchParams(back.split('?')[1] ?? '').get('draft');
  const active = loadDraft(account, id);
  const recent = id ? (active ? { id, draft: active } : null) : recentDraft(account);
  const missing = id && !active ? id : null;
  const paper = recent && composeUrl(recent.id, recent.draft.scope ?? 'public');
  const review = path.includes('/submissions') || path.includes('/four/') || params.get('view') === 'review';
  const returnTo = !id && ['/admin/r2', '/admin/r2/rooms', '/admin/r2/questions'].includes(path)
    ? path + search
    : recent && !recent.draft.fixed && !recent.draft.pendingCreation
      ? composeUrl(recent.id, 'mine') : bankUrl('mine', missing);
  const composing = !!active && path.endsWith('/rooms');
  const links = [
    ['首页', '/admin/r2', path === '/admin/r2' && !id],
    ['出题', authoringUrl(returnTo) ?? '/admin/r2/authoring', path.includes('/authoring')],
    ['题库', bankUrl('public', recent?.id ?? missing), path.includes('/questions')],
    ['考试房间', roomsPath, (review || path.includes('/rooms')) && !active],
  ] as const;
  return <nav aria-label="考官导航" className="desk-nav">
    {links.map(([label, url, current]) => <a key={label} aria-current={current ? 'page' : undefined} href={url}>{label}</a>)}
    {paper && <a href={paper} aria-current={composing ? 'page' : undefined}>
      {recent.draft.fixed ? '房间草稿' : '组卷草稿 · ' + recent.draft.selection.items.length}</a>}
  </nav>;
}
