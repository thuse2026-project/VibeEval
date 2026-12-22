import { useEffect, useRef, useState } from 'react';
import { api, ApiError } from '../../shared/api';
import './legacy-detail.css';
import { formatTime } from './types';
import { archivePage, archiveUrl, minute, resultUrl, reviewUrl } from './roomModel';

type Row = { definition?: string; stage_number?: number; stage_count?: number; published_score?: number | null; exam_id: string; submission_id: string; submitted_at: number; close_reason: string; title: string; candidate_id: string; candidate_name: string; exam_title: string };
type Criterion = { key: string; name: string; max: number; category?: string; full?: string; partial?: string; zero?: string };
type Objective = { status: string; score: number | null; cap: number | null; groups: (Criterion & { passed: boolean; score: number })[]; output: string; message?: string };
type Review = { revision: number; scores: Record<string, number>; note: string; reviewer: string; reviewed_at: number; evidence?: Record<string, string>; novel_tests_confirmed?: boolean };
type TestOutcome = { status: string; message: string; truncated?: boolean };
type TestEvidence = { status: string; notice: string; test_sha256: string; observed_at: number; versions: Record<string, { status: string; tests?: unknown[]; output?: string; message?: string; output_truncated?: boolean }>; rows: { id: string; original: TestOutcome | null; submitted: TestOutcome | null; possible_public_copy: boolean }[] };
type Detail = Row & { task_version: string; rule_version: string; summary: { value: unknown } | null; files: { path: string; content: string }[]; changes: { path: string; diff: string; truncated: boolean }[]; objective: Objective | null; last_attempt: Objective | null; review: Review | null; total_score: number | null; criteria: Criterion[]; manual_criteria: Criterion[]; review_evidence_required?: boolean; policies?: string[]; candidate_tests?: TestEvidence | null; candidate_tests_last_attempt?: TestEvidence | null; previous_scores?: { rule_sha256: string; objective: Objective | null; review: Review | null }[] };
type List = { items: Row[]; total: number; page: number; page_size: number };
const base = '/api/v1/admin/r2';
const outcomeNames: Record<string, string> = { passed: '通过', failed: '断言失败', error: '测试运行错误', skipped: '已跳过', expected_failure: '预期失败（非通过）', unexpected_success: '意外通过（需核查）', completed: '运行完成', infrastructure_failed: '平台未完成', timed_out: '运行超时', unconfirmed: '运行结果待核查', truncated: '测试条目已截断（证据不完整，不据此扣分）' };

function reviewPath(row: Row, page: number) {
  if (row.definition === 'r2-custom-paper') return resultUrl(row.exam_id, row.submission_id, page);
  if (row.definition === 'r2-four-stage') return reviewUrl(row.submission_id, null, page);
  return '/admin/r2/submissions/' + encodeURIComponent(row.submission_id) + '?archive=' + page;
}

export default function StageReview({ submissionId, search, onNavigate, onExpired }: { submissionId: string | null; search: string; onNavigate: (path: string) => void; onExpired: () => void }) {
  const page = archivePage(search, 'page') || 1;
  const back = archiveUrl(archivePage(search));
  const [detail, setDetail] = useState<Detail | null>(null);
  const [list, setList] = useState<List | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const [scores, setScores] = useState<Record<string, string>>({});
  const [note, setNote] = useState('');
  const [evidence, setEvidence] = useState<Record<string, string>>({});
  const [novelConfirmed, setNovelConfirmed] = useState(false);
  const [file, setFile] = useState('');
  const generation = useRef(0);
  const draftOwner = useRef<string | null>(null);
  const draftRevision = useRef(0);
  const endpoint = submissionId ? `submissions/${encodeURIComponent(submissionId)}` : `submissions?kind=all&page=${page}`;

  useEffect(() => {
    const current = ++generation.current;
    setDetail(null); setList(null); setError(''); setBusy(false);
    api<Detail | List>(endpoint, undefined, base).then(result => {
      if (generation.current !== current) return;
      if (submissionId) {
        const value = result as Detail;
        setDetail(value);
        if (draftOwner.current !== submissionId) {
          setNote(value.review?.note ?? '');
          setEvidence(value.review?.evidence ?? {});
          setNovelConfirmed(value.review?.novel_tests_confirmed ?? false);
          setScores(Object.fromEntries(value.manual_criteria.map(c => [c.key, value.review?.scores[c.key]?.toString() ?? ''])));
          draftRevision.current = value.review?.revision ?? 0;
          draftOwner.current = submissionId;
        }
        setFile(current => value.files.some(f => f.path === current) ? current : value.changes[0]?.path ?? value.files[0]?.path ?? '');
      } else setList(result as List);
    }).catch(value => {
      if (generation.current !== current) return;
      if (value instanceof ApiError && value.status === 401) onExpired();
      else setError((value as Error).message);
    });
    return () => { generation.current = current + 1; };
  }, [endpoint, onExpired, refresh, submissionId]);

  async function action(kind: 'evaluate' | 'review' | 'candidate-tests') {
    if (!detail || busy) return;
    const current = generation.current;
    setBusy(true); setError('');
    try {
      const body = kind !== 'review' ? {} : { expected_revision: draftRevision.current, scores: Object.fromEntries(detail.manual_criteria.map(c => [c.key, Number(scores[c.key])])), note, evidence, novel_tests_confirmed: novelConfirmed };
      await api(`${endpoint}/${kind}`, body, base, kind === 'candidate-tests' ? 180000 : 120000);
      if (generation.current === current) {
        if (kind === 'review') draftOwner.current = null;
        setRefresh(value => value + 1);
      }
    } catch (value) {
      if (generation.current !== current) return;
      if (value instanceof ApiError && value.status === 401) onExpired();
      else setError((value as Error).message);
    } finally { if (generation.current === current) setBusy(false); }
  }

  const objective = detail?.objective?.status === 'completed' ? detail.objective : null;
  const observation = detail?.candidate_tests ?? detail?.candidate_tests_last_attempt;
  const needsNovel = detail?.manual_criteria.some(c => c.category === 'tests' && Number(scores[c.key]) > 0);
  const invalidScore = detail?.manual_criteria.some(c => {
    const value = Number(scores[c.key]);
    return !!scores[c.key]?.trim() && (!Number.isFinite(value) || value < 0 || value > c.max);
  });
  return <section className={submissionId ? 'r2-review legacy-detail' : 'examiner-rooms submission-archive'}>
    <a className="back-trail" href={submissionId ? back : '/admin/r2/rooms'}>← {submissionId ? '返回历史答卷' : '考试房间'}</a>
    <div className={submissionId ? "records-title" : "examiner-heading"}>
      <h1>{detail ? detail.title : submissionId ? '答卷详情' : '历史答卷与评分'}</h1>
      {!submissionId && import.meta.env.VITE_R2_PUBLIC !== 'true' &&
        <button className="secondary" onClick={() => onNavigate('/admin?source=live')}>返回一期管理</button>}
    </div>
    {error && <p role="alert" className="error">{error} <button className="secondary" onClick={() => setRefresh(value => value + 1)}>重新读取</button></p>}
    {!list && !detail && !error && <p role="status">正在读取答卷…</p>}
    {list && <>
      {!!list.items.length && <ul className="room-cards" aria-label="历史答卷">
        {list.items.map(row => <li className="room-card" key={row.submission_id}>
          <div className="room-card-heading">
            <div>
              <details className="archive-id"><summary>{row.candidate_name}</summary>
                <small>考生编号</small> <code>{row.candidate_id}</code><br />
                <small>提交回执</small> <code>{row.submission_id}</code>
              </details>
              <p>{row.title}</p>
              <small>{row.exam_title}
                {row.stage_number && row.stage_count ? ' · 第 ' + row.stage_number + ' / ' + row.stage_count + ' 题' : ''}
              </small>
            </div>
            {row.published_score != null && <span className="room-published">{row.published_score} 分</span>}
          </div>
          <div className="room-card-footer">
            <div className="room-card-deadline">
              <time dateTime={new Date(row.submitted_at * 1000).toISOString()}>{minute(row.submitted_at)}</time>
              {' '}{row.close_reason === 'manual' ? '手动交卷' : '到时交卷'}
            </div>
            <div className="room-row-actions">
              <button onClick={() => onNavigate(reviewPath(row, page))}>
                {row.published_score != null ? '查看成绩' : '查看与评分'}
              </button>
            </div>
          </div>
        </li>)}
      </ul>}
      {!list.items.length && <div className="empty-state">
        <strong>{list.total ? '此页已没有答卷' : '还没有已交卷的答卷'}</strong>
        {page > 1 && <button onClick={() => onNavigate(archiveUrl(1))}>返回第一页</button>}
      </div>}
      {list.total > 0 && <div className="list-end"><span>共 {list.total} 份答卷</span>
        {list.total > list.page_size && <nav aria-label="答卷分页">
          <button disabled={page <= 1} onClick={() => onNavigate(archiveUrl(page - 1))}>上一页</button>
          <span>第 {page} / {Math.ceil(list.total / list.page_size)} 页</span>
          <button disabled={page * list.page_size >= list.total} onClick={() => onNavigate(archiveUrl(page + 1))}>下一页</button>
        </nav>}
      </div>}
    </>}
    {detail && <>
      <div className="legacy-meta">
        <strong>{detail.candidate_name}</strong>
        <span>{detail.exam_title}</span>
        <details>
          <summary>答卷与版本信息</summary>
          <dl>
            <div><dt>考生编号</dt><dd>{detail.candidate_id}</dd></div>
            <div><dt>提交回执</dt><dd>{detail.submission_id}</dd></div>
            {detail.task_version && <div><dt>题目版本</dt><dd>{detail.task_version}</dd></div>}
            {detail.rule_version && <div><dt>评分规则</dt><dd>{detail.rule_version}</dd></div>}
          </dl>
        </details>
      </div>
      <details className="r2-score-policy"><summary>评分规则与给分边界</summary><ul>{detail.policies?.map(text => <li key={text}>{text}</li>)}</ul></details>
      <div className="score-grid"><p><span>客观功能与回归</span><strong>{objective ? `${objective.score} / 70` : '未评 / 70'}</strong></p><p><span>考官评价</span><strong>{detail.review ? `${Object.values(detail.review.scores).reduce((a, b) => a + b, 0)} / 30` : '未评 / 30'}</strong></p><p><span>本题总分</span><strong>{detail.total_score === null ? '尚未评完' : `${detail.total_score} / 100`}</strong></p></div>
      <p className="output-note">客观分来自平台对交卷代码的测试。终端输出和自写测试通过数只供参考，未评的项目不计为零分。</p>
      {objective?.cap !== null && objective?.cap !== undefined && <p className="error">原始缺陷仍可复现，本题综合总分上限为 {objective.cap} 分。</p>}
      {objective?.cap != null && detail.review && <p>封顶前合计：{(objective.score ?? 0) + Object.values(detail.review.scores).reduce((a, b) => a + b, 0)} 分；按规则最终为 {detail.total_score} 分。</p>}
      <section className="evaluation-panel"><div className="records-title"><h2>客观评测 · 70 分</h2><button className="secondary" disabled={busy} onClick={() => void action('evaluate')}>{busy ? '正在处理…' : objective ? '重新评测固定快照' : '开始客观评测'}</button></div>
        <div className="evaluation-body"><ul className="test-results">{detail.criteria.map(c => { const result = objective?.groups.find(g => g.key === c.key); return <li key={c.key}>{result ? result.passed ? '通过' : '未通过' : '未评'} · {c.name}<span>{result ? result.score : '—'} / {c.max} 分</span></li>; })}</ul>
          {detail.last_attempt?.status === 'infrastructure_failed' && <p className="error">最近一次评测因平台问题未完成；不会计零分，有既有成功结果时继续保留。</p>}
          {objective?.output && <details><summary>查看平台评测记录</summary><pre tabIndex={0}>{objective.output}</pre></details>}
        </div></section>
      <section className="evaluation-panel"><div className="records-title"><h2>作答与代码依据</h2></div><div className="evaluation-body">
        <h3>考生说明</h3><p className="r2-review-summary">{typeof detail.summary?.value === 'string' && detail.summary.value.trim() ? detail.summary.value : '未提供实现说明。'}</p>
        <h3>改动文件</h3>{detail.changes.length ? detail.changes.map(change => <details key={change.path}><summary>{change.path}</summary>{change.diff && <pre tabIndex={0}>{change.diff}</pre>}{change.truncated && <p>差异较长，请在下方核对完整交卷文件。</p>}</details>) : <p>与原题一致。</p>}
        <h3>固定代码快照</h3><label>查看答卷文件<select value={file} onChange={event => setFile(event.target.value)}>{detail.files.map(value => <option key={value.path} value={value.path}>{value.path}</option>)}</select></label>
        <pre tabIndex={0} aria-label="固定答卷文件内容">{detail.files.find(value => value.path === file)?.content ?? ''}</pre>
      </div></section>
      <section className="evaluation-panel"><div className="records-title"><h2>新增测试对照</h2><button className="secondary" disabled={busy} onClick={() => void action('candidate-tests')}>{busy ? '正在处理…' : '运行新增测试对照'}</button></div><div className="evaluation-body">
        <p>用原始代码和交卷代码分别运行 <code>tests/test_candidate.py</code>，不含公开测试。</p>
        <details><summary>如何核对运行结果</summary>
          <ul>
            <li>原始失败、交卷通过时，测试可能覆盖了已修复的问题。</li>
            <li>两边都失败时，需检查是否仍有缺陷或断言有误。</li>
            <li>两边都通过时，仍需核对正常行为和边界检查的价值。</li>
          </ul>
        </details>
        {detail.candidate_tests_last_attempt?.status === 'incomplete' && <p className="error">最近一次对照未完整完成，不扣分；已有完整证据继续保留。</p>}
        {detail.candidate_tests_last_attempt?.status === 'incomplete' && <p>最新原始代码：{outcomeNames[detail.candidate_tests_last_attempt.versions.original.status] ?? detail.candidate_tests_last_attempt.versions.original.status}；最新交卷代码：{outcomeNames[detail.candidate_tests_last_attempt.versions.submitted.status] ?? detail.candidate_tests_last_attempt.versions.submitted.status}</p>}
        {!observation ? <p>尚未运行对照；新增测试分仍待评。</p> : <>
          <p className="output-note">{observation.notice} · {formatTime(observation.observed_at)}</p>
          <p>原始代码：{outcomeNames[observation.versions.original.status] ?? observation.versions.original.status}；交卷代码：{outcomeNames[observation.versions.submitted.status] ?? observation.versions.submitted.status}</p>
          {observation.rows.length === 0 && <p>{observation.status === 'completed' ? '两次均未发现可执行的新增测试。' : '运行未完成，暂无法逐条对照。'}</p>}
          <div className="r2-review-table"><table><thead><tr><th>新增测试</th><th>原始代码</th><th>交卷代码</th></tr></thead><tbody>{observation.rows.map(row => <tr key={row.id}><td>{row.id}{row.possible_public_copy && <small>疑似重复公开测试，须核对夹具及新增验证；复制部分不得新增测试分。</small>}</td>{(['original', 'submitted'] as const).map(version => <td key={version}>{row[version] ? outcomeNames[row[version].status] ?? row[version].status : '未观察到同名用例'}{row[version]?.message && <details><summary>查看原因</summary><pre>{row[version].message}</pre>{row[version].truncated && <small>原因过长，已截断；请结合测试代码核查。</small>}</details>}</td>)}</tr>)}</tbody></table></div>
          {(['original', 'submitted'] as const).map(version => <details key={version}><summary>{version === 'original' ? '原始代码' : '交卷代码'}运行输出</summary><pre>{observation.versions[version].message || observation.versions[version].output || '无额外输出。'}</pre>{observation.versions[version].output_truncated && <p>输出已截断，不代表全部运行记录。</p>}</details>)}
        </>}
      </div></section>
      <section className="evaluation-panel"><div className="records-title"><h2>考官评价 · 30 分</h2></div><div className="evaluation-body">
        <p>按小项独立给分。解释可来自提交说明、代码或测试注释；只扣对应缺失项，不重复扣分。正确发现尚未修好问题的测试仍可得分。</p>
        <div className="r2-review-fields">{detail.manual_criteria.map(c => <div key={c.key} className="r2-rubric-item"><label>{c.name}（满分 {c.max}）<input disabled={busy} type="number" min="0" max={c.max} step="0.5" value={scores[c.key] ?? ''} onChange={event => setScores(value => ({ ...value, [c.key]: event.target.value }))} /></label>
          {c.full && <ul className="r2-rubric-anchors"><li>满分：{c.full}</li><li>部分分：{c.partial}</li><li>零分：{c.zero}</li></ul>}
          {detail.review_evidence_required && <label>本项依据：{c.name}<textarea aria-label={`本项依据：${c.name}`} disabled={busy} maxLength={2000} rows={2} value={evidence[c.key] ?? ''} onChange={event => setEvidence(values => ({ ...values, [c.key]: event.target.value }))} placeholder="引用文件、测试名、注释或说明，并解释得分；零分也说明缺失内容。" /></label>}
        </div>)}</div>
        {detail.review_evidence_required && <label className="r2-novel-confirm"><input type="checkbox" disabled={busy} checked={novelConfirmed} onChange={event => setNovelConfirmed(event.target.checked)} />已确认测试项得分对应真正新增的验证，未给复制公开测试或只改名部分计分。</label>}
        <label>评分依据<textarea aria-label="评分依据" maxLength={4000} disabled={busy} rows={4} value={note} onChange={event => setNote(event.target.value)} placeholder="说明测试覆盖了什么、是否有效，以及实现或解释的优缺点。" /></label>
        {invalidScore && <p role="alert">请将每项得分填在 0 分到该项满分之间。</p>}
        <div className="legacy-actions">
        <button className="flow-primary" disabled={busy || invalidScore || !note.trim() || detail.manual_criteria.some(c => !scores[c.key]?.trim()) || (detail.review_evidence_required && (detail.manual_criteria.some(c => !evidence[c.key]?.trim()) || (!!needsNovel && !novelConfirmed)))} onClick={() => void action('review')}>{busy ? '正在保存…' : '保存考官评分'}</button>
        <button className="secondary" disabled={busy} onClick={() => { draftOwner.current = null; setRefresh(value => value + 1); }}>载入已保存评分（替换草稿）</button>
        </div>
        {detail.review && <p className="output-note">评分人：{detail.review.reviewer} · {formatTime(detail.review.reviewed_at)} · 修订 {detail.review.revision}</p>}
      </div></section>
      {!!detail.previous_scores?.length && <details className="r2-score-policy"><summary>旧规则评分（只读，不套用新细则）</summary>{detail.previous_scores.map(prior => <div key={prior.rule_sha256}><p>规则摘要：{prior.rule_sha256}</p><p>旧客观分：{prior.objective?.score ?? '未评'} / 70；旧考官分：{prior.review ? Object.values(prior.review.scores).reduce((a, b) => a + b, 0) : '未评'} / 30</p>{prior.review && <p>{prior.review.note} · {prior.review.reviewer} · {formatTime(prior.review.reviewed_at)}</p>}</div>)}</details>}
    </>}
  </section>;
}
