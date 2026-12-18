import { useState } from 'react';
import { WorkspaceIcon } from '../../shared/components/WorkspaceIcon';
import QuestionList from './QuestionList';
import { authoringUrl, bankUrl, composeUrl, loadDraft, recentDraft, roomsPath, saveDraft, type Question } from './paperDraft';

export default function QuestionBank({ account, search, onNavigate, onExpired }: {
  account: string; search: string; onNavigate: (url: string) => void; onExpired: () => void;
}) {
  const params = new URLSearchParams(search);
  const scope = params.get('scope') === 'mine' ? 'mine' : 'public';
  const draftId = params.get('draft') ?? recentDraft(account)?.id ?? null;
  const draft = loadDraft(account, draftId);
  const [error, setError] = useState('');
  const authoring = authoringUrl(bankUrl('mine', draft ? draftId : null));
  const [notice, setNotice] = useState('');
  const editable = draft && !draft.fixed && !draft.pendingCreation;
  function select(question: Question) {
    if (question.import_status !== 'ready') return;
    if (!draftId) {
      const id = crypto.randomUUID();
      try {
        saveDraft(account, id, { name: '', expiry: '', fixed: false, scope, requestKey: crypto.randomUUID(),
          selection: { items: [question], sameRepository: null } });
        onNavigate(composeUrl(id, scope));
      } catch (e) { setError((e as Error).message); }
      return;
    }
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
      {authoring && <a className="flow-primary" href={authoring}><WorkspaceIcon name="edit" />出题</a>}
    </header>
    {draft && draftId && <div className="desk-guide">
      {notice || (editable ? '选题后返回组卷，可调整题序和入场设置。' : '请先返回草稿确认建房结果或切换为自选题目。')}
      {' '}<a href={composeUrl(draftId, scope)}>查看试卷 <WorkspaceIcon name="forward" /></a>
    </div>}
    {error && <p role="alert">{error}</p>}
    {draftId && !draft && <p role="status">当前标签页没有这份组卷草稿，请返回考试房间重新组卷。</p>}
    <section className="examiner-card">
      <QuestionList key={scope} scope={scope} account={account} draftId={draft ? draftId : null} onScope={s => onNavigate(bankUrl(s, draft ? draftId : null))}
        action={draft ? "加入当前试卷" : "用此题组卷"} selected={draft?.selection.items}
        onSelect={editable || !draftId ? select : undefined} onExpired={onExpired} />
    </section>
  </section>;
}
