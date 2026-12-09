import { useEffect, useRef, useState } from 'react';
import { api, ApiError } from '../../shared/api';
import { WorkspaceIcon } from '../../shared/components/WorkspaceIcon';
import PaperPicker, { canCreatePaper } from './PaperPicker';
import { SealedAnswer } from './SealedAnswer';
import { authoringUrl, bankUrl, composeUrl, loadDraft, removeDraft, roomsPath, saveDraft, type PaperSelection, type Scope } from './paperDraft';
import './examiner-rooms.css';

const request = <T,>(path: string, body?: unknown) => api<T>(path, body, '/api/v1/admin/r2');
const rooms = 'rooms';
const states: Record<string, string> = { invited: '待入场', expired: '已过期', admitted: '已入场', in_progress: '考试中', completed: '已完成' };
const time = (seconds: number) => new Date(seconds * 1000).toLocaleString('zh-CN');
const deadline = new Intl.DateTimeFormat('sv-SE', { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false });
type Room = { id: string; candidate_name: string; exam_title: string; exam_status: string; admission_expires_at: number; token_available: boolean; stage_count: number; grading?: { graded: number; total: number; published: boolean; needs_review: boolean; review_submission_id: string | null } };
type Stage = { id: string; title: string; receipt: { id: string } | null; decision: Decision | null };
type Quote = { objective: number; original_subjective: number; subjective: number; raw: number; cap: number | null; final: number };
type Decision = { score: Quote; delta: number; reason: string; examiner: string; at: number; action: string };
type Listing = { items: Room[]; next_cursor: string | null; meta: { can_create_paper?: boolean; current_template: { title: string; version: string; can_create: boolean } | null } };
type Detail = { title: string; receipt: { id: string; kind: string }; submission: { question_version_id?: string; summary?: { value: string }; phases: { id: string; definition?: { title: string; capabilities?: string[] }; questions?: { id: string; title: string; body: string }[]; answers: Record<string, { value: unknown }> }[] }; grading: { state: string; final?: number | null; message?: string; revision: string; maximum?: number; subjective?: number; objective?: { score: number; cap?: number | null; groups: { key: string; name?: string; score: number; max: number }[] }; manual_criteria?: { key: string; name?: string; max: number }[]; review?: { scores: Record<string, number>; evidence?: Record<string, string> }; changes?: { path: string; diff: string; truncated: boolean }[] }; decision: Decision | null };
type Event = { id: string; actor: string; kind: string; text?: string; occurred_at: number; conversation_id: string; status?: string; approval?: string; path?: string; diff_id?: string; exit_code?: number; tool?: string };
const eventLabel = (event: Event) => {
  if (event.kind === 'approval') return event.status === 'approved' ? '批准执行' : event.status === 'rejected' ? '拒绝执行' : '审批结束';
  if (event.kind === 'tool') return event.tool ?? '工具操作';
  if (event.kind === 'file_edit') return event.status === 'succeeded' ? '已写入' : '文件操作';
  return '命令';
};
type Timeline = { items: Event[]; next_cursor: number | null; conversations: { id: string; title: string }[] };
type Diff = { diff: string; truncated: boolean; next_cursor: number | null };

type SealedCode = { files: { path: string; content: string }[]; sha256: string };

function PaperCode({ receiptId, onExpired }: { receiptId: string; onExpired: () => void }) {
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
    {code ? code.files.map(file => <details key={file.path}><summary>{file.path}</summary><pre>{file.content}</pre></details>)
      : <button disabled={busy} onClick={() => void load()}>{busy ? '正在读取…' : '查看封存文件'}</button>}
    {error && <p role="alert">{error}</p>}
  </section>;
}

export default function ExaminerRooms({ account, roomId, onNavigate, onExpired }: { account: string; roomId: string | null; onNavigate: (p: string, replace?: boolean) => void; onExpired: () => void }) {
  const [list, setList] = useState<Listing | null>(null);
  const [roomMeta, setRoomMeta] = useState<Listing['meta'] | null>(null);
  const [room, setRoom] = useState<(Room & { stages: Stage[] }) | null>(null);
  const [stage, setStage] = useState('');
  const [detail, setDetail] = useState<Detail | null>(null);
  const [error, setError] = useState('');
  const [filter, setFilter] = useState('');
  const [query, setQuery] = useState('');
  const listGeneration = useRef(0);
  const params = new URLSearchParams(window.location.search);
  const draftId = roomId ? null : params.get('draft');
  const [initial] = useState(() => loadDraft(account, draftId));
  const [customPaper, setCustomPaper] = useState(!!initial);
  const [selection, setSelection] = useState<PaperSelection>(initial?.selection ?? { items: [], sameRepository: null });
  const [creating, setCreating] = useState(!!initial);
  const [name, setName] = useState(initial?.name ?? '');
  const [expiry, setExpiry] = useState(initial?.expiry ?? '');
  const [createKey, setCreateKey] = useState(initial?.requestKey ?? '');
  const [credential, setCredential] = useState<{ id: string; token: string; entry_url: string } | null>(null);
  const [message, setMessage] = useState(draftId && !initial ? '当前标签页没有这份组卷草稿，可以重新创建房间。' : '');
  const [busy, setBusy] = useState(false);
  const [timeline, setTimeline] = useState<Timeline | null>(null);
  const [tab, setTab] = useState<'grades' | 'timeline'>('grades');
  const [conversation, setConversation] = useState('');
  const [diffs, setDiffs] = useState<Record<string, Diff>>({});
  const [delta, setDelta] = useState('0');
  const [reason, setReason] = useState('');
  const [preview, setPreview] = useState<{ body: { score_revision: string; delta: number; reason: string; action: string; request_key: string }; score: Quote } | null>(null);
  const [reload, refresh] = useState(0);
  const endpoint = `${rooms}/${roomId}/stages/${stage}`;

  const [scope, setScope] = useState<Scope>(params.get('scope') === 'mine' ? 'mine' : 'public');
  const authoringEnabled = authoringUrl(roomsPath) !== null;
  useEffect(() => { window.scrollTo(0, 0); }, [creating, roomId]);

  function changeSearch(text: string, status: string) {
    listGeneration.current++;
    setList(null);
    setCredential(null);
    setMessage('');
    setError('');
    setQuery(text);
    setFilter(status);
  }

  async function readForSearch<T,>(response: Promise<T>, apply: (value: T) => void) {
    const generation = listGeneration.current;
    try {
      const value = await response;
      if (generation === listGeneration.current) apply(value);
    } catch (error) {
      if (generation === listGeneration.current || (error instanceof ApiError && error.status === 401)) throw error;
    }
  }

  async function loadMoreRooms() {
    if (!list?.next_cursor) return;
    const params = new URLSearchParams({ status: filter, q: query, cursor: list.next_cursor });
    await readForSearch(request<Listing>(`${rooms}?${params}`), next => {
      setList(current => current === list ? { ...next, items: [...list.items, ...next.items] } : current);
    });
  }

  function showCredential(id: string) {
    return readForSearch(request<{ token: string; entry_url: string }>(`${rooms}/${id}/token`, {}),
      value => setCredential({ id, ...value }));
  }

  useEffect(() => {
    if (!creating || !customPaper) return;
    const id = draftId ?? crypto.randomUUID();
    try {
      saveDraft(account, id, { name, expiry, selection, requestKey: createKey });
      const url = composeUrl(id, scope);
      if (location.pathname + location.search !== url) onNavigate(url, true);
    }
    catch (e) { setError((e as Error).message); }
  }, [account, draftId, creating, customPaper, scope, name, expiry, selection, createKey, onNavigate]);

  function changePaperMode(custom: boolean) {
    if (!custom && draftId) {
      removeDraft(account, draftId);
      onNavigate(roomsPath, true);
    }
    setCustomPaper(custom);
    setCreateKey(crypto.randomUUID());
  }

  function openForm(custom: boolean) {
    if (draftId) onNavigate(roomsPath, true);
    setMessage('');
    setCredential(null);
    setCreating(true);
    setCustomPaper(custom);
    setSelection({ items: [], sameRepository: null });
    setCreateKey(crypto.randomUUID());
  }

  function leaveWithDraft(destination: 'bank' | 'authoring') {
    const id = draftId ?? crypto.randomUUID();
    const target = destination === 'bank' ? bankUrl(scope, id) : authoringUrl(composeUrl(id, 'mine'));
    if (!target) return;
    try {
      saveDraft(account, id, { name, expiry, selection, requestKey: createKey });
      onNavigate(composeUrl(id, scope), true);
      if (destination === 'bank') onNavigate(target);
      else window.location.assign(target);
    } catch (e) { setError((e as Error).message); }
  }

  function closeForm() {
    removeDraft(account, draftId);
    setCreating(false);
    setName('');
    setExpiry('');
    setSelection({ items: [], sameRepository: null });
    if (draftId) onNavigate(roomsPath, true);
  }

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
    const path = roomId ? `${rooms}/${roomId}` : `${rooms}?${new URLSearchParams({ status: filter, q: query })}`;
    void request<Listing | (Room & { stages: Stage[] })>(path).then(value => {
      if (!active) return;
      if ('stages' in value) {
        setRoom(value);
        const submission = new URLSearchParams(location.search).get('submission');
        setStage(previous => value.exam_status !== 'completed' ? '' : value.stages.some(item => item.id === previous) ? previous : value.stages.find(item => item.receipt?.id === submission)?.id ?? value.stages[0]?.id ?? '');
      } else { setList(value); setRoomMeta(value.meta); }
    }).catch(value => {
      if (!active) return;
      if (value instanceof ApiError && value.status === 401) onExpired();
      else setError((value as Error).message);
    });
    return () => { active = false; };
  }, [roomId, filter, query, reload, onExpired]);

  useEffect(() => {
    if (!roomId || !stage) return;
    let active = true;
    void request<Detail>(endpoint).then(value => {
      if (active) {
        setDetail(value);
        setPreview(previous => value.decision || previous?.body.score_revision !== value.grading.revision ? null : previous);
      }
    }).catch(value => {
      if (!active) return;
      if (value instanceof ApiError && value.status === 401) onExpired();
      else setError((value as Error).message);
    });
    return () => { active = false; };
  }, [roomId, stage, endpoint, reload, onExpired]);

  async function loadTimeline(cursor = 0, selected = conversation) {
    await run(async () => {
      const data = await request<Timeline>(`${endpoint}/timeline?${new URLSearchParams({ cursor: String(cursor), conversation_id: selected })}`);
      setTimeline(previous => ({ ...data, items: cursor ? [...(previous?.items ?? []), ...data.items] : data.items }));
    });
  }

  async function loadDiff(event: Event, cursor = 0) {
    await run(async () => {
      const diff = await request<Diff>(`${endpoint}/diffs/${event.diff_id}?cursor=${cursor}`);
      setDiffs(old => ({ ...old, [event.id]: { ...diff, diff: cursor ? (old[event.id]?.diff ?? '') + diff.diff : diff.diff } }));
    });
  }

  function selectStage(item: Stage) {
    if (stage === item.id || !item.receipt) return;
    setDetail(null);
    setTimeline(null);
    setDiffs({});
    setTab('grades');
    setConversation('');
    setPreview(null);
    setDelta('0');
    setReason('');
    setError('');
    setStage(item.id);
    onNavigate(`${roomsPath}/${roomId}?submission=${encodeURIComponent(item.receipt.id)}`, true);
  }

  const selectedGrade = detail?.grading;
  const originalScore = selectedGrade?.state === 'scored' && selectedGrade.objective
    ? Math.min(selectedGrade.objective.cap ?? 100, selectedGrade.objective.score + (selectedGrade.subjective ?? 0))
    : selectedGrade?.final ?? null;

  const stageScore = detail?.decision?.score.final ?? originalScore;
  const admission = creating && <>
    <section className="admission-settings"><h3>入场设置</h3><div className="admission-fields">
      <label>考生姓名 <input required disabled={busy} maxLength={80} value={name} onChange={e => { setName(e.target.value); setCreateKey(crypto.randomUUID()); }} /></label>
      <label>入场截止（本地时间） <input required disabled={busy} type="datetime-local" value={expiry} onChange={e => { setExpiry(e.target.value); setCreateKey(crypto.randomUUID()); }} /></label>
    </div><p className="flow-note">截止时间用于首次入场，作答时间另计。</p></section>
    {error && <p role="alert">{error}</p>}
    <div className="flow-actions"><button className="flow-primary" disabled={busy || (customPaper ? !roomMeta?.can_create_paper || !canCreatePaper(selection) : !roomMeta?.current_template?.can_create)}>{busy ? '正在创建…' : '生成凭证'}</button>
      <button className="flow-link" type="button" disabled={busy} onClick={closeForm}>取消</button></div>
  </>;
  return <section className={'examiner-rooms ' + (roomId ? 'room-dossier' : creating ? 'room-compose' : 'rooms-home')}>
    {error && !creating && <p role="alert">{error}</p>}
    {message && !credential && <p role="status">{message}</p>}
    {roomId ? <>
      <div className="dossier-tools">
        <a className="back-trail" href={roomsPath}>← 返回考试房间</a>
        <button className="tool-action" onClick={() => { setError(''); refresh(v => v + 1); }}><WorkspaceIcon name="refresh" />刷新结果</button>
      </div>
      <div className="examiner-heading"><div><h1>{room?.candidate_name ?? '考试结果'}</h1>
        {room && <p className="dossier-meta">{room.exam_title}<span>共 {room.stage_count} 题</span><span data-status={room.exam_status}>{states[room.exam_status]}</span></p>}</div></div>
      <div className="examiner-layout">
      {room && room.stages.length > 1 && <nav className="examiner-stages ink-tabs" aria-label="题目">{room.stages.map((item, i) =>
        <button key={item.id} disabled={busy || !item.receipt || room.exam_status !== 'completed'} aria-pressed={item.id === stage}
          onClick={() => selectStage(item)}>
          <strong>{i + 1}. {item.title}</strong><small>{item.decision ? `${item.decision.score.final} 分 · 已锁定` : item.receipt ? '已交卷' : '待交卷'}</small>
        </button>)}</nav>}
      {detail && <article className="examiner-content">
        <aside className="dossier-score"><h2>本题得分</h2>
          <p className="score-value">{stageScore === null ? '待评定' : <>{stageScore}<small> / 100</small></>}</p>
          {detail.grading.message && <p className="score-note">{detail.grading.message}</p>}
          {detail.grading.state === 'four_stage' && <a className="flow-primary" href={`/admin/r2/four/${detail.receipt.id}?room=${encodeURIComponent(roomId)}`}>查看逐题评定 <WorkspaceIcon name="forward" /></a>}
        </aside>
        <div className="dossier-reading"><h2 className="dossier-title">{detail.title}</h2>
        <nav className="examiner-tabs ink-tabs" aria-label="答卷内容">
          <button aria-pressed={tab === 'grades'} onClick={() => setTab('grades')}>评分与答卷</button>
          <button aria-pressed={tab === 'timeline'} onClick={() => { setTab('timeline'); if (!timeline) void loadTimeline(); }}>作答过程</button>
        </nav>
        {tab === 'grades' ? <>
        <section className="examiner-card">
        <div className="answer-caption"><h3>考生答卷</h3>
          {detail.submission.question_version_id && <details className="question-version"><summary>题目版本</summary><code>{detail.submission.question_version_id}</code></details>}</div>
        {detail.submission.phases.flatMap(phase => (phase.questions ?? []).map(question => {
          const answer = phase.answers[question.id];
          const canAnswer = !!answer || phase.definition?.capabilities?.includes('edit_answers');
          const phaseName = detail.submission.question_version_id && phase.definition?.title;
          const title = phaseName && phaseName !== question.title ? phaseName + ' · ' + question.title : question.title;
          return <section key={phase.id + ':' + question.id} className="dossier-question">
            {canAnswer && <><h4>{title}</h4><SealedAnswer id={question.id} value={answer?.value} /></>}
            <details><summary>{canAnswer ? '查看题面' : title}</summary><pre>{question.body}</pre></details>
          </section>;
        }))}
        {detail.submission.summary?.value && <p>提交说明：{detail.submission.summary.value}</p>}
        </section>
        {detail.submission.question_version_id && detail.receipt.kind === 'code' &&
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
        <h3>作答过程</h3>
        {!timeline ? <button disabled={busy} onClick={() => void loadTimeline()}>加载作答过程</button> :
          <><label>对话 <select disabled={busy} value={conversation} onChange={event => { setConversation(event.target.value); void loadTimeline(0, event.target.value); }}>
            <option value="">全部对话</option>{timeline.conversations.map(item => <option key={item.id} value={item.id}>{item.title}</option>)}
          </select></label>
          {!timeline.items.length && <p>没有可回放的 Agent 记录。</p>}
          <ol className="examiner-timeline">{timeline.items.map(event => <li key={event.id}><strong>{event.actor === 'candidate' ? '考生' : 'Agent'}</strong> <small>{time(event.occurred_at)}</small>
            {event.text ? <p className="examiner-preserve">{event.text}</p> : <p>{eventLabel(event)} · {event.status}{event.approval && ` · ${event.approval}`}{event.exit_code != null && ` · 退出码 ${event.exit_code}`}</p>}
            {event.diff_id && <details onToggle={e => { if (e.currentTarget.open && !diffs[event.id]) void loadDiff(event); }}>
              <summary>查看差异 · {event.path}</summary><pre>{diffs[event.id]?.diff ?? '正在读取差异…'}</pre>
              {diffs[event.id]?.truncated && <p>仅存历史预览</p>}
              {diffs[event.id]?.next_cursor != null && <button disabled={busy} onClick={() => void loadDiff(event, diffs[event.id].next_cursor!)}>加载下一段差异</button>}
            </details>}
          </li>)}</ol>
          {timeline.next_cursor !== null && <button disabled={busy} onClick={() => void loadTimeline(timeline.next_cursor!)}>加载更多</button>}</>}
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
            } finally { refresh(v => v + 1); }
          })}>确认锁定</button>
        </section>}
        </section>}
        </div></article>}
      </div>
    </> : <>
      <header className="examiner-heading room-page-heading">
        <h1>{creating ? customPaper ? '自选组卷' : '创建房间' : '考试房间'}</h1>
        <div className="room-page-actions" role="group" aria-label="考试管理">
          {creating && customPaper
            ? <button type="button" disabled={busy} onClick={() => leaveWithDraft('bank')}><WorkspaceIcon name="book" />题库</button>
            : !creating && <a href={bankUrl('public', null)}><WorkspaceIcon name="book" />题库</a>}
          {!creating && roomMeta?.can_create_paper && <button type="button" disabled={busy} onClick={() => openForm(true)}><WorkspaceIcon name="clipboard" />自选组卷</button>}
          {!creating && <button className="flow-primary" disabled={busy || !(roomMeta?.current_template?.can_create || roomMeta?.can_create_paper)} onClick={() => openForm(!roomMeta?.current_template?.can_create)}><WorkspaceIcon name="add" />创建房间</button>}
        </div>
      </header>
      {creating && <form className="examiner-card examiner-create-form" aria-label="创建考试房间" onSubmit={e => { e.preventDefault(); void run(async () => {
        const created = await request<{ room: Room; token: string | null; entry_url: string }>(rooms, {
          candidate_name: name, admission_expires_at: Math.floor(new Date(expiry).getTime() / 1000),
          ...(customPaper ? { paper: { items: selection.items.map(q => ({ question_version_id: q.question_version_id })), same_repository_only: selection.sameRepository } }
            : { template_version: roomMeta?.current_template?.version }),
          request_key: createKey,
        });
        setCredential(created.token ? { id: created.room.id, token: created.token, entry_url: created.entry_url } : null);
        setMessage(`已为${name}创建房间。`);
        closeForm(); setFilter(''); setQuery(''); refresh(v => v + 1);
      }); }}>
        <div className="compose-heading"><h2>{customPaper ? '组卷选题' : '试卷设置'}</h2><div className="compose-options">
        {roomMeta?.can_create_paper && <label>试卷<select disabled={busy} value={customPaper ? 'custom' : 'fixed'}
          onChange={e => changePaperMode(e.target.value === 'custom')}>
          {roomMeta.current_template?.can_create && <option value="fixed">原固定卷</option>}
          <option value="custom">自选题目</option>
        </select></label>}
        {customPaper && <button type="button" disabled={busy || !authoringEnabled} onClick={() => leaveWithDraft('authoring')}>{authoringEnabled ? '出题' : '出题（待接入）'}</button>}
        </div></div>
        {customPaper ? <fieldset className="paper-fieldset" aria-label="组卷选题" disabled={busy}>
          <PaperPicker scope={scope} onScope={setScope} value={selection} onExpired={onExpired} onChange={v => { setSelection(v); setCreateKey(crypto.randomUUID()); }}>
            {admission}
          </PaperPicker>
        </fieldset> : <><p className="flow-note">{roomMeta?.current_template?.title}</p>{admission}</>}
      </form>}
      {!creating && <section className="examiner-card examiner-list">
      <div className="room-list-heading"><h2>房间列表</h2><a href="/admin/r2/submissions">历史答卷与评分 <span aria-hidden="true">→</span></a></div>
      <div className="examiner-toolbar examiner-filters">
        <input aria-label="搜索考生" placeholder="搜索考生姓名" value={query} onChange={e => changeSearch(e.target.value, filter)} />
        <select aria-label="考试状态" value={filter} onChange={e => changeSearch(query, e.target.value)}><option value="">全部状态</option>{Object.entries(states).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select>
      </div>
      {list && !list.meta.current_template?.can_create && !list.meta.can_create_paper && <p>房间创建需要启用试卷与凭证配置。</p>}
      <div className="examiner-scroll"><table className="room-table" aria-label="考试房间列表"><colgroup>{['candidate','paper','status','deadline','grade','action'].map(col => <col className={'room-col-' + col} key={col} />)}</colgroup><thead><tr><th>考生</th><th>试卷</th><th>考试状态</th><th>入场截止</th><th>评阅进度</th><th>操作</th></tr></thead>
        <tbody>{list?.items.flatMap(item => [
          <tr key={item.id} className="room-row"><td><strong title={item.candidate_name}>{item.candidate_name}</strong></td><td data-label="试卷">{item.exam_title}</td><td><span className="examiner-badge" data-status={item.exam_status}>{states[item.exam_status]}</span></td><td data-label="入场截止"><time dateTime={new Date(item.admission_expires_at * 1000).toISOString()}>{deadline.format(item.admission_expires_at * 1000)}</time></td><td data-label="评阅进度">
            {item.grading ? <span className="room-grade">{item.grading.published ? '已发布' : `已评 ${item.grading.graded}/${item.grading.total} · ${item.grading.graded === item.grading.total ? '待发布' : item.grading.needs_review ? '有待复核' : '待评定'}`}</span> : <span className="room-na">—</span>}</td><td className="room-row-actions">
            {!item.token_available && item.exam_status !== 'completed' && <span className="room-na">—</span>}
            {item.exam_status === 'completed' && <button onClick={() => {
              setCredential(null);
              onNavigate(item.grading?.review_submission_id
                ? `/admin/r2/four/${item.grading.review_submission_id}?room=${encodeURIComponent(item.id)}`
                : `/admin/r2/rooms/${item.id}`);
            }}>{item.grading ? '阅卷' : '查看结果'}</button>}
            {item.token_available && <button disabled={busy} aria-expanded={credential?.id === item.id} onClick={() => {
              setMessage('');
              if (credential?.id === item.id) setCredential(null);
              else void run(() => showCredential(item.id));
            }}>入场凭证</button>}
          </td></tr>,
          ...(credential?.id === item.id ? [<tr className="examiner-token" key={item.id + ':token'}><td colSpan={6}><div className="room-credential"><strong>入场凭证</strong><code>{credential.token}</code><div className="credential-actions">
            <a href={credential.entry_url} target="_blank" rel="noopener noreferrer">打开考生入口</a>
            <button onClick={() => void run(async () => { await navigator.clipboard.writeText(credential.token); setMessage('已复制凭证'); })}>复制凭证</button>
            <button onClick={() => void run(async () => { await navigator.clipboard.writeText(`${new URL(credential.entry_url, location.origin)}\n入场凭证：${credential.token}\n截止：${time(item.admission_expires_at)}`); setMessage('已复制入场信息'); })}>复制入场信息</button>
          </div>{message && <p role="status">{message}</p>}</div></td></tr>] : []),
        ])}</tbody></table></div>
      {!list && !error && <p className="flow-note" role="status">正在读取房间…</p>}
      {!list && error && <button disabled={busy} onClick={() => { setError(''); refresh(v => v + 1); }}>重新读取房间</button>}
      {list && !list.items.length && <p className="flow-note">没有符合条件的房间。</p>}
      {list?.next_cursor && <button disabled={busy} onClick={() => void run(loadMoreRooms)}>加载更多</button>}
      </section>}
    </>}
  </section>;
}
