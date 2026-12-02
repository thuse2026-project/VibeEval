import { WorkspaceIcon } from "../../shared/components/WorkspaceIcon";
import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "../../shared/api";
import { EvidenceDiff } from "../../shared/components/EvidenceDiff";
import { AnswerLayout } from "../../shared/components/AnswerLayout";
import { renderMarkdown } from "../../shared/markdown";
import "../../candidate/multistage/multistage.css";
import "../../candidate/multistage/candidateAppearance.css";
import "./four-stage-review.css";

type Criterion = {
  key: string;
  label: string;
  maximum: number;
  answer_id: string;
  group: string;
  evidence_required?: boolean;
};
type Stage = {
  submission_id: string | null;
  title: string;
  score: number | null;
};
type RelatedEvent = { id: string; kind: string; status?: string | null };
type Evidence = {
  id: string;
  kind: string;
  actor: string;
  at?: number;
  data: Record<string, unknown>;
  related?: RelatedEvent[];
};
type SuggestedMark = {
  key?: string;
  criterion_id?: string;
  score: number | null;
  reason: string;
  quote?: string;
  answer_quote?: string;
  evidence?: unknown[];
};
type Proposal = {
  marks?: SuggestedMark[];
  questions?: { question_id: string; marks: SuggestedMark[] }[];
  review_note?: string;
};
type EventRef = { event_id: string };
type ProcessSuggestion = {
  score: number | null;
  reason?: string;
  evidence?: EventRef[];
  claims?: { text: string; evidence: EventRef[] }[];
  review_note?: string;
};
type SavedReview = {
  reviewed_answers?: Record<string, number>;
  confirm_answer_marks?: boolean;
  scores: Record<string, number | null>;
  evidence_notes?: Record<string, string>;
  evidence_refs?: Record<string, string>;
  reason: string;
  gap_reviewed: boolean;
  raw: number | null;
  final: number | null;
};
type Material = {
  suggested_scores?: Record<string, number>;
  metadata: { title: string; candidate_name: string; kind: string };
  revision: string;
  fixed_answers?: Record<string, number> | null;
  answer_review_plan?: Record<string, number | null> | null;
  supports_process_review?: boolean;
  retry_unavailable_after?: number | null;
  questions: { id: string; title: string; body: string }[];
  answers: Record<string, unknown>;
  rubric: Criterion[];
  basis: {
    content_sha256: string;
    code_sha256?: string;
    evidence?: { completeness: string; reason?: string };
  };
  files: { path: string; content: string }[];
  components: {
    process?: { status: string; suggestion?: ProcessSuggestion };
    objective?: {
      score: number | null;
      status: string;
      cap?: number | null;
      groups?: { name: string; core?: boolean; passed: boolean }[];
    };
    answers: {
      status: string;
      reason?: string;
      attempts?: { failure?: string | null }[];
      suggestion?: Proposal | null;
    };
    examiner_review?: SavedReview;
    process_review?: SavedReview;
  };
  exam: {
    stages: Stage[];
    revision: string;
    ready: boolean;
    publication: { examiner: string; published_at: number } | null;
  };
};
type EvidencePage = { items: Evidence[]; next_cursor: number | null; related?: Record<string, RelatedEvent[]> };
const savedReview = (m: Material) => m.components.examiner_review ?? m.components.process_review;
const withRelations = (page: EvidencePage) => page.items.map(item => ({ ...item, related: page.related?.[item.id] }));
const pretty = (v: unknown) =>
  typeof v === "string" ? v : JSON.stringify(v, null, 2);
const base = "/api/v1/admin/r2/submissions";
const failureLabels: Record<string, string> = {
  MODEL_UNAVAILABLE: "模型服务不可用",
  INVALID_RESPONSE_FORMAT: "模型回复格式未通过校验",
  GRADING_BINDING_CHANGED: "评分材料或模型配置已变更",
  INPUT_EXCEEDS_BUDGET: "材料超过模型输入上限",
  MISSING_MODEL_CONTENT: "模型未返回评分内容",
  EVIDENCE_REQUIRED: "缺少可核验的冻结文件或操作记录引用",
  ANSWER_QUOTE_MISMATCH: "所引文字与封存答案不一致",
  CRITERION_SET_MISMATCH: "模型返回的分项与量表不一致",
};

const eventLabels: Record<string, string> = {
  message: "消息", approval: "审批", command: "执行命令", edit: "文件改动",
  terminal: "终端记录", test_run: "运行测试",
};
const actorLabels: Record<string, string> = { candidate: "考生", agent: "Agent", system: "系统" };

function EvidenceCard({ event, busy, jump }: { event: Evidence; busy: boolean; jump: (id: string) => void }) {
  const d = event.data;
  const output = [d.output, d.stdout, d.stderr].filter(v => typeof v === "string" && v).join("\n");
  const command = Array.isArray(d.argv) ? d.argv.map(String).join(" ") : typeof d.command === "string" ? d.command : "";
  const labels: Record<string, string> = {
    approved: "已批准", rejected: "已拒绝", succeeded: "成功", failed: "失败",
    denied: "未执行", cancelled: "已取消", expired: "已过期",
  };
  const status = typeof d.status === "string" ? labels[d.status] ?? d.status : "";
  const preview = [d.path, d.text, command, output].find(v => typeof v === "string" && v.trim());
  return <details id={event.id} className="review-event" data-actor={event.actor} tabIndex={-1}>
    <summary><strong>{actorLabels[event.actor] ?? event.actor}</strong> · {eventLabels[event.kind] ?? event.kind}
      {status && <span> · {status}</span>}{event.at != null && <time>{new Date(event.at * 1000).toLocaleTimeString("zh-CN")}</time>}
      {typeof preview === "string" && <span className="review-event-preview">{preview.trim().replace(/\s+/g, " ").slice(0, 110)}</span>}
    </summary>
    {!!event.related?.length && <div className="review-event-related">
      {event.related.map(ref => <button type="button" key={ref.id} disabled={busy} onClick={() => jump(ref.id)}>
        关联{eventLabels[ref.kind] ?? ref.kind}{ref.status && " · " + (labels[ref.status] ?? ref.status)}
      </button>)}
    </div>}
    {typeof d.text === "string" && <div className="agent-markdown" dangerouslySetInnerHTML={renderMarkdown(d.text, true)} />}
    {command && <pre>{command}</pre>}
    {typeof d.exit_code === "number" && <small>退出码 {d.exit_code}</small>}
    {output && <pre>{output}</pre>}
    {(d.truncated === true || d.output_truncated === true || d.stdout_preview_has_more === true || d.stderr_preview_has_more === true) && <small>已保存输出的预览</small>}
    {typeof d.path === "string" && typeof d.diff !== "string" && <p>{d.path}</p>}
    {typeof d.diff === "string" && <EvidenceDiff diff={d.diff}
      label={d.status === "succeeded" || event.actor === "candidate" ? "代码差异" : "拟议差异"}
      path={typeof d.path === "string" ? d.path : undefined} truncated={d.diff_truncated === true} />}
  </details>;
}

export default function FourStageReview({
  sid,
  examiner,
  onExpired,
}: {
  sid: string;
  examiner: string;
  onExpired: () => void;
}) {
  const [data, setData] = useState<Material | null>(null),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(false);
  const [scores, setScores] = useState<Record<string, string>>({}),
    [pending, setPending] = useState<Record<string, boolean>>({}),
    [notes, setNotes] = useState<Record<string, string>>({}),
    [refs, setRefs] = useState<Record<string, string>>({}),
    [reasonDraft, setReason] = useState<string | null>(null),
    [ack, setAck] = useState(false);
  const [items, setItems] = useState<Evidence[]>([]),
    [cursor, setCursor] = useState<number | null>(0),
    [file, setFile] = useState("");
  const [reference, setReference] = useState<"evidence" | "files">("evidence");
  const [focusedSlice, setFocusedSlice] = useState(false);
  const [evidenceTarget, setEvidenceTarget] = useState<{ id: string } | null>(null);
  useEffect(() => {
    if (!evidenceTarget) return;
    const target = document.getElementById(evidenceTarget.id);
    if (target instanceof HTMLDetailsElement) {
      target.open = true;
      target.scrollIntoView({ block: "nearest" });
      target.focus({ preventScroll: true });
    }
  }, [evidenceTarget]);
  const [overview, setOverview] = useState(() => new URLSearchParams(window.location.search).get("view") === "exam");
  const hasEvidence = !!data?.basis.evidence;
  const [loadingEvidence, setLoadingEvidence] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [draftMessage, setDraftMessage] = useState("");
  const [savingReview, setSavingReview] = useState(false);
  const [answerReview, setAnswerReview] = useState<Record<string, string>>({});
  const [confirmAnswerMarks, setConfirmAnswerMarks] = useState(false);
  const draftKey = JSON.stringify(["vibeeval.process-draft.v1", examiner, sid]);
  const path = sid + "/four-stage";
  const room = new URLSearchParams(window.location.search).get("room");
  const roomQuery = room && /^room_[a-f0-9]{32}$/.test(room) ? "?room=" + room : "";
  const fail = useCallback(
    (e: unknown) => {
      if (e instanceof ApiError && e.status === 401) onExpired();
      else setError(e instanceof Error ? e.message : "读取失败");
    },
    [onExpired],
  );
  useEffect(() => {
    if (!hasEvidence) return;
    let active = true;
    setLoadingEvidence(true);
    api<EvidencePage>(sid + "/four-stage/evidence?after=0", undefined, base).then(page => {
      if (active) {
        setItems(withRelations(page));
        setCursor(page.next_cursor);
      }
    }).catch(e => { if (active) fail(e); }).finally(() => { if (active) setLoadingEvidence(false); });
    return () => { active = false; };
  }, [hasEvidence, sid, fail]);
  const reload = useCallback(async (draftBase?: Material) => {
    const m = await api<Material>(path + "/materials", {}, base, 90000);
    setData(m);
    const r = savedReview(m);
    if (!draftBase || JSON.stringify(m.answer_review_plan) !== JSON.stringify(draftBase.answer_review_plan)
        || JSON.stringify(savedReview(draftBase)) !== JSON.stringify(r) || m.exam.publication) {
      setAnswerReview(Object.fromEntries(Object.entries(r?.reviewed_answers ?? {}).map(([k,v]) => [k, String(v)])));
      setConfirmAnswerMarks(r?.confirm_answer_marks ?? false);
    }
    if (draftBase && !m.exam.publication) {
      if (JSON.stringify(savedReview(draftBase)) === JSON.stringify(r)) return;
      setError("本题的已保存评定已更新，已载入最新评定，请重新核对。");
    }
    setScores(
      Object.fromEntries(
        m.metadata.kind === "code"
          ? [["process.total", r?.scores["process.total"]?.toString() ?? ""]]
          : m.rubric.map((c) => [c.key, r?.scores[c.key]?.toString() ?? ""]),
      ),
    );
    setReason(null);
    setPending(
      Object.fromEntries(
        m.metadata.kind === "code"
          ? [["process.total", r?.scores["process.total"] === null]]
          : m.rubric.map((c) => [c.key, r?.scores[c.key] === null]),
      ),
    );
    const relevant = (values?: Record<string, string>) => Object.fromEntries(Object.entries(values ?? {}).filter(([k]) =>
      m.metadata.kind !== "code" || k === "process.total" || m.answer_review_plan?.[k] === null));
    setNotes(relevant(r?.evidence_notes));
    setRefs(relevant(r?.evidence_refs));
    setAck(r?.gap_reviewed ?? false);
    setConfirm(false);
    setDirty(false);
    setDraftMessage("");
    if (m.metadata.kind !== "code" || m.exam.publication) return;
    try {
      const saved = JSON.parse(sessionStorage.getItem(draftKey) ?? "null");
      if (!saved) return;
      if (saved.review !== JSON.stringify(r ?? null) || saved.content !== m.basis.content_sha256) {
        sessionStorage.removeItem(draftKey);
        return;
      }
      if ([saved.score, saved.note, saved.ref, saved.reason].every(value => typeof value === "string")
          && typeof saved.pending === "boolean" && typeof saved.ack === "boolean") {
        setScores({ "process.total": saved.score });
        setPending({ "process.total": saved.pending });
        setNotes({ "process.total": saved.note });
        setRefs({ "process.total": saved.ref });
        setReason(saved.reason);
        setAck(saved.ack);
        setDirty(true);
        setDraftMessage("已恢复本页草稿，尚未提交评定。");
      }
    } catch { /* Browser storage may be unavailable. Server grading remains available. */ }
  }, [path, draftKey]);
  useEffect(() => {
    void reload().catch(fail);
  }, [reload, fail]);
  async function action(url: string, body: unknown) {
    setBusy(true);
    setError("");
    try {
      const submitting = url === path + "/review";
      setSavingReview(submitting);
      await api(url, body, base, 180000);
      if (submitting) {
        try { sessionStorage.removeItem(draftKey); } catch { /* Storage may be disabled. */ }
        setDraftMessage("");
      }
      const keepProcessDraft = dirty && data?.metadata.kind === "code" && url !== path + "/review";
      await reload(keepProcessDraft ? data : undefined);
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
      setSavingReview(false);
    }
  }
  async function more(fromStart = false) {
    const after = fromStart ? 0 : cursor;
    if (after === null) return;
    setBusy(true);
    try {
      const v = await api<EvidencePage>(
        path + "/evidence?after=" + after,
        undefined,
        base,
      );
      setItems((old) => fromStart ? withRelations(v) : [...old, ...withRelations(v)]);
      setCursor(v.next_cursor);
      if (fromStart) setFocusedSlice(false);
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  }
  async function jumpToEvidence(id: string) {
    setReference("evidence");
    setBusy(true);
    try {
      if (!items.some(item => item.id === id)) {
        const result = await api<EvidencePage>(path + "/evidence?event_id=" + encodeURIComponent(id), undefined, base);
        setItems(withRelations(result));
        setCursor(result.next_cursor);
        setFocusedSlice(true);
      }
      setEvidenceTarget({ id });
    } catch (e) { fail(e); }
    finally { setBusy(false); }
  }
  const answers = data?.components.answers;
  const suggestion = answers?.reason === "GRADING_BINDING_CHANGED" || answers?.attempts?.at(-1)?.failure ? null : answers?.suggestion;
  const marks =
    suggestion?.marks ??
    suggestion?.questions?.flatMap((q) =>
      q.marks.map((m) => ({ ...m, key: q.question_id + "." + m.criterion_id })),
    ) ??
    [];
  const locked = !!data?.exam.publication || busy;
  const objective = data?.components.objective;
  const review = data && savedReview(data);
  const partial = data?.basis.evidence?.completeness === "partial";
  const controlled = data?.metadata.kind === "code";
  const editable: Criterion[] = controlled
    ? [{ key: "process.total", label: "过程分", maximum: 10, answer_id: "", group: "process", evidence_required: true }]
    : data?.rubric ?? [];
  const process = data?.components.process?.suggestion;
  const footnotes = [...new Set((process?.claims?.flatMap(claim => claim.evidence) ?? process?.evidence ?? []).map(ref => ref.event_id))];
  const evidenceLinks = (refs: EventRef[]) => [...new Set(refs.map(ref => ref.event_id))].map(id => {
    const number = footnotes.indexOf(id) + 1;
    return <sup key={id}><button type="button" className="evidence-footnote" disabled={busy || loadingEvidence}
      aria-label={'查看依据 ' + number} onClick={() => void jumpToEvidence(id)}>{number}</button></sup>;
  });
  const back = roomQuery ? `/admin/r2/rooms/${room}?submission=${encodeURIComponent(sid)}` : "/admin/r2/submissions";
  if (!data) return <div className="examiner-review-message">
    <a href={back}>← 返回</a>
    {error ? <p className="flow-error" role="alert">{error}</p> : <p role="status">正在读取封存材料…</p>}
  </div>;
  const evidence = data.basis.evidence;
  const showFiles = !evidence || reference === "files";
  const count = data.exam.stages.filter(stage => stage.score != null).length;
  const publication = data.exam.publication;
  const manualCriteria = data.rubric.filter(c => data.answer_review_plan?.[c.key] === null);
  const hasAnswerReview = !!data.answer_review_plan;
  const noteOnly = hasAnswerReview && manualCriteria.length === 0;
  const reviewedAnswers = Object.fromEntries(manualCriteria.filter(c => answerReview[c.key]?.trim())
    .map(c => [c.key, Number(answerReview[c.key])]));
  const enteredScores = Object.fromEntries(Object.entries(scores).map(([key, value]) =>
    [key, pending[key] || !value.trim() ? null : Number(value)]));
  const currentScores = Object.entries({ ...enteredScores, ...reviewedAnswers });
  const suggestions = data.suggested_scores ?? (controlled ? { "process.total": process?.score }
    : Object.fromEntries(marks.map(mark => [mark.key, mark.score])));
  const needsReason = currentScores.some(([key, score]) => {
    const old = review?.scores[key];
    const suggested = suggestions[key];
    return score != null && (old != null || suggested != null) && score !== old && score !== suggested;
  });
  const replacingScore = currentScores.some(([k, v]) => review?.scores[k] != null && v !== review.scores[k]);
  const reason = reasonDraft ?? (needsReason || replacingScore ? "" : review?.reason ?? "");
  const savedAnswerMarks = Object.entries(data.answer_review_plan ?? {}).map(([k, v]) => v ?? review?.reviewed_answers?.[k]);
  const savedAnswerPoints = savedAnswerMarks.length && (!noteOnly || review?.confirm_answer_marks) && savedAnswerMarks.every(v => v != null)
    ? Number(savedAnswerMarks.reduce((sum, v) => sum + v, 0).toFixed(2)) : null;
  const missingGrades: string[] = [];
  if (controlled && !data.fixed_answers && !hasAnswerReview) missingGrades.push("AI 问答评分通过校验");
  if (controlled && (objective?.status !== "completed" || objective.score == null)) missingGrades.push("客观评测完成");
  const evidenceSource = (key: string, label: string) => (
    <label>{label}
      <select required value={refs[key] ?? ""} onChange={event => setRefs({ ...refs, [key]: event.target.value })}>
        <option value="">选择冻结文件或已读取的操作记录</option>
        {refs[key]?.startsWith("event:") && !items.some(item => "event:" + item.id === refs[key]) &&
          <option value={refs[key]}>{refs[key]}</option>}
        {items.map(item => <option key={item.id} value={"event:" + item.id}>{item.kind} · {item.id}</option>)}
        {data.files.map(file => <option key={file.path} value={"file:" + file.path}>{file.path}</option>)}
      </select>
    </label>
  );
  const saveReview = (form: HTMLFormElement | null) => {
    if (locked || !form?.reportValidity()) return;
    if (needsReason && !reason.trim()) {
      setError("请填写本次调整分数的原因");
      return;
    }
    void action(path + "/review", {
      revision: data.revision,
      ...(data.answer_review_plan || review?.reviewed_answers ? { reviewed_answers: reviewedAnswers } : {}),
      ...(noteOnly ? { confirm_answer_marks: confirmAnswerMarks } : {}),
      scores: enteredScores,
      evidence_notes: Object.fromEntries(
        Object.entries(notes).filter(([k, v]) => v.trim() && (!controlled || k === "process.total" || k in reviewedAnswers)),
      ),
      evidence_refs: Object.fromEntries(
        Object.entries(refs).filter(([k, v]) => !pending[k] && v && (!controlled || k === "process.total" || reviewedAnswers[k] > 0)),
      ),
      // Older servers require a nonempty reason even for an unadjusted score.
      reason: reason.trim() || (data.suggested_scores ? "" : "本次未填写调整原因。"),
      gap_reviewed: ack,
    });
  };
  if (overview) return <section className="examiner-grade-overview">
    <button type="button" className="flow-link" onClick={() => { setOverview(false); setConfirm(false); }}>← 返回本题阅卷</button>
    <header className="examiner-masthead"><p>{data.metadata.candidate_name}</p><h1>整场成绩</h1>
      <span>{publication ? "已发布" : data.exam.ready ? "待发布" : "阅卷中"} · {count}/{data.exam.stages.length} 已评</span>
    </header>
    <ol>{data.exam.stages.map(stage => <li key={stage.title}><strong>{stage.title}</strong>
      {stage.score != null && <progress className="grade-meter" aria-hidden="true" max={100} value={stage.score} />}
      <span>{stage.score == null ? "待评定" : stage.score + " 分"}</span>
    </li>)}</ol>
    {error && <p role="alert">{error}</p>}
    {dirty && <p>本题有未保存的修改，请返回本题保存。</p>}
    {!publication && !data.exam.ready && <p>全部题目完成评定后可发布。</p>}
    <section aria-label="发布成绩">
      {publication ? <p>已由 {publication.examiner} 确认发布 · {new Date(publication.published_at * 1000).toLocaleString("zh-CN")}</p>
        : confirm ? <>
          <p>确认后将锁定以上四份评定。考生端继续显示离场页。</p>
          <button className="flow-primary" disabled={busy} onClick={() => void action(path + "/publish", { revision: data.exam.revision, confirm: true })}>
            确认发布四题成绩
          </button>
          <button className="flow-link" disabled={busy} onClick={() => setConfirm(false)}>返回核对</button>
        </> : <button className="flow-primary" disabled={busy || dirty || !data.exam.ready} onClick={() => setConfirm(true)}>核对并发布</button>}
    </section>
  </section>;
  return <div className="answer-studio four-stage-review">
    <AnswerLayout navigationLabel="切换题目" referenceLabel="阅卷材料" navigation={<>
      <a className="review-back" href={back}>← {roomQuery ? "返回本场考试" : "返回答卷列表"}</a>
      <h2>本场考试</h2>
      <p>{count} / {data.exam.stages.length} 已评</p>
      <ol className="review-stages">
        {data.exam.stages.map((stage, index) => <li key={stage.title}>
          {stage.submission_id
            ? <a aria-current={stage.submission_id === sid ? "page" : undefined} href={"/admin/r2/four/" + stage.submission_id + roomQuery}>
                <b>{String(index + 1).padStart(2, "0")}</b><span>{stage.title}</span><small>{stage.score ?? "待评"}</small>
              </a>
            : <span>{stage.title} · 待交卷</span>}
        </li>)}
      </ol>
      <button className="examiner-grade-overview-link" onClick={() => setOverview(true)}><WorkspaceIcon name="clipboard" />整场成绩与发布</button>
    </>} reference={<>
      <div className="reference-tabs" aria-label="阅卷材料类型">
        {evidence && <button type="button" aria-pressed={!showFiles} onClick={() => setReference("evidence")}><WorkspaceIcon name="chat" />作答过程</button>}
        <button type="button" aria-pressed={showFiles} onClick={() => setReference("files")}><WorkspaceIcon name="code" />冻结代码</button>
      </div>
      <div hidden={showFiles} className="review-reference">
        {evidence?.completeness === "partial" && <p className="flow-note">过程记录有采集缺口{evidence.reason ? " · " + evidence.reason : ""}</p>}
        {focusedSlice && <button type="button" disabled={busy} onClick={() => void more(true)}>从头查看完整过程</button>}
        {items.map(item => <EvidenceCard key={item.id} event={item} busy={busy || loadingEvidence} jump={id => void jumpToEvidence(id)} />)}
        {loadingEvidence && <p role="status">正在读取作答过程…</p>}
        {evidence && !loadingEvidence && cursor !== null && <button type="button" disabled={busy} onClick={() => void more()}>{items.length ? "加载更多记录" : "读取作答过程"}</button>}
        {cursor === null && items.length === 0 && <p className="flow-note">本题没有已保存的操作记录。</p>}
      </div>
      <div hidden={!showFiles} className="review-reference">
        {data.files.length ? <label className="reference-file">查看冻结文件
          <select value={file} onChange={event => setFile(event.target.value)}>
            <option value="">选择文件</option>
            {data.files.map(item => <option key={item.path}>{item.path}</option>)}
          </select>
        </label> : <p className="flow-note">本题未提交代码文件。</p>}
        {file && <pre className="review-code">{data.files.find(item => item.path === file)?.content}</pre>}
        {data.basis.code_sha256 && <details className="review-hash"><summary>代码摘要</summary><code>{data.basis.code_sha256}</code></details>}
      </div>
    </>}>
      <header className="review-paper-heading">
        <p>{data.metadata.candidate_name} · {publication ? "已发布，评定已锁定" : review?.final != null ? "本题已评定" : "本题待评定"}</p>
        <h1>{data.metadata.title}</h1>
      </header>
      {error && <p className="flow-error" role="alert">{error}</p>}
      {controlled && <dl className="review-score-strip">
        <div><dt>客观评测</dt><dd>{objective?.score ?? "—"} <small>/ 70</small></dd></div>
        <div><dt>{hasAnswerReview ? "问答分（含人工复核）" : "AI 问答分"}</dt><dd>{data.fixed_answers ? Number(Object.values(data.fixed_answers).reduce((sum, n) => sum + n, 0).toFixed(2)) : savedAnswerPoints == null ? "—" : Number(savedAnswerPoints.toFixed(2))} <small>/ 20</small></dd></div>
        <div><dt>考官过程分</dt><dd>{review?.scores["process.total"] ?? "—"} <small>/ 10</small></dd></div>
      </dl>}
      <div className="review-main">
          <section>
            <h2>封存答卷</h2>
            {data.questions.map((q) => (
              <details className="sealed-answer" key={q.id}>
                <summary>{q.title}</summary>
                <p>{q.body}</p>
                <pre>{pretty(data.answers[q.id]) || "未填写"}</pre>
              </details>
            ))}
          </section>
          <section>
            <h2 id="grading-basis" tabIndex={-1}>评分依据</h2>
            {data.components.objective && (
              <p>
                客观评测 {data.components.objective.score ?? "待评"} / 70{" "}
                <button
                  disabled={locked}
                  onClick={() => void action(sid + "/evaluate", {})}
                >
                  运行客观评测
                </button>
              </p>
            )}
            {objective?.cap != null && (
              <p>
                本题上限 {objective.cap} 分。未通过的核心测试：
                {objective.groups
                  ?.filter((g) => g.core && !g.passed)
                  .map((g) => g.name)
                  .join("、") || "核心修复验证"}
                。
              </p>
            )}
            {data.components.examiner_review && review && (
              <p>
                {review.final === null ? (
                  "仍有分项待复核，整场暂不能发布。"
                ) : (
                  <>
                    原始合计 {review.raw} 分 · 本题最终 {review.final} 分
                  </>
                )}
              </p>
            )}
            <p>
              {hasAnswerReview ? `问答评分 · ${savedAnswerPoints == null ? "待定" : savedAnswerPoints + " / 20"}`
                : controlled ? `AI 问答评分（只读） · ${data.fixed_answers ? Number(Object.values(data.fixed_answers).reduce((sum, value) => sum + value, 0).toFixed(2)) + " / 20" : "待定"}` : "问答建议"} ·{" "}
              {(
                {
                  pending: "待评分",
                  retryable: "可重试一次",
                  suggested: "已生成",
                  needs_review: savedAnswerPoints == null ? "需人工复核" : "已人工复核",
                } as Record<string, string>
              )[data.components.answers.status] ??
                data.components.answers.status}
              {data.retry_unavailable_after != null ? <button type="button" disabled={locked}
                onClick={() => void action(path + "/suggest", { retry_unavailable_after: data.retry_unavailable_after })}>
                重新运行 AI 问答评分
              </button> : controlled && data.components.answers.status === "needs_review" ? (
                hasAnswerReview ? <a href="#answer-review">查看问答复核</a> : <span>当前服务器尚未提供问答复核入口。</span>
              ) : <button
                disabled={
                  locked ||
                  (!controlled && !!data.components.examiner_review) ||
                  !["pending", "retryable"].includes(
                    data.components.answers.status,
                  )
                }
                onClick={() => void action(path + "/suggest", {})}
              >
                {controlled ? "运行 AI 问答评分" : "生成评分建议"}
              </button>}
            </p>
            {data.retry_unavailable_after != null &&
              <p>模型服务不可用，自动尝试已停止。服务恢复后可对本题封存答案重新评分。</p>}
            {!!data.components.answers.attempts?.length && (
              <details open={data.components.answers.status === "needs_review"}>
                <summary>
                  模型评分记录（{data.components.answers.attempts.length} 次）
                </summary>
                <ol>
                  {data.components.answers.attempts.map((a, i) => (
                    <li key={i}>
                      {a.failure
                        ? (failureLabels[a.failure] ?? a.failure)
                        : "已返回分项建议"}
                    </li>
                  ))}
                </ol>
              </details>
            )}
            {data.components.answers.reason && (
              <p>
                {failureLabels[data.components.answers.reason] ??
                  data.components.answers.reason}
              </p>
            )}
            {suggestion && (
              <details>
                <summary>分项建议、理由与引用</summary>
                {suggestion.review_note && <p>{suggestion.review_note}</p>}
                {marks.map((m) => (
                  <div key={m.key}>
                    <strong>
                      {m.key} · {m.score ?? "需复核"}
                    </strong>
                    <p>{m.reason}</p>
                    <blockquote>{m.quote ?? m.answer_quote}</blockquote>
                    {m.evidence?.map((ref, i) => ref && typeof ref === "object" && "event_id" in ref && typeof ref.event_id === "string"
                      ? <button type="button" disabled={busy || loadingEvidence} key={i} onClick={() => void jumpToEvidence(String(ref.event_id))}>查看对应操作</button>
                      : <small key={i}>{pretty(ref)}</small>)}
                  </div>
                ))}
                {!controlled && <button
                  disabled={locked}
                  onClick={() => {
                    setDirty(true);
                    setConfirm(false);
                    setScores((old) => ({
                      ...old,
                      ...Object.fromEntries(
                        marks
                          .filter((m) => m.key && m.score != null)
                          .map((m) => [m.key, String(m.score)]),
                      ),
                    }));
                  }}
                >
                  将建议分填入本题草稿
                </button>}
              </details>
            )}
          </section>
          <form
            onChange={() => {
              setDraftMessage("");
              setDirty(true);
              setConfirm(false);
            }}
            onSubmit={event => event.preventDefault()}
          >
            <h2>{controlled && !hasAnswerReview ? "确认过程分" : "考官评定"}</h2>
            {controlled && <div className="review-process">
              <p>{hasAnswerReview ? "请核对问答待复核分项，并确认本题过程分（0–10 分）。" : "客观分由测试给出，问答分由 AI 给出。考官确认本题过程分（0–10 分）。"}</p>
              {process ? <><p>AI 过程建议：{process.score ?? "证据不足"}{process.score != null && " / 10"}</p>
                {!!process.claims?.length && <ul>{process.claims.map((claim, index) =>
                  <li key={index}>{claim.text}{evidenceLinks(claim.evidence)}</li>
                )}</ul>}
                {process.review_note && <p>{process.review_note}</p>}
                {process.reason && <p>{process.reason}</p>}
                {!!process.evidence?.length && <p>整段参考依据{evidenceLinks(process.evidence)}</p>}
                {process.score != null && <button type="button" disabled={locked} onClick={() => {
                  setScores({ "process.total": String(process.score) });
                  setPending({});
                  setDirty(true);
                  setDraftMessage("过程建议已采用。可继续编辑，或保存本题评定。");
                  setConfirm(false);
                }}>采用过程建议</button>}
              </> : <button type="button" disabled={locked || partial} onClick={() => void action(path + "/suggest-process", {})}><WorkspaceIcon name="agent" />生成 AI 过程建议</button>}
            </div>}
            <fieldset disabled={locked}>
              {hasAnswerReview && <section id="answer-review" aria-labelledby="answer-review-title">
                <h3 id="answer-review-title">问答人工复核</h3>
                {noteOnly ? <>
                  <p>{suggestion?.review_note}</p>
                  <label><input type="checkbox" checked={confirmAnswerMarks} onChange={e => setConfirmAnswerMarks(e.target.checked)} /> 已核对问答分项建议，确认采用这些分数</label>
                </> : <p>对照封存答案填写以下分项。留空的分项继续待复核。</p>}
                {manualCriteria.map(c => <div className="review-criterion" key={c.key}>
                  <label>
                    <span>{c.answer_id.toUpperCase()} · {c.label}</span>
                    <input aria-label={c.key} type="number" min="0" max={c.maximum} step="0.01"
                      value={answerReview[c.key] ?? ""} onChange={e => setAnswerReview({ ...answerReview, [c.key]: e.target.value })} /> / {c.maximum}
                  </label>
                  {c.evidence_required && reviewedAnswers[c.key] > 0 && <>
                    {evidenceSource(c.key, "复核依据来源")}
                    {partial && <label>本项采用的依据<textarea required maxLength={2000} value={notes[c.key] ?? ""}
                      onChange={e => setNotes({ ...notes, [c.key]: e.target.value })} /></label>}
                  </>}
                </div>)}
              </section>}
              {editable.map((c) => (
                <div key={c.key} className="review-criterion">
                  <label>
                    <span>{c.label}</span>{" "}
                    <input
                      aria-label={c.key}
                      disabled={!!pending[c.key]}
                      required={!pending[c.key]}
                      type="number"
                      step="0.01"
                      min="0"
                      max={c.maximum}
                      value={scores[c.key] ?? ""}
                      onChange={(e) =>
                        setScores({ ...scores, [c.key]: e.target.value })
                      }
                    />{" "}
                    / {c.maximum}
                  </label>{" "}
                  <label>
                    <input
                      type="checkbox"
                      checked={!!pending[c.key]}
                      onChange={(e) =>
                        setPending({ ...pending, [c.key]: e.target.checked })
                      }
                    />{" "}
                    待复核
                  </label>
                  {partial && c.evidence_required && !pending[c.key] && evidenceSource(c.key, "依据来源")}
                  {(pending[c.key] ||
                    (partial && c.evidence_required) ||
                    notes[c.key]) && (
                    <label>
                      {pending[c.key] ? "缺少的依据" : "本项采用的依据"}
                      <textarea
                        required={
                          !!pending[c.key] || !!(partial && c.evidence_required)
                        }
                        maxLength={2000}
                        value={notes[c.key] ?? ""}
                        onChange={(e) =>
                          setNotes({ ...notes, [c.key]: e.target.value })
                        }
                      />
                    </label>
                  )}
                </div>
              ))}
              <label>
                调整原因{needsReason ? "（必填）" : "（选填）"}{" "}
                <textarea
                  required={needsReason}
                  placeholder={needsReason ? "说明为什么调整分数" : undefined}
                  maxLength={4000}
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                />
              </label>
              {data.basis.evidence?.completeness === "partial" && (
                <label>
                  <input
                    type="checkbox"
                    required
                    checked={ack}
                    onChange={(e) => setAck(e.target.checked)}
                  />
                  已核实采集缺口及可替代依据
                </label>
              )}
              {missingGrades.length > 0 && !publication && <p className="review-prerequisites">
                {data.supports_process_review
                  ? `可先保存过程评定。待${missingGrades.join("、")}后，再次保存即可核算本题总分。`
                  : `当前服务器尚未支持单独保存过程评定，需先等${missingGrades.join("、")}。`}{" "}
                <a href="#grading-basis">查看评分依据</a>
              </p>}
              <button type="button" className="flow-primary" aria-busy={savingReview}
                onClick={event => saveReview(event.currentTarget.form)}>
                {savingReview ? "正在保存评定…" : "保存本题评定"}
              </button>
              <span className="review-save-state" role="status">{draftMessage || (dirty ? "有未提交的修改" : publication ? "已发布" : data.components.process_review
                ? (hasAnswerReview && savedAnswerPoints == null ? "已保存，问答评分仍待复核。" : missingGrades.length ? "过程评定已保存，本题总分待定。" : "过程评定已保存，评分依据已齐，请再次保存以核算总分。")
                : review ? "已保存，发布前可再次修改。" : "")}</span>
              {error && <p className="flow-error">{error}</p>}
            </fieldset>
          </form>

      </div>
    </AnswerLayout>
  </div>;
}
