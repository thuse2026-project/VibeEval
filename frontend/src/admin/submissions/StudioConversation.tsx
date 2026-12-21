import { useEffect, useRef, useState } from 'react';
import { useStudioInput } from './studioInput';
import { WorkspaceIcon } from '../../shared/components/WorkspaceIcon';
import { renderMarkdown } from '../../shared/markdown';
import { DiscussionComposer, DiscussionThread, Outline } from './StudioDiscussion';
import { bankUrl, composeUrl, roomsPath } from './paperDraft';
import { minute } from './roomModel';
import { actionHint, confirmedPlan, errorText, isCode, offerBlob, samples, short, stepLabel,
  type Detail, type Progress, type Run, type Save, type Submit } from './studioModel';

function progressLabel(step: string, data?: Run['progress']) {
  if (data?.review_questions && /^[1-5](、[1-5])*$/.test(data.review_questions)) {
    const verb = step.startsWith('reuse_') ? '复核原记录' : step.endsWith('_repair') ? '补充核对' : '核对答案与评分';
    return verb + ' · 第 ' + data.review_questions + ' 问';
  }
  const question = data?.sample_index?.match(/^q([1-5])_case(\d+)$/);
  return stepLabel(step) + (data?.sample && samples[data.sample] ? ' · ' + samples[data.sample] :
    question ? ' · 第 ' + question[1] + ' 问，用例 ' + question[2] : '');
}
function eventLabel(event: Progress) {
  if (event.kind === 'tool') return event.data.tool === 'skill' ? '加载命题 Skill' :
    '读取 ' + (event.data.target?.split('/').pop() ?? '材料');
  return progressLabel(event.data.step ?? event.kind, event.data);
}
function exampleRecovery(feedback?: string) {
  const details = feedback ?? '';
  const numbers = [...new Set(Array.from(details.matchAll(/\bq([1-5])\s*[：:]/gi), m => m[1]))];
  const subject = numbers.length ? `第 ${numbers.join('、')} 问的验证用例` : '验证用例';
  const reason = /lambda|动态定义或延迟执行|直接验证语句/.test(details)
    ? '使用了当前检查器无法识别的写法'
    : /语法有误/.test(details) ? '存在 Python 语法错误' : '未通过检查';
  return `${subject}${reason}。继续后，Agent 会按已确认的要求调整用例，再用固定源码验证。无需重复填写要求。`;
}
const runNames = { draft: '起草与修订', validate: '验证与审核', discuss: '回复', plan: '方案讨论', release: '试考与入库' };
function RunTime({ job, events }: { job: Run; events: Progress[] }) {
  const [now, setNow] = useState(() => Math.floor(Date.now() / 1000));
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Math.floor(Date.now() / 1000)), 1000);
    return () => window.clearInterval(timer);
  }, []);
  if (!job.created_at) return null;
  const elapsed = Math.max(0, now - job.created_at);
  const calls = Math.max(job.usage?.requests ?? 0, ...events.map(e =>
    e.kind === 'request' ? e.data.count ?? 0 : e.kind === 'usage' ? e.data.requests ?? 0 : 0));
  return <small className="studio-elapsed">本次{job.trial_only ? "隔离试考" : job.reuse_trial ? "回执复核" : runNames[job.action]}已用 {elapsed < 60 ? elapsed + ' 秒' :
    Math.floor(elapsed / 60) + ' 分 ' + String(elapsed % 60).padStart(2, '0') + ' 秒'}
    {calls > 0 && <> · 已发出 {calls} 次模型请求</>}</small>;
}
function LiveProgress({ job, events, cancel, pending, kind, standard }: { job: Run; events: Progress[]; cancel: () => void; pending: boolean; kind: string; standard?: boolean }) {
  const activity = events.filter(e => e.job_id === job.id);
  const latest = activity.filter(e => e.kind === 'progress' && e.created_at >= job.updated_at).at(-1);
  const rows = activity.filter(e => ['tool', 'progress'].includes(e.kind)).slice(-6);
  const step = latest?.data.step ?? job.step;
  const unit = latest?.data ?? job.progress;
  const release = job.action === 'release';
  const trials = isCode(kind) ? ['reference'] : standard ? ['reference', 'mistake'] : ['reference', 'partial', 'blank', 'equivalent', 'mistake'];
  const sample = trials.indexOf(unit?.sample ?? '');
  const phase = step.replace(/(_repair)+$/, '');
  const tested = job.tested_questions ?? [];
  const repairing = (job.repair_cycle ?? 0) > 1;
  const scoped = job.limit_question;
  const target = job.question ?? scoped;
  const writing = target ? '修订第 ' + target + ' 问及相关材料' : repairing ? '按核验反馈修订' : '起草题目与评分细则';
  const stages = ['核对方案', writing, '验证源码与答案', '独立审核', '生成交付材料'];
  const position = job.action === 'draft'
    ? ['draft', 'solutions', 'design_tests', 'examples', 'probe', 'recover_probes', 'reuse_examples', 'reuse_draft'].includes(phase) ? 1 : 0
    : phase === 'package' ? 4 : /^(reuse_)?(solve|final|audit[2-5]?)$/.test(phase) ? 3 : 2;
  const automatic = !!job.repair_cycle;
  const checking = job.action === 'validate';
  const visibleStages = automatic ? stages : checking ? stages.slice(2) : [];
  const currentStage = position - (stages.length - visibleStages.length);
  const queued = job.status === 'queued' && (!latest || latest.data.step?.startsWith('auto_'));
  const headline = queued ? (job.action === 'validate' ? '排队等待验证' : '任务已排队')
    : scoped ? checking ? '第 ' + scoped + ' 问已修改，正在复验整题' : '正在修改第 ' + scoped + ' 问'
    : automatic ? repairing ? '正在修订与复验' : '正在自动命题'
    : checking ? '正在核验当前版本' : progressLabel(step, unit);
  return <section className="studio-live">
    <div className="studio-row"><strong role="status"><i />{headline}</strong>
      <button disabled={pending} className="studio-accent" onClick={cancel}><WorkspaceIcon name="stop" />{job.action === 'release' ? '暂停' : job.action === 'discuss' ? '停止回复' : '暂停并修改要求'}</button></div>
    <RunTime job={job} events={activity} />
    {release && job.reuse_trial && <p>正在复核本版已锁定的试考成绩。沿用原试考回执，无需重复评分。</p>}
    {release && !job.reuse_trial && <>
      <p>在独立考场核对材料、阶段权限与评分。{job.trial_only ? '仅试考，入库前仍需你确认。' : '通过后，当前版本将进入私有题库。'}</p>
      <ol className="studio-progress">{[...trials.map(key => samples[key] + '试考'), job.trial_only ? '核对试考回执' : '确认回执并入库'].map((title, i) => {
        const current = step === 'publication' ? trials.length : sample;
        return <li key={title} data-state={i === current ? 'active' : i < current ? 'done' : 'future'} aria-current={i === current ? 'step' : undefined}>
          <span>{i < current ? <WorkspaceIcon name="check" /> : i + 1}</span>
          <div>{title}{i === current && i < trials.length && <small>{stepLabel(step)}</small>}</div>
        </li>;
      })}</ol>
    </>}
    {visibleStages.length > 0 && <ol className="studio-progress">{visibleStages.map((title, i) =>
      <li key={title} data-state={i === currentStage ? 'active' : i < currentStage ? 'done' : 'future'} aria-current={i === currentStage ? 'step' : undefined}>
        <span>{i < currentStage ? <WorkspaceIcon name="check" /> : i + 1}</span>
        <div>{title}{currentStage === i && <small>{phase === 'draft' && (repairing || scoped) ? '同步检查题面、答案和评分' :
          progressLabel(step, unit)}{automatic && <> · 第 {job.repair_cycle} / {job.repair_limit} 轮</>}</small>}</div>
      </li>)}</ol>}
    {tested.length > 0 && ['examples', 'probe', 'draft'].includes(phase) &&
      <small>第 {tested.join('、')} 问已试跑，交付前还会独立复验。</small>}
    <small>{queued ? '轮到本题时会自动继续，无需重新提交。' : job.action === 'discuss' ? '正在查阅本版材料，原稿与验证结果不变。' : '可以离开页面，任务会继续。'}{automatic && '暂停会保留已保存的草稿，已返回的用量仍记入参考费用，当前不收费。'}</small>
    {rows.length > 0 && <details><summary>查看最近步骤</summary>
      {rows.map(row => <p key={row.sequence}>{minute(row.created_at)} {eventLabel(row)}</p>)}
    </details>}
  </section>;
}

function Published({ item, returnTo, download, pending }: {
  item: Detail; returnTo: string | null; download: () => void; pending: boolean;
}) {
  const url = new URL(returnTo || bankUrl('mine', null), window.location.origin);
  const draft = url.searchParams.get('draft');
  const paper = draft && url.pathname === roomsPath;
  const target = (paper ? composeUrl(draft!, 'mine') : bankUrl('mine', draft))
      + '&' + new URLSearchParams({ locate: item.proof?.question_version_id ?? '' });
  return <div className="studio-success">
    <h3><WorkspaceIcon name="check" />{item.proof?.risk_accepted ? '已确认评分风险并入库' : '已通过试考并入库'}</h3>
    {item.proof?.risk_accepted && <p>已保留试考争议记录。阅卷时请复核对应评分点，详情见「验证与审核」。</p>}
    <p>已归档第 {item.revision} 版与本题评分规则。{paper ? '返回后选择加入，原组卷草稿保持不变。' : '可以在我的题库中查看并组卷。'}</p>
    <small>题目版本 · {short(item.proof?.question_version_id ?? '')}</small>
    <div className="studio-actions">
      <a className="studio-primary" href={target}>{paper ? '返回组卷并定位' : '在题库中查看'} <WorkspaceIcon name="forward" /></a>
      <button disabled={pending} onClick={download}><WorkspaceIcon name="download" />下载题包</button>
    </div>
  </div>;
}

function TrialRisk({ item, run, disabled }: { item: Detail; run: Submit; disabled: boolean }) {
  const [ack, setAck] = useState(false);
  const risk = item.trial_risk;
  const pair = item.proof?.verification?.contrast;
  if (!risk || !pair) return null;
  const scores = risk.scores;
  return <section className="studio-recommend studio-risk" aria-label="试考评分风险">
    <h3>{risk.target_distinct ? '试考已完成 · 需复核评分' : `评分风险 · 第 ${pair.question.slice(1)} 问`}</h3>
    <p>{risk.target_distinct ? `第 ${pair.question.slice(1)} 问的目标评分点已区分正确和错误回答。评分服务仍建议人工复核。`
      : '自动评分未能按预期区分以下回答，可能影响实际阅卷。'}</p>
    {!!risk.other_changes?.length && <p>第 {risk.other_changes.join('、')} 问还有其他评分变化。请核对相同答案的得分是否稳定，避免重复扣分。</p>}
    {risk.changes?.map(change => {
      const marks = item.content.document?.questions[change.question - 1]?.marks;
      const index = marks?.findIndex(m => `q${change.question}.${m.key}` === change.criterion) ?? -1;
      return <p key={change.sample + change.criterion}>第 {change.question} 问{index >= 0 ? `第 ${index + 1} 个评分点` : ''} · 原卷 {change.before} 分，{change.sample === 'equivalent' ? '等义卷' : '易错卷'} {change.after} 分</p>;
    })}
    <dl>{([['reference', '原回答', pair.before], ['equivalent', '等义改写', pair.equivalent],
      ['mistake', '预设错误', pair.mistake]] as const).filter(([key]) => typeof scores[key] === 'number').map(([key, label, value]) =>
      <div key={key}><dt>{label} · {scores[key]} / {risk.maximum} 分</dt>
        <dd dangerouslySetInnerHTML={renderMarkdown(value, true)} /></div>)}</dl>
    <details><summary>查看评分点、审核依据和评分说明</summary>
      <div dangerouslySetInnerHTML={renderMarkdown(pair.anchor, true)} />
      <p>{pair.basis}</p>
      {risk.reason && <p>评分模型的说明 · {risk.reason}</p>}
    </details>
    <p>可继续讨论修改。若保留本版，请在正式阅卷时复核以上分差。</p>
    <div className="studio-actions studio-risk-confirm">
      <label className="studio-consent"><input type="checkbox" checked={ack} disabled={disabled}
        onChange={e => setAck(e.target.checked)} />我已核对评分争议，接受本版风险</label>
      <button className="studio-primary" disabled={!ack || disabled} onClick={() => void run({
        action: 'release', confirm: true, proof_hash: risk.proof, trial_risk_hash: risk.hash,
      })}>保留第 {item.revision} 版并入库</button>
    </div>
  </section>;
}

function Completion({ item }: { item: Detail }) {
  const { document, decision, adjustment, proposal, amendment_outline } = item.content;
  const behavior = item.proof?.behavior;
  if (!document || !behavior) return null;
  const topics = decision?.amend ? adjustment?.outline : undefined;
  const disagreements = behavior.mode === 'observations' ? Object.keys(behavior.reconciliation ?? {}).length : 0;
  const covered = document.questions.filter(q => q.checks?.length).length;
  const reviewed = Object.values(item.proof?.verification?.questions ?? {});
  const reused = item.proof?.verification?.reused.filter(k => /^q[1-5]$/.test(k)) ?? [];
  const checked = Object.keys(item.proof?.verification?.questions ?? {}).filter(k => !reused.includes(k));
  return <div className="studio-completion">
    {item.proof?.verification?.profile ? <>
      {reused.length ? <p>{!!checked.length && <>本次独立复核第 {checked.map(k => k.slice(1)).join('、')} 问，</>}沿用 {reused.length} 问的审核记录。</p> :
        <p>已独立核对 {reviewed.length} 问的题面、参考答案和评分规则。</p>}
      {item.proof.review.warnings?.map((note, i) => <p key={i}>审核提示 · {note}</p>)}
    </> : !!reviewed.length && <p>已按考生材料独立解答 {reviewed.length} 问，逐项核对 {reviewed.reduce((n, q) => n + Object.keys(q.marks).length, 0)} 个评分点。</p>}
    {behavior.mode === 'observations' ? <>
      <p>固定源码实测 {behavior.results.checks.length} 条用例，覆盖 {covered} / {document.questions.length} 问。{!!behavior.reused_cases?.length && <>其中 {behavior.reused_cases.length} 条复用原实测及复跑结果。</>}</p>
      {disagreements > 0 && <p>其中 {disagreements} 条最初的独立推演与实测不符，已复跑并核对源码。可在“验证与审核”查看依据。</p>}
    </> : behavior.mode === 'controls' ?
      <p>已运行基线、部分实现和参考实现。可在“验证与审核”逐项核对得分。</p> :
      <p>本版仅审核了源码和材料，没有运行用例。</p>}
    {decision?.amend && <div className="studio-last-request">
      <strong>{decision.question ? '你对第 ' + decision.question + ' 问的要求' : '你最后补充的要求'}</strong>
      <p className="studio-preline">{decision.text}</p>
    </div>}
    {!!topics?.length && proposal && <details>
      <summary>对照提纲与当前题目</summary>
      <ol>{topics.map((topic, i) => {
        const previous = (amendment_outline ?? proposal.outline)?.[i];
        return <li key={i}>
          <strong>{document.questions[i]?.title}</strong>
          {previous && previous !== topic && <div className="studio-markdown">
            <small>{amendment_outline ? '调整前' : '最初建议'}</small>
            <div dangerouslySetInnerHTML={renderMarkdown(previous, true)} />
          </div>}
          <div className="studio-markdown"><small>本版提纲</small>
            <div dangerouslySetInnerHTML={renderMarkdown(topic, true)} />
          </div>
        </li>;
      })}</ol>
    </details>}
  </div>;
}

type Props = {
  inputId: string;
  item: Detail; active: Run | null; events: Progress[]; pending: boolean; readOnly: boolean;
  run: Submit; cancel: (job: Run) => void; save: Save; revise: () => void;
  returnTo: string | null; local: string; download: () => void;
  allChecks: boolean; setAllChecks: (value: boolean) => void;
};

export default function StudioConversation({ inputId, item, readOnly, active, events, pending, run, cancel, save, revise, returnTo, local, download, allChecks, setAllChecks }: Props) {
  const data = item.content;
  const proposed = confirmedPlan(item);
  const regroup = !!item.needs_replan && !!proposed && !data.document;
  const input = useStudioInput(inputId + ':requirements', { text: '' });
  const { text: message, target: partChoice } = input;
  const [editing, setEditing] = useState(false);
  const [changeAfterFailure, setChangeAfterFailure] = useState('');
  const [confirmed, setConfirmed] = useState(false);
  const [checking, setChecking] = useState(false);
  const panel = useRef<HTMLDivElement>(null);
  const revealDetails = ({ currentTarget }: { currentTarget: HTMLDetailsElement }) => {
    const body = panel.current;
    if (!currentTarget.open || !body || body.scrollHeight <= body.clientHeight) return;
    const area = body.getBoundingClientRect();
    const box = currentTarget.getBoundingClientRect();
    // Keep the summary and its first lines together above the fixed composer.
    body.scrollTop += Math.max(0, Math.min(box.top - area.top - 6, box.bottom - area.bottom + 8));
  };
  const busy = pending || !!active;
  const current = active?.item_key === item.item_key ? active : null;
  const published = item.stage === 'published';
  const localOnly = item.stage === 'local';
  const chat = item.discussions !== undefined && !!data.document && !localOnly;
  const last = item.discussions?.at(-1);
  const showLast = last?.current;
  const ready = item.stage === 'review' && !!item.proof?.question_version_id;
  useEffect(() => {
    const body = panel.current;
    if (!body || !chat || !showLast || checking) return;
    const exchanges = body.querySelectorAll('.studio-exchange');
    const lastExchange = exchanges[exchanges.length - 1];
    if (!lastExchange || current || last?.reply?.change) body.scrollTop = body.scrollHeight;
    else body.scrollTop += lastExchange.getBoundingClientRect().top - body.getBoundingClientRect().top - 8;
  }, [chat, showLast, last?.status, last?.id, last?.reply?.change, checking, current]);
  const failed = !item.trial_risk && item.job?.revision === item.revision && ['paused', 'failed', 'cancelled'].includes(item.job.status);
  const planFormat = failed && item.job?.action === 'plan' && item.job.error_code === 'PROPOSAL_FORMAT';
  const resume = failed && item.job?.can_resume ? item.job : undefined;
  const formatIssue = resume?.error_code === 'PROPOSAL_FORMAT' && resume.step.startsWith('reconcile');
  const exampleIssue = resume?.step === 'probe' || resume?.step.startsWith('examples');
  const incomplete = resume?.action === 'draft' && ['PROPOSAL_FORMAT', 'PROBE_INCOMPLETE'].includes(resume.error_code ?? '') &&
    (resume.step.startsWith('draft') || exampleIssue);
  const draftIssue = incomplete && !data.document;
  const revisionIssue = incomplete && !!data.document;
  const quickResume = draftIssue && changeAfterFailure !== resume.id && !message.trim();
  const inconsistent = resume?.error_code === 'UNRESOLVED_CHECK';
  const missing = data.document?.questions.flatMap((q, i) => q.checks?.length === 0 ? [i + 1] : []) ?? [];
  const needsAnswer = (item.proof?.review ?? data.advice)?.verdict === '需考官决定';
  const proposalNeedsScope = proposed && isCode(item.kind) && !data.scope?.writable.length;
  const sourceIssue = failed && item.job?.error_code === 'SOURCE_INCOMPLETE' ? item.job.source_issue : undefined;
  const editable = !published && !localOnly && !readOnly;
  const canCompose = editable && !current && !!data.scope && !proposalNeedsScope && !sourceIssue;
  const runnable = canCompose && proposed && item.automatic && !needsAnswer && item.kind === 'repository_understanding' &&
    data.scope?.files.some(p => p.endsWith('.py') && !p.startsWith('tests/'));
  const staticTopics = runnable && item.stage === 'waiting' && !data.document && !resume && !data.decision &&
    proposed.outline?.length ? Object.keys(proposed.static ?? {}) : [];
  const verifyEveryQuestion = staticTopics.length > 0 && allChecks;
  const messageLimit = 6000;
  const offerChecks = runnable && missing.length > 0 && !message.trim() &&
    resume?.action === 'validate' && !resume.question;
  const checks = failed ? item.validation_issues ?? [] : [];
  const explanations = failed ? item.explanation_issues ?? [] : [];
  const targets = [...new Set(checks.filter(check => check.revise).map(check => check.question))];
  const retryBlind = checks.length > 0 && !targets.length;
  const repair = !!item.repair_limit && !retryBlind && !!data.document && !!proposed;
  const extend = repair && item.proof && item.review_scope?.length ? item.review_scope.join('、') : null;
  const part = partChoice || (resume?.question ? String(resume.question) : repair && targets.length === 1 ? String(targets[0]) : 'all');
  const atLimit = !!item.job?.repair_cycle && item.job.repair_cycle === item.job.repair_limit;
  const interrupted = failed && data.document && data.decision && item.job?.action === 'draft' &&
    ['MODEL_UNAVAILABLE', 'TIMEOUT', 'INTERRUPTED'].includes(item.job.error_code ?? '');
  const resumePart = !repair && interrupted && part !== 'all' && !message.trim() && !checks.length;
  const notes = item.proof?.review.issues ?? item.pending_review?.issues ?? data.advice?.issues ?? [];
  const history = data.conversation.slice();
  if (item.stage === 'waiting' && history.at(-1)?.role === 'agent') history.pop();

  async function compose(draft: boolean) {
    const body = resumePart && draft
      ? `继续上次中断的修订，仅处理第 ${part} 问。若有实测差异，保留原调用，核对固定源码并同步修正检查预期、参考答案、评分点和试考作答。`
      : message.trim();
    if (draft && proposed) {
      if (await run({ action: 'draft', confirm: true, decision_id: proposed.id, message: body,
        ...(verifyEveryQuestion && { require_checks: true }),
        ...((repair || item.automatic) && { auto_repair: true }),
        ...(part !== 'all' && { question: Number(part) }) })) input.clear();
    } else if (await run({ action: 'plan', message: body, ...(verifyEveryQuestion && { require_checks: true }) })) input.clear();
  }

  function addChecks() {
    if (proposed) void run({
      action: 'draft', confirm: true, auto_repair: true, require_checks: true, decision_id: proposed.id,
      message: '保留已确认的考点与最新要求，补齐第 ' + missing.join('、') + ' 问的可执行用例，逐问实测。明确初始值、操作顺序、异常发生后是否继续，统一题面、参考答案、试考答案和评分规则。保留已有有效用例。',
    });
  }

  function transfer() {
    if (localOnly) { void save({ transfer: 'online' }); return; }
    if (window.confirm('将当前题号留给本地 Agent，在线记录会保留。本地上传成功后此题号不能再切回。继续吗？'))
      void save({ transfer: 'local' });
  }

  function exportDraft() {
    const block = { task_id: item.task_id, item_key: item.item_key, revision: item.revision, ...data };
    offerBlob(new Blob([JSON.stringify(block, null, 2)], { type: 'application/json' }), item.item_key + '-draft.json');
  }

  return <section className="studio-panel studio-talk">
    <header className="studio-row"><h2><WorkspaceIcon name="agent" />命题对话</h2>
      <div className="studio-actions">
        {editable && <button disabled={busy} className="studio-text" onClick={revise}><WorkspaceIcon name="settings" />调整范围</button>}
        <button className="studio-text" onClick={exportDraft}><WorkspaceIcon name="download" />导出草稿</button>
        {!localOnly && !published && <button className="studio-text" disabled={busy} onClick={transfer}>转为本地命题</button>}
      </div>
    </header>
    <div className="studio-panel-body" ref={panel}>
      <div className="studio-context">
        <details className="studio-goal" open={!proposed && !current && !failed && !data.document}>
          <summary>考官 · 考查目标</summary>
          <p className="studio-preline">{data.goal}</p>
          {!!item.requirements?.length && <ol>{item.requirements.map((text, i) =>
            <li className="studio-preline" key={i}>{text}</li>)}</ol>}
        </details>
        {history.length > 0 && <details className="studio-history">
          <summary>此前对话 · {history.length} 条</summary>
          {history.map((entry, i) => <article key={i} data-speaker={entry.role}>
            <strong>{entry.role === 'examiner' ? '考官' : entry.role === 'reviewer' ? '独立复审' : '命题 Agent'}</strong>
            <p className="studio-preline">{entry.text}</p></article>)}</details>}
        {regroup && !current && <div className="studio-recommend" role="status">
          <h3>已保留你指定的考点和题号</h3>
          <p>重新整理时会保留你指定的题号，由 Agent 补齐其他考点。核对新方案后再确认命题。</p>
          {!!item.requirements?.length && <p className="studio-note studio-preline">上次补充 · {item.requirements.at(-1)}</p>}
        </div>}
        {proposed && <details className="studio-proposal" open={!regroup && !data.document && !current && !failed && !notes.length}>
          <summary>{regroup ? '查看旧方案' : data.decision?.amend && data.decision.approved_revision === item.revision ? '原方案与本次调整' : data.decision ? '已确认的方案' : 'Agent 建议'}</summary>
          <h3>{data.decision ? proposed.title : '方案概述'}</h3>
          {!data.decision && proposed.changed_question && <small>本次只调整第 {proposed.changed_question} 问，其他四问沿用原提纲。</small>}
          {!data.decision && item.explored && /^q[1-5]$/.test(item.explored) &&
            <small>第 {item.explored.slice(1)} 问的关键调用已在固定源码上试跑。确认后逐问核验。</small>}
          <div className="studio-markdown" dangerouslySetInnerHTML={renderMarkdown(proposed.summary ?? '', true)} />
          {(!!data.document || !!proposed.outline?.length) && proposed.suggestion && proposed.suggestion !== proposed.summary &&
            <div className="studio-markdown" dangerouslySetInnerHTML={renderMarkdown(proposed.suggestion, true)} />}
          {!data.decision && proposed.question && <div className="studio-recommend"><strong>请确认</strong>
            <div className="studio-markdown" dangerouslySetInnerHTML={renderMarkdown(proposed.question, true)} /></div>}
          {data.decision && <div className="studio-note">考官确认 · {data.decision.text}</div>}
          {data.document && <Outline plan={proposed} all={data.decision?.require_checks} />}
        </details>}
      </div>
      {current && current.action !== 'discuss' && <LiveProgress kind={item.kind} job={current} events={events} pending={pending} standard={item.proof?.verification?.profile === 'standard'} cancel={() => cancel(current)} />}
      {!current && resume && <section className="studio-recommend" role="status">
        <h3>{draftIssue ? '起草未完成，方案已保存' : revisionIssue ? '修订未完成，上一版草稿已保留' :
          inconsistent ? '独立复核未通过，草稿已保留' :
          resume.status === 'cancelled' ? '任务已暂停' : '进度已保存'}</h3>
        <p>{resume.status === 'cancelled' ? '可以直接继续，也可以在下方修改要求。' :
          incomplete && exampleIssue ? exampleRecovery(item.feedback) :
          draftIssue ? 'Agent 提交的命题材料不完整。继续后会按已确认的考点重新起草，核对源码依据和评分材料。无需重复填写要求。' :
          revisionIssue ? 'Agent 提交的修改不完整。继续后会核对原要求并补全修改。你也可以先查看上一版，或与 Agent 讨论。' :
          inconsistent ? '两次实测一致，但复核报告中的结论和结果对不上。继续后会重新运行用例并独立复核，通过前不能入库。' :
          formatIssue ? '两次运行结果一致，独立复核的回复格式有误。已保留当前草稿，可继续核验。' :
          resume.error_code === 'PROPOSAL_FORMAT' && resume.action === 'validate' ?
            '核验记录不完整，当前版本还没有通过审核。继续后会重新核对缺失的部分，无需重新起草。' :
          resume.error_code === 'PROPOSAL_FORMAT' ? 'Agent 未能生成完整材料，继续后会重新处理这一步。' : errorText(resume.error_code ?? '')}</p>
        {!incomplete && !inconsistent && <small>停在「{stepLabel(resume.step)}」 · {data.document ? '已保留上一份草稿' : '已保留确认的方案'}</small>}
        {quickResume && canCompose && <div className="studio-actions studio-recovery">
          <button className="studio-primary" disabled={busy}
            onClick={() => void run({ action: resume.action, resume_id: resume.id })}>按原要求继续</button>
          <button className="studio-text" disabled={busy} onClick={() => setChangeAfterFailure(resume.id)}>修改要求</button>
        </div>}
        {exampleIssue && !!resume.tested_questions?.length &&
          <small>已保留第 {resume.tested_questions.join('、')} 问的程序。继续后会重新实测，无需重新设计。</small>}
        {revisionIssue && canCompose && item.proof?.verification?.profile && data.document &&
          <button className="studio-text" disabled={busy} onClick={() => void run({ action: 'validate' })}>保留草稿重新验证</button>}
        {offerChecks && <p>第 {missing.join('、')} 问还没有可执行用例。选择补齐后，Agent 会保留已有考点，核对初始条件和异常处理，修订整题并逐问实测。</p>}
        {resume.error_code && <details onToggle={revealDetails}><summary>{inconsistent ? '查看有分歧的复核说明（未采信）' : '查看技术详情'}</summary><small>{resume.error_code}</small>
          {item.feedback && <p className="studio-preline">{item.feedback}</p>}</details>}
      </section>}
      {!current && failed && !resume && !!explanations.length && <section className="studio-recommend" role="status">
        <h3>第 {explanations.map(x => x.question).join('、')} 问需要修正</h3>
        <p>现有材料和要求或核验依据有冲突。草稿已保留，修订后会重新验证和独立审核。</p>
        <details onToggle={revealDetails}><summary>查看逐问依据</summary>
          <ul>{explanations.map(x => <li key={x.question}>{x.message}</li>)}</ul>
        </details>
      </section>}
      {!current && sourceIssue && <section className="studio-recommend" role="alert">
        <h3>还缺少运行所需的源码</h3>
        <p>隔离环境没能加载所选 Python 模块，本次已在调用模型前停止。你的要求已保存。</p>
        <div className="studio-imports">{sourceIssue.files.map(path => <code key={path}>{path}</code>)}</div>
        {sourceIssue.files.length ? <p>可在已有快照中补选这些文件，核对授权后继续分析。</p> :
          <p>请核对仓库入口和本地依赖。隔离环境不能联网安装第三方包，也可以导出材料交给本地 Agent。</p>}
        {editable && <button className="studio-primary" disabled={busy} onClick={revise}>调整源码范围</button>}
      </section>}
      {!current && !sourceIssue && failed && !resume && !explanations.length && item.job && <div className={checks.length ? 'studio-checks' : 'studio-problem'} role="alert">
        <strong>{item.job.error_code === 'DISAGREEMENT' && checks.length ?
          retryBlind ? '仅独立推演与实测不符' : '第 ' + targets.join('、') + ' 问需要修订' :
          stepLabel(item.job.step) + (item.job.status === 'cancelled' ? ' · 已暂停' : ' · 未完成')}</strong>
        {planFormat ? <>
          <p>已保存你的要求。重新分析时会按原题号整理方案，无需再输入。</p>
          <details><summary>查看技术详情</summary><small>{item.job.error_code}</small>
            {item.feedback && <p className="studio-preline">{item.feedback}</p>}</details>
        </> : (!checks.length || item.job.error_code !== 'DISAGREEMENT') && <>
          {item.job.error_code && <p>{interrupted && item.job.error_code === 'MODEL_UNAVAILABLE'
            ? '这次修订未能完成。你的要求和上一份草稿都已保留。' : errorText(item.job.error_code)}</p>}
          {item.job.error_code === 'UNRESOLVED_CHECK' ? <details onToggle={revealDetails}><summary>查看复核疑点（未采信）</summary>
            <p className="studio-preline">{item.feedback}</p></details> : <>
            {item.feedback && <p className="studio-preline">{item.feedback}</p>}
            {item.job.error_code === 'TRIAL_FAILED' && item.job.step === 'grading' &&
              item.kind === 'repository_understanding' && item.proof && !item.proof.answer_passages &&
              !item.proof.trial_preview && editable && <>
                <p>新版评分可以直接定位作答原文。重新验证会保留当前草稿，使用新版规则重新试考时需要重新评分。</p>
                <button className="studio-text" disabled={busy} onClick={() => void run({ action: 'validate' })}>
                  保留草稿，用新版评分重新验证</button>
              </>}
            {item.job.error_code && <small>原因编号 {item.job.error_code}</small>}
          </>}
        </>}
        {checks.map((check, i) => <p key={i} data-revise={check.revise}>{check.message}</p>)}
      </div>}
      {!current && !resume && notes.length > 0 && <div className="studio-recommend">
        {chat && repair && !needsAnswer ? <>
          <strong>{item.pending_review?.measured_conflict ? '材料与固定源码的运行结果不一致' : item.pending_review ? '修订前的核对中断了' : `审核发现 ${notes.length} 处需要核对`}</strong>
          <p>{item.pending_review?.measured_conflict ? '原稿和实测记录已保留。继续后会核对有冲突的小问、修订材料并重新审核。' : extend ? `第 ${extend} 问有待核实的内容，超出了上次允许修改的范围。确认后只处理这些小问的审核意见，其他小问保持原样。也可以先和 Agent 讨论。` : item.pending_review
            ? `正文没有改动。第 ${item.pending_review.revision} 版的审核意见已保留，继续后会先核对现稿，再修订并复验。`
            : '草稿已保留。可让 Agent 按原要求修订，也可以先交流，再决定怎么改。'}</p>
          <details onToggle={revealDetails}><summary>查看审核意见</summary><ul>{notes.map((s, i) => <li key={i}>{s}</li>)}</ul></details>
        </> : <><strong>{needsAnswer ? '请确认以下问题' : '需要核对的内容'}</strong><ul>{notes.map((s, i) => <li key={i}>{s}</li>)}</ul></>}
        {canCompose && repair && item.stage === 'blocked' && data.preliminary?.verdict === '通过' &&
          <button className="studio-text" disabled={busy || !!message.trim()}
            onClick={() => void run({ action: 'validate' })}>保留草稿重新验证</button>}
      </div>}
      {published ? <Published item={item} pending={pending} download={download} returnTo={returnTo} />
      : localOnly ? <section className="studio-recommend"><h3>已切换到本地命题</h3>
        <p>下载草稿后交给本地 Agent，沿用本题编号 {item.item_key}。上传成功前可切回。</p>
        <div className="studio-actions"><a href={local} className="studio-primary">本地命题与上传</a>
          {!readOnly && <button disabled={busy} onClick={transfer}>切回在线</button>}</div></section>
      : editable && !current && !canCompose && !sourceIssue && <div className="studio-recommend">
          <p>{proposalNeedsScope ? '当前编程题仅能保存方案。可补选可编辑的 Python 文件重新确认范围，或导出草稿转交本地 Agent。' : '已有命题目标。选择源码，检查可见文件后开始分析。'}</p>
          <button className="studio-primary" disabled={busy} onClick={revise}>选择源码与范围</button>
        </div>}
      {item.trial_risk && !current && <TrialRisk key={item.trial_risk.hash} item={item} run={run} disabled={!canCompose || busy || item.release_enabled === false} />}
      {canCompose && !item.trial_risk && !resume && !repair && data.document && data.preliminary?.verdict === '通过' && <section className="studio-recommend">
        {item.stage === 'review' && item.proof?.question_version_id ? <>
          <h3><WorkspaceIcon name="check" />验证与独立审核通过</h3>
          {item.proof.trial_preview && <p>隔离试考已完成 · {item.proof.trials?.map(t => samples[t.sample] + ' ' + t.total + ' 分').join('，')}</p>}
          {item.proof.trial_warning && <p className="studio-problem">{item.proof.trial_warning}</p>}
          {chat && !showLast && !checking && <Completion item={item} />}
          {!editing && !chat && <ol className="studio-outline">{data.document.questions.map((q, i) =>
            <li key={i}>{q.title}</li>)}</ol>}
          {editing ? <p>修改后会重新验证，当前版本的入库确认不会沿用。</p> : item.release_enabled === false ? <p>此题型的试考发布暂未开放，可以保留本版和验证结果。</p> : chat && !checking ?
            <p>{item.proof.trial_preview ? '可继续交流。请核对本版试考回执后再决定是否入库。' : '可继续交流或修改。请核对材料后再开始试考。'}</p> : <>
          {item.proof.trial_preview ? <p>已完成隔离试考，尚未入库。确认时将复核并沿用本版试考回执。</p> : <p>{item.proof.verification?.profile === 'standard' ? '将用参考答案和一份关键事实写错的答卷隔离试考。' : item.proof.verification?.contrast ? '将用五份答卷隔离试考，检查评分能否识别等义改写和关键误解。' : '确认后先隔离试考，用真实评分服务检查示例答卷。'}{item.proof.verification?.profile ? '可先查看结果，再决定是否入库。' : '通过后将这一版写入私有题库。'}</p>}
          {item.proof.refresh_contrast && !item.proof.trial_preview && <>
            <p>易错作答比参考作答短很多，可能混入漏答。可保留草稿，重新审核这一问并只替换一个片段。</p>
            <button className="studio-text" disabled={busy} onClick={() => void run({ action: 'validate' })}>更新试考对照</button>
          </>}
          <label className="studio-consent">
            <input type="checkbox" checked={confirmed} disabled={busy} onChange={e => setConfirmed(e.target.checked)} />
            <span>{item.proof.trial_preview_hash ? '我已核对题目和评分差异，接受本次试考风险。' : '我已核对当前题面、源码、权限和私有评分材料。'}<small>验证凭据 {short(item.proof.hash)}</small></span>
          </label>
          <button className="studio-primary" disabled={busy || !confirmed} onClick={() => void run({
            action: 'release', proof_hash: item.proof!.hash, confirm: true, trial_preview_hash: item.proof!.trial_preview_hash,
          })}><WorkspaceIcon name="check" />{item.proof.trial_preview ? '确认入库' : '确认试考并入库'}</button>
          {item.proof.verification?.profile && !item.proof.trial_preview && <button className="studio-text" disabled={busy} onClick={() => void run({
            action: 'release', proof_hash: item.proof!.hash, trial_only: true,
          })}>仅试考，暂不入库</button>}
          {chat && <button className="studio-text" onClick={() => { setChecking(false); setConfirmed(false); }}>返回交流</button>}</>}
          {!chat && <button className="studio-text" onClick={() => { setEditing(!editing); setConfirmed(false); }}>{editing ? '收起修改' : '继续修改要求'}</button>}
        </> : <>
          <strong>当前草稿</strong>
          <p>{retryBlind ? '草稿预期与实测相符。重新验证时，系统会自动复核推演分歧，保留本版草稿。' :
            targets.length ? '请先修订与实测不符的内容。直接重新验证会再次检查当前草稿。' :
              '先核对题面和独立评分项。验证会检查固定源码、可执行用例和交付复审结果。'}</p>
          <button className={targets.length ? 'studio-text' : 'studio-primary'} disabled={busy} onClick={() => void run({ action: 'validate' })}>
            <WorkspaceIcon name="test" />{retryBlind ? '重新独立核验' : failed || item.stage === 'blocked' ? '重新验证' : '开始验证'}</button>
        </>}
      </section>}
      {chat && !checking && (!current || current.action === 'discuss') &&
        <DiscussionThread item={item} run={run} disabled={busy || readOnly} reveal={revealDetails} />}
      {current?.action === 'discuss' && <LiveProgress kind={item.kind} job={current} events={events} pending={pending} cancel={() => cancel(current)} />}
    </div>
    {chat && !current && !readOnly && !checking && <>
      {(resume || repair || (ready && item.release_enabled !== false)) && <div className="studio-row studio-next">
        {resume ? <>{offerChecks ? <button className="studio-accent" disabled={busy} onClick={addChecks}>补齐用例并复验</button>
          : <small>已保留中断前的进度</small>}
          <button className={offerChecks ? 'studio-text' : 'studio-accent'} disabled={busy}
            onClick={() => void run({ action: resume.action, resume_id: resume.id })}>
            {resume.error_code === 'BUDGET' ? '额度调整后继续' : '按原要求继续'}</button></> :
          extend && proposed && item.proof ? <><small>需要你确认修订范围</small>
            <button className="studio-accent" disabled={busy} onClick={() => void run({
              action: 'draft', decision_id: proposed.id, confirm: true, auto_repair: true,
              review_scope: item.review_scope, proof_hash: item.proof!.hash,
            })}>允许修订第 {extend} 问并复验</button></> :
          repair ? <><small>{atLimit ? '本轮自动修订已结束' : '已保留上轮核验反馈'}</small>
            <button className="studio-accent" disabled={busy} onClick={() => void compose(true)}>按原要求修订并复验</button></> :
            <><small>第 {item.revision} 版 · 入库前需要你确认</small>
            <button className="studio-accent" disabled={busy} onClick={() => {
              setChecking(true); setConfirmed(false); if (panel.current) panel.current.scrollTop = 0;
            }}>{item.proof?.trial_preview ? '核对试考结果与入库' : '试考与入库'} <WorkspaceIcon name="forward" /></button></>}
      </div>}
    </>}
    {chat && !current && !readOnly && <div hidden={checking}>
      <DiscussionComposer inputId={inputId + ':discussion'} item={item} disabled={busy || checking} run={run} changed={() => setConfirmed(false)}
        resume={!!resume} repair={repair} needsAnswer={needsAnswer} />
    </div>}
    {!chat && canCompose && !quickResume && (item.stage !== 'review' || editing) && <div className="studio-composer">
      {staticTopics.length > 0 && <label className="studio-consent">
        <input type="checkbox" checked={allChecks} disabled={busy} onChange={e => setAllChecks(e.target.checked)} />
        <span>第 {staticTopics.join('、')} 问也用固定源码实测
          <small>{allChecks ? '保留原考点，五问分别设计用例并实际运行。' : '这些小问原计划只读源码。勾选后会保留考点，增加实测。'}</small>
        </span>
      </label>}
      <label>
        <span className="studio-row">{resume ? '修改要求（可选）' : needsAnswer ? '回复审核问题' : repair ? '修改命题要求（可选）' : data.document ? '要求 Agent 修订' : '补充要求（可选）'}
          <small aria-hidden="true">{message.length} / {messageLimit}</small></span>
        <textarea rows={5} maxLength={messageLimit} value={message} disabled={busy}
          onChange={e => input.update({ text: e.target.value })} placeholder={regroup || planFormat ? '留空沿用已保存的要求。如需调整，只写有变化的部分。' : draftIssue ? '只需说明想调整的地方，其余要求会保留。' : repair ?
            '留空沿用原要求。也可以写下新的考点、难度或限制，Agent 会结合验证反馈修订。' : interrupted && !checks.length ?
            '可在下方选择小问，继续上次修订。也可以在这里补充新的要求。' : actionHint(item)} />
      </label>
      {input.restored && <small>已恢复此标签页尚未发送的要求。</small>}
      {proposed && item.automatic && !resume && !repair && !regroup && <small>确认后自动起草、验证和审核。可随时暂停修改，入库前由你确认。</small>}
      {repair && !resume && <small>{atLimit ? '已达本次修订上限。' : '已停下，等待你确认。'}点击后最多修订和复验 {item.repair_limit} 轮，可随时暂停。通过后由你确认入库。</small>}
      <div className="studio-actions">
        {data.document && (!resume || !!message.trim()) && <label>修订范围
          <select value={part} disabled={busy} onChange={e => input.update({ target: e.target.value })}>
            <option value="all">整题及评分材料</option>
            {data.document.questions.map((q, i) => <option key={i} value={String(i + 1)}>仅第 {i + 1} 问 · {q.title}</option>)}
          </select>
        </label>}
        {offerChecks && <button className="studio-primary" disabled={busy} onClick={addChecks}>补齐用例并复验</button>}
        {regroup ? <button className="studio-primary" disabled={busy} onClick={() => void compose(false)}>
          <WorkspaceIcon name="agent" />{message.trim() ? '合并补充要求并重新整理' : '按指定题号重新整理'}</button>
        : resume && !message.trim() ? <button className={offerChecks ? 'studio-text' : 'studio-primary'} disabled={busy}
          onClick={() => void run({ action: resume.action, resume_id: resume.id })}>
          {resume.error_code === 'BUDGET' ? '额度调整后继续' : '按原要求继续'}</button> : proposed ? <>
          {message.trim() && <button disabled={busy || message.length > messageLimit} onClick={() => void compose(false)}>先重新讨论方案</button>}
          <button className="studio-primary"
            disabled={busy || message.length > messageLimit || (needsAnswer && !message.trim()) || (!!data.document && !message.trim() && !resumePart && !repair)} onClick={() => void compose(true)}>
            <WorkspaceIcon name="send" />{resume ? '更新要求并继续' : repair ? (message.trim() ? '按新要求修订并复验' : '按原要求修订并复验') :
              resumePart ? `继续修订第 ${part} 问` : data.document ? item.automatic ? '修订并验证' : '按要求修订' :
              item.automatic ? message.trim() ? '确认并按新要求命题' : '确认方案并自动命题' : '采用建议并起草'}</button>
        </> : <button disabled={busy} className="studio-primary" onClick={() => void compose(false)}>
          <WorkspaceIcon name="agent" />{failed ? '重新分析' : '让 Agent 分析'}</button>}
      </div>
    </div>}
  </section>;
}
