import { useStudioInput } from './studioInput';
import { WorkspaceIcon } from '../../shared/components/WorkspaceIcon';
import { renderMarkdown } from '../../shared/markdown';
import { minute } from './roomModel';
import { errorText, type Detail, type Discussion, type Proposal, type Submit } from './studioModel';

export function Outline({ plan, all }: { plan: Proposal; all?: boolean }) {
  if (!plan.outline?.length) return null;
  return <div className="studio-plan">
    <p>{[plan.audience, plan.difficulty].filter(Boolean).join(' · ')}</p>
    <ol>{plan.outline.map((topic, i) => {
      const verify = all || plan.check_questions?.includes(i + 1);
      const assigned = plan.fixed_questions?.includes(i + 1);
      const text = topic.replace(/^\s*(?:(?:第\s*)?[一二三四五1-5]\s*(?:小?问|小题|[.、)）])|[qQ][1-5]\b)\s*[：:]?\s*/, '');
      return <li key={i}>
        {assigned && <strong className="studio-assigned">你指定的考点</strong>}
        <div className="studio-markdown" dangerouslySetInnerHTML={renderMarkdown(text, true)} />
        {verify ? <small>固定源码实测</small> : plan.static?.[i + 1] && <small>源码审阅 · {plan.static[i + 1]}</small>}
      </li>;
    })}</ol>
  </div>;
}

type Reveal = (event: { currentTarget: HTMLDetailsElement }) => void;

function Transcript({ turn, item, reveal }: { turn: Discussion; item: Detail; reveal: Reveal }) {
  const sources = item.content.document?.sources;
  return <article className="studio-exchange">
    <div className="studio-turn" data-speaker="examiner">
      <small>我 · 第 {turn.revision} 版 · {minute(turn.created_at)}</small>
      <p className="studio-preline">{turn.message}</p>
    </div>
    {turn.status === 'done' ? <div className="studio-turn">
      <strong>命题 Agent</strong>
      {turn.reply && <>
        <div className="studio-markdown" dangerouslySetInnerHTML={renderMarkdown(turn.reply.answer, true)} />
        {turn.current && <small>{turn.reply.refs.map(id => sources?.[id] ?
          sources[id].path + ' L' + sources[id].start + '–' + sources[id].end : id).join(' · ')}</small>}
        {turn.rubric && <details className="studio-rubric" onToggle={reveal}>
          <summary>核对第 {turn.rubric.question} 问评分原文 · 第 {turn.revision} 版</summary>
          <small>以上解释供讨论，判分以本版评分规则为准。</small>
          <ol>{turn.rubric.marks.map((mark, i) => <li key={i}>
            <b>{mark.points} 分</b>
            <div className="studio-markdown" dangerouslySetInnerHTML={renderMarkdown(mark.anchor, true)} />
          </li>)}</ol>
        </details>}
        {turn.reply.change && <p className="studio-preline"><b>建议修改</b> {turn.reply.change}</p>}
      </>}
      {turn.proposal && <>
        <h3>备选方案 · {turn.proposal.title}</h3>
        <div className="studio-markdown" dangerouslySetInnerHTML={renderMarkdown(turn.proposal.summary, true)} />
        <div className="studio-markdown" dangerouslySetInnerHTML={renderMarkdown(turn.proposal.suggestion, true)} />
        <Outline plan={turn.proposal} all={item.content.decision?.require_checks} />
        {turn.proposal.question && <p>{turn.proposal.question}</p>}
      </>}
    </div> : !['queued','running'].includes(turn.status) && <div className="studio-note">
      {turn.status === 'cancelled' ? '已停止回复。' : errorText(turn.error_code ?? '')} 原稿与核验记录未改动。
    </div>}
  </article>;
}

export function DiscussionThread({ item, disabled, run, reveal }: { item: Detail; disabled: boolean; run: Submit; reveal: Reveal }) {
  const turns = item.discussions ?? [];
  const current = turns.filter(turn => turn.current);
  const older = turns.filter(turn => !turn.current);
  const latest = current.at(-1);
  const suggestion = latest?.reply?.change;
  const question = latest?.reply?.question;
  const decision = latest?.proposal ?? item.content.proposal;
  const editable = item.stage !== 'published';
  return <>
    {older.length > 0 && <details className="studio-past" onToggle={reveal}><summary>早期版本的讨论 · {older.length}</summary>
      {older.map(turn => <Transcript key={turn.id} turn={turn} item={item} reveal={reveal} />)}
    </details>}
    {current.map(turn => <Transcript key={turn.id} turn={turn} item={item} reveal={reveal} />)}
    {latest && editable && decision && latest.status === 'done' && (latest.proposal || suggestion) &&
      <section className="studio-apply">
        <button className="studio-primary" disabled={disabled} onClick={() => void run({
          action: 'draft', decision_id: decision.id, discussion_id: latest.id, auto_repair: true, confirm: true,
          ...(question && { question }),
        })}>{latest.proposal ? '确认新方案并重新命题' : question ? '仅修改第 ' + question + ' 问并复验' : '按建议修改整题并复验'}</button>
        <small>将生成新版本，保留当前稿和修改记录。</small>
      </section>}
    {latest && editable && ['failed','paused'].includes(latest.status) && latest.error_code !== 'BUDGET' &&
      <button className="studio-text" disabled={disabled}
        onClick={() => void run({ action: latest.mode, message: latest.message })}>重新提问</button>}
  </>;
}

const modes = { discuss: '交流', draft: '直接修改', plan: '讨论新方案' } as const;
type Mode = keyof typeof modes;

// Reflect an unambiguous limit while the examiner types. The API independently
// enforces the same boundary, including for older clients.
function requestedQuestion(text: string) {
  const part = /(?:第\s*([一二三四五1-5])\s*(?:小问|问|小题)|[qQ]([1-5])(?![0-9]))/.source;
  const only = /(?<![不非])(?:只|仅|单独)\s*(?:需要|需|想|希望)?\s*(?:修改|更新|调整|替换|重写|更换|改动|改写|换掉|改|调)?\s*/.source;
  const grading = /(?:的)?(?:评分|判分|给分|分值|分配比例|分数)/.source;
  const matches = new Set<string>();
  for (const pattern of [only + part, part + '\\s*' + only + grading]) {
    for (const match of text.matchAll(new RegExp(pattern, 'g'))) {
      const rest = text.slice(match.index + match[0].length);
      if (/^\s*(?:和|及|与|到|至|或|、|，|,|~|-)\s*(?:第\s*)?(?:[一二三四五1-5]\s*(?:小题|小问|问)|[qQ][1-5])/.test(rest)) return;
      const raw = match[1] || match[2];
      matches.add(String(Number(raw) || '零一二三四五'.indexOf(raw)));
    }
  }
  return matches.size === 1 ? [...matches][0] : undefined;
}

export function DiscussionComposer({ inputId, item, disabled, run, changed, resume, repair, needsAnswer }: {
  inputId: string;
  item: Detail; disabled: boolean; run: Submit; changed: () => void;
  resume: boolean; repair: boolean; needsAnswer: boolean;
}) {
  const pausedForEdits = resume && item.job?.status === 'cancelled';
  const published = item.stage === 'published';
  const input = useStudioInput(inputId, { text: '', mode: needsAnswer || pausedForEdits ? 'draft' : 'discuss' });
  const mode = published ? 'discuss' : input.mode ?? 'discuss';
  const { text, target: choice } = input;
  const requested = mode === 'draft' ? requestedQuestion(text) : undefined;
  const target = choice || requested || String((resume && item.job?.question) || 'all');
  const mismatch = requested && target !== requested;
  const outside = requested && Number(requested) > (item.content.document?.questions.length ?? 0);
  const proposal = item.content.proposal;
  const prompt = mode === 'discuss' ? (repair || resume ? '可以先问问这次为什么停下，或选择“直接修改”补充要求。' : '例如，为什么这样设计第 3 问？请解释它的参考答案。') :
    mode === 'plan' ? '说说你想换成什么考查方向。确认新方案前会保留本稿。' :
    needsAnswer ? '补充你的取舍，确认后继续命题。' : '说明想改动的场景、难度或评分点。也可以只改一问。';
  const send = async (keepExamples = false) => {
    const message = text.trim();
    if (!message || disabled || mismatch || outside) return;
    changed();
    const ok = mode === 'draft' ? proposal && await run({
      action: mode, message, decision_id: proposal.id, confirm: true, auto_repair: true,
      ...(keepExamples && { proof_hash: item.proof?.hash }),
      ...(target !== 'all' && { question: Number(target) }),
    }) : await run({ action: mode, message });
    if (ok) input.clear();
  };
  return <div className="studio-composer studio-discussion">
    <div className="studio-row">
      {!published ? <div className="studio-switch" role="group" aria-label="对话方式">
        {(Object.keys(modes) as Mode[]).map(m => <button key={m} aria-pressed={mode === m} disabled={disabled}
          onClick={() => { input.update({ mode: m }); changed(); }}>{modes[m]}</button>)}
      </div> : <strong>咨询已归档的题目</strong>}
      <small aria-hidden="true">{text.length} / 6000</small>
    </div>
    <textarea aria-label={mode === 'draft' ? '修改要求' : '给命题 Agent 的消息'} rows={4} maxLength={6000}
      disabled={disabled} value={text} onChange={e => { input.update({ text: e.target.value }); changed(); }}
      onKeyDown={e => {
        if (mode !== 'draft' && (e.ctrlKey || e.metaKey) && e.key === 'Enter' && !e.nativeEvent.isComposing) {
          e.preventDefault(); void send();
        }
      }} placeholder={prompt} />
    {input.restored && <small>已恢复此标签页尚未发送的文字。</small>}
    {outside ? <small role="alert">本题没有第 {requested} 问，请检查题号。</small> :
      mismatch ? <small role="alert">文字要求只改第 {requested} 问，请核对修订范围。</small> : null}
    <div className="studio-actions">
      {mode === 'draft' ? <label>修订范围
        <select value={target} disabled={disabled} onChange={e => input.update({ target: e.target.value })}>
          <option value="all">整题及评分材料</option>
          {item.content.document?.questions.map((q, i) => <option key={i} value={String(i + 1)}>仅第 {i + 1} 问 · {q.title}</option>)}
        </select>
      </label> : <small>{published ? '已入库版本只读' : mode === 'plan' ? '确认新方案前保留原稿' : '交流不会改稿或清除验证结果'}</small>}
      {mode === 'draft' && item.stage === 'blocked' && item.proof?.verification?.profile && item.proof.review.verdict === '需核实' &&
        <button className="studio-text" disabled={disabled || !text.trim() || !!mismatch || !!outside} onClick={() => void send(true)}>保留用例修订并复验</button>}
      <button className="studio-primary" disabled={disabled || !text.trim() || !!mismatch || !!outside} onClick={() => void send()}>
        <WorkspaceIcon name="send" />{mode === 'plan' ? '生成备选方案' : mode === 'discuss' ? '发送' :
          needsAnswer || resume ? '更新要求并继续' : target === 'all' ? '修改整题并复验' : '修改第 ' + target + ' 问并复验'}</button>
    </div>
  </div>;
}
