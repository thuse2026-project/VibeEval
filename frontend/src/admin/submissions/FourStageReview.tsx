import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError } from "../../shared/api";
import { AnswerLayout } from "../../shared/components/AnswerLayout";
import { archivePage, archiveUrl, minute, resultUrl, reviewUrl } from "./roomModel";
import { draftProgress, reviewFields, storedReviewMatches, stageStatus, withRelations, type Criterion, type EventRef, type Evidence,
  type EvidencePage, type Material, type ReviewDraft, type ReferenceTab, type SourceTarget } from "./reviewModel";
import { ReviewBasis } from "./ReviewBasis";
import { ReviewPrompt, ReviewReference, TaskPrompts } from "./ReviewReference";
import { ReviewRubric } from "./ReviewRubric";
import { SealedAnswer } from "./SealedAnswer";
import "./four-stage-review.css";

const base = "/api/v1/admin/r2/submissions";

function reviewBasis(record: Material) {
  return JSON.stringify([
    record.basis, record.rubric, record.components.examiner_review, record.components.process_review,
  ]);
}

export default function FourStageReview({
  sid,
  onExpired,
  account,
  rememberReview,
  interrupted,
  clearInterrupted,
}: {
  sid: string;
  account: string;
  onExpired: () => void;
  rememberReview: (draft: ReviewDraft | null) => void;
  interrupted: ReviewDraft | null;
  clearInterrupted: () => void;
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
    [cursor, setCursor] = useState<number | null>(0);
  const [reference, setReference] = useState<ReferenceTab>(() =>
    window.location.hash === "#examiner-assessment" ? "answers" : "questions");
  const [source, setSource] = useState<SourceTarget>({ path: "" });
  const [compareId, setCompareId] = useState("");
  const [activePart, setActivePart] = useState("sealed-answer");
  const [conflict, setConflict] = useState(false);
  const errorPanel = useRef<HTMLDivElement>(null);
  const groupNav = useRef<HTMLElement>(null);
  const paperReady = !!data;
  useEffect(() => {
    if (error) errorPanel.current?.focus();
  }, [error, busy]);
  useEffect(() => {
    if (!paperReady) return;
    const current = document.querySelector(".review-stages [aria-current=page]");
    current?.scrollIntoView({ block: "nearest", inline: "nearest" });
    const start = document.querySelector(".review-resumed") ? "examiner-assessment" : window.location.hash.slice(1);
    if (["sealed-answer", "examiner-assessment", "exam-publication"].includes(start)) {
      document.getElementById(start)?.scrollIntoView({ block: "start" });
    }
    const sheet = groupNav.current?.closest(".answer-sheet");
    const redraw = () => {
      const navBottom = groupNav.current?.getBoundingClientRect().bottom ?? 0;
      const viewport = sheet && getComputedStyle(sheet).overflowY === "auto"
        ? sheet.getBoundingClientRect().bottom : window.innerHeight;
      const assessment = document.getElementById("examiner-assessment")?.getBoundingClientRect();
      const publication = document.getElementById("exam-publication")?.getBoundingClientRect();
      if (!assessment || !publication) return;
      // Short sections can share the same scroll position at the bottom.
      const target = window.location.hash;
      if (target === "#examiner-assessment" && assessment.top >= navBottom - 4 && assessment.top < viewport) {
        setActivePart("examiner-assessment");
      } else if (publication.top <= navBottom + 40 || (publication.bottom <= viewport &&
          (assessment.top < navBottom || target === "#exam-publication"))) {
        setActivePart("exam-publication");
      } else {
        setActivePart(assessment.top <= navBottom + 40 ? "examiner-assessment" : "sealed-answer");
      }
    };
    redraw();
    window.addEventListener("hashchange", redraw);
    window.addEventListener("resize", redraw);
    sheet?.addEventListener("scroll", redraw, { passive: true });
    window.addEventListener("scroll", redraw, { passive: true });
    return () => {
      window.removeEventListener("hashchange", redraw);
      window.removeEventListener("resize", redraw);
      sheet?.removeEventListener("scroll", redraw);
      window.removeEventListener("scroll", redraw);
    };
  }, [paperReady]);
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
  const resume = useRef(interrupted);
  const [restored, setRestored] = useState(false);
  const [superseded, setSuperseded] = useState<ReviewDraft | null>(null);
  const reading = useRef<symbol | null>(null);
  const [pendingRead, setPendingRead] = useState<{
    draftBasis?: Material; publicationUnconfirmed?: boolean; saveUnconfirmed?: boolean;
  } | null>(null);
  const path = sid + "/four-stage";
  const search = new URLSearchParams(window.location.search);
  const room = search.get("room");
  const timeline = search.get("tab") === "timeline";
  const roomId = room && /^room_[a-f0-9]{32}$/.test(room) ? room : null;
  const archive = archivePage(window.location.search);
  useEffect(() => {
    rememberReview(dirty && data ? {
      account, sid, revision: data.revision, content: data.basis.content_sha256,
      scores, pending, notes, refs, reason, ack,
    } : null);
    return () => rememberReview(null);
  }, [account, sid, rememberReview, dirty, data, scores, pending, notes, refs, reason, ack]);

  useEffect(() => {
    if (!dirty) return;
    const warn = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = true;
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);
  const fail = useCallback(
    (e: unknown) => {
      if (e instanceof ApiError && e.status === 401) onExpired();
      else {
        setConflict(e instanceof ApiError && e.status === 409);
        setError(e instanceof Error ? e.message : "读取失败");
      }
    },
    [onExpired],
  );
  const reload = useCallback(async (draftBasis?: Material, checkSave?: ReturnType<typeof reviewFields>) => {
    const sequence = Symbol();
    reading.current = sequence;
    const m = await api<Material>(path + "/materials", {}, base, 90000);
    if (sequence !== reading.current) return;
    setPendingRead(null);
    setConflict(false);
    setError("");
    const r = m.components.examiner_review ?? m.components.process_review;
    if (draftBasis && !m.exam.publication && !(checkSave && storedReviewMatches(r, checkSave))) {
      if (reviewBasis(m) !== reviewBasis(draftBasis)) {
        throw new ApiError(409, checkSave
          ? "服务端已有不同的评定记录，请保留草稿内容，读取最新记录后核对是否保存。"
          : "本题评定记录或评分依据已更新。请保留草稿内容，刷新后核对最新记录。");
      }
      setData(m);
      setConfirm(false);
      if (checkSave) setError("上次保存未生效，草稿仍在，请重新保存。");
      return;
    }
    setData(m);
    const draft = resume.current;
    if (draft) {
      resume.current = null;
      clearInterrupted();
      const fields = reviewFields(draft.scores, draft.pending, draft.notes, draft.refs, draft.reason, draft.ack);
      if (!storedReviewMatches(r, fields)) {
        if (!m.exam.publication && draft.revision === m.revision && draft.content === m.basis.content_sha256) {
          setScores(draft.scores);
          setPending(draft.pending);
          setNotes(draft.notes);
          setRefs(draft.refs);
          setReason(draft.reason);
          setAck(draft.ack);
          setDirty(true);
          setRestored(true);
          return;
        }
        // Never apply an interrupted draft to an updated or published review.
        setSuperseded(draft);
      }
    }
    setRestored(false);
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
  }, [path, clearInterrupted]);
  useEffect(() => {
    let active = true;
    void reload().catch(error => { if (active) fail(error); });
    return () => { active = false; reading.current = null; };
  }, [reload, fail]);
  // A worker can finish while the examiner is reading or entering scores.
  // Observe it without requesting another model run or replacing form values.
  const waitingForAdvice = data && data.metadata.kind !== "code" && !data.exam.publication &&
    !data.components.examiner_review && ["pending", "retryable"].includes(data.components.answers.status);
  useEffect(() => {
    if (!data || !waitingForAdvice || busy || pendingRead || conflict || error) return;
    let active = true;
    let timer = 0;
    let reads = 0;
    const check = async () => {
      if (!active) return;
      if (!document.hidden) {
        reads++;
        try {
          const next = await api<Material>(path + "/materials", {}, base, 15000);
          if (!active) return;
          if (next.exam.publication || reviewBasis(next) !== reviewBasis(data)) {
            fail(new ApiError(409, "本题已有新的评定或发布记录。请保留草稿，核对最新记录。"));
            return;
          }
          if (next.revision !== data.revision) {
            setData(previous => previous === data ? next : previous);
            return;
          }
        } catch (e) {
          if (!active) return;
          if (e instanceof ApiError && e.status === 401) { fail(e); return; }
        }
      }
      if (reads < 12) timer = window.setTimeout(check, reads < 4 ? 5000 : 15000);
    };
    timer = window.setTimeout(check, 4000);
    return () => { active = false; window.clearTimeout(timer); };
  }, [data, waitingForAdvice, path, busy, pendingRead, conflict, error, fail]);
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
      if (!acknowledged && e instanceof ApiError && (e.status === 0 || e.status >= 500)) {
        if (url === path + "/publish") setPendingRead({ publicationUnconfirmed: true });
        if (url === path + "/review" && data) setPendingRead({ saveUnconfirmed: true, draftBasis: data });
      }
      fail(e);
    } finally {
      setBusy(false);
    }
  }
  async function refreshScores() {
    setBusy(true);
    try { await reload(dirty && data ? data : undefined); }
    catch (e) { fail(e); }
    finally { setBusy(false); }
  }
  async function retryRead() {
    setBusy(true);
    try {
      await reload(pendingRead?.draftBasis, pendingRead?.saveUnconfirmed
        ? reviewFields(scores, pending, notes, refs, reason, ack) : undefined);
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
    setError("");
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
    setError("");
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
  const back = roomId ? resultUrl(roomId, sid, archive, timeline) : archiveUrl(archive);
  if (!data) return <div className="examiner-review-message">
    <a href={back}>← 返回</a>
    {error ? <p className="flow-error" role="alert">{error}</p> : <p role="status">正在读取封存材料…</p>}
    {error && <button disabled={busy} onClick={() => void retryRead()}>重新读取封存材料</button>}
  </div>;

  const { exam, metadata } = data;
  const published = !!exam.publication;
  const current = exam.stages.find(stage => stage.submission_id === sid);
  const showBreakdown = !published || (review?.final != null && review.final === publishedStage?.score);
  const progress = draftProgress(editable, scores, pending, data.answers);
  const objectiveWaiting = controlled && (objective?.status !== "completed" || objective.score == null);
  const waitingFor = [
    objectiveWaiting && "客观分",
    controlled && !data.fixed_answers && "AI 问答分",
  ].filter(Boolean).join("和 ");
  const scoreWaiting = !!waitingFor;
  const processOnly = scoreWaiting && !review;
  const selectReference = (tab: ReferenceTab, id = "") => {
    setReference(tab);
    if (tab === "evidence" && data.basis.evidence && !busy && cursor === 0 && !items.length) void more();
    setCompareId(id);
  };
  const compare = (id: string) => {
    if (compareId !== id && !controlled) selectReference("answers", id);
  };
  const adopt = (values: Record<string, string>) => {
    const keys = Object.keys(values);
    const replaces = keys.some(key => pending[key] || (scores[key] && Number(scores[key]) !== Number(values[key])));
    if (replaces && !window.confirm("用 AI 建议替换已填写的对应分数或待复核标记？")) return;
    setDirty(true);
    setConfirm(false);
    setScores(old => ({ ...old, ...values }));
    setPending(old => ({ ...old, ...Object.fromEntries(keys.map(key => [key, false])) }));
  };
  const part = (key: string) => activePart === key ? "location" : undefined;
  const next = exam.stages.find(stage => stage.submission_id && stage.submission_id !== sid && stage.score == null);
  const score = published ? publishedStage?.score : current?.score ?? (current?.needs_review ? null : review?.final);
  const single = exam.stages.length === 1;
  return <div className="four-stage-review" data-single={single}>
    <AnswerLayout navigationLabel={single ? "考试信息" : "切换题目"} referenceLabel="阅卷材料"
      initialReferenceWidth={single ? 42 : 32} navigation={<>
      <a className="review-back" href={back}>← {roomId ? "返回本场考试" : "返回答卷列表"}</a>
      <div className="review-candidate">
        <h2>{metadata.candidate_name}</h2>
        <span>{published ? "成绩已发布" : "已评 " + exam.stages.filter(stage => stage.score != null).length + " / " + exam.stages.length + " 题"}</span>
        {exam.total != null && <strong>总分 {exam.total} 分</strong>}
      </div>
      {!single && <ol className="review-stages">
        {exam.stages.map((stage, index) => <li key={stage.submission_id ?? index}>
          {stage.submission_id ? <a aria-current={stage.submission_id === sid ? "page" : undefined}
            href={reviewUrl(stage.submission_id, roomId, archive, timeline)}>
            <b>{String(index + 1).padStart(2, "0")}</b><span>{stage.title}</span>
            <small>{stage.submission_id === sid && dirty ? "未保存" : stageStatus(stage)}</small>
          </a> : <span>{index + 1}. {stage.title} · 待交卷</span>}
        </li>)}
      </ol>}
    </>} reference={<ReviewReference data={data} tab={reference} select={selectReference} target={compareId}
      source={source} setSource={setSource}
      items={items} busy={busy} cursor={cursor} focusedSlice={focusedSlice}
      more={fromStart => void more(fromStart)} jump={id => void jumpToEvidence(id)} />}>
      <header className="review-paper-heading">
        <h1>{metadata.title}</h1>
        {score != null ? <strong>{score} <small>/ 100</small></strong> : <span>{current?.needs_review ? "待复核" : "待评定"}</span>}
        {(metadata.question_version_id || metadata.task_version) && <details className="review-version">
          <summary>题目版本</summary>
          {metadata.task_version && <span>{metadata.task_version}</span>}
          {metadata.question_version_id && <code>{metadata.question_version_id}</code>}
        </details>}
      </header>
      <nav className="review-jumps" aria-label="本题阅卷导航" ref={groupNav}>
        <a href="#sealed-answer" aria-current={part("sealed-answer")} onClick={() => selectReference("questions")}>封存答卷</a>
        <a href="#examiner-assessment" aria-current={part("examiner-assessment")}
          onClick={() => selectReference(controlled ? data.basis.evidence ? "evidence" : "files" : "answers", editable[0]?.answer_id)}>
          {published ? "评定记录" : "考官评定"}</a>
        <a href="#exam-publication" aria-current={part("exam-publication")}>{published ? "整场成绩" : "整场发布"}</a>
        <a href="#review-reference" className="review-narrow">材料</a>
      </nav>
      {error && <div className="review-error" ref={errorPanel} tabIndex={-1}>
        <p className="flow-error" role="alert">{error}</p>
        {pendingRead && <p>{pendingRead.publicationUnconfirmed ? "发布结果尚未确认，请读取最新评分记录。"
          : pendingRead.saveUnconfirmed ? "保存结果尚未确认，请读取最新评分记录。" : "操作已完成，请读取最新评分记录。"}</p>}
        {(pendingRead || conflict) && <button disabled={busy} onClick={() => {
          if (pendingRead || !dirty || window.confirm("读取最新记录会替换本页未保存的评定。已备份草稿并继续？")) void retryRead();
        }}>读取最新评分记录</button>}
      </div>}
      <div className="review-main">
        <section id="sealed-answer" tabIndex={-1}>
          {!!data.task_prompts?.length && <div className="review-narrow"><TaskPrompts data={data} narrow /></div>}
          {data.questions.map((q, index) => <article key={q.id} className="review-answer">
            {data.questions.length > 1 && <div className="review-answer-heading">
              <h3>{index + 1}. {q.title}</h3>
              <button type="button" className="review-wide" onClick={() => selectReference("questions", q.id)}>对照题面</button>
            </div>}
            <details className="review-narrow review-compare"><summary>查看题面</summary><ReviewPrompt question={q} /></details>
            <SealedAnswer id={q.id} value={data.answers[q.id]} />
          </article>)}
          {!data.questions.length && <p className="flow-note">本题没有独立问答。</p>}
        </section>
        {showBreakdown && <ReviewBasis data={data} busy={busy} locked={locked}
          openSource={target => { setSource(target); selectReference("files"); }}
          evaluate={() => void action(sid + "/evaluate", {}, true)}
          suggest={body => void action(path + "/suggest", body, true)}
          jump={id => void jumpToEvidence(id)}
          adopt={adopt} />}
        <form id="examiner-assessment" tabIndex={-1}
            onChange={() => {
              setDirty(true);
              setConfirm(false);
            }}
            onKeyDown={event => {
              if (event.key === "Enter" && event.target instanceof HTMLInputElement) event.preventDefault();
            }}
            onSubmit={(e) => {
              e.preventDefault();
              if (locked || published || (scoreWaiting && !processOnly)) return;
              for (const field of e.currentTarget.querySelectorAll("textarea:required")) {
                if (field instanceof HTMLTextAreaElement && !field.value.trim()) {
                  field.setCustomValidity("请输入具体依据，不能只填空格。");
                  field.reportValidity();
                  field.setCustomValidity("");
                  return;
                }
              }
              void action(path + "/review", {
                revision: data.revision,
                ...(processOnly ? { process_only: true } : {}),
                ...reviewFields(scores, pending, notes, refs, reason, ack),
              });
            }}
          >

            {restored && dirty && <p className="review-resumed" role="status">已恢复登录前填写的评定，请核对后保存。</p>}
            {superseded && <details className="review-resumed">
              <summary>{published ? "成绩已发布" : "评分记录已更新"}，查看登录前的草稿</summary>
              <p>下方表单使用服务器上的最新记录。草稿只供核对。</p>
              <dl>{Object.entries(superseded.scores).map(([key, value]) => <div key={key}>
                <dt>{editable.find(row => row.key === key)?.label ?? key}</dt>
                <dd>{superseded.pending[key] ? "待复核" : value ? value + " 分" : "未填"}</dd>
                {superseded.notes[key] && <dd>{superseded.notes[key]}</dd>}
                {superseded.refs[key] && <dd>依据 {superseded.refs[key]}</dd>}
              </div>)}</dl>
              {superseded.reason && <p>{superseded.reason}</p>}
            </details>}
            <div className="review-grading-heading">
              <h2>{published ? "评定记录" : controlled ? "确认过程分" : "考官评定"}</h2>
              {!published && (scoreWaiting || waitingForAdvice) && <button type="button" disabled={locked}
                onClick={() => void refreshScores()}>刷新评分</button>}
              {!published && !controlled && <span>
                已填 {progress.done} / {editable.length} 项{progress.held > 0 && " · " + progress.held + " 项待复核"}
                {progress.done > 0 && " · 小计 " + progress.sum + " 分"}
              </span>}
            </div>
            {controlled && showBreakdown && (!published || process) && <div className="review-process">
              {!published && scoreWaiting && <p role="status">{processOnly ? "可先暂存过程分，" : ""}待{waitingFor}就绪后保存本题评定。</p>}
              {process ? <><p>AI 过程建议：{process.score ?? "证据不足"}{process.score != null && " / 10"}</p>
                {!!process.claims?.length && <ul>{process.claims.map((claim, index) =>
                  <li key={index}>{claim.text}{evidenceLinks(claim.evidence)}</li>
                )}</ul>}
                {process.review_note && <p>{process.review_note}</p>}
                {!process.claims && process.reason && <p>{process.reason}</p>}
                {!process.claims && !!process.evidence?.length && <p>整段参考依据{evidenceLinks(process.evidence)}</p>}
                {!published && process.score != null && <button type="button" disabled={locked}
                  onClick={() => adopt({ "process.total": String(process.score) })}>采用过程建议</button>}
              </> : <button type="button" disabled={locked || partial} onClick={() => void action(path + "/suggest-process", {}, true)}>生成 AI 过程建议</button>}
            </div>}

            {showBreakdown && <fieldset disabled={locked}>
              <ReviewRubric data={data} rows={editable} items={items} compare={compare}
                scores={scores} pending={pending} notes={notes} refs={refs}
                setScores={setScores} setPending={setPending} setNotes={setNotes} setRefs={setRefs} />
              {published ? <div className="review-reason">
                <h3>评定依据及调整原因</h3>
                <p>{review?.reason}</p>
                {review?.at && <small>{review.examiner} · {minute(review.at)}</small>}
              </div> : <>
                <label className="review-reason">评定依据及调整原因
                  <textarea required maxLength={4000} value={reason} onChange={event => setReason(event.target.value)} />
                </label>
                {partial && <label className="review-check">
                  <input type="checkbox" required checked={ack} onChange={event => setAck(event.target.checked)} />
                  已核实采集缺口及可替代依据
                </label>}
                <div className="review-save">
                  <button type="submit" className="flow-primary" disabled={processOnly ? !dirty : scoreWaiting}>
                    {processOnly ? "暂存过程分" : "保存本题评定"}
                  </button>
                  {!dirty && data.components.process_review && <span role="status">
                    {scoreWaiting ? "过程分已暂存" : "已载入暂存内容，请核对后保存评定"}
                  </span>}
                  {dirty && <span role="status">本题有未保存的修改</span>}
                  {!dirty && review && next?.submission_id &&
                    <a href={reviewUrl(next.submission_id, roomId, archive, timeline)}>下一道待评题 →</a>}
                </div>
              </>}
            </fieldset>}
            <div className="review-result" role="status">
              {published ? publishedStage?.score != null && <p>
                {showBreakdown && review?.raw != null && review.raw !== publishedStage.score && <>原始合计 {review.raw} 分 · </>}
                本题发布成绩 {publishedStage.score} 分
              </p> : !dirty && review && <p>
                {review.final === null ? "仍有分项待复核，整场暂不能发布。" : current?.needs_review ?
                  "本题需重新核实评分依据并保存。" : <>原始合计 {review.raw} 分 · 本题最终 {review.final} 分</>}
              </p>}
            </div>
          </form>
          <section id="exam-publication" className="publication-panel" tabIndex={-1} data-published={published}>
            <div className="review-grading-heading">
              <h2>{published ? "整场成绩" : "整场发布"}</h2>
              {exam.total != null && <strong>整场总分 {exam.total} 分</strong>}
            </div>
            {!exam.ready && !published && <p>待评题目：{exam.stages.flatMap((stage, i) =>
              stage.score == null ? [`第 ${i + 1} 题 · ${stage.title}`] : []).join("、")}</p>}
            {(published || confirm) && <ol className="publication-scores">
              {exam.stages.map((stage, index) => <li key={stage.submission_id ?? index}>
                <span>{index + 1}. {stage.title}</span><strong>{stageStatus(stage)}</strong>
              </li>)}
            </ol>}
            {exam.publication ? <>
              <p>已由 {exam.publication.examiner} 确认发布</p>
              <span>{minute(exam.publication.published_at)} · 已锁定</span>
            </> : confirm ? <>
              <p>发布后将锁定本场 {exam.stages.length} 道题的成绩。</p>
              <div className="review-save">
                <button className="flow-primary" disabled={locked || dirty || !exam.ready}
                  onClick={() => void action(path + "/publish", { revision: exam.revision, confirm: true })}>
                  确认发布整场成绩
                </button>
                <button disabled={busy} onClick={() => setConfirm(false)}>返回核对</button>
              </div>
            </> : <>
              {dirty && !scoreWaiting && <p>请先保存本题评定。</p>}
              <button className="flow-primary" disabled={locked || dirty || !exam.ready}
                onClick={() => setConfirm(true)}>核对并发布</button>
            </>}
          </section>
      </div>
    </AnswerLayout>
  </div>;
}
