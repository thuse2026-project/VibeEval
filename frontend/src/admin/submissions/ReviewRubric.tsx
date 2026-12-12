import type { Dispatch, SetStateAction } from "react";
import { draftProgress, groupCriteria, scoreLimit, type Criterion, type Evidence, type Material } from "./reviewModel";
import { ReviewPrompt } from "./ReviewReference";
import { SealedAnswer } from "./SealedAnswer";

type Values = Record<string, string>;
type Flags = Record<string, boolean>;
type Setter<T> = Dispatch<SetStateAction<T>>;
type Props = {
  data: Material;
  rows: Criterion[];
  items: Evidence[];
  scores: Values;
  pending: Flags;
  notes: Values;
  refs: Values;
  setScores: Setter<Values>;
  setPending: Setter<Flags>;
  setNotes: Setter<Values>;
  setRefs: Setter<Values>;
  compare: (id: string) => void;
};

export function ReviewRubric({ data, rows, items, scores, pending, notes, refs, setScores, setPending,
  setNotes, setRefs, compare }: Props) {
  const partial = data.basis.evidence?.completeness === "partial";
  const published = !!data.exam.publication;
  const groups = groupCriteria(rows, data.questions);
  return groups.map(({ title, question, rows: criteria }, groupIndex) => {
    const progress = draftProgress(criteria, scores, pending, data.answers);
    const answer = question && data.answers[question.id];
    const empty = question && criteria.every(c => scoreLimit(c, data.answers) === 0);
    const repeated = groups[groupIndex - 1]?.question?.id === question?.id;
    return <section className="rubric-group" key={criteria[0].key}
      onFocus={event => {
        if (question && !event.currentTarget.contains(event.relatedTarget)) compare(question.id);
      }}>
      {title && <div className="rubric-heading">
        {groups.length > 1 && <span>{String(groupIndex + 1).padStart(2, "0")}</span>}
        <h3>{title}</h3>
        <span>{progress.done ? progress.sum : "–"} / {progress.max}</span>
      </div>}
      {question && <details className="review-narrow review-compare">
        <summary>对照原答与题面</summary>
        <SealedAnswer id={question.id} value={answer} />
        <ReviewPrompt question={question} />
      </details>}
      {empty && !repeated && !published && <p className="flow-note">未填写有效答案，只能记 0 分或标为待复核。</p>}
      {criteria.map(row => {
        const { key, label, maximum, evidence_required } = row;
        const held = !!pending[key];
        const evidence = partial && evidence_required;
        const note = notes[key] ?? "";
        return <div key={key} className="review-criterion" data-held={held}>
          {published ? <>
            <span>{label}</span>
            <strong>{scores[key] || "—"} <small>/ {maximum}</small></strong>
            {note && <p className="rubric-note">{note}</p>}
            {refs[key] && <p className="rubric-note">依据来源 · {refs[key]}</p>}
          </> : <>
            <label className="rubric-score">
              <span>{label}</span>
              <input aria-label={label} data-criterion={key}
                aria-description={(title ? title + "，" : "") + "满分 " + maximum + " 分"}
                disabled={held} required={!held} type="number" step="0.01" inputMode="decimal"
                min="0" max={scoreLimit(row, data.answers)} value={scores[key] ?? ""}
                onChange={event => setScores({ ...scores, [key]: event.target.value })} />
              <small>/ {maximum}</small>
            </label>
            <label className="rubric-hold">
              <input type="checkbox" checked={held} aria-description={label}
                onChange={event => setPending({ ...pending, [key]: event.target.checked })} />待复核
            </label>
            {evidence && !held && <label className="rubric-note">
              依据来源
              <select required value={refs[key] ?? ""} onChange={event => setRefs({ ...refs, [key]: event.target.value })}>
                <option value="">选择冻结文件或已读取的操作记录</option>
                {refs[key]?.startsWith("event:") && !items.some(i => "event:" + i.id === refs[key]) &&
                  <option value={refs[key]}>{refs[key]}</option>}
                {items.map(i => <option key={i.id} value={"event:" + i.id}>{i.kind} · {i.id}</option>)}
                {data.files.map(f => <option key={f.path} value={"file:" + f.path}>{f.path}</option>)}
              </select>
            </label>}
            {(held || evidence || note) && <label className="rubric-note">
              {held ? "缺少的依据" : "本项采用的依据"}
              <textarea required={held || evidence} maxLength={2000} value={note}
                onChange={event => setNotes({ ...notes, [key]: event.target.value })} />
            </label>}
          </>}
        </div>;
      })}
    </section>;
  });
}
