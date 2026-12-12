import { useState } from 'react';
import { WorkspaceIcon } from '../../shared/components/WorkspaceIcon';
import QuestionList from './QuestionList';
import { authoringUrl, bankUrl, composeUrl, loadDraft, roomsPath, saveDraft, type Question } from './paperDraft';

export default function QuestionBank({ account, search, onNavigate, onExpired }: {
  account: string; search: string; onNavigate: (url: string) => void; onExpired: () => void;
}) {
  const params = new URLSearchParams(search);
  const scope = params.get('scope') === 'mine' ? 'mine' : 'public';
  const draftId = params.get('draft');
  const draft = loadDraft(account, draftId);
  const [error, setError] = useState('');
  const authoring = authoringUrl(bankUrl('mine', draft ? draftId : null));
  function select(question: Question) {
    const id = draft && draftId ? draftId : crypto.randomUUID();
    const previous = draft ?? { name: '', expiry: '', selection: { items: [], sameRepository: null } };
    try {
      saveDraft(account, id, { ...previous, fixed: false, scope, pendingCreation: false, requestKey: crypto.randomUUID(),
        selection: { ...previous.selection, items: [...previous.selection.items, question] } });
      onNavigate(composeUrl(id, scope));
    } catch (e) { setError((e as Error).message); }
  }
  return <section className="examiner-rooms bank-page">
    <a className="back-trail" href={draft && draftId ? composeUrl(draftId, scope) : roomsPath}>← {draft ? '返回当前组卷' : '考试房间'}</a>
    <header className="examiner-heading"><div className="compose-title"><h1>题库</h1>
      {draft && <span className="flow-note">本场已选 {draft.selection.items.length} / 16 题</span>}</div>
      {authoring ? <a className="flow-primary" href={authoring}><WorkspaceIcon name="edit" />出题</a>
        : <button type="button" disabled>出题（待接入）</button>}
    </header>
    {error && <p role="alert">{error}</p>}
    {draftId && !draft && <p role="status">当前标签页没有这份组卷草稿，可以重新选题。</p>}
    <section className="examiner-card">
      <QuestionList key={scope} scope={scope} account={account} draftId={draft ? draftId : null} onScope={s => onNavigate(bankUrl(s, draft ? draftId : null))}
        action={draft ? '加入当前试卷' : '用这道题组卷'} selected={draft?.selection.items}
        onSelect={select} onExpired={onExpired} />
    </section>
  </section>;
}
