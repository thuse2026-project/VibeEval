import { conclusionLabels, findingFields, findingLabels, isReviewReport } from "../../shared/reviewReport";
import "./sealed-answer.css";

export function SealedAnswer({ id, value }: { id: string; value: unknown }) {
  if (value == null || value === "") return <p>未填写</p>;
  if (id !== "findings" || !isReviewReport(value)) {
    return <pre>{typeof value === "string" ? value : JSON.stringify(value, null, 2)}</pre>;
  }
  return <div className="sealed-report">
    <p>审阅结论 · <strong>{conclusionLabels[value.conclusion]}</strong></p>
    {value.reports.map((finding, i) => <section key={i}>
      <h3>报告 {i + 1}</h3>
      <dl>{findingFields.map(field => <div key={field}>
        <dt>{findingLabels[field]}</dt>
        <dd>{finding[field] || "未填写"}</dd>
      </div>)}</dl>
    </section>)}
    {value.conclusion === "found" && !value.reports.length && <p>未填写具体报告</p>}
  </div>;
}
