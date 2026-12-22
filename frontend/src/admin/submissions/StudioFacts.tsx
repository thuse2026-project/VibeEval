import { renderMarkdown } from '../../shared/markdown';
import type { CallEvidence, Content, Proof, QuestionEvidence } from './studioModel';

function Text({ value }: { value: string }) {
  return <div className="studio-markdown" dangerouslySetInnerHTML={renderMarkdown(value, true)} />;
}

function Excerpt({ id, sheet }: { id: string; sheet: QuestionEvidence }) {
  const observed = sheet.observations[id];
  const label = observed ? '实测 ' + observed.position : sheet.reference[id] ? '参考答案' : '试考作答';
  const output = observed?.actual;
  return <div className="studio-excerpt">
    <dt>{label}</dt>
    <dd>{observed ? <code>{JSON.stringify(output && typeof output === 'object' && 'value' in output ? output.value : output)}</code> :
      <Text value={sheet.reference[id] ?? sheet.sample[id]} />}</dd>
  </div>;
}

function ContainerReferences({ rows }: { rows: NonNullable<CallEvidence['references']> }) {
  const label = (n: number | null) => n === null ? '—' : '对象 ' + n;
  return <details>
    <summary>查看容器引用关系</summary>
    <p>同一步里编号相同表示指向同一对象。横线表示未记录。不同步骤的编号不能直接比较。</p>
    <table className="studio-refs">
      <thead><tr><th scope="col">位置</th><th scope="col">调用前</th><th scope="col">调用后</th></tr></thead>
      <tbody>{rows.map(([[root, ...path], before, after]) => {
        const name = root === '@' ? '返回值' : root.startsWith('#') ? '参数 ' + root.slice(1) : root.slice(1);
        return <tr key={JSON.stringify([root, ...path])}>
          <th scope="row"><code>{name}{path.map(part => '[' + JSON.stringify(part) + ']').join('')}</code></th>
          <td>{label(before)}</td><td>{before !== null && after !== null && before !== after ?
            <strong>{label(after)}（已替换）</strong> : label(after)}</td>
        </tr>;
      })}</tbody>
    </table>
  </details>;
}

export function ExecutionTrace({ rows }: { rows?: CallEvidence[] }) {
  if (!rows?.length) return null;
  return <details>
    <summary>查看执行位置与参数变化</summary>
    <p>复跑输出与实测一致。行号按每个文件首次执行到该行的顺序排列，重复执行的行只列一次。</p>
    {rows.map(({ step, lines, arguments: args, references }) => <div className="studio-run-path" key={step}>
      <strong>步骤 {step}</strong>
      {Object.entries(lines).map(([path, visits]) => <div key={path}>
        <small>{path}</small><code>{visits.map(n => 'L' + n).join(' → ')}</code>
      </div>)}
      {Object.entries(args).map(([id, arg]) => <p key={id}>第 {id} 个参数{arg.changed ? '的内容发生了变化' : '前后内容相同'}{arg.returned && '，返回的是这个对象本身'}。</p>)}
      {!!references?.length && <ContainerReferences rows={references} />}
    </div>)}
  </details>;
}

export function FactReview({ proof, content, index, select }: {
  proof: Proof; content: Content; index: number; select: (i: number) => void;
}) {
  const doc = content.document;
  const verified = proof.verification;
  if (!verified || !doc) return null;
  const reused = verified.reused.filter(key => /^q[1-5]$/.test(key));
  const changed = Object.keys(verified.questions).filter(key => !reused.includes(key));
  const numbers = (keys: string[]) => keys.map(k => k.slice(1)).join('、');
  const retained = proof.behavior.mode === 'observations' ? proof.behavior.reused_cases?.length : 0;
  if (verified.profile) return <section className="studio-review studio-facts" data-verdict={proof.review.verdict}>
    <h3>{reused.length ? '增量审核' : '独立审核'}<span>{proof.review.verdict}</span></h3>
    {reused.length ? <p>{!!changed.length && <>本次独立审核第 {numbers(changed)} 问。</>}第 {numbers(reused)} 问的材料和要求未变，已核对并沿用审核记录。</p> :
      <p>审核员已读取固定源码，核对 {Object.keys(verified.questions).length} 问的题意、答案、验证依据和评分规则。</p>}
    {!!retained && <p>{retained} 组程序、源码与运行环境未变，已核对并沿用实测及复跑记录。</p>}
    {Object.entries(verified.questions).map(([id, sheet]) => {
      const requirement = content.question_requirements?.[id];
      if (!sheet.alignment || !requirement) return null;
      return <details key={id}>
        <summary>第 {id.slice(1)} 问 · 你的要求与审核依据</summary>
        {[requirement.topic, ...(requirement.updates ?? [])].map((line, i) => line && <p className="studio-note studio-preline" key={i}>{line}</p>)}
        <Text value={sheet.alignment.replace(/\bo(\d+)\b/g, '实测 $1').replace(/\bm(\d+)\b/g, '评分点 $1')} />
      </details>;
    })}
    {proof.review.issues.map((issue, i) => <Text key={i} value={issue} />)}
    {!!proof.review.warnings?.length && <details open><summary>供考官判断 · {proof.review.warnings.length} 条</summary>
      {proof.review.warnings.map((issue, i) => <Text key={i} value={issue} />)}</details>}
    <small>独立审核 · {verified.models.audit}</small>
  </section>;
  const key = 'q' + (index + 1);
  const sheet = verified.questions[key];
  const assignment = proof.assignments?.[key];
  const part = doc.questions[index];
  if (!sheet || !part) return null;
  const { independent, marks, verdict } = sheet;
  const line = independent.evidence;
  const count = Object.values(verified.questions).reduce((n, q) => n + Object.keys(q.marks).length, 0);
  const total = doc.questions.reduce((n, q) => n + q.marks.length, 0);
  return <section className="studio-review studio-facts" data-verdict={count === total ? '通过' : '需核实'}>
    <h3>逐问核对<span>已核对 {count} / {total} 个评分点</span></h3>
    {doc.questions.length > 1 && <div role="group" aria-label="选择核对的小问" className="studio-switch">
      {doc.questions.map((_, i) => <button key={i} aria-pressed={i === index} onClick={() => select(i)}>
        第 {i + 1} 问{verified.questions['q' + (i + 1)]?.verdict === '需修订' && ' · 待修订'}
      </button>)}
    </div>}
    <div key={key}>
      <h4>{part.title}</h4>
      <strong>{verdict === '一致' ? '独立解与题稿相符' : verdict === '需修订' ? '审核发现需要修订的内容' : '独立解有误，已核对源码'}</strong>
      <Text value={sheet.basis} />
      {assignment && <details>
        <summary>题面如何落实考点</summary>
        <small>作答要求原文</small><Text value={assignment.demand} />
        <small>审核者对照考点和题面的说明</small><Text value={assignment.alignment} />
      </details>}
      {!!sheet.rechecks?.length && <details>
        <summary>查看中断后重新核对的疑点 · {sheet.rechecks.length}</summary>
        {sheet.rechecks.map(({ question, answer }, i) => <div key={i}>
          <small>上次审核中断时尚未证实的疑点</small><Text value={question} />
          <small>本次独立复核的依据</small><Text value={answer} />
        </div>)}
      </details>}
      {sheet.dispute && sheet.resolution && <details>
        <summary>查看争议与独立复核依据</summary>
        <small>先前的审核意见</small>
        {sheet.dispute.objections.map((objection, i) => <Text value={objection} key={i} />)}
        <small>作者保留原文的依据</small><Text value={sheet.dispute.response.basis} />
        <small>再次核对源码后的结论</small><Text value={sheet.resolution} />
      </details>}
      <details>
        <summary>只看考生材料的独立作答</summary>
        <Text value={independent.answer} />
        {independent.gap && <><small>独立解题时发现的疑问</small><Text value={independent.gap} /></>}
        <small>源码摘录 · {line.path} · L{line.start}{line.start !== line.end && '–' + line.end}</small><pre>{line.quote}</pre>
      </details>
      {part.marks.map(m => {
        const related = marks[m.key];
        if (!related) return null;
        return <details key={m.key} className="studio-fact">
          <summary>{m.points} 分 · {m.anchor.split('\x60').map((s, i) => i % 2 ? <code key={i}>{s}</code> : s)}</summary>
          <Text value={related.basis} />
          {related.conditions?.map((clause, i) => <div key={i} className="studio-excerpt">
            <small>附加判分条件</small><Text value={clause.text} />
            <small>审核依据</small><Text value={clause.basis} />
            <small>对应的参考答案</small><Text value={clause.reference} />
          </div>)}
          <small>{related.refs.map(ref => doc.sources[ref].path + ' L' + doc.sources[ref].start + '–' + doc.sources[ref].end).join(' · ')}</small>
          <dl>{related.items.map(id => <Excerpt key={id} id={id} sheet={sheet} />)}</dl>
        </details>;
      })}
    </div>
    <small>独立解题 {verified.models.solve} · 逐项审核 {verified.models.audit}</small>
    {!!verified.reused.length && <small>已复用并复核输入完全相同的{[...new Set(verified.reused.map(s => s === 'solve' ? '独立解答' : '逐项审核'))].join('、')}记录。</small>}
  </section>;
}

export function ContrastReview({ proof, document }: { proof: Proof; document: NonNullable<Content['document']> }) {
  const pair = proof.verification?.contrast;
  if (!pair) return null;
  const target = proof.trial_contrast;
  const standard = proof.verification?.profile === 'standard';
  const scores = (sample: string) => proof.trials?.find(t => t.sample === sample)?.scores;
  const result = (sample: string) => target ? scores(sample)?.[target.criterion] : undefined;
  // The trial varies one span. Report any collateral score movement without
  // inferring its cause or changing the locked grades.
  const baseline = scores('reference');
  const changes = target && baseline ? document.questions.flatMap((q, i) => q.marks.flatMap((mark, j) => {
    const key = 'q' + (i + 1) + '.' + mark.key;
    if (key === target.criterion || typeof baseline[key] !== 'number') return [];
    return ['equivalent', 'mistake'].flatMap(sample => {
      const after = scores(sample)?.[key];
      return typeof after === 'number' && after !== baseline[key] ?
        [{ key, sample, before: baseline[key], after, question: i + 1, number: j + 1, anchor: mark.anchor }] : [];
    });
  })) : [];
  return <section className="studio-review studio-facts">
    <h3>评分区分度 · 第 {pair.question.slice(1)} 问</h3>
    {proof.risk_accepted && <p>考官已确认此项评分争议并保留本版，阅卷时请人工复核。</p>}
    <Text value={pair.anchor} />
    {target ? <p>目标评分点满分 {target.maximum} 分。原回答得 {result('reference')} 分，{!standard && <>等义改写得 {result('equivalent')} 分，</>}易错回答得 {result('mistake')} 分。</p> :
      <p>试考将针对该评分点构造错答，检查评分是否能识别关键误解。{!standard && '同时检查等义改写能否得分。'}</p>}
    {!!changes.length && <details>
      <summary>其他评分点也发生变化 · {changes.length} 处</summary>
      <p>请对照两份作答，核对是否有重复扣分或评分波动。</p>
      {changes.map(c => <div key={c.sample + c.key}>
        <strong>第 {c.question} 问 · 评分点 {c.number} · {c.sample === 'equivalent' ? '等义改写' : '易错回答'}从 {c.before} 分变为 {c.after} 分</strong>
        <Text value={c.anchor} />
      </div>)}
    </details>}
    <details><summary>查看试考对照</summary>
      <dl>{[['原回答', pair.before], ...standard ? [] : [['等义改写', pair.equivalent]], ['故意写错', pair.mistake]].map(([label, value]) =>
        <div className="studio-excerpt" key={label}><dt>{label}</dt><dd><Text value={value} /></dd></div>)}</dl>
      <small>{proof.verification?.profile ? '审核模型的试考设计说明，仅供复核，实际按上方评分规则判分' : '技术审核的判分依据'}</small><Text value={pair.basis} />
      {proof.review.contrast && <><small>独立终审的判分依据</small><Text value={proof.review.contrast.basis} /></>}
    </details>
  </section>;
}
