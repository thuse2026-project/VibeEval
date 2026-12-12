import { memo, useEffect, useRef } from "react";
import { EvidenceCard } from "./EvidenceCard";
import { renderMarkdown } from "../../shared/markdown";
import { SealedSource } from "./SealedSource";
import { SealedAnswer } from "./SealedAnswer";
import type { Evidence, Material, ReferenceTab, ReviewQuestion, SourceTarget } from "./reviewModel";

export const ReviewPrompt = memo(function ReviewPrompt({ question }: { question: Pick<ReviewQuestion, "body"> }) {
  return <>
    <div className="reference-markdown" dangerouslySetInnerHTML={renderMarkdown(question.body, true)} />
    <details className="sealed-question-source">
      <summary>题面原文</summary>
      <pre>{question.body}</pre>
    </details>
  </>;
});

export function TaskPrompts({ data, narrow }: { data: Material; narrow?: boolean }) {
  return data.task_prompts?.map((prompt, i) => {
    const task = <ReviewPrompt question={prompt} />;
    const name = data.metadata.kind === "code" ? "编程任务" : prompt.phase;
    return data.metadata.kind === "code" && !narrow
      ? <section className="review-task" key={i} aria-label={name}>{task}</section>
      : <details className="review-compare" key={i}><summary>{name} · 阶段题面</summary>{task}</details>;
  });
}

type Props = {
  data: Material;
  tab: ReferenceTab;
  select: (tab: ReferenceTab) => void;
  target: string;
  source: SourceTarget;
  setSource: (source: SourceTarget) => void;
  busy: boolean;
  items: Evidence[];
  cursor: number | null;
  focusedSlice: boolean;
  more: (fromStart?: boolean) => void;
  jump: (id: string) => void;
};

export function ReviewReference({ data, tab, select, target, source, setSource, busy, items, cursor, focusedSlice, more, jump }: Props) {
  const { evidence, code_sha256: hash } = data.basis;
  const container = useRef<HTMLDivElement>(null);
  const tabs: [ReferenceTab, string][] = [];
  if (data.questions.length || data.task_prompts?.length) tabs.push(["questions", "题面"]);
  if (data.questions.length) tabs.push(["answers", "原答对照"]);
  if (evidence) tabs.push(["evidence", "作答过程"]);
  if (data.files.length || hash || !tabs.length) tabs.push(["files", "冻结代码"]);
  const current = tabs.some(([key]) => key === tab) ? tab : tabs[0][0];

  useEffect(() => {
    const pane = container.current;
    if (!pane || (current !== "answers" && current !== "questions")) return;
    const section = Array.from(pane.children).find(child => child.getAttribute("data-question") === target);
    pane.scrollTop = (section instanceof HTMLElement ? section.offsetTop : 0);
  }, [current, target]);

  return <>
    <div className="reference-tabs" id="review-reference" role="group" aria-label="阅卷材料类型" tabIndex={-1}>
      {tabs.map(([key, title]) => <button key={key} type="button" aria-pressed={current === key}
        onClick={() => select(key)}>{title}</button>)}
      <a href="#examiner-assessment" className="review-narrow">回到评定</a>
    </div>
    {(current === "questions" || current === "answers") && <div className="review-reference" ref={container} key={current}>
      {current === "questions" && <TaskPrompts data={data} />}
      {data.questions.map((q, index) => <section data-question={q.id} key={q.id}
        className={target === q.id && data.questions.length > 1 ? "review-target" : undefined}>
        {data.questions.length > 1 && <h3>{index + 1}. {q.title}</h3>}
        {current === "questions" ? <ReviewPrompt question={q} /> : <>
          <SealedAnswer id={q.id} value={data.answers[q.id]} />
          <details className="review-compare"><summary>对照题面</summary><ReviewPrompt question={q} /></details>
        </>}
      </section>)}
    </div>}
    {evidence && <div hidden={current !== "evidence"} className="review-reference">
      {evidence.completeness === "partial" && <p className="flow-note">过程记录有采集缺口{evidence.reason ? " · " + evidence.reason : ""}</p>}
      {focusedSlice && <button type="button" disabled={busy} onClick={() => more(true)}>从头查看完整过程</button>}
      {items.map(item => <EvidenceCard key={item.id} event={item} busy={busy} jump={jump}
        openFile={data.files.some(f => f.path === item.data.path)
          ? file => { setSource({ path: file }); select("files"); } : undefined} />)}
      {cursor !== null && <button type="button" disabled={busy} onClick={() => more()}>{busy ? "正在读取…" : items.length ? "加载更多记录" : "读取作答过程"}</button>}
      {cursor === null && items.length === 0 && <p className="flow-note">本题没有已保存的操作记录。</p>}
    </div>}
    <div hidden={current !== "files"} className="review-reference">
      <SealedSource files={data.files} changes={data.file_changes} hash={hash}
        path={source.path} range={source.range} setPath={path => setSource({ path })} />
    </div>
  </>;
}
