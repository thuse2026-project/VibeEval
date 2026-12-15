import { useEffect, useRef, type ReactNode } from 'react';
import { WorkspaceIcon } from '../../shared/components/WorkspaceIcon';
import QuestionList, { VersionInfo } from './QuestionList';
import { questionKinds as kinds, versionHints } from './questionLabels';
import type { PaperSelection, Scope } from './paperDraft';

export function canCreatePaper({ items, sameRepository }: PaperSelection) {
  return sameRepository !== null && items.length > 0 && items.length <= 16
    && (!sameRepository || items.every(q => q.repository_id === items[0].repository_id));
}

export default function PaperPicker({ account, draftId, value, onChange, onExpired, scope, onScope, children }: {
  account: string; draftId: string;
  value: PaperSelection; onChange: (value: PaperSelection) => void; onExpired: () => void; scope: Scope; onScope: (scope: Scope) => void;
  children: ReactNode;
}) {
  const { items, sameRepository } = value;
  const hintFor = versionHints(items);
  const order = useRef<HTMLOListElement>(null);
  const previousSize = useRef(items.length);
  useEffect(() => {
    const list = order.current;
    if (list && items.length > previousSize.current && list.scrollHeight > list.clientHeight) {
      list.scrollTop = list.scrollHeight;
    }
    previousSize.current = items.length;
  }, [items.length]);
  const mixed = sameRepository && items.some(item => item.repository_id !== items[0].repository_id);

  function move(index: number, step: number) {
    const copy = [...items];
    const target = index + step;
    [copy[index], copy[target]] = [copy[target], copy[index]];
    onChange({ ...value, items: copy });
    requestAnimationFrame(() => {
      const row = order.current?.children[target];
      row?.querySelector<HTMLButtonElement>('.order-actions button[data-move="' + step + '"]:enabled')?.focus();
      if (!row?.contains(document.activeElement)) row?.querySelector<HTMLElement>('summary')?.focus();
    });
  }

  return <div className="paper-picker">
    <nav className="picker-jump" aria-label="组卷导航">
      <a href="#catalogue">选择题目</a>
      <a href="#paper-order">本场试卷 · {items.length}</a>
      <a href="#admission">入场设置</a>
    </nav>
    <div className="paper-catalogue" id="catalogue">
      <QuestionList key={scope} scope={scope} account={account} draftId={draftId} onScope={onScope} readyOnly action="添加" selected={items}
        onSelect={q => onChange({ ...value, items: [...items, q] })} onExpired={onExpired} />
    </div>
    <section className="paper-order" id="paper-order">
      <header><h2>本场试卷</h2><span aria-live="polite">已选 {items.length} / 16 题</span></header>
      <label className="paper-repository">仓库范围<select required value={sameRepository === null ? '' : String(sameRepository)}
        onChange={e => onChange({ ...value, sameRepository: e.target.value === '' ? null : e.target.value === 'true' })}>
        <option value="">请选择</option><option value="true">仅允许同一仓库</option><option value="false">允许跨仓库</option>
      </select></label>
      {!items.length && <p className="order-empty">添加题目后，可在这里调整题序。</p>}
      <ol aria-label="本场题序" ref={order}>{items.map((q, index) => {
        const hint = hintFor(q);
        const name = hint ? q.title + ' · ' + hint : q.title;
        return <li key={index + ':' + q.question_version_id}
          data-conflict={!!mixed && q.repository_id !== items[0].repository_id}>
          <span className="paper-sequence">{String(index + 1).padStart(2, '0')}</span>
          <details className="chosen-question" onToggle={e => {
            if (e.currentTarget.open) e.currentTarget.scrollIntoView({ block: 'nearest' });
          }}>
            <summary><strong>{q.title}</strong><small>
              <span className="chosen-meta">
                <span>{kinds[q.kind] ?? q.kind} · {q.repository_name || q.repository_id}</span>
                {hint && <span>{hint}</span>}
              </span>
              <WorkspaceIcon name="collapse" />
            </small></summary>
            <VersionInfo question={q} />
          </details>
          <div className="order-actions">
            <button type="button" className="tool-action" data-move="-1" hidden={!index} disabled={!index} title="上移" aria-label={'上移 ' + name} onClick={() => move(index, -1)}><WorkspaceIcon name="collapse" /></button>
            <button type="button" className="tool-action" data-move="1" hidden={index === items.length - 1} disabled={index === items.length - 1} title="下移" aria-label={'下移 ' + name} onClick={() => move(index, 1)}><WorkspaceIcon name="collapse" /></button>
            <button type="button" className="tool-action" title="移除" aria-label={'移除 ' + name}
              onClick={() => onChange({ ...value, items: items.filter((_, i) => i !== index) })}><WorkspaceIcon name="close" /></button>
          </div></li>;
      })}</ol>
      {mixed && <p role="alert">已选题目来自不同仓库。请调整选题，或选择允许跨仓库。</p>}
      {children}
    </section>
  </div>;
}
