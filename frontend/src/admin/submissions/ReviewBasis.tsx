import { fileCitation, type Material, type SourceTarget } from "./reviewModel";
import { minute } from "./roomModel";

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

const answerStatus: Record<string, string> = {
  pending: "待评分", retryable: "可重试一次", suggested: "已生成", needs_review: "需人工复核",
};

type Props = {
  data: Material;
  locked: boolean;
  busy: boolean;
  evaluate: () => void;
  suggest: (body: object) => void;
  adopt: (marked: Record<string, string>) => void;
  jump: (id: string) => void;
  openSource: (target: SourceTarget) => void;
};

export function ReviewBasis({ data, locked, busy, evaluate, suggest, adopt, jump, openSource }: Props) {
  const controlled = data.metadata.kind === "code";
  const { answers, objective, examiner_review: review, review_history: history } = data.components;
  const suggestion = answers.attempts?.at(-1)?.failure ? null : answers.suggestion;
  const marks = suggestion?.marks ?? suggestion?.questions?.flatMap(q =>
    q.marks.map(m => ({ ...m, key: q.question_id + "." + m.criterion_id }))) ?? [];
  const proposed = Object.fromEntries(marks.filter(m => m.key && m.score != null &&
    data.rubric.some(c => c.key === m.key)).map(m => [m.key, String(m.score)]));
  const canSuggest = !data.exam.publication && (controlled || !review) &&
    ["pending", "retryable"].includes(answers.status);
  const fixed = data.fixed_answers && Number(Object.values(data.fixed_answers)
    .reduce((sum, value) => sum + value, 0).toFixed(2));
  const failedRun = objective?.status === "infrastructure_failed";
  const retryable = data.retry_unavailable_after != null && !data.exam.publication;
  const answerLabel = retryable ? "待重试" : answerStatus[answers.status] ?? answers.status;
  const showAnswers = controlled || suggestion || answers.attempts?.length || canSuggest || answers.reason;

  if (!showAnswers && !objective && !history?.length) return null;
  return <section className="review-basis" id="review-basis">
    <h2>评分依据</h2>
    {objective && <>
      <div className="review-basis-line">
        <span>客观评测 · {objective.score ?? "待评"} / 70</span>
        {!data.exam.publication && objective.status !== "completed" &&
          <button type="button" disabled={locked} onClick={evaluate}>{failedRun ? "重试客观评测" : "运行客观评测"}</button>}
      </div>
      {failedRun && <p className="review-warning" role="status">评测服务未能完成测试，本次不计分。服务恢复后可重试。</p>}
      {!!objective.groups?.length && <details className="review-tests">
        <summary>测试明细（{objective.groups.filter(g => g.passed).length} / {objective.groups.length} 通过）</summary>
        <ul>{objective.groups.map((group, index) => <li key={index}>
          <span>{group.name}{group.core && " · 核心"}</span>
          {group.score != null && group.max != null && <span>{group.score} / {group.max}</span>}
          <span data-passed={group.passed}>{group.passed ? "通过" : "未通过"}</span>
        </li>)}</ul>
      </details>}
      {objective.cap != null && <p className="review-warning">
        本题上限 {objective.cap} 分。未通过的核心测试包括{objective.groups?.filter(g => g.core && !g.passed)
          .map(g => g.name).join("、") || "核心修复验证"}。
      </p>}
    </>}
    {showAnswers && <div className="review-basis-line">
      <span>{controlled ? "AI 问答评分（只读） · " + (fixed != null ? fixed + " / 20" : "待定") +
        " · " + answerLabel :
        suggestion ? "AI 评分建议已生成" : canSuggest ? "评分建议尚未就绪，可先评定。建议不会覆盖已填分数。" : "AI 问答建议"}</span>
      {retryable ?
        <button type="button" disabled={locked} onClick={() => suggest({ retry_unavailable_after: data.retry_unavailable_after })}>
          重新运行 AI 问答评分
        </button> : canSuggest && <button type="button" disabled={locked} onClick={() => suggest({})}>
          {controlled ? "运行 AI 问答评分" : "生成评分建议"}
        </button>}
    </div>}
    {retryable && <p role="status">模型服务不可用。服务恢复后可对本题封存答案重新评分。</p>}
    {!!answers.attempts?.length && <details open={!retryable && answers.status === "needs_review"}>
      <summary>模型评分记录（{answers.attempts.length} 次）</summary>
      <ol>{answers.attempts.map((a, i) => <li key={i}>
        {a.failure ? (failureLabels[a.failure] ?? a.failure) : "已返回分项建议"}
      </li>)}</ol>
    </details>}
    {answers.reason && <p>{failureLabels[answers.reason] ?? answers.reason}</p>}
    {suggestion && <details>
      <summary>分项建议、理由与引用</summary>
      {suggestion.review_note && <p>{suggestion.review_note}</p>}
      {marks.map(m => <div key={m.key} className="review-suggestion">
        <strong>{data.rubric.find(c => c.key === m.key)?.label ?? m.key} · {m.score ?? "需复核"}</strong>
        <p>{m.reason}</p>
        {(m.quote || m.answer_quote) && <blockquote>{m.quote ?? m.answer_quote}</blockquote>}
        {!!m.evidence?.length && <div className="review-citations">{m.evidence.map((ref, i) => {
          if (ref && typeof ref === "object" && "event_id" in ref && typeof ref.event_id === "string") {
            return <button type="button" disabled={busy} key={i} onClick={() => jump(String(ref.event_id))}>查看对应操作</button>;
          }
          const source = fileCitation(ref);
          if (!source) return <small key={i}>{typeof ref === "string" ? ref : "引用信息不完整"}</small>;
          const { path, range: { first, last } } = source;
          const label = path + " · 第 " + (first === last ? first : first + "–" + last) + " 行";
          return data.files.some(file => file.path === path)
            ? <button type="button" key={i} onClick={() => openSource(source)}>{label}</button>
            : <small key={i}>{label}（封存文件不可用）</small>;
        })}</div>}
      </div>)}
      {!controlled && !data.exam.publication && Object.keys(proposed).length > 0 &&
        <button type="button" disabled={locked} onClick={() => adopt(proposed)}>将建议分填入本题草稿</button>}
    </details>}
    {!!history?.length && <details>
      <summary>往次评定（{history.length} 次）</summary>
      {history.map((r, index) => <div key={index} className="review-suggestion">
        <strong>{r.final == null ? "待复核" : r.final + " 分"} · {r.examiner} · {minute(r.at)}</strong>
        <p>{r.reason}</p>
      </div>)}
    </details>}
  </section>;
}
