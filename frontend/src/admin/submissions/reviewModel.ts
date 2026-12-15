export type Criterion = {
  key: string;
  label: string;
  maximum: number;
  answer_id: string;
  group: string;
  evidence_required?: boolean;
};
export type Stage = {
  submission_id: string | null;
  title: string;
  needs_review?: boolean;
  score: number | null;
};
type RelatedEvent = { id: string; kind: string; status?: string | null };
export type Evidence = {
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
export type EventRef = { event_id: string };
export type SourceTarget = { path: string; range?: { first: number; last: number } };

export function fileCitation(value: unknown) {
  if (!value || typeof value !== "object" || !("path" in value) ||
      !("first_line" in value) || !("last_line" in value)) return null;
  const { path, first_line: first, last_line: last } = value;
  if (typeof path !== "string" || !path || typeof first !== "number" || typeof last !== "number" ||
      !Number.isSafeInteger(first) || !Number.isSafeInteger(last) || first < 1 || last < first) return null;
  return { path, range: { first, last } };
}
type ProcessSuggestion = {
  score: number | null;
  reason?: string;
  evidence?: EventRef[];
  claims?: { text: string; evidence: EventRef[] }[];
  review_note?: string;
};
export type Material = {
  metadata: { question_version_id?: string; task_version?: string; title: string; candidate_name: string; kind: string };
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
  task_prompts?: { title: string; phase: string; body: string }[];
  file_changes?: SealedChange[] | null;
  components: {
    process?: { status: string; suggestion?: ProcessSuggestion };
    objective?: {
      score: number | null;
      status: string;
      cap?: number | null;
      groups?: { name: string; core?: boolean; passed: boolean; score?: number; max?: number }[];
    };
    answers: {
      status: string;
      reason?: string;
      attempts?: { failure?: string | null }[];
      suggestion?: Proposal | null;
    };
    review_history?: { at: number; examiner: string; final: number | null; reason: string }[];
    process_review?: Material["components"]["examiner_review"];
    examiner_review?: {
      at?: number;
      examiner?: string;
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
export type SealedChange = { path: string; diff: string | null; truncated?: boolean };
export type EvidencePage = { items: Evidence[]; next_cursor: number | null; related?: Record<string, RelatedEvent[]> };
export const withRelations = (page: EvidencePage) => page.items.map(item => ({ ...item, related: page.related?.[item.id] }));

// In-memory recovery for an expired login. Never store answers, code or credentials in the draft.
export type ReviewDraft = {
  account: string;
  sid: string;
  revision: string;
  content: string;
  scores: Record<string, string>;
  pending: Record<string, boolean>;
  notes: Record<string, string>;
  refs: Record<string, string>;
  reason: string;
  ack: boolean;
};

export type ReviewQuestion = Material["questions"][number];
export type ReferenceTab = "questions" | "answers" | "evidence" | "files";

export function stageStatus(stage: Stage) {
  if (!stage.submission_id) return "待交卷";
  if (stage.score != null) return stage.score + " 分";
  return stage.needs_review ? "待复核" : "待评定";
}

// The server remains authoritative. Only fold repeated text for display, never change keys or order.
export function groupCriteria(criteria: Criterion[], questions: ReviewQuestion[]) {
  const groups: { question?: ReviewQuestion; title: string; rows: Criterion[] }[] = [];
  const prefix = (label: string) => {
    const i = label.lastIndexOf(" · ");
    return i > 0 ? label.slice(0, i) : "";
  };
  for (const row of criteria) {
    const last = groups.at(-1);
    const first = last?.rows[0];
    if (first && first.answer_id === row.answer_id && prefix(first.label) === prefix(row.label)) {
      last.rows.push(row);
    } else {
      const question = questions.find(q => q.id === row.answer_id);
      groups.push({ title: question?.title ?? "", question, rows: [row] });
    }
  }
  for (const group of groups) {
    const heading = prefix(group.rows[0].label);
    if (heading && group.rows.length > 1) {
      group.title = heading;
      group.rows = group.rows.map(row => ({ ...row, label: row.label.slice(heading.length + 3) }));
    }
  }
  return groups;
}

export function isBlankAnswer(value: unknown) {
  if (typeof value === "string") return !value.trim();
  if (Array.isArray(value)) return !value.length;
  if (value && typeof value === "object") {
    return !("reports" in value && Array.isArray(value.reports) && value.reports.length);
  }
  return !value;
}

export function scoreLimit(row: Criterion, answers: Material["answers"]) {
  return row.group === "answers" && isBlankAnswer(answers[row.answer_id]) ? 0 : row.maximum;
}

export function draftProgress(rows: Criterion[], scores: Record<string, string>, pending: Record<string, boolean>,
  answers: Material["answers"]) {
  let sum = 0, max = 0, done = 0, held = 0;
  for (const row of rows) {
    max += row.maximum;
    const value = scores[row.key];
    if (pending[row.key]) held++;
    else if (value?.trim() && Number(value) >= 0 && Number(value) <= scoreLimit(row, answers)) {
      done++;
      sum += Number(value);
    }
  }
  return { sum: Number(sum.toFixed(2)), max: Number(max.toFixed(2)), done, held };
}

export function reviewFields(scores: Record<string, string>, pending: Record<string, boolean>,
  notes: Record<string, string>, refs: Record<string, string>, reason: string, gapReviewed: boolean) {
  return {
    scores: Object.fromEntries(Object.entries(scores).map(([key, value]) =>
      [key, pending[key] || !value.trim() ? null : Number(value)])),
    evidence_notes: Object.fromEntries(Object.entries(notes).filter(([, value]) => value.trim())
      .map(([key, value]) => [key, value.trim()])),
    evidence_refs: Object.fromEntries(Object.entries(refs).filter(([key, value]) => !pending[key] && value)),
    reason: reason.trim(),
    gap_reviewed: gapReviewed,
  };
}

export function storedReviewMatches(saved: Material["components"]["examiner_review"], draft: ReturnType<typeof reviewFields>) {
  const same = (a: Record<string, string> = {}, b: Record<string, string>) =>
    Object.keys(a).length === Object.keys(b).length && Object.keys(b).every(key => a[key] === b[key]);
  // Saved code reviews include immutable AI answer scores. Compare only examiner inputs.
  return saved && saved.reason === draft.reason && saved.gap_reviewed === draft.gap_reviewed &&
    same(saved.evidence_notes, draft.evidence_notes) && same(saved.evidence_refs, draft.evidence_refs) &&
    Object.entries(draft.scores).every(([key, value]) => saved.scores[key] === value);
}
