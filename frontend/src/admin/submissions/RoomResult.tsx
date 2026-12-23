import { useEffect, useState } from 'react';
import { ApiError } from '../../shared/api';
import { WorkspaceIcon } from '../../shared/components/WorkspaceIcon';
import { renderMarkdown } from '../../shared/markdown';
import { roomsPath } from './paperDraft';
import { archivePage, archiveUrl, request, resultUrl, reviewUrl, states, time, type Room, type RoomProps } from './roomModel';
import type { SealedChange } from './reviewModel';
import { SealedSource } from './SealedSource';
import { SealedAnswer } from './SealedAnswer';
import AgentTimeline from './AgentTimeline';
import CandidateActivity from './CandidateActivity';
import './room-result.css';

type Stage = { id: string; title: string; receipt: { id: string } | null; decision: Decision | null };
type Quote = { objective: number; original_subjective: number; subjective: number; raw: number; cap: number | null; final: number };
type Decision = { score: Quote; delta: number; reason: string; examiner: string; at: number; action: string };
type Detail = { title: string; receipt: { id: string; kind: string }; submission: { question_version_id?: string; summary?: { value: string }; phases: { id: string; definition?: { title: string; capabilities?: string[] }; questions?: { id: string; title: string; body: string }[]; answers: Record<string, { value: unknown }> }[] }; grading: { state: string; final?: number | null; message?: string; revision: string; maximum?: number; subjective?: number; objective?: { score: number; cap?: number | null; groups: { key: string; name?: string; score: number; max: number }[] }; manual_criteria?: { key: string; name?: string; max: number }[]; review?: { scores: Record<string, number>; evidence?: Record<string, string> }; changes?: { path: string; diff: string; truncated: boolean }[] }; decision: Decision | null };
type SealedCode = { file_changes?: SealedChange[] | null; files: { path: string; content: string }[]; sha256: string };

function PaperCode({ receiptId, onExpired }: { receiptId: string; onExpired: () => void }) {
  const [path, setPath] = useState('');
  const [code, setCode] = useState<SealedCode | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  async function load() {
    setBusy(true); setError('');
    try { setCode(await request<SealedCode>(`submissions/${receiptId}/sealed-code`)); }
    catch (e) {
      if (e instanceof ApiError && e.status === 401) onExpired();
      else setError(e instanceof Error ? e.message : '读取封存代码失败');
    } finally { setBusy(false); }
  }
  return <section className="examiner-card"><h3>本题封存代码</h3>
    {code ? <SealedSource files={code.files} changes={code.file_changes} hash={code.sha256}
      path={path} setPath={setPath} />
      : <button disabled={busy} onClick={() => void load()}>{busy ? '正在读取…' : '查看封存文件'}</button>}
    {error && <p role="alert">{error}</p>}
  </section>;
}

type Result = Room & { stages: Stage[] };
type Props = Pick<RoomProps, 'onExpired' | 'onNavigate'>;

export default function RoomResult({ roomId, onNavigate, onExpired }: Props & { roomId: string }) {
  const [room, setRoom] = useState<Result | null>(null);
  const [error, setError] = useState('');
  const [revision, setRevision] = useState(0);
  const [reading, setReading] = useState(true);
  const archive = archivePage(location.search);
  const queue = new URLSearchParams(location.search).get('view') === 'review';
  const search = new URLSearchParams(location.search);
  const submission = search.get('submission');
  const timeline = search.get('tab') === 'timeline';
  const complete = room?.exam_status === 'completed';
  const selectStage = (id: string | undefined) => {
    if (id) onNavigate(resultUrl(roomId, id, archive, timeline), true);
  };
  const selected = complete ? room.stages.find(item => item.receipt?.id === submission) ?? room.stages[0] : null;

  const index = selected && room ? room.stages.indexOf(selected) : -1;

  useEffect(() => {
    let active = true;
    setReading(true);
    setError('');
    void request<Result>('rooms/' + roomId).then(value => {
      if (active) setRoom(value);
    }).catch(e => {
      if (!active) return;
      if (e instanceof ApiError && e.status === 401) onExpired();
      else setError((e as Error).message);
    }).finally(() => { if (active) setReading(false); });
    return () => { active = false; };
  }, [roomId, revision, onExpired]);
  useEffect(() => {
    const active = document.querySelector('.examiner-stages [aria-pressed=true]');
    active?.scrollIntoView({ inline: 'nearest', block: 'nearest' });
  }, [selected?.id]);
  const refresh = () => setRevision(v => v + 1);

  return <section className="examiner-rooms room-dossier">
    <div className="dossier-tools">
      <a className="back-trail" href={archive ? archiveUrl(archive) : queue ? roomsPath + '?view=review' : roomsPath}>← {archive ? '返回历史答卷' : queue ? '返回阅卷列表' : '返回考试房间'}</a>
      <button className="tool-action" disabled={reading} onClick={refresh}><WorkspaceIcon name="refresh" />刷新结果</button>
    </div>
    {error && <div className="room-error"><p role="alert">{error}</p><button onClick={refresh}>重新读取房间</button></div>}
    {!room && reading && <p className="empty-state" role="status">正在读取考试结果…</p>}
    {room && <>
      <header className="examiner-heading"><div>
        <h1>{room.candidate_name}</h1>
        <div className="dossier-meta">{room.exam_title} · 共 {room.stage_count} 题
          <span className="examiner-badge" data-status={room.exam_status}>{states[room.exam_status]}</span>
          {room.grading?.published && <span className="room-published">
            整场成绩已发布{room.grading.published_total != null && ' · 总分 ' + room.grading.published_total + ' 分'}
          </span>}
          <details><summary>房间信息</summary><div>{room.created_at && '创建于 ' + time(room.created_at) + ' · '}<code>{room.id}</code></div></details>
        </div>
      </div></header>
      {room.exam_status === 'blank' && <section className="examiner-card"><h2>空白卷</h2>
        <p>考生在截止前未开始考试。以下题目均未作答。</p>
        <ol>{room.stages.map(item => <li key={item.id}>{item.title} · 未作答</li>)}</ol>
      </section>}
      {!complete && room.exam_status !== 'blank' && <p className="empty-state" role="status">本场考试尚未交卷，完成后可查看答卷。</p>}
      {complete && room.stages.length > 4 ? <nav className="dossier-picker" aria-label="题目">
        <label>当前题目
          <select value={selected?.receipt?.id ?? ''} onChange={event => selectStage(event.target.value)}>
            {room.stages.map((item, i) => <option key={item.id} disabled={!item.receipt} value={item.receipt?.id ?? ''}>
              {i + 1} / {room.stages.length} · {item.title}
            </option>)}
          </select>
        </label>
        <button disabled={!room.stages[index - 1]?.receipt}
          onClick={() => selectStage(room.stages[index - 1]?.receipt?.id)}>上一题</button>
        <button disabled={!room.stages[index + 1]?.receipt}
          onClick={() => selectStage(room.stages[index + 1]?.receipt?.id)}>下一题</button>
      </nav> : complete && room.stages.length > 1 && <nav className="examiner-stages ink-tabs" aria-label="题目">
        {room.stages.map((item, i) => <button key={item.id} disabled={!item.receipt} aria-pressed={item.id === selected?.id}
          onClick={() => selectStage(item.receipt?.id)}>
          <strong>{i + 1}. {item.title}</strong>{item.decision && <small>{item.decision.score.final} 分 · 已锁定</small>}
        </button>)}
      </nav>}
      {selected && submission && selected.receipt?.id !== submission && <p role="alert">这份回执不在本场考试中，已显示第一题。</p>}
      {selected?.receipt && <StageAnswer key={selected.id} hasTabs={room.stages.length > 1 && room.stages.length <= 4} roomId={roomId} stage={selected.id} receipt={selected.receipt.id}
        reload={revision} onRefresh={refresh} onExpired={onExpired} onNavigate={onNavigate} />}
    </>}
  </section>;
}

function StageAnswer({ roomId, stage, receipt, hasTabs, reload, onRefresh, onExpired, onNavigate }: Props & {
  roomId: string; stage: string; receipt: string; hasTabs: boolean; reload: number; onRefresh: () => void;
}) {
  const endpoint = 'rooms/' + roomId + '/stages/' + stage;
  const archive = archivePage(location.search);
  const [detail, setDetail] = useState<Detail | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const tab = new URLSearchParams(location.search).get('tab') === 'timeline' ? 'timeline' : 'grades';
  const [delta, setDelta] = useState('0');
  const [reason, setReason] = useState('');
  const [preview, setPreview] = useState<{ body: { score_revision: string; delta: number; reason: string; action: string; request_key: string }; score: Quote } | null>(null);
  function failed(value: unknown) {
    if (value instanceof ApiError && value.status === 401) onExpired();
    else setError(value instanceof Error ? value.message : '请求失败');
  }
  async function run(action: () => Promise<void>) {
    setBusy(true); setError('');
    try { await action(); } catch (value) { failed(value); }
    finally { setBusy(false); }
  }

  useEffect(() => {
    let active = true;
    setError('');
    void request<Detail>(endpoint).then(value => {
      if (!active) return;
      if (value.receipt.id !== receipt) throw new Error('答卷回执与当前题目不一致，请刷新后重试。');
      setDetail(value);
      setPreview(previous => value.decision || previous?.body.score_revision !== value.grading.revision ? null : previous);
    }).catch(e => {
      if (!active) return;
      if (e instanceof ApiError && e.status === 401) onExpired();
      else setError((e as Error).message);
    });
    return () => { active = false; };
  }, [endpoint, receipt, reload, onExpired]);

  const selectedGrade = detail?.grading;
  const originalScore = selectedGrade?.state === 'scored' && selectedGrade.objective
    ? Math.min(selectedGrade.objective.cap ?? 100, selectedGrade.objective.score + (selectedGrade.subjective ?? 0))
    : selectedGrade?.final ?? null;

  const stageScore = detail?.decision?.score.final ?? originalScore;

  const failure = error && <div className="room-error"><p role="alert">{error}</p>
    <button disabled={busy} onClick={onRefresh}>重新读取答卷</button></div>;
  if (!detail) return failure || <p className="empty-state" role="status">正在读取考生答卷…</p>;
  const tabs = <nav className="examiner-tabs ink-tabs" aria-label="答卷内容">
    <button aria-pressed={tab === 'grades'} onClick={() => onNavigate(resultUrl(roomId, receipt, archive), true)}>评分与答卷</button>
    <button aria-pressed={tab === 'timeline'} onClick={() => onNavigate(resultUrl(roomId, receipt, archive, true), true)}>作答过程</button>
  </nav>;
  return <article className="examiner-content" aria-label={detail.title}>
    <div className="dossier-heading" data-tabbed={hasTabs}>
      {hasTabs ? tabs : <h2 className="dossier-title">{detail.title}</h2>}
      <aside className="dossier-score">
        <span>本题得分</span><strong>{stageScore === null ? '待评定' : <>{stageScore}<small> / 100</small></>}</strong>
        {detail.grading.state === 'four_stage' && <a className="flow-primary" href={reviewUrl(detail.receipt.id, roomId, archive, tab === 'timeline')}>查看逐题评定 <WorkspaceIcon name="forward" /></a>}
      </aside>
    </div>
    {detail.grading.state !== 'four_stage' && detail.grading.message && <p className="score-note">{detail.grading.message}</p>}
    {failure}
    <div className="dossier-reading">
      {!hasTabs && tabs}
      {tab === 'grades' ? <>
        <section className="examiner-card">
        <div className="answer-caption"><h3>考生答卷</h3>
          {detail.submission.question_version_id && <details className="question-version"><summary>题目版本</summary><code>{detail.submission.question_version_id}</code></details>}</div>
        {detail.submission.phases.flatMap(phase => (phase.questions ?? []).map(question => {
          const answer = phase.answers[question.id];
          const canAnswer = !!answer || phase.definition?.capabilities?.includes('edit_answers');
          const phaseName = phase.definition?.title;
          const title = canAnswer ? question.title : phaseName || question.title;
          return <section key={phase.id + ':' + question.id} className="dossier-question">
            {canAnswer && <><h4>{title}</h4><SealedAnswer id={question.id} value={answer?.value} /></>}
            <details><summary>{canAnswer ? '查看题面' : title}</summary><div className="question-markdown" dangerouslySetInnerHTML={renderMarkdown(question.body, true)} /><details><summary>题面原文</summary><pre>{question.body}</pre></details></details>
          </section>;
        }))}
        {detail.submission.summary?.value && <p>提交说明：{detail.submission.summary.value}</p>}
        </section>
        {(detail.submission.question_version_id || detail.grading.state === 'four_stage') && detail.receipt.kind === 'code' &&
          <PaperCode key={detail.receipt.id} receiptId={detail.receipt.id} onExpired={onExpired} />}
        {(detail.grading.objective || detail.grading.review || !!detail.grading.changes?.length ||
          (detail.grading.state !== 'four_stage' && !detail.submission.question_version_id && detail.receipt.kind === 'code')) && <section className="examiner-card">
        <h3>评分</h3>
        {detail.grading.objective && <dl className="examiner-points">{detail.grading.objective.groups.map(part => <div key={part.key}><dt>{part.name ?? part.key}</dt><dd>{part.score} / {part.max}</dd></div>)}</dl>}
        {detail.grading.review && <dl className="examiner-points">{detail.grading.manual_criteria?.map(part => <div key={part.key}><dt>{part.name ?? part.key}{detail.grading.review?.evidence?.[part.key] && <small>{detail.grading.review.evidence[part.key]}</small>}</dt><dd>{detail.grading.review?.scores[part.key]} / {part.max}</dd></div>)}</dl>}
        {detail.grading.state !== 'scored' && !detail.grading.message && <p>评分尚未齐全</p>}
        {detail.grading.state !== 'four_stage' && !detail.submission.question_version_id && detail.receipt.kind === 'code' && <a href={`/admin/r2/submissions/${detail.receipt.id}`}>查看评测与评分来源</a>}
        {detail.grading.changes?.map(change => <details key={change.path}><summary>最终差异 · {change.path}</summary><pre>{change.diff}</pre>{change.truncated && <p>差异已截断</p>}</details>)}
        </section>}
        </> : <section className="examiner-card">
        {detail.receipt.kind === 'code' && detail.grading.state === 'four_stage' &&
          <CandidateActivity key={reload} receipt={receipt} onExpired={onExpired} />}
        {detail.receipt.kind === 'code' && <h3>Agent 对话</h3>}
        <AgentTimeline key={'agent:' + reload} endpoint={endpoint} onExpired={onExpired} />
        </section>}
        {(detail.decision || (detail.receipt.kind === 'code' && detail.grading.state === 'scored')) && <section className="examiner-card">
        <h3>考官复核</h3>
        {detail.decision ? <p>{detail.decision.action === 'confirm' ? '已确认原分' : '已调分'}并锁定 · {detail.decision.score.final} 分 · {detail.decision.examiner} · {time(detail.decision.at)}{detail.decision.reason && ` · ${detail.decision.reason}`}</p> :
          <form onSubmit={event => { event.preventDefault(); void run(async () => {
            const number = Number(delta);
            if (number !== 0 && !reason.trim()) throw new Error('调分需要填写理由');
            const payload = { score_revision: detail.grading.revision, delta: number };
            const score = await request<Quote>(`${endpoint}/review-preview`, payload);
            setPreview({ body: { ...payload, action: number ? 'adjust' : 'confirm', reason: reason.trim(), request_key: crypto.randomUUID() }, score });
          }); }}>
            <p>基础主观分 {detail.grading.subjective} / {detail.grading.maximum}。调整 0 分表示确认原分。</p>
            <label>主观调整分 <input required type="number" min={-10} max={10} value={delta} disabled={busy || !!preview} onChange={e => setDelta(e.target.value)} /></label>
            <label>调分理由 <input value={reason} disabled={busy || !!preview} maxLength={2000} onChange={e => setReason(e.target.value)} /></label>
            <button disabled={busy || !!preview}>预览确认</button>
          </form>}
        {preview && !detail.decision && <section><p>封顶前 {preview.score.raw} 分 · 最终 {preview.score.final} 分{preview.score.cap != null && ` · 上限 ${preview.score.cap} 分`}。确认后锁定。</p>
          <button disabled={busy} onClick={() => setPreview(null)}>返回修改</button>
          <button disabled={busy} onClick={() => void run(async () => {
            try {
              const decision = await request<Decision>(`${endpoint}/review`, preview.body);
              setDetail(old => old && { ...old, decision }); setPreview(null);
            } finally { onRefresh(); }
          })}>确认锁定</button>
        </section>}
        </section>}
        </div>
  </article>;
}
