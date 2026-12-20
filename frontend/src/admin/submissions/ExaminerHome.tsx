import { useEffect, useReducer } from 'react';
import DeskArt from './DeskArt';
import { WorkspaceIcon } from '../../shared/components/WorkspaceIcon';
import { authoringUrl, bankUrl, composeUrl, loadDraft, recentDraft, roomsPath } from './paperDraft';
import './examiner-home.css';

export function ExaminerHome({ account }: { account: string }) {
  const recent = recentDraft(account);
  return <section className="desk-home">
    <h1>考官工作台</h1>
    <div className="desk-doors">
      <a href="/admin/r2/authoring">
        <DeskArt /><small aria-hidden="true">QUESTION STUDIO</small><strong>出题</strong>
        <span>创建任务，校验入库</span>
        <b>进入命题工作台 <WorkspaceIcon name="forward" /></b>
      </a>
      <a href={roomsPath}>
        <DeskArt room /><small aria-hidden="true">EXAM ROOMS</small><strong>考试房间</strong>
        <span>组卷开考，评阅答卷</span>
        <b>管理房间与阅卷 <WorkspaceIcon name="forward" /></b>
      </a>
    </div>
    <a className="desk-bank" href={bankUrl('public', null)}><WorkspaceIcon name="book" />题库
      <span>浏览公共题和我的题目</span><WorkspaceIcon name="forward" /></a>
    {recent && <a className="desk-resume" href={composeUrl(recent.id, recent.draft.scope ?? 'public')}>
      继续编辑{recent.draft.fixed ? '固定卷房间' : '试卷 · 已选 ' + recent.draft.selection.items.length + ' 题'}
      <WorkspaceIcon name="forward" /></a>}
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
  const review = path.includes('/submissions') || params.get('view') === 'review';
  const returnTo = recent && !recent.draft.fixed && !recent.draft.pendingCreation
    ? composeUrl(recent.id, 'mine') : bankUrl('mine', missing);
  const composing = !!active && path.endsWith('/rooms');
  const links = [
    ['首页', '/admin/r2', false],
    ['出题', authoringUrl(returnTo) ?? '/admin/r2/authoring', path.includes('/authoring')],
    ['题库', bankUrl('public', recent?.id ?? missing), path.includes('/questions')],
    ['考试房间', roomsPath, !review && path.includes('/rooms') && !active],
    ['阅卷', roomsPath + '?view=review', review],
  ] as const;
  return <nav aria-label="考官导航" className="desk-nav">
    {links.map(([label, url, current]) => <a key={label} aria-current={current ? 'page' : undefined} href={url}>{label}</a>)}
    {paper && <a href={paper} aria-current={composing ? 'page' : undefined}>
      {recent.draft.fixed ? '房间草稿' : '组卷草稿 · ' + recent.draft.selection.items.length}</a>}
  </nav>;
}
