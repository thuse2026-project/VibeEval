import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "../../shared/api";
import { EvidenceDiff } from "../../shared/components/EvidenceDiff";
import { AnswerLayout } from "../../shared/components/AnswerLayout";
import { renderMarkdown } from "../../shared/markdown";
import { SealedAnswer } from "./SealedAnswer";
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
type Material = {
  metadata: { question_version_id?: string; title: string; candidate_name: string; kind: string };
  revision: string;
  fixed_answers?: Record<string, number> | null;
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
    examiner_review?: {
      scores: Record<string, number | null>;
      evidence_notes?: Record<string, string>;
      evidence_refs?: Record<string, string>;
      reason: string;
      gap_reviewed: boolean;
      raw: number | null;
      final: number | null;
    };
  };
  exam: {
    stages: Stage[];
    revision: string;
    ready: boolean;
    total?: number | null;
    publication: { examiner: string; published_at: number } | null;
  };
};
type EvidencePage = { items: Evidence[]; next_cursor: number | null; related?: Record<string, RelatedEvent[]> };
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
  onExpired,
}: {
  sid: string;
  onExpired: () => void;
}) {
  const [data, setData] = useState<Material | null>(null),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(false);
  const [scores, setScores] = useState<Record<string, string>>({}),
    [pending, setPending] = useState<Record<string, boolean>>({}),
    [notes, setNotes] = useState<Record<string, string>>({}),
    [refs, setRefs] = useState<Record<string, string>>({}),
    [reason, setReason] = useState(""),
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
  const [confirm, setConfirm] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [pendingRead, setPendingRead] = useState<{ draftBasis?: Material; publicationUnconfirmed?: boolean } | null>(null);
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
  const reload = useCallback(async (draftBasis?: Material) => {
    const m = await api<Material>(path + "/materials", {}, base, 90000);
    setPendingRead(null);
    setError("");
    if (draftBasis && !m.exam.publication) {
      if (JSON.stringify([m.basis, m.rubric, m.components.examiner_review]) !==
          JSON.stringify([draftBasis.basis, draftBasis.rubric, draftBasis.components.examiner_review])) {
        throw new Error("本题评定记录或评分依据已更新。请保留草稿内容，刷新后核对最新记录。");
      }
      setData(m);
      setConfirm(false);
      return;
    }
    setData(m);
    const r = m.components.examiner_review;
    setScores(
      Object.fromEntries(
        m.metadata.kind === "code"
          ? [["process.total", r?.scores["process.total"]?.toString() ?? ""]]
          : m.rubric.map((c) => [c.key, r?.scores[c.key]?.toString() ?? ""]),
      ),
    );
    setReason(r?.reason ?? "");
    setPending(
      Object.fromEntries(
        m.metadata.kind === "code"
          ? [["process.total", r?.scores["process.total"] === null]]
          : m.rubric.map((c) => [c.key, r?.scores[c.key] === null]),
      ),
    );
    const relevant = (values?: Record<string, string>) => Object.fromEntries(Object.entries(values ?? {}).filter(([k]) => m.metadata.kind !== "code" || k === "process.total"));
    setNotes(relevant(r?.evidence_notes));
    setRefs(relevant(r?.evidence_refs));
    setAck(r?.gap_reviewed ?? false);
    setConfirm(false);
    setDirty(false);
  }, [path]);
  useEffect(() => {
    void reload().catch(fail);
  }, [reload, fail]);
  async function action(url: string, body: unknown, preserveDraft = false) {
    setBusy(true);
    setError("");
    let acknowledged = false;
    try {
      await api(url, body, base, 180000);
      acknowledged = true;
      const draftBasis = preserveDraft && dirty && data ? data : undefined;
      setPendingRead({ draftBasis });
      await reload(draftBasis);
    } catch (e) {
      if (!acknowledged && url === path + "/publish" && e instanceof ApiError && (e.status === 0 || e.status >= 500)) {
        setPendingRead({ publicationUnconfirmed: true });
      }
      fail(e);
    } finally {
      setBusy(false);
    }
  }
  async function retryRead() {
    setBusy(true);
    try {
      await reload(pendingRead?.draftBasis);
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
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
  const suggestion = answers?.attempts?.at(-1)?.failure ? null : answers?.suggestion;
  const marks =
    suggestion?.marks ??
    suggestion?.questions?.flatMap((q) =>
      q.marks.map((m) => ({ ...m, key: q.question_id + "." + m.criterion_id })),
    ) ??
    [];
  const locked = !!data?.exam.publication || !!pendingRead || busy;
  const publishedStage = data?.exam.publication
    ? data.exam.stages.find(stage => stage.submission_id === sid) : undefined;
  const objective = data?.components.objective;
  const review = data?.components.examiner_review;
  const partial = data?.basis.evidence?.completeness === "partial";
  const controlled = data?.metadata.kind === "code";
  const editable: Criterion[] = controlled
    ? [{ key: "process.total", label: "过程分", maximum: 10, answer_id: "", group: "process", evidence_required: true }]
    : data?.rubric ?? [];
  const process = data?.components.process?.suggestion;
  const footnotes = [...new Set((process?.claims?.flatMap(claim => claim.evidence) ?? process?.evidence ?? []).map(ref => ref.event_id))];
  const evidenceLinks = (refs: EventRef[]) => [...new Set(refs.map(ref => ref.event_id))].map(id => {
    const number = footnotes.indexOf(id) + 1;
    return <sup key={id}><button type="button" className="evidence-footnote" disabled={busy}
      aria-label={'查看依据 ' + number} onClick={() => void jumpToEvidence(id)}>{number}</button></sup>;
  });
  const back = roomQuery ? `/admin/r2/rooms/${room}?submission=${encodeURIComponent(sid)}` : "/admin/r2/submissions";
  if (!data) return <div className="examiner-review-message">
    <a href={back}>← 返回</a>
    {error ? <p className="flow-error" role="alert">{error}</p> : <p role="status">正在读取封存材料…</p>}
    {error && <button disabled={busy} onClick={() => void retryRead()}>重新读取封存材料</button>}
  </div>;
  const evidence = data.basis.evidence;
  const showFiles = !evidence || reference === "files";
  const showQuestionReference = data.metadata.kind === "text" && !evidence && !data.files.length && !data.basis.code_sha256;
  return <div className="answer-studio four-stage-review">
    <AnswerLayout navigationLabel="切换题目" referenceLabel="阅卷材料" navigation={<>
      <a className="review-back" href={back}>← {roomQuery ? "返回本场考试" : "返回答卷列表"}</a>
      <h2>本场考试</h2>
      <p>{data.exam.stages.filter(stage => stage.score != null).length} / {data.exam.stages.length} 已评</p>
      <ol className="review-stages">
        {data.exam.stages.map((stage, index) => <li key={stage.submission_id ?? index}>
          {stage.submission_id
            ? <a aria-current={stage.submission_id === sid ? "page" : undefined} href={"/admin/r2/four/" + stage.submission_id + roomQuery}>
                <b>{String(index + 1).padStart(2, "0")}</b><span>{stage.title}</span><small>{stage.score ?? "待评"}</small>
              </a>
            : <span>{stage.title} · 待交卷</span>}
        </li>)}
      </ol>
    </>} reference={showQuestionReference ? <div className="review-question-reference">
      <h2>本题题面</h2>
      {data.questions.map(q => <section id={"sealed-question-" + q.id} tabIndex={-1} key={q.id}>
        {data.questions.length > 1 && <h3>{q.title}</h3>}
        <div className="reference-markdown" dangerouslySetInnerHTML={renderMarkdown(q.body, true)} />
        <details className="sealed-question-source">
          <summary>查看题面原文 · {q.title}</summary>
          <pre>{q.body}</pre>
        </details>
      </section>)}
    </div> : <>
      <div className="reference-tabs" aria-label="阅卷材料类型">
        {evidence && <button type="button" aria-pressed={!showFiles} onClick={() => setReference("evidence")}>作答过程</button>}
        <button type="button" aria-pressed={showFiles} onClick={() => setReference("files")}>冻结代码</button>
      </div>
      <div hidden={showFiles} className="review-reference">
        {evidence?.completeness === "partial" && <p className="flow-note">过程记录有采集缺口{evidence.reason ? " · " + evidence.reason : ""}</p>}
        {focusedSlice && <button type="button" disabled={busy} onClick={() => void more(true)}>从头查看完整过程</button>}
        {items.map(item => <EvidenceCard key={item.id} event={item} busy={busy} jump={id => void jumpToEvidence(id)} />)}
        {evidence && cursor !== null && <button type="button" disabled={busy} onClick={() => void more()}>{items.length ? "加载更多记录" : "读取作答过程"}</button>}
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
        <p>{data.metadata.candidate_name}</p>
        <h1>{data.metadata.title}</h1>
        {data.metadata.question_version_id && <details className="review-version"><summary>题目版本</summary><code>{data.metadata.question_version_id}</code></details>}
        <nav className="review-jumps" aria-label="本题阅卷导航">
          <a href="#sealed-answer">封存答卷</a><a href="#examiner-assessment">考官评定</a><a href="#exam-publication">整场发布</a>
        </nav>
      </header>
      {error && <p className="flow-error" role="alert">{error}</p>}
      {pendingRead && error && <div><p>{pendingRead.publicationUnconfirmed
        ? "发布结果尚未确认，请读取最新评分记录。" : "操作已完成，请读取最新评分记录。"}</p>
        <button disabled={busy} onClick={() => void retryRead()}>读取最新评分记录</button></div>}
      <div className="review-main">
          <section id="sealed-answer" tabIndex={-1}>
            <h2>封存答卷</h2>
            {data.questions.map((q) => {
              const answer = <SealedAnswer id={q.id} value={data.answers[q.id]} />;
              const prompt = showQuestionReference
                ? <a className="sealed-question-link" href={"#sealed-question-" + q.id}>查看题面</a>
                : <p>{q.body}</p>;
              return showQuestionReference && data.questions.length === 1
                ? <div key={q.id}>{prompt}{answer}</div>
                : <details key={q.id}>
                <summary>{q.title}</summary>
                {prompt}{answer}
              </details>;
            })}
          </section>
          <section>
            <h2>评分依据</h2>
            {data.components.objective && (
              <p>
                客观评测 {data.components.objective.score ?? "待评"} / 70{" "}
                <button
                  disabled={locked}
                  onClick={() => void action(sid + "/evaluate", {}, true)}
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
            {data.exam.publication ? (
              publishedStage?.score != null && <p>
                {review?.final === publishedStage.score && review.raw != null && <>原始合计 {review.raw} 分 · </>}
                本题发布成绩 {publishedStage.score} 分
              </p>
            ) : review && (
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
              {controlled ? `AI 问答评分（只读） · ${data.fixed_answers ? Object.values(data.fixed_answers).reduce((sum, value) => sum + value, 0).toFixed(2).replace(/\.?0+$/, "") + " / 20" : "待定"}` : "问答建议"} ·{" "}
              {(
                {
                  pending: "待评分",
                  retryable: "可重试一次",
                  suggested: "已生成",
                  needs_review: "需人工复核",
                } as Record<string, string>
              )[data.components.answers.status] ??
                data.components.answers.status}
              {data.retry_unavailable_after != null ? <button type="button" disabled={locked}
                onClick={() => void action(path + "/suggest", { retry_unavailable_after: data.retry_unavailable_after }, true)}>
                重新运行 AI 问答评分
              </button> : <button
                disabled={
                  locked ||
                  (!controlled && !!data.components.examiner_review) ||
                  !["pending", "retryable"].includes(
                    data.components.answers.status,
                  )
                }
                onClick={() => void action(path + "/suggest", {}, true)}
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
                      ? <button type="button" disabled={busy} key={i} onClick={() => void jumpToEvidence(String(ref.event_id))}>查看对应操作</button>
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
          <form id="examiner-assessment" tabIndex={-1}
            onChange={() => {
              setDirty(true);
              setConfirm(false);
            }}
            onSubmit={(e) => {
              e.preventDefault();
              void action(path + "/review", {
                revision: data.revision,
                scores: Object.fromEntries(
                  Object.entries(scores).map(([k, v]) => [
                    k,
                    pending[k] || !v.trim() ? null : Number(v),
                  ]),
                ),
                evidence_notes: Object.fromEntries(
                  Object.entries(notes).filter(([, v]) => v.trim()),
                ),
                evidence_refs: Object.fromEntries(
                  Object.entries(refs).filter(([k, v]) => !pending[k] && v),
                ),
                reason,
                gap_reviewed: ack,
              });
            }}
          >
            <h2>{controlled ? "确认过程分" : "考官评定"}</h2>
            {controlled && <div className="review-process">
              <p>客观分由测试给出，问答分由 AI 给出。考官确认本题过程分（0–10 分）。</p>
              {!data.fixed_answers && <p>AI 问答分通过校验后才能保存最终评定。</p>}
              {process ? <><p>AI 过程建议：{process.score ?? "证据不足"}{process.score != null && " / 10"}</p>
                {!!process.claims?.length && <ul>{process.claims.map((claim, index) =>
                  <li key={index}>{claim.text}{evidenceLinks(claim.evidence)}</li>
                )}</ul>}
                {process.review_note && <p>{process.review_note}</p>}
                {!process.claims && process.reason && <p>{process.reason}</p>}
                {!process.claims && !!process.evidence?.length && <p>整段参考依据{evidenceLinks(process.evidence)}</p>}
                {process.score != null && <button type="button" disabled={locked} onClick={() => { setScores({ "process.total": String(process.score) }); setPending({}); setDirty(true); setConfirm(false); }}>采用过程建议</button>}
              </> : <button type="button" disabled={locked || partial} onClick={() => void action(path + "/suggest-process", {}, true)}>生成 AI 过程建议</button>}
            </div>}
            <fieldset disabled={locked || (controlled && !data.fixed_answers)}>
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
                  {partial && c.evidence_required && !pending[c.key] && (
                    <label>
                      依据来源
                      <select
                        required
                        value={refs[c.key] ?? ""}
                        onChange={(e) =>
                          setRefs({ ...refs, [c.key]: e.target.value })
                        }
                      >
                        <option value="">选择冻结文件或已读取的操作记录</option>
                        {refs[c.key]?.startsWith("event:") &&
                          !items.some(
                            (i) => "event:" + i.id === refs[c.key],
                          ) && (
                            <option value={refs[c.key]}>{refs[c.key]}</option>
                          )}
                        {items.map((i) => (
                          <option key={i.id} value={"event:" + i.id}>
                            {i.kind} · {i.id}
                          </option>
                        ))}
                        {data.files.map((f) => (
                          <option key={f.path} value={"file:" + f.path}>
                            {f.path}
                          </option>
                        ))}
                      </select>
                    </label>
                  )}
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
                评定依据及调整原因{" "}
                <textarea
                  required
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
              <button className="flow-primary">保存本题评定</button>
            </fieldset>
          </form>
          <section id="exam-publication" className="publication-panel" tabIndex={-1} data-published={!!data.exam.publication}>
            <h2>整场发布</h2>
            {data.exam.total != null && <p>整场总分 {data.exam.total} 分</p>}
            {!data.exam.ready && <p>待评题目：{data.exam.stages.flatMap((stage, i) =>
              stage.score == null ? [`第 ${i + 1} 题 · ${stage.title}`] : []).join("、")}</p>}
            {data.exam.publication ? (
              <p>已由 {data.exam.publication.examiner} 确认发布</p>
            ) : confirm ? (
              <>
                <p>发布后将锁定本场 {data.exam.stages.length} 道题的成绩。</p>
                <button className="flow-primary"
                  disabled={locked || dirty || !data.exam.ready}
                  onClick={() =>
                    void action(path + "/publish", {
                      revision: data.exam.revision,
                      confirm: true,
                    })
                  }
                >
                  确认发布整场成绩
                </button>{" "}
                <button onClick={() => setConfirm(false)}>返回核对</button>
              </>
            ) : (
              <button className="flow-primary"
                disabled={locked || dirty || !data.exam.ready}
                onClick={() => setConfirm(true)}
              >
                核对并发布
              </button>
            )}
          </section>
      </div>
    </AnswerLayout>
  </div>;
}
