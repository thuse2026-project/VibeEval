import { useState } from 'react';
import { WorkspaceIcon } from '../../shared/components/WorkspaceIcon';
import { renderMarkdown } from '../../shared/markdown';
import { ApiError } from '../../shared/api';
import { minute } from './roomModel';
import { Outline } from './StudioDiscussion';
import { ContrastReview, ExecutionTrace, FactReview } from './StudioFacts';
import { confirmedPlan, samples, short, studioRequest, type Content, type Detail, type Line, type Proof, type Review, type Save } from './studioModel';

const tabs = { public: '考生预览', marking: '私有评分', verify: '验证与审核', sources: '源码依据', history: '修订' };
type Tab = keyof typeof tabs;
type View = { tab: Tab; second: boolean; index: number };

// Keep navigation across consultation and refresh. Never put exam content,
// replies or the examiner's consent in browser storage.
function useMaterialView(item: Detail) {
  const key = ['authoring-view', item.task_id, item.item_key].join('/');
  const version = [item.revision, item.digest, item.proof?.hash].join('/');
  const [view, set] = useState<View>(() => {
    const verify = item.proof && (!item.discussions || item.proof.trials || item.stage === 'blocked');
    const scopeOnly = item.content.scope && !item.content.proposal && !item.content.document;
    const unresolved = item.content.document?.questions.findIndex((_, i) =>
      item.proof?.verification?.questions['q' + (i + 1)]?.verdict === '需修订') ?? -1;
    const initial: View = { tab: verify ? 'verify' : scopeOnly ? 'sources' : 'public', second: false, index: Math.max(0, unresolved) };
    try {
      const saved = JSON.parse(sessionStorage.getItem(key) || 'null');
      if (saved?.version === version && item.preview && item.content.document &&
          typeof saved.tab === 'string' && Object.hasOwn(tabs, saved.tab) && Number.isInteger(saved.index) && saved.index >= 0 &&
          saved.index < item.content.document.questions.length) {
        return { tab: saved.tab, second: saved.second === true, index: saved.index };
      }
    } catch { /* Storage is optional. */ }
    return initial;
  });
  function change(patch: Partial<View>) {
    const next = { ...view, ...patch };
    set(next);
    try { sessionStorage.setItem(key, JSON.stringify({ ...next, version })); }
    catch { /* Continue with this tab's in-memory state. */ }
  }
  return { view, change };
}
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

function Preview({ item, view: { second, index }, change }: { item: Detail } & ReturnType<typeof useMaterialView>) {
  const phases = item.content.proposal?.phases ?? [];
  const names = Object.keys(item.preview ?? {});
  const questions = item.preview?.[names[second ? 1 : 0]];
  const question = questions?.[second ? index : 0];
  const firstHeading = question?.body.match(/^\s*#{1,6}\s+([^\r\n]+)/)?.[1]?.trim();
  return <>
    <div className="studio-switch" role="group" aria-label="预览考生阶段">
      {phases.map((phase, i) => <button key={phase.title} aria-pressed={second === !!i}
        onClick={() => change({ second: !!i })}>{'阶段' + (i ? '二' : '一')} · {phase.title}</button>)}
    </div>
    <small>{phases[second ? 1 : 0]?.capabilities.map(k => capabilities[k] ?? k).join('、')}</small>
    {second && questions && questions.length > 1 && <div className="studio-switch">
      {questions.map((q, i) => <button key={q.id} aria-pressed={index === i} onClick={() => change({ index: i })}>第 {i + 1} 问</button>)}
    </div>}
    {question && <article className="studio-markdown">
      {firstHeading !== question.title && <h3>{question.title}</h3>}
      <div dangerouslySetInnerHTML={renderMarkdown(question.body, true)} />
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

function Rubric({ content, index }: { content: Content; index: number }) {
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
    {doc.questions.map((q, i) => <details key={i} open={i === index}>
      <summary>{i + 1}. {q.title} · {q.marks.reduce((s, m) => s + m.points, 0)} 分</summary>
      <div className="studio-markdown" dangerouslySetInnerHTML={renderMarkdown(q.reference, true)} />
      {q.marks.map(m => <div className="studio-mark" key={m.key}>
        <strong>{m.points} 分</strong><div><div className="studio-markdown" dangerouslySetInnerHTML={renderMarkdown(m.anchor, true)} />
          <small>{m.refs.map(r => doc.sources[r].path + ' L' + doc.sources[r].start + '–' + doc.sources[r].end).join(' · ')}{m.evidence_required && ' · 需要作答证据'}</small></div>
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
    <div className="studio-markdown" dangerouslySetInnerHTML={renderMarkdown(review.conclusion, true)} />
    {review.issues.length > 0 && <ul>{review.issues.map((issue, i) => <li key={i} className="studio-markdown" dangerouslySetInnerHTML={renderMarkdown(issue, true)} />)}</ul>}
    {!!review.fields.length && <details><summary>已审核 {review.fields.length} 项 · 引用 {review.refs.length} 处源码</summary>
      <small>{review.fields.map(field => fieldTitles[field] || field).join('、')}</small>
      <small>证据编号 {review.refs.join('、')}</small>
    </details>}
  </section>;
}

function outputs(rows?: unknown[]) {
  if (!rows) return '无记录';
  return rows.map(value => {
    if (value && typeof value === 'object') {
      if ('raised' in value) return '抛出 ' + String(value.raised);
      if ('value' in value) return JSON.stringify(value.value);
    }
    return JSON.stringify(value);
  }).join(' → ');
}

function UnresolvedChecks({ item }: { item: Detail }) {
  const checks = item.content.document?.questions.flatMap((q, i) =>
    q.checks.map(c => ({ ...c, question: i + 1 }))) ?? [];
  return <section className="studio-review">
    <h3>独立复核未通过</h3>
    <p>草稿预期和两次实测一致，独立推演得出了不同的结果。复核未能解释分歧，当前稿不能入库。</p>
    {item.disputed_checks?.map(row => {
      const test = checks.find(c => c.key === row.key);
      return test && <details key={row.key} open>
        <summary>第 {test.question} 问 · {test.name}</summary>
        <dl className="studio-results">
          <dt>草稿预期</dt><dd><code>{outputs(test.expected)}</code></dd>
          <dt>独立推演</dt><dd><code>{outputs(row.predicted)}</code></dd>
          <dt>固定源码实测</dt><dd><code>{outputs(row.actual)}</code></dd>
          <dt>独立环境复跑</dt><dd><code>{outputs(row.repeated)}</code></dd>
        </dl>
        <details><summary>{test.python ? '查看 Python 验证代码' : '查看用例'}</summary><pre>{test.python ?? pretty(test.steps)}</pre></details>
      </details>;
    })}
  </section>;
}

function Evidence({ proof, content, index, select }: { proof: Proof; content: Content; index: number; select: (i: number) => void }) {
  const behavior = proof.behavior;
  const checks = content.document?.questions.flatMap((q, i) =>
    q.checks.map(c => ({ ...c, question: i + 1 }))) ?? [];
  const staticQuestions = content.document?.questions.flatMap((q, i) => q.checks.length ? [] : [i + 1]) ?? [];
  return <>
    {!proof.verification?.profile && <ReviewRecord title={proof.review.fields.length ? '交付前独立复审' : '逐项审核未通过'} review={proof.review} />}
    <FactReview proof={proof} content={content} index={index} select={select} />
    {behavior.mode === 'static' ? <div className="studio-problem">{behavior.note}</div>
      : behavior.mode === 'observations' ? <section className="studio-review"><h3>源码行为实测 · {behavior.results.checks.length} 条</h3>
        <p>{behavior.reconciliation && Object.keys(behavior.reconciliation).length
          ? '所有用例的实测结果都与草稿一致。初次推演有分歧的用例已再次运行，并逐项复核源码。'
          : behavior.predictions ? '独立推演、实测和题目的预期逐项一致。' : '固定源码实测结果与草稿预期一致。'}</p>
        {staticQuestions.length > 0 && <p className="studio-note">第 {staticQuestions.join('、')} 问仅审阅源码，没有运行用例。</p>}
        {behavior.results.checks.map(c => {
          const test = checks.find(row => row.key === c.key);
          const correction = behavior.reconciliation?.[c.key];
          const reference = correction ?? proof.citations?.[c.key];
          const trace = behavior.transitions?.[c.key];
          const prefix = test ? '第 ' + test.question + ' 问 · ' : '';
          return <details key={c.key} open={!proof.verification || test?.question === index + 1}><summary>{!test?.name?.startsWith(prefix) && prefix}{test?.name ?? c.key}{correction && ' · 有分歧，已复核'}</summary>
            <dl className="studio-results">
              {behavior.initial_expectations?.[c.key] && outputs(behavior.initial_expectations[c.key]) !== outputs(test?.expected) &&
                <><dt>起草前预判</dt><dd><code>{outputs(behavior.initial_expectations[c.key])}</code></dd></>}
              <dt>草稿预期</dt><dd><code>{outputs(test?.expected)}</code></dd>
              {behavior.predictions?.[c.key] && <><dt>独立推演</dt><dd><code>{outputs(behavior.predictions[c.key])}</code></dd></>}
              <dt>固定源码实测</dt><dd><code>{outputs(c.actual)}</code></dd>
            </dl>
            <ExecutionTrace rows={behavior.execution?.[c.key]} />
            {!reference && test?.python && <details><summary>查看验证代码</summary><pre>{test.python}</pre></details>}
            {!!trace?.length && <details className="studio-trace">
              <summary>查看调用过程 · {trace.length} 次</summary>
              <p>平台在独立环境重跑，全部输出与常规实测一致。下方列出首个字符串参数的变化和实际返回位置。</p>
              {trace.map(row => <div key={row.step}>
                <strong>步骤 {row.step} · <code>{row.call}</code></strong>
                <dl className="studio-results">
                  <dt>传入 {row.parameter}</dt><dd><code>{JSON.stringify(row.input)}</code></dd>
                  {row.after_line.map(([line, value], i) => <div className="studio-trace-step" key={i}>
                    <dt>第 {line} 行后</dt><dd><code>{JSON.stringify(value)}</code>
                      {row.changed_by?.[line] && <><br /><code>{row.changed_by[line]}</code></>}</dd>
                  </div>)}
                  {row.substitutions?.map(rule => <div className="studio-trace-step" key={rule.line}>
                    <dt>第 {rule.line} 行替换</dt><dd>
                      <code>{rule.pattern}</code> → <code>{rule.replacement || '空字符串'}</code>
                      <br />{rule.changed ? '替换后的值有变化' : '执行后值不变'}
                    </dd>
                  </div>)}
                  {row.table_entry && <><dt>匹配的表项</dt><dd>第 {row.table_entry.line} 行
                    {row.table_entry.position && <> · 表中第 {row.table_entry.position} 项，共 {row.table_entry.total} 项</>}
                    <br /><code>{row.table_entry.source}</code></dd></>}
                  <dt>返回位置</dt><dd>第 {row.return_line} 行{row.returned !== undefined && <> · <code>{JSON.stringify(row.returned)}</code></>}</dd>
                </dl>
              </div>)}
            </details>}
            {reference && <>
              <small>{correction ? '分歧复核说明' : '独立推演依据'}</small>
              <div className="studio-markdown" dangerouslySetInnerHTML={renderMarkdown(reference.basis, true)} />
              <code>{reference.citation.path} · L{reference.citation.start}–{reference.citation.end}</code>
              <details><summary>查看源码摘录和用例</summary><pre>{reference.citation.quote}</pre>
                <pre>{test?.python ?? pretty(test?.steps)}</pre></details>
            </>}
            {correction && <small>两次实测输出一致</small>}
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
    {content.document && <ContrastReview proof={proof} document={content.document} />}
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
  async function read(ref: Pick<Line, 'path' | 'start' | 'end'>) {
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
      <pre key={file.path + ':' + file.start}>{file.start === 0 ? file.content.split(/\r?\n/).map((line, i) => String(i + 1).padStart(4) + ' ' + line).join('\n') :
        file.content.split(/\r?\n/).map((line, i) => i + 1 < file.start - 8 || i + 1 > file.end + 8 ? null :
          <span key={i} data-hit={i + 1 >= file.start && i + 1 <= file.end}>{String(i + 1).padStart(4)} {line}{'\n'}</span>)}</pre>
    </div>}
    <details open={!refs}><summary>考生可见的仓库文件 · {scope.files.length}</summary>
      <div className="studio-scope-files">{scope.files.map(path => <button key={path} className="studio-text"
        onClick={() => void read({ path, start: 0, end: 0 })}>
        <code>{path}</code><small>{scope.writable.includes(path) ? '可编辑' : '只读'}</small>
      </button>)}</div>
    </details>
    {refs && <p className="studio-note">以下为源码摘录，每处最多 300 字符。点击文件和行号查看完整选段。</p>}
    {refs ? Object.entries(refs).map(([id, ref]) => <article key={id}>
      <button className="studio-text" onClick={() => void read(ref)}>{id} · {ref.path} L{ref.start}–{ref.end}</button>
      <pre>{ref.quote}</pre></article>) : <p className="studio-note">点击文件可先查看内容。Agent 只会阅读已选的源码，分析后会在这里列出命题依据。</p>}
    {item.content.original && <details><summary>原始题包 · {item.content.original.item_key}</summary><pre>{item.content.original.markdown}</pre></details>}
  </>;
}

function Changes({ from, to }: { from: Content; to: Content }) {
  const older = from.document;
  const newer = to.document;
  if (!older || !newer) return <p>{older || newer ? '所选版本与当前版中，只有一版已生成题目。' : '两个版本均未起草。'}</p>;
  const fields = [
    ['title', '标题'], ['body', '题干'], ['reference', '参考答案'], ['sample', '试考回答'],
    ['findings', '审阅发现'], ['marks', '评分点'], ['checks', '验证用例'],
  ] as const;
  const changed = newer.questions.flatMap((q, i) => {
    const before = older.questions[i];
    const updated = fields.filter(([key]) => pretty(q[key]) !== pretty(before?.[key]));
    return updated.length ? [{ i, q, before, updated }] : [];
  });
  return <section className="studio-diff">
    {older.first !== newer.first && <p>第一阶段考生材料有改动。</p>}
    {older.questions.length !== newer.questions.length && <p>小问数量从 {older.questions.length} 改为 {newer.questions.length}。</p>}
    {changed.map(({ i, q, before, updated }) => <details key={i} open={changed.length === 1}>
      <summary>第 {i + 1} 问 · {updated.map(([, label]) => label).join('、')}</summary>
      {updated.map(([field, label]) => <div key={field}>
        <strong>{label}</strong>
        {[before?.[field], q[field]].map((value, j) => <div key={j}>
          <small>{j ? '当前版' : '所选版本'}</small>
          {typeof value === 'string' ? <p className="studio-preline">{value}</p> : <pre>{pretty(value ?? '无')}</pre>}
        </div>)}
      </div>)}
    </details>)}
    {!changed.length && older.questions.length === newer.questions.length && <p>各问题干、参考答案、评分与用例相同。</p>}
    {changed.length > 0 && changed.length < newer.questions.length && <p>其余 {newer.questions.length - changed.length} 问未更改。</p>}
  </section>;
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
    ['考官决定', 'decision'], ['执行方案', 'adjustment'], ['题面与评分', 'document'], ['对照实现', 'variants'], ['对话', 'conversation'],
  ] as const).filter(([, k]) => pretty(version.content[k]) !== pretty(item.content[k]));
  return <>
    {error && <div role="alert">{error}</div>}
    {version && <section className="studio-compare">
      <div className="studio-row"><h3>第 {version.revision} 版与当前版</h3><button onClick={() => setVersion(undefined)}>收起</button></div>
      {version.content.decision?.text && <p>当时的要求 · {version.content.decision.text}</p>}
      <Changes from={version.content} to={item.content} />
      {rows?.length ? <details><summary>查看完整字段变化</summary>{rows.map(([title, k]) => <details key={k}><summary>{title} 有变化</summary>
        <small>第 {version.revision} 版</small><pre>{pretty(version.content[k])}</pre>
        <small>当前版</small><pre>{pretty(item.content[k])}</pre></details>)}</details> : <p>关键材料相同。</p>}
      {!disabled && <button className="studio-accent" onClick={() => {
        if (window.confirm('恢复为新修订并保留当前版历史。若所选草稿已有通过的方案审核，系统会重新验证。继续吗？')) void save({ restore: version.revision });
      }}>恢复为新修订</button>}
    </section>}
    {item.history.map(h => <div className="studio-row studio-version" key={h.revision}>
      <div><strong>第 {h.revision} 版 · {reasons[h.reason] || h.reason}</strong><small>{minute(h.created_at)} · {short(h.digest)}</small></div>
      {h.revision === item.revision ? <small>当前</small> : <button onClick={() => void open(h.revision)}>对比</button>}
    </div>)}
  </>;
}

type Props = { item: Detail; save: Save; disabled: boolean; edit: () => void; expire: () => void; allChecks: boolean };

export default function StudioMaterials({ item, save, disabled, edit, expire, allChecks }: Props) {
  const { view, change } = useMaterialView(item);
  const { tab } = view;
  const data = item.content;
  const plan = !data.document && confirmedPlan(item);
  const scopeOnly = !data.document && !plan && !!data.scope;
  const previews = item.job?.revision === item.revision && !data.document ? item.job.probe_preview ?? [] : [];
  return <section className="studio-panel studio-materials">
    <header className="studio-row">
      <h2>题目材料 <small>{data.document ? item.draft_count ? `已出稿 ${item.draft_count} 次` : '当前稿' : scopeOnly ? '版本已固定' : '待起草'}</small></h2>
      {data.document && !disabled && <button className="studio-text" onClick={edit}><WorkspaceIcon name="edit" />编辑草稿</button>}
    </header>
    <div className="studio-tabs" role="group" aria-label="切换命题材料">
      {(Object.keys(tabs) as Tab[]).filter(k => data.document || (k !== 'marking' && k !== 'verify' && !(scopeOnly && k === 'public'))).map(k =>
        <button key={k} aria-pressed={tab === k} onClick={() => change({ tab: k })}>{plan && k === 'public' ? '命题方案' : scopeOnly && k === 'sources' ? '源码范围' : tabs[k]}</button>)}
    </div>
    <div className="studio-panel-body" key={tab}>
      {tab === 'public' && (plan ? <>
        {!!previews.length && <section className="studio-measures">
          <h3>已试跑 {previews.length} 问</h3>
          <p>以下是固定源码的试跑记录，正式题面、参考答案和评分仍需核验。</p>
          {previews.map(entry => <details key={entry.question}>
            <summary>第 {entry.question} 问 · {entry.results.length} 项观测</summary>
            <pre>{entry.python}</pre>
            <ol>{entry.results.map((row, i) => <li key={i}><code>{'raised' in row
              ? '抛出 ' + row.raised : JSON.stringify(row.value)}</code></li>)}</ol>
          </details>)}
        </section>}
        {item.needs_replan && <p className="studio-note">旧方案仅供对照，题号可能与要求不符。</p>}
        {data.decision && <p className="studio-note studio-preline">{item.retain_original_topics
          ? '已保留原提纲。每一问都将用固定源码实测。' : '最新要求 · ' + data.decision.text}</p>}
        {data.decision?.amend && data.decision.approved_revision === item.revision ? <>
          <p>已保存补充要求，未提到的内容沿用原方案。</p>
          <details><summary>查看调整前的方案</summary><Outline plan={plan} all={data.decision?.require_checks} /></details>
        </> : <><Outline plan={plan} all={allChecks || data.decision?.require_checks} />
        {!plan.outline?.length && <article className="studio-markdown">
          <h3>建议考点与取舍</h3>
          <div dangerouslySetInnerHTML={renderMarkdown(plan.suggestion || plan.summary || '', true)} />
        </article>}</>}
        <Visibility content={data} />
      </> : item.preview ? <Preview item={item} view={view} change={change} /> : <>
        <div className="studio-empty-materials"><WorkspaceIcon name="book" /><h3>等待起草</h3>
          <p>确认方案后，按考生实际看到的阶段预览题面。</p></div></>)}
      {tab === 'marking' && (data.document ? <Rubric content={data} index={view.index} /> : <p>草稿生成后，可核对逐问评分项、参考结论和试考作答。</p>)}
      {tab === 'verify' && <>
        {item.proof && <Evidence proof={item.proof} content={data} index={view.index} select={index => change({ index, second: true })} />}
        {!item.proof && !!item.disputed_checks?.length && <UnresolvedChecks item={item} />}
        {!item.proof && !item.disputed_checks?.length && data.document?.questions.some(q => q.checks.some(c => c.python)) &&
          <section className="studio-review">
            <h3>Python 验证用例</h3>
            <p>以下为当前草稿的验证代码与预期。验证完成后可核对固定源码实测结果和独立审核结论。</p>
            {data.document.questions.flatMap((q, i) => q.checks.filter(c => c.python).map(c =>
              <details key={c.key}>
                <summary>第 {i + 1} 问 · {q.title}{q.checks.length > 1 ? ' · ' + c.key : ''}</summary>
                <pre>{c.python}</pre>
                <dl className="studio-results"><dt>草稿预期</dt><dd><code>{outputs(c.expected)}</code></dd></dl>
              </details>))}
          </section>}
        {data.preliminary && <ReviewRecord title={data.preliminary.method === 'platform' ? '起草前平台检查' : '起草前独立复审'} review={data.preliminary} />}
        {!item.proof && !item.disputed_checks?.length && <p>当前修订尚未完成交付验证。修改后需要重新验证。</p>}
      </>}
      {tab === 'sources' && (data.scope ? <Sources item={item} expire={expire} /> : <p>请先选择源码快照。</p>)}
      {tab === 'history' && <History item={item} disabled={disabled} save={save} expire={expire} />}
    </div>
  </section>;
}
