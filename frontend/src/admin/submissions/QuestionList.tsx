import { useCallback, useEffect, useState } from 'react';
import { WorkspaceIcon } from '../../shared/components/WorkspaceIcon';
import { api, ApiError } from '../../shared/api';
import type { Question, Scope } from './paperDraft';

const kinds: Record<string, string> = {
  feature_extension: '业务拓展', bug_fix: '缺陷修复',
  repository_understanding: '仓库理解', code_review: '代码审阅',
};
const statuses: Record<string, string> = { ready: '已就绪', validating: '准备中', failed: '准备失败' };

export default function QuestionList({ scope, onScope, readyOnly = false, action, disabled, onSelect, onExpired }: {
  scope: Scope; onScope: (scope: Scope) => void; readyOnly?: boolean; action: string; disabled?: boolean;
  onSelect: (q: Question) => void; onExpired: () => void;
}) {
  const [revision, setRevision] = useState(0);
  const [result, setResult] = useState<{ query: string; items: Question[]; error?: string } | null>(null);
  const query = 'questions?' + new URLSearchParams(readyOnly ? { scope, import_status: 'ready' } : { scope });
  const refresh = useCallback(() => { setResult(null); setRevision(n => n + 1); }, []);
  useEffect(() => {
    function onReturn(event: PageTransitionEvent) { if (event.persisted) refresh(); }
    window.addEventListener('pageshow', onReturn);
    return () => window.removeEventListener('pageshow', onReturn);
  }, [refresh]);
  useEffect(() => {
    let active = true;
    void api<{ items: Question[] }>(query, undefined, '/api/v1/admin/r2', undefined, 'no-store')
      .then(({ items }) => { if (active) setResult({ query, items: readyOnly ? items.filter(q => q.import_status === 'ready') : items }); })
      .catch(error => {
        if (!active) return;
        if (error instanceof ApiError && error.status === 401) onExpired();
        else setResult({ query, items: [], error: '题库读取失败，请重试。' });
      });
    return () => { active = false; };
  }, [query, readyOnly, revision, onExpired]);
  const [search, setSearch] = useState('');
  const current = result?.query === query ? result : null;
  const term = search.trim().toLowerCase();
  const matches = current?.items.filter(q => [q.title, q.repository_name, q.repository_id, q.question_version_id].some(field => field?.toLowerCase().includes(term)));
  return <>
    <div className="library-heading"><div className="ink-tabs" role="group" aria-label="题库范围">
      {(['public','mine'] as const).map(value => <button key={value} type="button" aria-pressed={scope === value}
        onClick={() => { setSearch(''); onScope(value); }}>{value === 'public' ? '公共题库' : '我的题库'}</button>)}
    </div><button type="button" className="tool-action" disabled={!current} onClick={refresh} aria-label="刷新题库" title="刷新题库"><WorkspaceIcon name="refresh" /></button></div>
    <label className="library-search"><WorkspaceIcon name="search" /><input type="search" aria-label="搜索题目" placeholder="搜索题名、仓库或版本" value={search} onChange={event => setSearch(event.target.value)} /></label>
    {!current ? <p role="status">正在读取题目…</p> : current.error
      ? <p role="alert">{current.error}</p>
      : !current.items.length ? <div className="bank-empty"><WorkspaceIcon name="book" /><p>{readyOnly ? '当前题库没有就绪的题目。' : '当前题库还没有题目。'}</p>
        {scope === 'public' && <button type="button" className="text-action" onClick={() => { setSearch(''); onScope('mine'); }}>查看我的题库 <span aria-hidden="true">→</span></button>}</div>
      : !matches?.length ? <p>没有匹配的题目。</p>
      : <ul className="bank-items" aria-label={readyOnly ? '可选题目' : '题目列表'}>{matches.map(q => <li key={q.question_version_id}>
        <div><strong>{q.title}</strong><small>{kinds[q.kind] ?? q.kind} · {q.repository_name || q.repository_id} · {q.source_commit.slice(0, 8)}</small>
          {!readyOnly && <small className="bank-status" data-status={q.import_status}>{statuses[q.import_status] ?? '尚未就绪'}</small>}
          <details className="question-version"><summary>题目版本</summary><code>{q.question_version_id}</code></details></div>
        <button type="button" className="text-action" disabled={disabled || q.import_status !== 'ready'} aria-label={action + ' ' + q.title}
          onClick={() => onSelect(q)}>{action}<WorkspaceIcon name={readyOnly ? 'add' : 'forward'} /></button>
      </li>)}</ul>}
  </>;
}
