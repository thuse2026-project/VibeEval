import QuestionList from './QuestionList';
import type { ReactNode } from 'react';
import type { PaperSelection, Scope } from './paperDraft';

export function canCreatePaper({ items, sameRepository }: PaperSelection) {
  return sameRepository !== null && items.length > 0 && items.length <= 16
    && (!sameRepository || items.every(q => q.repository_id === items[0].repository_id));
}

export default function PaperPicker({ value, onChange, onExpired, scope, onScope, children }: {
  value: PaperSelection; onChange: (value: PaperSelection) => void; onExpired: () => void; scope: Scope; onScope: (scope: Scope) => void;
  children: ReactNode;
}) {

  function move(index: number, step: number) {
    const copy = [...value.items];
    [copy[index], copy[index + step]] = [copy[index + step], copy[index]];
    onChange({ ...value, items: copy });
  }
  return <div className="paper-picker">
    <div className="paper-catalogue">
    <QuestionList scope={scope} onScope={onScope} readyOnly action="添加" disabled={value.items.length >= 16}
      onSelect={q => onChange({ ...value, items: [...value.items, q] })} onExpired={onExpired} />
    </div><section className="paper-order"><h3>本场试卷 <small>已选 {value.items.length} / 16 题</small></h3>
    <label className="paper-repository">仓库范围<select required value={value.sameRepository === null ? '' : String(value.sameRepository)}
      onChange={e => onChange({ ...value, sameRepository: e.target.value === '' ? null : e.target.value === 'true' })}>
      <option value="">请选择</option><option value="true">仅允许同一仓库</option><option value="false">允许跨仓库</option>
    </select></label>
    {!value.items.length && <p className="order-empty">添加题目后，可在这里调整题序。</p>}
    <ol aria-label="本场题序">{value.items.map((q, index) => <li key={index}>
      <span className="paper-sequence">{index + 1}</span><div className="chosen-question"><strong>{q.title}</strong>
        <small>{q.repository_name || q.repository_id} · {q.source_commit.slice(0, 8)}</small>
        <details className="question-version"><summary>题目版本</summary><code>{q.question_version_id}</code></details>
      </div><div className="order-actions">
        <button type="button" disabled={!index} aria-label={`上移 ${q.title}`} onClick={() => move(index, -1)}>上移</button>
        <button type="button" disabled={index === value.items.length - 1} aria-label={`下移 ${q.title}`} onClick={() => move(index, 1)}>下移</button>
        <button type="button" aria-label={`移除 ${q.title}`} onClick={() => onChange({ ...value, items: value.items.filter((_, i) => i !== index) })}>移除</button>
      </div></li>)}</ol>
    {value.sameRepository && value.items.some(q => q.repository_id !== value.items[0].repository_id)
      && <p role="alert">已选题目来自不同仓库。请调整选题，或选择允许跨仓库。</p>}
    {children}
    </section>
  </div>;
}
