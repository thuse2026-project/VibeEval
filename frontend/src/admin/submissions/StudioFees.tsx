import { useId, useState } from 'react';
import { WorkspaceIcon } from '../../shared/components/WorkspaceIcon';
import { RateNote } from './StudioModels';
import { amountLabel, effortLabel, periods, tokenLabel, type Breakdown, type Fees, type Overview, type Summary } from './studioPricing';

const count = (value: number) => value.toLocaleString('zh-CN');
function Counters({ row }: { row: Summary }) {
  return <div className="studio-fee-tokens">
    <span>输入 <b>{tokenLabel(row.input, row.missing_input, row)}</b></span>
    <span>含缓存命中 <b>{tokenLabel(row.cached, row.missing_cache, row)}</b></span>
    <span>输出 <b>{tokenLabel(row.output, row.missing_output, row)}</b></span>
    <span>含推理 <b>{tokenLabel(row.reasoning, row.missing_reasoning, row)}</b></span>
  </div>;
}

function Pending({ row }: { row: Summary }) {
  const unknown = row.unknown;
  return <>
    {!!row.estimated && <p>其中 {row.estimated} 次缺少缓存明细，按较高的输入单价估算，已计入参考费用。</p>}
    {!!row.pending && <p>{row.pending} 次请求等待回执。预算预留上限为输入 {count(row.reserved_input)}、输出 {count(row.reserved_output)} Token，未计入参考费用。</p>}
    {!!(row.unresolved_input || row.unresolved_output) && <p>部分请求未返回完整用量。任务预算仍预留{[
      row.unresolved_input && '输入 ' + count(row.unresolved_input),
      row.unresolved_output && '输出 ' + count(row.unresolved_output),
    ].filter(Boolean).join('、')} Token，未计入参考费用。</p>}
    {!!(unknown + row.unpriced + row.gaps) && <p className="studio-fee-unknown">待核对 · {[
      unknown && unknown + ' 次用量或模型回执不完整',
      row.unpriced && row.unpriced + ' 次缺少历史单价',
      row.gaps && row.gaps + ' 项历史记录缺少调用明细',
    ].filter(Boolean).join('，')}。合计仅含可核算部分。</p>}
  </>;
}

const timestamp = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
});

function rateSuffix(row: Breakdown, details: Breakdown[]) {
  const peers = details.filter(x => x.phase === row.phase && x.model === row.model && x.effort === row.effort);
  if (peers.length < 2) return '';
  if (!row.rate) return ' · 缺少单价';
  if (peers.filter(x => x.rate?.period === row.rate?.period).length === 1) return ' · ' + periods[row.rate.period] + '价';
  return ' · 费率 ' + (peers.indexOf(row) + 1);
}

function PhaseRows({ details }: { details: Breakdown[] }) {
  return details.map(row => <details className="studio-fee-line"
    key={JSON.stringify([row.item, row.phase, row.model, row.effort, row.rate])}>
    <summary>
      <span>{row.label}{rateSuffix(row, details)}<small>{row.model}{row.effort && ' · ' + effortLabel(row.effort)}</small></span>
      <span>{row.requests ? count(row.requests) + ' 次' : '—'}</span>
      <span>{amountLabel(row)}</span>
    </summary>
    <div>
      <Counters row={row} />
      <Pending row={row} />
      {row.first_at != null && <small>{row.requests > 1 ? '首次调用' : '调用时间'} · {timestamp.format(row.first_at * 1000)}（北京时间）</small>}
      {row.rate && <RateNote rate={row.rate} />}
      {row.revisions?.length === 1
        ? <small>发起于第 {row.revisions[0].revision} 版</small>
        : row.revisions?.map(version => <details className="studio-fee-line studio-fee-version" key={version.revision}>
          <summary>
            <span>第 {version.revision} 版发起</span>
            <span>{version.requests ? count(version.requests) + ' 次' : '—'}</span>
            <span>{amountLabel(version)}</span>
          </summary>
          <div><Counters row={version} /><Pending row={version} /></div>
        </details>)}
    </div>
  </details>);
}

function ModelTotals({ row }: { row: Overview }) {
  if (!row.by_model || row.by_model.length < 2) return null;
  return <details className="studio-model-totals">
    <summary>按模型汇总</summary>
    {row.by_model.map(model => <details key={model.model} className="studio-fee-line">
      <summary>
        <span>{model.model}</span>
        <span>{model.requests ? count(model.requests) + ' 次' : '—'}</span>
        <span>{amountLabel(model)}</span>
      </summary>
      <div><Counters row={model} /><Pending row={model} /></div>
    </details>)}
  </details>;
}

type Props = {
  fees: Fees; currency?: string | null; item?: string; items: { item_key: string; title: string }[];
  refresh: () => void; stale: boolean;
};
function ItemRows({ fees, items, currency }: Pick<Props, 'fees' | 'items' | 'currency'>) {
  const titles = new Map(items.map(i => [i.item_key, i.title]));
  const keys = Array.from(new Set([...titles.keys(), ...Object.keys(fees.items)]))
    .sort((a, b) => a.localeCompare(b, 'zh-CN', { numeric: true }));
  return keys.map(k => {
    const row = fees.items[k];
    return <details key={k} className="studio-fee-line studio-fee-item">
      <summary>
        <span>{k.toUpperCase()} · {titles.get(k) || '历史题目'}</span>
        <span>{count(row?.requests ?? 0)} 次</span>
        <span>{amountLabel(row, currency)}</span>
      </summary>
      <div>{row ? <>
        <Counters row={row} /><Pending row={row} />
        <PhaseRows details={fees.details.filter(d => d.item === k)} />
      </> : <small>还没有模型用量记录。</small>}</div>
    </details>;
  });
}

export default function StudioFees({ fees, currency, item, items, refresh, stale }: Props) {
  const multiple = items.length > 1 || Object.keys(fees.items).length > 1;
  const id = useId();
  const [all, setAll] = useState(false);
  const single = !!item && !all;
  const current = item ? fees.items[item] : fees.total;
  const row = single ? current : fees.total;
  const details = single ? fees.details.filter(d => d.item === item) : fees.details;
  return <div className="studio-meter studio-cost">
    <button className="studio-text" type="button" popoverTarget={id} onClick={() => { setAll(false); refresh(); }}>
      <span>{item ? '本题' : '任务'}参考费用</span>
      <strong>{amountLabel(current, currency)}</strong>
      <small>{stale ? '更新中断 · ' : current?.pending ? '等待回执 · ' : ''}当前不收费</small>
    </button>
    <div className="studio-usage-detail studio-fees" popover="auto" id={id} role="region" aria-label="参考费用明细"
      onToggle={e => { if (e.newState === 'open') e.currentTarget.scrollTop = 0; }}>
      <div className="studio-row">
        <strong>参考费用明细 <small>当前不收费</small></strong>
        <button type="button" className="studio-text" popoverTarget={id} popoverTargetAction="hide" aria-label="关闭费用明细"><WorkspaceIcon name="close" /></button>
      </div>
      {multiple && item && <div className="studio-switch" role="group" aria-label="费用统计范围">
        <button type="button" aria-pressed={single} onClick={() => setAll(false)}>本题 {item.toUpperCase()}</button>
        <button type="button" aria-pressed={all} onClick={() => setAll(true)}>整个任务</button>
      </div>}
      {stale && <p role="status">暂时无法更新，以下为上次读取的用量。<button onClick={refresh}>重试</button></p>}
      <div className="studio-fee-top">
        <strong>{amountLabel(row, currency)}</strong>
        <span>{row?.gaps ? '已记录 ' : '共 '}{count(row?.requests ?? 0)} 次调用</span>
      </div>
      {row && <>
        <Pending row={row} />
        {!!(row.requests || row.gaps) && <Counters row={row} />}
        <ModelTotals row={row} />
      </>}
      {!details.length ? <p>还没有模型用量记录。</p> : <>
        <div className="studio-fee-heading"><b>{!single && multiple ? '按题汇总' : '环节与模型'}</b><span>调用</span><span>参考费用</span></div>
        {!single && multiple ? <ItemRows fees={fees} items={items} currency={currency} /> : <PhaseRows details={details} />}
      </>}
      <footer>
        <small>含历史版本、隔离试考及失败或暂停时已用的模型资源。不含正式考试评分，纯本地源码验证不产生模型费用。</small>
        <small>不同单价分行列出。展开查看用量和单价。缓存计入输入，推理计入输出。“—”表示缺少记录。金额汇总后四舍五入。</small>
      </footer>
    </div>
  </div>;
}
