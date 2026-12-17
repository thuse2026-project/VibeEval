import { useCallback, useEffect, useRef, useState } from 'react';
import { ApiError } from '../../shared/api';
import { WorkspaceIcon } from '../../shared/components/WorkspaceIcon';
import { bankUrl, composeUrl, recentDraft, roomsPath, startDraft } from './paperDraft';
import { gradeFilters, minute, request, resultUrl, reviewUrl, states, type Room, type RoomMeta, type RoomProps } from './roomModel';
import { questionKinds } from './questionLabels';
import './examiner-home.css';

export const authorPath = '/admin/r2/authoring';
const exams = ['in_progress', 'invited', 'completed', 'needs_review'] as const;
const captions = { ...states, ...gradeFilters };
const taskLabels: Record<string, string> = {
  waiting_upload: '待上传', ready: '可组卷', failed: '需修正', pending: '待绑定',
  new: '待分析', source_required: '待补源码', blocked: '需核实', approved: '已确认方案', local: '转入本地',
  drafting: '起草中', waiting: '待回答', verifying: '验证中', paused: '已暂停', draft: '草稿', review: '待确认',
};
type RecentTask = {
  title: string | null; kind: string | null; task_id: string; item_key: string | null;
  status: string; updated_at: number; online?: boolean;
};
type Overview = {
  counts: Record<string, number>; meta: RoomMeta; as_of: number;
  recent: Room[]; todos: (Room & { action: string })[];
  tasks: RecentTask[]; bank: { mine: number; ready: number }; online?: boolean;
};
const roomsUrl = (status = 'all') => roomsPath + '?status=' + status;
const shortDate = (seconds: number) => minute(seconds).slice(5).replace('-', '/');

export function ExaminerNav({ current }: { current: 'home' | 'rooms' | 'bank' | 'authoring' }) {
  return <nav className="examiner-nav" aria-label="考官导航">
    {[
      ['home', '/admin/r2', '首页'], ['rooms', roomsPath, '考试房间'],
      ['bank', bankUrl('public', null), '题库'], ['authoring', authorPath, '命题工作台'],
    ].map(([key, href, title]) => <a key={key} href={href} aria-current={current === key ? 'page' : undefined}>{title}</a>)}
  </nav>;
}

function Metric({ name, count }: { name: typeof exams[number]; count: number }) {
  const paths = {
    in_progress: 'M2 12h5l3-9 4 18 3-9h5',
    invited: 'M13 4h7v16h-7M3 12h12m-5-5 5 5-5 5',
    completed: 'M21 12a9 9 0 1 1-9-9c1.5 0 3 .4 4 1M8 12l3 3 10-10',
    needs_review: 'M12 21H5a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h12a1 1 0 0 1 1 1v4M8 7h6m-6 4h3m8.5 4.5a3.5 3.5 0 1 1-7 0 3.5 3.5 0 1 1 7 0ZM19 18l3 3',
  };
  return <a data-state={name} className="home-metric" href={roomsUrl(name)}>
    <span className="metric-icon"><svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={paths[name]} /></svg></span>
    <span>{captions[name]}<strong>{count.toLocaleString('zh-CN')}</strong></span>
    <WorkspaceIcon name="forward" />
  </a>;
}

function AuthorArt() {
  return <svg className="author-art" width="116" height="100" viewBox="0 0 116 100" aria-hidden="true" fill="none" strokeWidth="1.4" strokeLinejoin="round" strokeLinecap="round">
    <g transform="rotate(12 65 50)">
      <rect x="39" y="22" width="52" height="67" rx="6" fill="currentColor" opacity=".16" />
      <rect x="39" y="22" width="52" height="67" rx="6" stroke="currentColor" opacity=".42" />
    </g>
    <g transform="rotate(-9 48 50)">
      <rect x="22" y="16" width="52" height="68" rx="6" fill="var(--surface)" stroke="currentColor" />
      <path d="M32 29h16M32 57h32M32 64h25M32 71h12" stroke="currentColor" opacity=".6" strokeWidth="2.6" />
      <path d="m39 37-6 5 6 5m15-10 6 5-6 5m-5-12-5 14" stroke="currentColor" strokeWidth="2" />
    </g>
    <path d="m83 7 3.5 12L98 23l-11.5 4L83 39l-4-12-11-4 11-4z" fill="currentColor" stroke="var(--surface)" />
    <path d="M103 43v10m-5-5h10M11 70v8m-4-4h8" stroke="currentColor" />
  </svg>;
}

function Recent({ rooms }: { rooms: Room[] }) {
  return <section className="home-block home-recent">
    <header><h2>近期考试</h2><a href={roomsUrl()}>全部房间 <WorkspaceIcon name="forward" /></a></header>
    {!rooms.length ? <div className="home-blank"><WorkspaceIcon name="clipboard" /><strong>还没有考试房间</strong>创建房间后，可以在这里跟进考生进度。</div> :
    <ul>{rooms.map(room => <li key={room.id}>
      <a href={room.exam_status === 'completed' ? resultUrl(room.id) : roomsUrl(room.exam_status)}>
        <span className="home-name">{room.candidate_name}<small>#{room.id.slice(-6)}</small></span>
        <span className="home-sub">{room.exam_title} · {room.stage_count} 题</span>
        <span className="home-state" data-state={room.exam_status}>{states[room.exam_status]}</span>
        {room.created_at && <time title={'创建于 ' + minute(room.created_at)}>{shortDate(room.created_at)}</time>}
        <WorkspaceIcon name="forward" />
      </a>
    </li>)}</ul>}
  </section>;
}

function Queue({ data }: { data: Overview }) {
  const [action, setAction] = useState('');
  const items = action ? data.todos.filter(item => item.action === action) : data.todos.slice(0, 5);
  const available = data.counts.needs_review + data.counts.awaiting_grade + data.counts.awaiting_publish;
  return <section className="home-block home-queue">
    <header><h2>阅卷待办 {available > 0 && <span>{available}</span>}</h2>
      {available > 0 && <div className="home-queue-tabs" role="group" aria-label="待办筛选">
        {['needs_review', 'awaiting_grade', 'awaiting_publish'].map(key =>
          <button key={key} aria-pressed={key === action} disabled={!data.counts[key] && key !== action}
            onClick={() => setAction(key === action ? '' : key)}>{captions[key]} {data.counts[key]}</button>)}
      </div>}
    </header>
    {!available ? <div className="home-blank"><WorkspaceIcon name="check" /><strong>当前没有阅卷待办</strong>考生交卷后，待复核、待评定和待发布的答卷会出现在这里。</div> :
      <><ul>{items.map(item => {
        const grading = item.grading!;
        const actionLabel = { needs_review: '去复核', awaiting_grade: '去评定', awaiting_publish: '核对成绩' }[item.action];
        return <li key={item.id}>
          <a href={grading.review_submission_id ? reviewUrl(grading.review_submission_id, item.id) : resultUrl(item.id)}>
            <span className="home-state" data-state={item.action}>{captions[item.action]}</span>
            <span className="home-name">{item.candidate_name}<small>#{item.id.slice(-6)}</small></span>
            <span className="home-sub">{item.exam_title} · 已评 {grading.graded}/{grading.total}</span>
            <span>{grading.review_submission_id ? actionLabel : '查看结果'} <WorkspaceIcon name="forward" /></span>
          </a>
        </li>;
      })}</ul>
      {action && items.length < data.counts[action] && <a className="home-more" href={roomsUrl(action)}>查看全部{captions[action]}答卷 <WorkspaceIcon name="forward" /></a>}
      </>}
  </section>;
}

function RecentTasks({ tasks }: { tasks: RecentTask[] }) {
  return <section className="home-block home-tasks">
    <header><h2>命题任务</h2><a href={authorPath}>全部任务 <WorkspaceIcon name="forward" /></a></header>
    {tasks.length ? <ul>{tasks.map(t => <li key={t.task_id + ':' + t.item_key}>
      <a href={authorPath + '/' + t.task_id + (t.online ? '/studio?item=' + encodeURIComponent(t.item_key ?? '') : '')}>
        <span className="home-name">{t.title || '出题任务 #' + t.task_id.slice(-6)}
          <small>{t.kind ? questionKinds[t.kind] : t.online ? '在线命题' : '本地命题'} · {shortDate(t.updated_at)}</small></span>
        <span className="home-state" data-state={t.status}>{taskLabels[t.status] ?? '待处理'}</span>
      </a>
    </li>)}</ul> : <div className="home-blank">尚未开始命题。选择上方任一方式，创建第一道题。</div>}
  </section>;
}

export default function ExaminerHome({ account, name, onNavigate, onExpired }: RoomProps & { name: string }) {
  const [data, setData] = useState<Overview | null>(null);
  const [error, setError] = useState('');
  const [actionError, setActionError] = useState('');
  const [refreshing, setRefreshing] = useState(true);
  const [busy, setBusy] = useState('');
  const [saved] = useState(() => recentDraft(account));
  const epoch = useRef({ sequence: 0 });
  const keys = useRef(new Map<string, string>());
  const refresh = useCallback(async () => {
    const id = ++epoch.current.sequence;
    setRefreshing(true);
    try {
      const value = await request<Overview>('home');
      if (id !== epoch.current.sequence) return;
      setData(value);
      setError('');
    } catch (e) {
      if (id !== epoch.current.sequence) return;
      if (e instanceof ApiError && e.status === 401) onExpired();
      else setError((e as Error).message);
    } finally { if (id === epoch.current.sequence) setRefreshing(false); }
  }, [onExpired]);
  useEffect(() => {
    const gate = epoch.current;
    const sequence = gate.sequence;
    queueMicrotask(() => { if (sequence === gate.sequence) void refresh(); });
    let focusTimer: number | undefined;
    const check = () => {
      clearTimeout(focusTimer);
      if (!document.hidden) focusTimer = window.setTimeout(() => void refresh(), 100);
    };
    const timer = window.setInterval(check, 30000);
    window.addEventListener('focus', check);
    document.addEventListener('visibilitychange', check);
    return () => {
      gate.sequence++;
      clearTimeout(focusTimer);
      clearInterval(timer);
      window.removeEventListener('focus', check);
      document.removeEventListener('visibilitychange', check);
    };
  }, [refresh]);
  const meta = data?.meta;
  const create = (custom: boolean) => {
    try { onNavigate(startDraft(account, custom, meta?.current_template?.version)); }
    catch (e) { setActionError((e as Error).message); }
  };
  async function author(online: boolean) {
    const mode = online ? 'online' : 'local';
    const origin = location.href;
    setBusy(mode);
    setActionError('');
    try {
      const key = keys.current.get(mode) ?? crypto.randomUUID();
      keys.current.set(mode, key);
      const value = await request<{ id: string }>('authoring', { request_key: key });
      if (origin === location.href) onNavigate(authorPath + '/' + value.id + (online ? '/studio' : ''));
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) onExpired();
      else setActionError((e as Error).message);
    } finally { setBusy(''); }
  }
  const hour = new Date().getHours();
  return <div className="examiner-home">
    <header className="home-heading">
      <div><h1>{hour < 6 ? '你好' : hour < 12 ? '上午好' : hour < 14 ? '中午好' : hour < 18 ? '下午好' : '晚上好'}，{name}</h1>
        <div className="home-scope">我创建的全部考试 · 按人次统计
          {data && <time>{error ? '上次成功' : '更新于'} {new Date(data.as_of * 1000).toLocaleTimeString('zh-CN', { hour12: false })}</time>}
          <button aria-label="刷新首页" title="刷新首页" disabled={refreshing} onClick={() => void refresh()}><WorkspaceIcon name="refresh" /></button>
        </div></div>
      <div className="home-actions">
        <a href={roomsUrl()}>全部考试房间</a>
        <button type="button" className="flow-primary" disabled={!meta?.can_create_paper && !meta?.current_template?.can_create}
          onClick={() => create(!meta?.current_template?.can_create)}><WorkspaceIcon name="add" />创建房间</button>
      </div>
    </header>
    {error && <div className="home-error" role="alert">{error} <button onClick={() => void refresh()}>重新读取</button></div>}
    {actionError && <div className="home-error" role="alert">{actionError}</div>}
    {!data && !error && <div className="home-blank" role="status">正在读取考试与命题进度…</div>}
    {data && <>
      <section className="home-metrics" aria-label="考试概览">{exams.map(key => <Metric name={key} count={data.counts[key]} key={key} />)}</section>
      {saved && <a className="home-resume" href={composeUrl(saved.id, saved.draft.scope ?? 'public')}>
        <WorkspaceIcon name="edit" /><span>本标签页有未完成的{saved.draft.fixed ? '房间' : '组卷'}草稿{saved.draft.name && ' · ' + saved.draft.name}
          {!saved.draft.fixed && ' · 已选 ' + saved.draft.selection.items.length + ' 题'}</span>继续编辑 <WorkspaceIcon name="forward" /></a>}
      <div className="home-columns">
        <div><Queue data={data} /><Recent rooms={data.recent} /></div>
        <aside>
          <section className="home-block home-tools">
            <header><h2>命题与组卷</h2></header>
            <button className="home-agent" disabled={!!busy || !data.online} onClick={() => void author(true)}>
              <strong><WorkspaceIcon name="agent" />{busy === 'online' ? '正在创建…' : '在线命题'}</strong>
              <span>{data.online ? '和 Agent 一起读源码、出题' : '当前环境尚未启用'}</span>
              <AuthorArt />
            </button>
            <button className="home-tool" disabled={!!busy} onClick={() => void author(false)}>
              <WorkspaceIcon name="download" />{busy === 'local' ? '正在创建…' : '本地 Skill 命题'}<small>上传 ZIP</small><WorkspaceIcon name="forward" /></button>
            <a className="home-tool" href={bankUrl('mine', null)}><WorkspaceIcon name="book" />我的题库<small>{data.bank.ready} / {data.bank.mine} 可组卷</small><WorkspaceIcon name="forward" /></a>
            <button className="home-tool" disabled={!meta?.can_create_paper} onClick={() => create(true)}>
              <WorkspaceIcon name="clipboard" />自选组卷<small>从题库选题</small><WorkspaceIcon name="forward" /></button>
          </section>
          <RecentTasks tasks={data.tasks} />
        </aside>
      </div>
    </>}
  </div>;
}
