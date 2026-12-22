import { useId, useRef, useState } from 'react';
import { WorkspaceIcon } from '../../shared/components/WorkspaceIcon';
import { currencyLabel, effortLabel, initialChoice, periods, selectedModel,
  type Choice, type Models, type Rate, type SavedChoice } from './studioPricing';

const hints: Record<string, string> = {
  none: '优先速度，适合讨论要求、处理清晰的任务。',
  minimal: '尽量减少思考，适合快速沟通。仍可能使用推理 Token。',
  low: '少量推理，兼顾响应速度和多步分析。',
  medium: '给复杂问题更多推理空间，可能增加耗时和输出费用。',
  high: '适合推演复杂逻辑。思考计入输出，耗时和费用可能明显增加。',
  max: '适合难解的边界情况。等待时间更长，可能产生大量推理输出。',
};

function TrialRate({ grader }: { grader: Models['grader'] }) {
  if (!grader) return <small>隔离试考沿用平台评分模型，参考单价暂不可用。</small>;
  const price = grader.rate?.platform;
  return <small>隔离试考由 {grader.name} 评分，{price && grader.rate
    ? '每百万 Token 参考单价为 ' + currencyLabel(grader.rate.currency) + price.input + '（输入）、' +
      currencyLabel(grader.rate.currency) + price.cached + '（命中）、' + currencyLabel(grader.rate.currency) + price.output + '（输出）。'
    : '参考单价暂不可用。'}</small>;
}

function Prices({ rate }: { rate: Rate | null }) {
  if (!rate) return <span className="studio-rate-missing">参考单价未知</span>;
  return (['input', 'cached', 'output'] as const).map(key => <span key={key}>
    <span className="studio-price-label">{{ input: '未命中输入', cached: '缓存命中', output: '输出' }[key]}</span>
    {currencyLabel(rate.currency)}{rate.platform[key]}</span>);
}

type Props = { models: Models; choice?: Choice; disabled: boolean; change: (value: Choice) => void };
export function ModelOptions({ models, choice, disabled, change }: Props) {
  const id = useId();
  const selected = selectedModel(models, choice);
  const period = models.options.find(m => m.rate && m.rate.period !== 'standard')?.rate?.period;
  const expensive = selected?.rate && models.options.some(m => m.rate &&
    Number(m.rate.platform.output) * 2 < Number(selected.rate?.platform.output));
  return <fieldset disabled={disabled} className="studio-model-options">
    <legend>命题模型</legend>
    <div className="studio-price-unit">参考单价{models.currency && ' · ' + models.currency + ' / 百万 Token'} · 当前不收费</div>
    <div className="studio-price-line studio-price-head" aria-hidden="true">
      <span>模型与适用场景</span><span>未命中输入</span><span>缓存命中</span><span>输出</span>
    </div>
    {models.options.map(m => <label className="studio-price-line" key={m.model} data-selected={selected?.model === m.model}>
      <span className="studio-model-name">
        <input type="radio" name={id} value={m.model} checked={selected?.model === m.model}
          onChange={() => change({ model: m.model, effort: m.default_effort })} />
        <span>{m.name}<small>{m.positioning}</small></span>
      </span>
      <Prices rate={m.rate} />
    </label>)}
    {!selected && <p role="status" className="studio-problem">{models.options.length
      ? '原模型或思考档位当前不可用，请重新选择。' : '暂无可用命题模型，仍可查看已保存的材料。'}</p>}
    {selected && choice && <>
      <div className="studio-intensity" role="group" aria-label="思考强度">
        <strong>思考强度</strong>
        {selected.efforts.map(e => <button type="button" key={e.id} aria-pressed={choice.effort === e.id}
          onClick={() => change({ model: selected.model, effort: e.id })}>{e.label}</button>)}
      </div>
      <div className="studio-effort-hint" aria-live="polite">{hints[choice.effort]}
        {expensive && ' 该模型输出单价较高。'}{!selected.rate && ' 目前只能记录用量，费用待核对。'}</div>
    </>}
    <div className="studio-profile-info">
      <small>命题和独立审核使用同一设置，审核另开会话。{period && 'DeepSeek 当前为' + periods[period] + '价，按每次请求开始时的单价计算。'}</small>
      <TrialRate grader={models.grader} />
    </div>
  </fieldset>;
}

export function RateNote({ rate }: { rate: Rate }) {
  const { currency, platform } = rate;
  return <small>{periods[rate.period]}价 · {currency} / 百万 Token · 未命中输入 {platform.input}，缓存命中 {platform.cached}，输出 {platform.output} · 费率版本 {rate.version}</small>;
}

type Picker = {
  current: SavedChoice; models: Models; scoped: boolean; disabled: boolean; running: boolean; archived: boolean;
  apply: (value: Choice) => Promise<boolean>; refresh: () => void;
};

export function ModelPicker({ current, models, scoped, disabled, running, archived, apply, refresh }: Picker) {
  const id = useId();
  const pop = useRef<HTMLDivElement>(null);
  const [candidate, choose] = useState(() => initialChoice(models, current));
  const [consent, setConsent] = useState(false);
  const saved = selectedModel(models, current);
  const selected = selectedModel(models, candidate);
  const needsConsent = selected?.provider === 'aihubmix' && scoped && !current.allow_aihubmix;
  const changed = current.model !== candidate?.model || current.effort !== candidate?.effort ||
    current.audit_model !== current.model || needsConsent;
  const effort = saved?.efforts.find(e => e.id === current.effort);
  const name = saved && current.available ? saved.name + ' · ' + effortLabel(effort?.label) : '重新选择模型';
  return <div className="studio-meter studio-model-picker">
    <button className="studio-text" type="button" popoverTarget={id} onClick={() => {
      choose(initialChoice(models, current)); setConsent(false); refresh();
    }}><WorkspaceIcon name="settings" />{name}</button>
    <div ref={pop} className="studio-usage-detail studio-model-pop" id={id} popover="auto" role="region" aria-label="本题模型设置"
      onToggle={e => { if (e.newState === 'open') e.currentTarget.scrollTop = 0; }}>
      <div className="studio-row"><strong>本题模型设置</strong>
        <button type="button" className="studio-text" popoverTarget={id} popoverTargetAction="hide" aria-label="关闭模型设置"><WorkspaceIcon name="close" /></button>
      </div>
      <ModelOptions models={models} choice={candidate} disabled={disabled} change={value => { choose(value); setConsent(false); }} />
      {current.model !== current.audit_model && <p>本题此前单独配置了审核模型 {models.options.find(m => m.model === current.audit_model)?.name ?? '（已下线）'}。</p>}
      {needsConsent && !disabled && <label className="studio-consent"><input type="checkbox" checked={consent} onChange={e => setConsent(e.target.checked)} />
        <span>我有权并同意将本题所选源码、历史对话、原题及草稿材料交由 AIHubMix 和 Google 处理。</span></label>}
      <footer className="studio-row">
        <small>{running ? '运行结束或暂停后可切换模型。' : disabled ? '仅供查看' :
          archived ? '仅影响后续咨询，已入库的题目和评分规则保持不变。' : '从下一次请求生效。保留对话、草稿和已有验证记录。'}</small>
        {!disabled && <button className="studio-primary" type="button" disabled={!candidate || !selected || !changed || (needsConsent && !consent)}
          onClick={() => {
            if (!candidate) return;
            pop.current?.hidePopover();
            void apply({ ...candidate, allow_aihubmix: needsConsent && consent });
          }}>应用设置</button>}
      </footer>
    </div>
  </div>;
}
