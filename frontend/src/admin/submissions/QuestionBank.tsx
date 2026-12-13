import { useState } from 'react';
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
  const [notice, setNotice] = useState('');
  const authoring = authoringUrl(bankUrl('mine', draft ? draftId : null));
  function select(question: Question) {
    const id = draft && draftId ? draftId : crypto.randomUUID();
    const previous = loadDraft(account, id) ?? { name: '', expiry: '', selection: { items: [], sameRepository: null } };
    if (previous.selection.items.length >= 16) return;
    try {
      saveDraft(account, id, { ...previous, requestKey: crypto.randomUUID(),
        customPaper: true, selection: { ...previous.selection, items: [...previous.selection.items, question] } });
      setError('');
      if (draft && draftId) setNotice(`已加入「${question.title}」，本场已选 ${previous.selection.items.length + 1} 题。`);
      else onNavigate(composeUrl(id, scope));
    } catch (e) { setError((e as Error).message); }
  }
  return <section className="examiner-rooms bank-page">
    <a href={draft && draftId ? composeUrl(draftId, scope) : roomsPath}>← {draft ? '返回当前组卷' : '考试房间'}</a>
    <header className="examiner-heading"><h1>题库</h1></header>
    <nav className="examiner-tabs bank-tabs" aria-label="题库范围">
      <a href={bankUrl('public', draft ? draftId : null)} aria-current={scope === 'public' ? 'page' : undefined}>公共题库</a>
      <a href={bankUrl('mine', draft ? draftId : null)} aria-current={scope === 'mine' ? 'page' : undefined}>我的题库</a>
    </nav>
    <div className="examiner-heading bank-scope-heading">
      <h2>{scope === 'mine' ? '我的题库' : '公共题库'}</h2>
      {(scope === 'mine' || draft) && authoring && <a className="flow-primary" href={authoring}>新建题目</a>}
    </div>
    {notice && <p role="status">{notice}</p>}
    {error && <p role="alert">{error}</p>}
    {draftId && !draft && <p role="status">当前标签页没有这份组卷草稿，可以重新选题。</p>}
    {draft && <p>本场已选 {draft.selection.items.length} / 16 题</p>}
    <section className="examiner-card">
      <QuestionList scope={scope}
        action={draft ? '加入当前试卷' : '用这道题组卷'} disabled={(draft?.selection.items.length ?? 0) >= 16}
        onSelect={select} onExpired={onExpired} />
    </section>
  </section>;
}
