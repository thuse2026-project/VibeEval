import type { Choice, Fees, Models, SavedChoice } from './studioPricing';
import { ApiError } from '../../shared/api';

export type Source = {
  id: string; repository: string; version: string; origin: string; count: number;
  bytes: number; sha256: string; excluded: Record<string, number>; created_at: number;
};
export type Inventory = Source & { files: string[] };
export type Scope = Inventory & {
  writable: string[]; consent_at: number; selected_hash: string; reference: Source | null;
};
export type Selection = { source_id: string; files: string[]; writable: string[]; consent: true; reference_id?: string };
export type Form = { choice?: Choice; model_version?: number; kind: string; goal: string; selection?: Selection; from_item?: string };
export type Original = { item_key: string; title: string; kind: string; repository: string; source_version: string };
export type Usage = { requests: number; input: number; output: number; cached: number; uncertain: number };
export type Run = {
  tested_questions?: number[]; reuse_trial?: boolean;
  source_issue?: { files: string[]; reason: 'missing' | 'dependency' };
  probe_preview?: { question: number; python: string; results: ({value: unknown} | {raised: string})[] }[];
  can_resume?: boolean; question?: number | null; limit_question?: number | null;
  progress?: { sample?: string; sample_index?: string; review_questions?: string };
  repair_cycle?: number; repair_limit?: number;
  id: string; item_key: string; revision: number; trial_only?: boolean; action: 'draft' | 'plan' | 'validate' | 'release' | 'discuss';
  status: string; step: string; error_code: string | null; usage: Usage; created_at?: number; updated_at: number;
};
export type Item = {
  task_id: string; item_key: string; kind: string; title: string; revision: number;
  digest: string; status: string; stage: string; updated_at: number; online: boolean;
};
export type Task = { models?: Models; fees?: Fees; id: string; read_only?: boolean; items: Item[]; usage: Usage; model_usage?: (Usage & { name: string })[]; active: Run | null; sequence: number };
export type Line = { path: string; start: number; end: number; quote: string };
export type Review = { method?: string; verdict: string; fields: string[]; refs: string[]; issues: string[]; conclusion: string; warnings?: string[];
  contrast?: { basis: string } };
export type Proposal = {
  changed_question?: number;
  title: string; id: string; summary: string; suggestion: string; question: string;
  audience?: string; difficulty?: string; outline?: string[]; static?: Record<string, string>; check_questions?: number[];
  fixed_questions?: number[];
  sources: Record<string, Line>; phases: { title: string; minutes: number; capabilities: string[] }[];
};
export type Discussion = {
  id: string; revision: number; current: boolean; status: string; created_at: number; error_code?: string | null;
  message: string; mode: 'plan' | 'discuss'; proposal?: Proposal;
  rubric?: { question: number; marks: Pick<Mark, 'points' | 'anchor'>[] };
  reply?: { answer: string; refs: string[]; change?: string | null; question?: number | null };
};
export type Mark = { key: string; points: number; anchor: string; refs: string[]; evidence_required: boolean };
export type Question = {
  title: string; body: string; marks: Mark[]; reference: string; sample?: string;
  checks: { key: string; name: string; steps?: unknown[]; python?: string; expected: unknown[] }[];
  findings?: Record<string, string>[];
};
export type Document = {
  kind: string; title: string; first: string; questions: Question[]; sources: Record<string, Line>;
  fields: Record<string, { value: string; source: string; refs: string[] }>;
  tests?: { criteria: { name: string; key: string; max: number; public: boolean; core: boolean; regression: boolean }[];
    failure_cap: number | null; cap_basis: string } | null;
};
export type Variants = Record<string, Record<string, string>>;
export type Content = {
  kind: string; goal: string; scope: Scope | null; decision: { id: string; text: string; at: number; question?: number; require_checks?: boolean; amend?: boolean; approved_revision?: number } | null;
  advice?: Review | null; proposal: Proposal | null; adjustment?: Pick<Proposal, 'summary' | 'suggestion' | 'outline'>; amendment_outline?: string[];
  question_requirements?: Record<string, { topic?: string; updates?: string[] }>;
  document: Document | null; variants: Variants; preliminary?: Review;
  conversation: { role: string; text: string }[]; original?: { item_key: string; markdown: string };
};
export type QuestionEvidence = {
  alignment?: string;
  independent: { answer: string; gap: string; evidence: Line };
  verdict: '一致' | '独立解有误' | '需修订'; basis: string;
  dispute?: { objections: string[]; response: { basis: string; refs: string[] } }; resolution?: string;
  rechecks?: { question: string; answer: string }[];
  marks: Record<string, { basis: string; items: string[]; refs: string[]; points: number;
    conditions?: { text: string; basis: string; reference: string }[] }>;
  reference: Record<string, string>; sample: Record<string, string>;
  observations: Record<string, { case: string; position: number; actual: unknown }>;
};
export type CallEvidence = { step: number; lines: Record<string, number[]>;
  references?: [[string, ...(string | number)[]], number | null, number | null][];
  arguments: Record<string, { changed: boolean; returned: boolean }> };
export type Proof = {
  answer_passages?: boolean;
  refresh_contrast?: boolean;
  hash: string; image: string; release_hash: string; review: Review; question_version_id?: string;
  verification?: { protocol?: string; profile?: 'standard' | 'expanded'; models: { solve?: string; audit: string }; reused: string[];
    questions: Record<string, QuestionEvidence>;
    contrast?: { question: string; anchor: string; before: string; equivalent: string; mistake: string; basis: string } | null };
  trial_contrast?: { criterion: string; maximum: number } | null;
  risk_accepted?: boolean; trial_preview?: boolean; trial_warning?: string | null; trial_preview_hash?: string;
  citations?: Record<string, { citation: Line; basis: string }>;
  assignments?: Record<string, { demand: string; alignment: string }>;
  published_at?: number; trials?: { sample: string; answers: number; total: number; objective: number | null;
    process: number | null; receipt: string; locked: boolean; rule: string; public_tests: number[]; scores?: Record<string, number> }[];
  behavior: { mode: 'static'; note: string } |
    { mode: 'controls'; results: { score: number; observations?: Record<string, unknown>; groups: { key: string; passed: boolean; score: number; max: number; name: string }[] }[] } |
    { mode: 'observations'; results: { checks: { key: string; actual: unknown[]; matches: boolean }[] };
      predictions?: Record<string, unknown[]>;
      reused_cases?: string[];
      execution?: Record<string, CallEvidence[]>;
      initial_expectations?: Record<string, unknown[]>;
      transitions?: Record<string, { step: number; call: string; input: string; parameter: string;
        after_line: [number, string][]; changed_by?: Record<string, string>; return_line: number; returned?: string;
        substitutions?: { line: number; pattern: string; replacement: string; changed: boolean }[];
        table_entry?: { line: number; source: string; position?: number; total?: number } }[]>;
      reconciliation?: Record<string, { citation: Line; basis: string }> };
};
export type Detail = Item & {
  choice?: SavedChoice;
  explored?: string | null;
  trial_risk?: { hash: string; proof: string; criterion: string; maximum: number;
    scores: Record<string, number>; reason?: string | null; other_changes?: number[];
    target_distinct?: boolean; changes?: {question: number; sample: string; criterion: string; before: number; after: number}[] };
  automatic?: boolean; draft_count?: number; retain_original_topics?: boolean;
  verified_summary?: string | null;
  discussions?: Discussion[]; requirements?: string[];
  needs_replan?: boolean;
  repair_limit?: number;
  review_scope?: number[];
  pending_review?: { revision: number; issues: string[]; measured_conflict?: boolean };
  content: Content; sequence: number; release_enabled?: boolean; feedback?: string; job: Run | null; proof?: Proof;
  validation_issues?: { question: number; revise: boolean; message: string }[];
  disputed_checks?: { key: string; predicted: unknown[]; actual: unknown[]; repeated: unknown[] }[];
  explanation_issues?: { question: number; message: string }[];
  preview?: Record<string, { title: string; body: string; id: string }[]>;
  history: { revision: number; reason: string; created_at: number; digest: string }[];
};
export function confirmedPlan(item: Detail) {
  const { proposal, adjustment } = item.content;
  if (!proposal) return proposal;
  const plan = item.retain_original_topics ? proposal : { ...proposal, ...adjustment };
  return item.verified_summary ? { ...plan, summary: item.verified_summary } : plan;
}
export type Progress = {
  sequence: number; item_key: string; kind: string; job_id: string | null; created_at: number;
  data: { step?: string; tool?: string; target?: string; code?: string; action?: string; count?: number; requests?: number } & NonNullable<Run['progress']>;
};
export type Change = Partial<Form> & { document?: Document; variants?: Variants; transfer?: string; restore?: number };
export type Action = { resume_id?: string; discussion_id?: string; action: Run['action']; message?: string; confirm?: boolean; decision_id?: string; question?: number; proof_hash?: string; trial_risk_hash?: string; trial_preview_hash?: string; trial_only?: boolean; auto_repair?: boolean; require_checks?: boolean; review_scope?: number[] };
export type Submit = (body: Action) => Promise<boolean>;
export type Save = (changes: Change) => Promise<boolean>;

export const labels: Record<string, string> = {
  source_required: '待补源码', new: '待分析', waiting: '待确认方案', draft: '草稿', approved: '已确认方案',
  blocked: '待处理', review: '待确认发布', published: '可组卷', local: '本地命题', failed: '待处理',
  paused: '已暂停', drafting: '起草中', verifying: '验证中',
};
export const steps: Record<string, string> = {
  discuss: '查阅当前材料，准备答复', replan: '根据新方向整理备选方案',
  trial_review: '核对原试考答卷与锁定成绩',
  adjustment: '将最新要求合入执行方案',
  examples: '编写逐问验证程序', probe: '在隔离沙箱试跑固定源码', explore: '试跑关键考点，核对方案可行性',
  reuse_adjustment: '已核对当前执行方案', reuse_examples: '已核对并复跑本版用例',
  reuse_draft: '已复跑用例，恢复上次起草的材料',
  reuse_inputs: '保留已核验的程序，按实测修订材料',
  permissions: '核对评分依据与考生权限',
  explanation: '核对答案中的源码引用和中间步骤',
  auto_draft: '按验证反馈修订', auto_validate: '重新验证修订稿',
  queued: '排队中', start: '准备隔离环境', resume: '恢复已记录的进度', plan: '阅读源码，整理方案',
  source_check: '在隔离环境检查源码能否加载', recover_probes: '用新版沙箱复查已保存的程序',
  preflight: '核对已确认的提纲和源码范围', clarify: '核实方案疑点', preliminary: '独立审核命题方案', draft: '起草题面和评分细则', snapshot: '核对源码，构建工作区',
  design_tests: '设计公开、私有和回归测试', solutions: '准备对照实现',
  controls: '运行基线、部分实现和参考实现', blind: '独立推演源码行为', observe: '执行核验并比对结果',
  repeat: '再次运行有分歧的用例', reconcile: '结合两次实测复核源码',
  reuse_blind: '核对本版已记录的独立推演',
  execution: '复跑用例，核对执行位置与参数变化',
  solve: '仅按考生材料独立解题', audit: '逐问核对答案、实测与每个评分点',
  reuse_solve: '考生材料未变，已核对原独立作答', reuse_audit: '已核对相同材料的逐问审核记录',
  reuse_reconciliation: '复跑结果一致，已核对本版分歧复核记录',
  reuse_preliminary: '已核对本版通过的方案审核记录',
  final: '独立审核交付材料', package: '按原 Skill 打包', approval: '核对确认版本',
  admission: '准备独立试考', trial: '试考作答与封卷', grading: '评分、复核与成绩回查', publication: '写入版本归档',
  done: '已完成', cancelled: '已暂停',
};
export const samples: Record<string, string> = { reference: '参考答案', partial: '部分答案', blank: '空卷', equivalent: '等义改写', mistake: '易错答案' };
export function stepLabel(step: string) {
  if (/^examples(_repair)+$/.test(step)) return '根据试跑结果调试未通过的小问';
  const group = /^(reuse_)?audit([2-5])((?:_repair)*)$/.exec(step);
  if (group) return (group[3] ? '补充核对 · ' : '') + (group[1] ? '已核对原审核记录' : '核对源码、答案与评分') + ' · 第 ' + group[2] + ' 组';
  if (step.endsWith('_repair')) return '补充核对 · ' + (steps[step.replace(/(_repair)+$/, '')] || '返回格式');
  return steps[step] || step;
}
const errors: Record<string, string> = {
  RELEASE_DISABLED: '此题型的试考发布已暂停，已保存的验证结果仍可查阅。',
  DISABLED: '在线命题已暂停，可以查看、导出或转到本地命题。',
  EVIDENCE_REQUIRED: '请核对需要本人操作或冻结代码证据的评分项。',
  REFERENCE_CHANGED: '参考实现与固定修复提交不符，请重新核对。',
  BUDGET: '任务已达到调用额度。草稿已保留，额度调整后可继续，也可以转到本地命题。继续时仍会核对额度。',
  MODEL_LIMIT: '模型服务限流，稍后可以继续。', MODEL_UNAVAILABLE: '上次模型请求未完成。服务恢复后可按原要求继续。',
  MODEL_QUOTA: '模型服务的可用额度已耗尽。请联系管理员补充额度，再按原要求继续。重复点击无法恢复额度。',
  MODEL_LENGTH: '本轮回复过长，没能完整交付。已核对的材料会保留，可以从中断处继续。',
  MODEL_STALLED: 'Agent 在同一步长时间没有进展，已暂停以节省额度。可以从已保存的步骤继续。',
  MODEL_FORBIDDEN: '模型服务拒绝了请求。请联系管理员检查访问权限和调用限制。',
  MODEL_MISMATCH: '模型服务返回了与本环节不符的模型。请联系管理员核对配置后继续。',
  CONTRAST: '两次审核对评分边界的判断有分歧。草稿已保存，可以继续核对，或修改给分条件后重新验证。',
  TRIAL_CONTRAST: '试考评分存在争议，请核对评分依据和试考记录。',
  TRIAL_FAILED: '试考没有通过，题目未入库。请根据下方说明核对材料或评分结果。',
  MODEL_CONFIGURATION: '命题服务的模型配置不完整，请联系管理员。', NO_COMPLETION: '模型没有完成本轮，可以从已保存的版本继续。',
  INTERRUPTED: '会话中断，平台没有重复发送未确认的请求。可以手动继续。',
  TIMEOUT: '本轮运行超时，草稿已保留。', STALE_APPROVAL: '确认的版本已过期，请重新验证。',
  PROPOSAL_FORMAT: 'Agent 的回复仍缺少必要信息。已有材料已保存，可重新处理这一步。',
  PROBE_INCOMPLETE: '部分验证程序尚未通过。已保留确认方案和通过的程序，继续时只需补齐未完成部分。',
  WORKER: '后台处理意外中断，已保存当前进度。服务恢复后可以继续，若再次中断请联系管理员。',
  MODEL_USAGE: '模型服务没有返回完整的用量记录。已保留进度，请核对剩余额度后再继续。',
  MATERIALS: '生成材料中的题面、用例或评分需要核对，可以交给 Agent 修订。',
  REVIEW_REQUIRED: '独立审核凭据不完整，请重新核对本版方案与材料。',
  SOURCE_DIGEST: '本次读取的源码与固定版本不一致，已停止处理。请重新选择并确认源码范围。',
  SOURCE_INCOMPLETE: '当前源码无法在隔离环境加载，请检查运行所需的文件。',
  PACKAGE: '交付材料没有通过题包检查，请根据反馈修订本版。',
  UNSAFE_OUTPUT: '回复可能含有敏感信息，无法写入。请检查选取的文件和要求。',
  IMAGE_MISMATCH: '固定镜像不可用，请联系平台恢复对应版本。', RUNTIME: '隔离运行环境暂不可用，请稍后重试。',
  TRIAL_DB: '独立试考数据库尚未就绪，已阻止正式入库。', TRIAL_MISMATCH: '试考与正式版本不一致，请重新验证。',
  SKILL_MISMATCH: '命题 Skill 版本已有变化，请重新确认范围。', DISAGREEMENT: '评分依据、独立推演与实测未能相互印证。',
  UNSTABLE_CHECK: '用例未能稳定复现，已保留本版草稿。',
  UNRESOLVED_CHECK: '用例两次运行的结果一致，独立复核仍有疑点。请先核对相关调用和答案，再决定是否修订。未通过前不能入库。',
  CONTROLS: '对照实现未达到预期。', CHECKPOINT_MISMATCH: '材料已改变，请重新核对并启动验证。',
};
export const errorText = (code: string) => errors[code] ?? '这一步未能完成，草稿仍在。请核对材料或联系平台。';
export const actionHint = (item: Detail) => item.content.document ?
  '写明要改什么，可只修订其中一问。若要改变考查目标，填好后选择“先重新讨论方案”。' :
  item.content.proposal ? '可以直接采用建议，也可以先说说希望调整的范围。' : '可补充排除项、难度或必须覆盖的行为。';
export const isCode = (kind: string) => ['feature_extension', 'bug_fix'].includes(kind);
export const short = (id: string) => id.replace(/^sha256:/, '').slice(0, 10);
export const taskPath = (id: string) => '/admin/r2/authoring/' + id;
const endpoint = (task: string, path: string) => '/api/v1/admin/r2/authoring/' + task + path;
const headers = { 'X-VibeEval-Request': '1' };

export async function studioRequest<T>(task: string, path: string, body?: unknown, method?: 'POST' | 'PATCH'): Promise<T> {
  const upload = body instanceof Blob;
  let result: Response;
  try {
    result = await fetch(endpoint(task, path), {
      credentials: 'same-origin', cache: 'no-store', method: method || (body === undefined ? 'GET' : 'POST'),
      headers: { ...headers, 'Content-Type': upload ? 'application/zip' : 'application/json' },
      body: upload ? body : body === undefined ? undefined : JSON.stringify(body),
      signal: AbortSignal.timeout(path === '/github' || upload ? 100000 : 25000),
    });
  } catch {
    throw new ApiError(0, '暂时无法连接服务，请检查网络后重试。');
  }
  if (!result.ok) {
    const data = await result.json().catch(() => ({}));
    throw new ApiError(result.status, typeof data.detail === 'string' ? data.detail : '操作未完成，请重试。');
  }
  return result.json();
}

export async function download(task: string, item: string) {
  const response = await fetch(endpoint(task, '/items/' + encodeURIComponent(item) + '/package'),
    { headers, cache: 'no-store', credentials: 'same-origin' });
  if (!response.ok) throw new ApiError(response.status, '无法下载题包，请重新读取。');
  offerBlob(await response.blob(), item + '.zip');
}
export function offerBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url; link.download = filename; link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1500);
}

// This is a same-origin authenticated stream. On reconnect the application
// supplies the last committed sequence, not a vendor session or URL.
export async function readStream(task: string, after: number, signal: AbortSignal, receive: (e: Progress) => void) {
  const r = await fetch(endpoint(task, '/events?after=' + after), {
    credentials: 'same-origin', cache: 'no-store', headers: { ...headers, Accept: 'text/event-stream' },
    signal: AbortSignal.any([signal, AbortSignal.timeout(26000)]),
  });
  if (!r.ok || !r.body) throw new ApiError(r.status, '进度连接暂时中断。');
  const reader = r.body.pipeThrough(new TextDecoderStream()).getReader();
  let rest = '';
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) return;
      rest += value;
      const blocks = rest.split(/\r?\n\r?\n/);
      rest = blocks.pop() ?? '';
      for (const block of blocks) {
        if (block.startsWith('event: closed')) throw new ApiError(401, '请重新登录。');
        const json = block.split(/\r?\n/).find(line => line.startsWith('data: '));
        if (json) receive(JSON.parse(json.slice(6)) as Progress);
      }
    }
  } finally { await reader.cancel().catch(() => undefined); }
}
