import { useEffect, useState } from 'react';
import { api, ApiError } from '../../shared/api';

type Question = {
  question_version_id: string;
  title: string;
  kind: string;
  repository_id: string;
  repository_name?: string;
  source_commit: string;
  import_status: string;
};

export type PaperSelection = { items: Question[]; sameRepository: boolean | null };

const kinds: Record<string, string> = {
  feature_extension: '业务拓展', bug_fix: '缺陷修复',
  repository_understanding: '仓库理解', code_review: '代码审阅',
};

export function canCreatePaper({ items, sameRepository }: PaperSelection) {
  return sameRepository !== null && items.length > 0 && items.length <= 16
    && (!sameRepository || items.every(q => q.repository_id === items[0].repository_id));
}

export default function PaperPicker({ value, onChange, onExpired }: {
  value: PaperSelection; onChange: (value: PaperSelection) => void; onExpired: () => void;
}) {
  const [scope, setScope] = useState('public');
  const [items, setItems] = useState<Question[]>([]);
  const [status, setStatus] = useState('');
  const [loading, setLoading] = useState(true);
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    let active = true;
    setLoading(true); setStatus(''); setItems([]);
    void api<{ items: Question[] }>(`questions?scope=${scope}&import_status=ready`, undefined, '/api/v1/admin/r2')
      .then(result => { if (active) setItems(result.items.filter(q => q.import_status === 'ready')); })
      .catch(error => {
        if (!active) return;
        if (error instanceof ApiError && error.status === 401) onExpired();
        else setStatus('题库读取失败，请重试。');
      }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [scope, retry, onExpired]);

  function move(index: number, step: number) {
    const copy = [...value.items];
    [copy[index], copy[index + step]] = [copy[index + step], copy[index]];
    onChange({ ...value, items: copy });
  }
  return <div className="paper-picker">
    <label>仓库范围<select required value={value.sameRepository === null ? '' : String(value.sameRepository)}
      onChange={e => onChange({ ...value, sameRepository: e.target.value === '' ? null : e.target.value === 'true' })}>
      <option value="">请选择</option><option value="true">仅允许同一仓库</option><option value="false">允许跨仓库</option>
    </select></label>
    <label>题库<select value={scope} onChange={e => setScope(e.target.value)}>
      <option value="public">公共题库</option><option value="mine">我的题库</option>
    </select></label>
    {loading ? <p role="status">正在读取题目…</p> : status ? <p role="alert">{status} <button type="button" onClick={() => setRetry(r => r + 1)}>重试</button></p>
      : !items.length && <p>当前题库没有就绪的题目。</p>}
    <ul aria-label="可选题目">{items.map(q => <li key={q.question_version_id}>
      <span>{q.title}<small>{kinds[q.kind] ?? q.kind} · {q.repository_name ?? q.repository_id} · {q.source_commit.slice(0, 8)}</small></span>
      <button type="button" aria-label={`添加 ${q.title}`} disabled={value.items.length >= 16}
        onClick={() => onChange({ ...value, items: [...value.items, q] })}>添加</button>
    </li>)}</ul>
    <strong>本场试卷（{value.items.length} / 16）</strong>
    <ol aria-label="本场题序">{value.items.map((q, index) => <li key={index}>
      <span>{index + 1}. {q.title}<small>{q.repository_name ?? q.repository_id} · {q.source_commit.slice(0, 8)}</small></span><div>
        <button type="button" disabled={!index} aria-label={`上移 ${q.title}`} onClick={() => move(index, -1)}>上移</button>
        <button type="button" disabled={index === value.items.length - 1} aria-label={`下移 ${q.title}`} onClick={() => move(index, 1)}>下移</button>
        <button type="button" aria-label={`移除 ${q.title}`} onClick={() => onChange({ ...value, items: value.items.filter((_, i) => i !== index) })}>移除</button>
      </div></li>)}</ol>
    {value.sameRepository && value.items.some(q => q.repository_id !== value.items[0].repository_id)
      && <p role="alert">已选题目来自不同仓库。请调整选题，或选择允许跨仓库。</p>}
  </div>;
}
