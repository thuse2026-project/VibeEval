import { useCallback, useEffect, useState } from 'react';
import { api, ApiError } from '../../shared/api';
import type { Question, Scope } from './paperDraft';

import { questionKinds as kinds, questionStatuses as statuses } from './questionLabels';

export default function QuestionList({ scope, action, disabled, onSelect, onExpired }: {
  scope: Scope; action: string; disabled?: boolean;
  onSelect: (q: Question) => void; onExpired: () => void;
}) {
  const [revision, setRevision] = useState(0);
  const [result, setResult] = useState<{ query: string; items: Question[]; error?: string } | null>(null);
  const query = 'questions?' + new URLSearchParams({ scope });
  const refresh = useCallback(() => { setResult(null); setRevision(n => n + 1); }, []);
  useEffect(() => {
    function onReturn(event: PageTransitionEvent) { if (event.persisted) refresh(); }
    window.addEventListener('pageshow', onReturn);
    return () => window.removeEventListener('pageshow', onReturn);
  }, [refresh]);
  useEffect(() => {
    let active = true;
    void api<{ items: Question[] }>(query, undefined, '/api/v1/admin/r2', undefined, 'no-store')
      .then(({ items }) => { if (active) setResult({ query, items }); })
      .catch(error => {
        if (!active) return;
        if (error instanceof ApiError && error.status === 401) onExpired();
        else setResult({ query, items: [], error: '题库读取失败，请重试。' });
      });
    return () => { active = false; };
  }, [query, revision, onExpired]);
  const current = result?.query === query ? result : null;
  return <>
    <div className="bank-controls">
      <button type="button" disabled={!current} onClick={refresh}>{current?.error ? '重试' : '刷新题库'}</button>
    </div>
    {!current ? <p role="status">正在读取题目…</p> : current.error
      ? <p role="alert">{current.error}</p>
      : !current.items.length ? <p>当前题库还没有题目。</p>
      : <ul className="bank-items" aria-label="题目列表">{current.items.map(q => <li key={q.question_version_id}>
        <div><strong>{q.title}</strong><small>{kinds[q.kind] ?? q.kind} · {q.repository_name || q.repository_id} · {q.source_commit.slice(0, 8)}</small>
          <small>题目版本 {q.question_version_id} · {statuses[q.import_status] ?? '尚未就绪'}</small></div>
        <button type="button" disabled={disabled || q.import_status !== 'ready'} aria-label={action + ' ' + q.title}
          onClick={() => onSelect(q)}>{action}</button>
      </li>)}</ul>}
  </>;
}
