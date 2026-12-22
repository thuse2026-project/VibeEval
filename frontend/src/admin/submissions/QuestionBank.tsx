import { useEffect, useState } from 'react';
import { ApiError } from '../../shared/api';
import { WorkspaceIcon } from '../../shared/components/WorkspaceIcon';
import QuestionList from './QuestionList';
import { authoringUrl, bankUrl, composeUrl, loadDraft, roomsPath, saveDraft, startDraft, type Question } from './paperDraft';
import { request, type Listing, type RoomMeta } from './roomModel';

export default function QuestionBank({ account, search, onNavigate, onExpired }: {
  account: string; search: string; onNavigate: (url: string) => void; onExpired: () => void;
}) {
  const params = new URLSearchParams(search);
  const scope = params.get('scope') === 'mine' ? 'mine' : 'public';
  const draftId = params.get('draft');
  const draft = loadDraft(account, draftId);
  const [error, setError] = useState('');
  const authoring = authoringUrl(bankUrl('mine', draft ? draftId : null));
  const [notice, setNotice] = useState('');
  const editable = draft && !draft.fixed && !draft.pendingCreation;
  const canStart = !params.has('draft') && scope === 'mine';
  const focused = canStart ? params.get('locate') : null;
  const [meta, setMeta] = useState<RoomMeta | null>(null);
  useEffect(() => {
    if (!canStart) return;
    let active = true;
    void request<Listing>('rooms?limit=1').then(result => {
      if (active) setMeta(result.meta);
    }).catch(e => {
      if (active && e instanceof ApiError && e.status === 401) onExpired();
    });
    return () => { active = false; };
  }, [canStart, onExpired]);
  function compose(question: Question) {
    if (!canStart || !meta?.can_create_paper || question.import_status !== 'ready'
      || (focused && focused !== question.question_version_id)) return;
    try { onNavigate(startDraft(account, true, meta.current_template?.version, { question, scope })); }
    catch (e) { setError((e as Error).message); }
  }
  function select(question: Question) {
    if (!draftId || question.import_status !== 'ready') return;
    const current = loadDraft(account, draftId);
    if (!current || current.fixed || current.pendingCreation || current.selection.items.length >= 16) return;
    const items = [...current.selection.items, question];
    try {
      saveDraft(account, draftId, { ...current, scope, requestKey: crypto.randomUUID(),
        selection: { ...current.selection, items } });
      setError('');
      setNotice(`已加入「${question.title}」，本场已选 ${items.length} 题。`);
    } catch (e) { setError((e as Error).message); }
  }
  return <section className="examiner-rooms bank-page">
    <a className="back-trail" href={draft && draftId ? composeUrl(draftId, scope) : roomsPath}>← {draft ? '返回当前组卷' : '考试房间'}</a>
    <header className="examiner-heading"><div className="compose-title"><h1>题库</h1>
      {draft && <span role="status" aria-label={notice || undefined} className="flow-note">本场已选 {draft.selection.items.length} / 16 题</span>}</div>
      {(scope === 'mine' || editable) && authoring && <a className="flow-primary" href={authoring}><WorkspaceIcon name="edit" />出题</a>}
    </header>
    {error && <p role="alert">{error}</p>}
    {draftId && !draft && <p role="status">当前标签页没有这份组卷草稿，请返回考试房间重新组卷。</p>}
    <section className="examiner-card">
      <QuestionList key={scope} scope={scope} account={account} draftId={draft ? draftId : null} onScope={s => onNavigate(bankUrl(s, draft ? draftId : null))}
        action={canStart ? '用这道题组卷' : '加入当前试卷'} selected={draft?.selection.items}
        onSelect={editable ? select : canStart && meta?.can_create_paper ? compose : undefined} onExpired={onExpired} />
    </section>
  </section>;
}
