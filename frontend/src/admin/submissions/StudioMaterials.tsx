import { useState } from 'react';
import { WorkspaceIcon } from '../../shared/components/WorkspaceIcon';
import { renderMarkdown } from '../../shared/markdown';
import { ApiError } from '../../shared/api';
import { minute } from './roomModel';
import { samples, short, studioRequest, type Content, type Detail, type Line, type Proof, type Review, type Save } from './studioModel';

const tabs = { public: '考生预览', marking: '私有评分', verify: '验证与审核', sources: '源码依据', history: '修订' };
type Tab = keyof typeof tabs;
const reasons: Record<string, string> = {
  auto: '按反馈自动修订',
  create: '创建题目', plan: '命题方案', message: '调整要求', decision: '确认方案', scope: '更新范围',
  draft: '起草结果', edit: '考官修改', restore: '恢复旧版', local: '转到本地', online: '转回在线',
};
const capabilities: Record<string, string> = {
  read_repository: '查阅源码', edit_answers: '提交答案', read_notes: '查看笔记', edit_notes: '编辑笔记',
  read_frozen_code: '查阅冻结代码', use_agent: '使用考生 Agent', use_terminal: '运行测试', write_repository: '编辑许可文件',
};
const fieldTitles: Record<string, string> = {
  C1: '版本与来源', C2: '目标与范围', C3: '材料与入口', C4: '阶段与权限', C5: '评分结构',
  U1: '探索目标', U2: '五问设计', U3: '逐问评分', R1: '审阅约定', R2: '报告方式', R3: '参考发现',
  F1: '用户目标', F2: '验收边界', F3: '评测设计', F4: '问答与过程',
  B1: '缺陷与预期', B2: '复现与边界', B3: '根因与评测', B4: '问答与过程',
};
const pretty = (value: unknown) => JSON.stringify(value, null, 2);

function Visibility({ content }: { content: Content }) {
  return <div className="studio-phase-strip">{content.proposal?.phases.map(p =>
    <div key={p.title}><strong>{p.title} · {p.minutes} 分钟</strong>
      <small>{p.capabilities.map(k => capabilities[k] ?? k).join('、')}</small></div>)}</div>;
}

function Preview({ item }: { item: Detail }) {
  const [second, setSecond] = useState(false);
  const [index, setIndex] = useState(0);
  const phases = item.content.proposal?.phases ?? [];
  const names = Object.keys(item.preview ?? {});
  const questions = item.preview?.[names[second ? 1 : 0]];
  const question = questions?.[second ? index : 0];
  return <>
    <div className="studio-switch" role="group" aria-label="预览考生阶段">
      {phases.map((phase, i) => <button key={phase.title} aria-pressed={second === !!i}
        onClick={() => setSecond(!!i)}>{'阶段' + (i ? '二' : '一')} · {phase.title}</button>)}
    </div>
    <small>{phases[second ? 1 : 0]?.capabilities.map(k => capabilities[k] ?? k).join('、')}</small>
    {second && questions && questions.length > 1 && <div className="studio-switch">
      {questions.map((q, i) => <button key={q.id} aria-pressed={index === i} onClick={() => setIndex(i)}>第 {i + 1} 问</button>)}
    </div>}
    {question && <article className="studio-markdown">
      <h3>{question.title}</h3><div dangerouslySetInnerHTML={renderMarkdown(question.body, true)} />
      {second && <div className="studio-answer-blank">{item.kind === 'code_review' ?
        '审阅结论与结构化报告 · 位置、触发条件、实际行为、预期行为和根因' : '在这里填写文字答案 · 每问最多 1500 字符'}</div>}
    </article>}
    <details><summary>考试文件 · {item.content.scope?.files.length}</summary>
      <div className="studio-file-list">{item.content.scope?.files.map(p => <code key={p}>{p}
        <small>{!second && item.content.scope?.writable.includes(p) ? '可编辑' : '只读'}</small>
      </code>)}{item.content.document?.tests && <code>tests/test_public.py <small>平台提供 · 只读</small></code>}</div>
    </details>
  </>;
}

function Rubric({ content }: { content: Content }) {
  const doc = content.document!;
  return <>
    <div className="studio-aside-note"><WorkspaceIcon name="lock" /><div>
      <strong>以下内容不向考生开放</strong><p>{doc.tests ? '客观测试 70 分 · 冻结问答 20 分 · 过程 10 分' : '本题的独立评分项合计 100 分'}</p>
    </div></div>
    {doc.tests && <details open><summary>客观测试 · 70 分</summary>
      {doc.tests.criteria.map(c => <p key={c.key}><strong>{c.max} 分</strong> {c.name} · {c.public ? '公开' : '私有'}{c.core ? ' · 核心' : c.regression ? ' · 回归' : ''}</p>)}
      {doc.tests.cap_basis && <p>封顶依据 {doc.tests.cap_basis}</p>}
      <details><summary>检查步骤与预期</summary><pre>{pretty(doc.tests)}</pre></details>
      {Object.entries(content.variants).map(([k, v]) => <details key={k}><summary>{k === 'reference' ? '参考实现' : '部分实现'}</summary>
        {Object.entries(v).map(([path, text]) => <div key={path}><code>{path}</code><pre>{text}</pre></div>)}</details>)}
    </details>}
    {doc.questions.map((q, i) => <details key={i} open={i === 0}>
      <summary>{i + 1}. {q.title} · {q.marks.reduce((s, m) => s + m.points, 0)} 分</summary>
      <p className="studio-preline">{q.reference}</p>
      {q.marks.map(m => <div className="studio-mark" key={m.key}>
        <strong>{m.points} 分</strong><div>{m.anchor}
          <small>{m.refs.map(r => doc.sources[r].path + ' L' + doc.sources[r].start).join(' · ')}{m.evidence_required && ' · 需要作答证据'}</small></div>
      </div>)}
      {(q.sample || q.findings) && <details><summary>试考作答</summary><pre>{q.sample || pretty(q.findings)}</pre></details>}
      {q.checks.length > 0 && <details><summary>可执行行为检查</summary><pre>{pretty(q.checks)}</pre></details>}
    </details>)}
    <details><summary>Skill 必备信息</summary>
      {Object.entries(doc.fields).sort(([a], [b]) => a.localeCompare(b)).map(([id, field]) =>
        <div key={id} className="studio-field"><strong>{id} {fieldTitles[id]} · {field.source}</strong>
          <p>{field.value}</p><small>{field.refs.join('、')}</small></div>)}
    </details>
  </>;
}

export function ReviewRecord({ title, review }: { title: string; review: Review }) {
  return <section className="studio-review" data-verdict={review.verdict}>
    <h3>{title}<span>{review.verdict}</span></h3>
    <p>{review.conclusion}</p>
    {review.issues.length > 0 && <ul>{review.issues.map((issue, i) => <li key={i}>{issue}</li>)}</ul>}
    <small>已审核 {review.fields.join('、')} · 证据 {review.refs.join('、')}</small>
  </section>;
}

function Evidence({ proof }: { proof: Proof }) {
  const behavior = proof.behavior;
  return <>
    <ReviewRecord title="交付前独立复审" review={proof.review} />
    {behavior.mode === 'static' ? <div className="studio-problem">{behavior.note}</div>
      : behavior.mode === 'observations' ? <section className="studio-review"><h3>源码行为实测</h3>
        <p>{behavior.reconciliation
          ? '所有用例的实测结果都与草稿一致。初次推演有分歧的用例已再次运行，并逐项复核源码。'
          : '独立推演、实测和题目的预期逐项一致。'}</p>
        {behavior.results.checks.map(c => {
          const correction = behavior.reconciliation?.[c.key];
          const reference = correction ?? proof.citations?.[c.key];
          return <details key={c.key} open><summary>{correction && '已复核 · '}{c.key}</summary>
            {reference && <>
              <p>{reference.basis}</p>
              <code>{reference.citation.path} · L{reference.citation.start}–{reference.citation.end}</code>
              <pre>{reference.citation.quote}</pre>
            </>}
            <small>{correction ? '两次实测输出一致' : '实际输出'}</small><pre>{pretty(c.actual)}</pre>
            {correction && <details><summary>查看初次推演的分歧</summary>
              <p>{proof.citations?.[c.key]?.basis}</p>
              <pre>{pretty(behavior.predictions?.[c.key])}</pre>
            </details>}
          </details>;
        })}
      </section> : <section className="studio-review"><h3>真实对照评测 · 70 分</h3>
        {behavior.results.map((r, i) => <details key={i}><summary>{['未实现基线', '部分实现', '参考实现'][i]} · {r.score} 分</summary>
          {r.groups.map(group => <p key={group.key}>{group.name} · {group.score}/{group.max} · {group.passed ? '通过' : '未通过'}</p>)}
          {r.observations && <details><summary>实测输出</summary><pre>{pretty(r.observations)}</pre></details>}
        </details>)}
      </section>}
    {!!proof.trials?.length && <section className="studio-review"><h3>试考回执</h3>
      {proof.trials.map(t => <details key={t.sample}>
        <summary>{samples[t.sample]} · {t.total} 分 · {t.locked ? '已锁定' : '待核实'}</summary>
        <p>主观题 {t.answers} 分{t.objective !== null && '，客观测试 ' + t.objective + ' 分，过程 ' + t.process + ' 分'}</p>
        <small>回执摘要</small><code>{t.receipt}</code><small>独立评分规则</small><code>{t.rule}</code>
      </details>)}
    </section>}
    <details><summary>版本与环境摘要</summary>
      <small>候选版本</small><code>{proof.release_hash}</code><small>镜像</small><code>{proof.image}</code>
      <small>凭据</small><code>{proof.hash}</code>
    </details>
  </>;
}

function Sources({ item, expire }: { item: Detail; expire: () => void }) {
  const [file, setFile] = useState<{ path: string; content: string; start: number; end: number }>();
  const [error, setError] = useState('');
  const scope = item.content.scope!;
  const refs = item.content.document?.sources ?? item.content.proposal?.sources;
  async function read(ref: Line) {
    setError('');
    try {
      const data = await studioRequest<{ content: string }>(item.task_id, '/sources/' + scope.id + '/file?path=' + encodeURIComponent(ref.path));
      setFile({ ...ref, content: data.content });
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) expire();
      else setError('暂时读不到该文件，请稍后重新打开。');
    }
  }
  return <>
    <div className="studio-info"><strong>{scope.repository}</strong><code>{scope.version}</code>
      <small>{scope.files.length} 个可读 · {scope.writable.length} 个允许编辑</small>
      {scope.reference && <small>私有修复对照 {scope.reference.version}</small>}</div>
    {error && <div role="alert">{error}</div>}
    {file && <div className="studio-code-view"><div className="studio-row"><code>{file.path}</code>
      <button onClick={() => setFile(undefined)}>收起</button></div>
      <pre>{file.content.split(/\r?\n/).map((line, i) => i + 1 < file.start - 8 || i + 1 > file.end + 8 ? null :
        <span key={i} data-hit={i + 1 >= file.start && i + 1 <= file.end}>{String(i + 1).padStart(4)} {line}{'\n'}</span>)}</pre>
    </div>}
    {refs ? Object.entries(refs).map(([id, ref]) => <article key={id}>
      <button className="studio-text" onClick={() => void read(ref)}>{id} · {ref.path} L{ref.start}–{ref.end}</button>
      <pre>{ref.quote}</pre></article>) : <p>分析后可查看逐条源码引用。</p>}
    {item.content.original && <details><summary>原始题包 · {item.content.original.item_key}</summary><pre>{item.content.original.markdown}</pre></details>}
  </>;
}

function History({ item, disabled, save, expire }: { item: Detail; disabled: boolean; save: Save; expire: () => void }) {
  const [version, setVersion] = useState<{ revision: number; content: Content }>();
  const [error, setError] = useState('');
  async function open(revision: number) {
    setError('');
    try { setVersion(await studioRequest(item.task_id, '/drafts/' + item.item_key + '/history/' + revision)); }
    catch (e) {
      if (e instanceof ApiError && e.status === 401) expire();
      else setError('读取历史修订失败，请重试。');
    }
  }
  const rows = version && ([
    ['考查目标', 'goal'], ['题型', 'kind'], ['源码范围', 'scope'], ['方案', 'proposal'],
    ['考官决定', 'decision'], ['题面与评分', 'document'], ['对照实现', 'variants'], ['对话', 'conversation'],
  ] as const).filter(([, k]) => pretty(version.content[k]) !== pretty(item.content[k]));
  return <>
    {error && <div role="alert">{error}</div>}
    {version && <section className="studio-compare">
      <div className="studio-row"><h3>第 {version.revision} 版与当前版</h3><button onClick={() => setVersion(undefined)}>收起</button></div>
      {rows?.length ? rows.map(([title, k]) => <details key={k}><summary>{title} 有变化</summary>
        <small>第 {version.revision} 版</small><pre>{pretty(version.content[k])}</pre>
        <small>当前版</small><pre>{pretty(item.content[k])}</pre></details>) : <p>关键材料相同。</p>}
      {!disabled && <button className="studio-accent" onClick={() => {
        if (window.confirm('将选中版本恢复为新修订，保留当前版历史并重新验证。继续吗？')) void save({ restore: version.revision });
      }}>恢复为新修订</button>}
    </section>}
    {item.history.map(h => <div className="studio-row studio-version" key={h.revision}>
      <div><strong>第 {h.revision} 版 · {reasons[h.reason] || h.reason}</strong><small>{minute(h.created_at)} · {short(h.digest)}</small></div>
      {h.revision === item.revision ? <small>当前</small> : <button onClick={() => void open(h.revision)}>对比</button>}
    </div>)}
  </>;
}

type Props = { item: Detail; save: Save; disabled: boolean; edit: () => void; expire: () => void };

export default function StudioMaterials({ item, save, disabled, edit, expire }: Props) {
  const [tab, setTab] = useState<Tab>(item.proof ? 'verify' : 'public');
  const data = item.content;
  const plan = !data.document && data.proposal;
  return <section className="studio-panel studio-materials">
    <header className="studio-row">
      <h2>题目材料 <small>{data.document ? item.draft_count ? `已出稿 ${item.draft_count} 次` : '当前稿' : '待起草'}</small></h2>
      {data.document && !disabled && <button className="studio-text" onClick={edit}><WorkspaceIcon name="edit" />编辑草稿</button>}
    </header>
    <div className="studio-tabs" role="group" aria-label="切换命题材料">
      {(Object.keys(tabs) as Tab[]).filter(k => !plan || (k !== 'marking' && k !== 'verify')).map(k =>
        <button key={k} aria-pressed={tab === k} onClick={() => setTab(k)}>{plan && k === 'public' ? '命题方案' : tabs[k]}</button>)}
    </div>
    <div className="studio-panel-body" key={tab}>
      {tab === 'public' && (plan ? <>
        <Visibility content={data} />
        <article className="studio-markdown">
          <h3>建议考点与取舍</h3>
          <div dangerouslySetInnerHTML={renderMarkdown(plan.suggestion || plan.summary || '', true)} />
        </article>
        {data.decision && <p className="studio-note studio-preline">最新要求 · {data.decision.text}</p>}
      </> : item.preview ? <Preview item={item} /> : <>
        <div className="studio-empty-materials"><WorkspaceIcon name="book" /><h3>等待起草</h3>
          <p>确认方案后，按考生实际看到的阶段预览题面。</p></div></>)}
      {tab === 'marking' && (data.document ? <Rubric content={data} /> : <p>草稿生成后，可核对逐问评分项、参考结论和试考作答。</p>)}
      {tab === 'verify' && <>
        {item.proof && <Evidence proof={item.proof} />}
        {data.preliminary && <ReviewRecord title="起草前独立复审" review={data.preliminary} />}
        {!item.proof && <p>当前修订尚未完成交付验证。修改后需要重新验证。</p>}
      </>}
      {tab === 'sources' && (data.scope ? <Sources item={item} expire={expire} /> : <p>请先选择源码快照。</p>)}
      {tab === 'history' && <History item={item} disabled={disabled} save={save} expire={expire} />}
    </div>
  </section>;
}
