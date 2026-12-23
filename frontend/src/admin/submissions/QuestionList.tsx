import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { WorkspaceIcon } from '../../shared/components/WorkspaceIcon';
import { ApiError } from '../../shared/api';
import { renderMarkdown } from '../../shared/markdown';
import { request } from './roomModel';
import { authoringUrl, bankUrl, readFilter, saveFilter, type Question, type Scope } from './paperDraft';
import { bindingMessage, questionKinds as kinds, questionStatuses as statuses, versionHints } from './questionLabels';

export function VersionInfo({ question: q }: { question: Question }) {
  return <dl className="version-info">
    <div><dt>仓库来源</dt><dd>{q.repository_id}</dd></div>
    {q.source_commit && <div><dt>{q.source_commit.startsWith('sha256:') ? '源码快照' : '代码提交'}</dt><dd><code>{q.source_commit}</code></dd></div>}
    {q.question_id && <div><dt>题目编号</dt><dd><code>{q.question_id}</code></dd></div>}
    <div><dt>题目版本</dt><dd><code>{q.question_version_id}</code></dd></div>
  </dl>;
}

type Detail = Question & {
  resources?: { files: number; writable: string[]; objective: number; answers: number; process: number };
  phases?: { title: string; duration_seconds: number }[];
  questions?: { title: string; body: string }[];
};

function PromptPreview({ questions, title, records }: {
  questions: NonNullable<Detail['questions']>; title: string; records: ReactNode;
}) {
  const preview = useRef<HTMLElement>(null);
  const reader = useRef<HTMLDialogElement>(null);
  const [long, setLong] = useState(false);
  const [reading, setReading] = useState(false);
  const content = useMemo(() => questions.map((q, index) => <article key={index}>
    {questions.length > 1 && <h3>{q.title}</h3>}
    <div dangerouslySetInnerHTML={renderMarkdown(q.body, true)} />
  </article>), [questions]);

  useEffect(() => {
    const element = preview.current;
    if (!element) return;
    const measure = () => setLong(element.scrollHeight > element.clientHeight + 1 ||
      element.scrollWidth > element.clientWidth + 1);
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    for (const article of element.children) observer.observe(article);
    measure();
    return () => observer.disconnect();
  }, [questions]);
  useEffect(() => {
    if (reading && reader.current && !reader.current.open) reader.current.showModal();
  }, [reading]);

  return <>
    {(records || long || reading) && <div className="bank-recovery">
      {(long || reading) && <button className="text-action" type="button" aria-haspopup="dialog" onClick={() => setReading(true)}>
        <WorkspaceIcon name="book" />阅读完整题面
      </button>}
      {records}
    </div>}
    <section className="bank-prompt" tabIndex={0} ref={preview} aria-label="公开题面">{content}</section>
    {reading && <dialog ref={reader} className="prompt-reader" aria-label={title} onClose={() => setReading(false)}>
      <header><strong>{title}</strong>
        <button type="button" className="text-action" onClick={() => reader.current?.close()}><WorkspaceIcon name="close" />关闭</button>
      </header>
      <section className="bank-prompt" tabIndex={0} aria-label="完整题面">{content}</section>
    </dialog>}
  </>;
}

function QuestionDetail({ item, onExpired, block, records }: {
  item: Question; records: string | null; onExpired: () => void; block: (version: string, value: boolean) => void;
}) {
  const [detail, setDetail] = useState<Detail | null>(null);
  const [error, setError] = useState('');
  const [revision, setRevision] = useState(0);
  const { question_id: key, question_version_id: version, import_status: status } = item;
  useEffect(() => {
    if (!key) return;
    let active = true;
    const path = 'questions/' + encodeURIComponent(key) + '/versions/' + encodeURIComponent(version);
    // A closed or immediately superseded preview must not consume a version read.
    void Promise.resolve().then(() => active ? request<Detail>(path) : null).then(value => {
      if (!active || value === null) return;
      if (value.question_version_id !== version || value.question_id !== key || value.import_status !== status) {
        throw new ApiError(409, '题目或准备状态已更新，请刷新题库后重新选择。');
      }
      setDetail(value);
      block(version, false);
    }).catch(e => {
      if (!active) return;
      if (e instanceof ApiError && e.status === 401) onExpired();
      else {
        if (e instanceof ApiError && [404, 409].includes(e.status)) block(version, true);
        setError(e instanceof ApiError ? e.message : '题目详情读取失败。');
      }
    });
    return () => { active = false; };
  }, [key, version, status, revision, onExpired, block]);

  if (!key) return <VersionInfo question={item} />;
  const prompts = detail?.questions ?? [];
  const hint = bindingMessage(detail?.message);
  const recordLink = records && <a href={records}>查看对应入库记录 <WorkspaceIcon name="forward" /></a>;
  return <div className="question-detail">
    {error ? <div className="room-error"><p role="alert">{error}</p>
      <button type="button" onClick={() => { setError(''); setRevision(n => n + 1); }}>重试读取详情</button>
    </div> : !detail ? <p role="status">正在读取题目详情…</p> : <>
      {!!detail.phases?.length && <div className="phase-durations" aria-label="作答阶段">
        {detail.phases.map((p, i) => <span key={i}>{p.title} · {p.duration_seconds % 60
          ? p.duration_seconds + ' 秒' : p.duration_seconds / 60 + ' 分钟'}</span>)}
      </div>}
      {detail.resources && <section className="resource-summary" aria-label="代码与评分">
        <details><summary>代码范围 · {detail.resources.files} 个文件 · {detail.resources.writable.length ? detail.resources.writable.length + ' 个可编辑' : '只读'}</summary>
          {detail.resources.writable.map(path => <code key={path}>{path}</code>)}
          <span>仓库 · {detail.repository_id}</span>
        </details>
        <p>评分构成 · {detail.resources.objective > 0 && <>客观测试 {detail.resources.objective} 分 · </>}
          主观问答 {detail.resources.answers} 分{detail.resources.process > 0 && <> · 作答过程 {detail.resources.process} 分</>}</p>
      </section>}
      {prompts.length ? <PromptPreview questions={prompts} title={item.title} records={recordLink} />
        : (hint || records) && <div className="bank-recovery">{hint && <span>{hint}</span>}{recordLink}</div>}
    </>}
    <details open={!prompts.length && !!detail && status === 'ready'}>
      <summary>版本信息</summary><VersionInfo question={item} />
      {detail?.message && hint !== detail.message && <p>{detail.message}</p>}
    </details>
  </div>;
}

function Availability({ question, mine }: { question: Question; mine: boolean }) {
  if (!mine && question.import_status === 'validating') return null;
  if (question.import_status === 'fixed_only') return <p className="bank-issue">仅可通过原固定卷使用，单题尚未归档。</p>;
  const failed = question.import_status === 'failed';
  const hint = failed
    ? mine ? '请展开题目查看原因，并在出题任务中核对材料。' : '运行或评分材料不可用，请联系题库维护者。'
    : '运行环境和评分材料尚未就绪，请稍后刷新题库。';
  return <p className="bank-issue" data-failed={failed}>{bindingMessage(question.message) || hint}</p>;
}

type Props = {
  account: string; draftId: string | null;
  scope: Scope; onScope: (scope: Scope) => void; readyOnly?: boolean; action: string;
  selected?: Question[]; onSelect?: (q: Question) => void; onExpired: () => void;
};

export default function QuestionList({ account, draftId, scope, onScope, readyOnly = false, action, selected = [], onSelect, onExpired }: Props) {
  const [revision, setRevision] = useState(0);
  const [result, setResult] = useState<{ query: string; items: Question[]; error?: string } | null>(null);
  const filterReady = readyOnly && scope === 'mine';
  const query = 'questions?' + new URLSearchParams(filterReady ? { scope, import_status: 'ready' } : { scope });
  // A link from an import points at one exact version. Keep the previous search intact.
  const locate = scope === 'mine' ? new URLSearchParams(location.search).get('locate') : null;
  const [expanded, setExpanded] = useState(locate || '');
  const [blocked, setBlocked] = useState<Record<string, boolean>>({});
  const block = useCallback((id: string, blocked: boolean) => {
    setBlocked(old => ({ ...old, [id]: blocked }));
  }, []);
  const refresh = useCallback(() => { setResult(null); setBlocked({}); setRevision(n => n + 1); }, []);
  useEffect(() => {
    let active = true;
    void request<{ items: Question[] }>(query)
      .then(({ items }) => { if (active) setResult({ query, items: filterReady ? items.filter(q => q.import_status === 'ready') : items }); })
      .catch(error => {
        if (!active) return;
        if (error instanceof ApiError && error.status === 401) onExpired();
        else setResult({ query, items: [], error: error instanceof ApiError ? error.message : '题库读取失败，请重试。' });
      });
    return () => { active = false; };
  }, [query, filterReady, revision, onExpired]);

  const [filters, setFilters] = useState(() => {
    const saved = readFilter(account, scope, readyOnly, draftId);
    return { search: saved.search, kind: Object.hasOwn(kinds, saved.kind) ? saved.kind : '',
      status: !readyOnly && !(scope === 'public' && saved.status === 'validating') && Object.hasOwn(statuses, saved.status) ? saved.status : '' };
  });
  const { search, kind, status } = filters;
  function update(values: Partial<typeof filters>) {
    const next = { ...filters, ...values };
    setFilters(next);
    saveFilter(account, scope, readyOnly, draftId, next);
  }
  const current = result?.query === query ? result : null;
  const term = search.trim().toLowerCase();
  const matches = current?.items.filter(q => locate ? q.question_version_id === locate : (!kind || q.kind === kind)
    && (!status || (blocked[q.question_version_id] ? 'failed' : q.import_status) === status)
    && [q.title, q.repository_name, q.repository_id, q.question_id, q.question_version_id, q.source_commit, kinds[q.kind]]
      .some(field => field?.toLowerCase().includes(term))) ?? [];
  const hintFor = versionHints([...(current?.items ?? []), ...selected]);
  const clear = () => update({ search: '', kind: '', status: '' });
  const full = selected.length >= 16;
  const actions = readyOnly || (onSelect && !full && matches.some(q => q.import_status === 'ready'));
  return <div className={'question-catalogue' + (readyOnly ? ' chooser' : actions ? '' : ' browse-only')}>
    <div className="library-heading">
      <div className="ink-tabs" role="group" aria-label="题库范围">
        {(['public','mine'] as const).map(value => <button key={value} type="button" aria-pressed={scope === value}
          onClick={() => { if (scope !== value) onScope(value); }}>{value === 'public' ? '公共题库' : '我的题库'}</button>)}
      </div>
      <button type="button" className="tool-action" disabled={!current} onClick={refresh} aria-label="刷新题库" title="刷新题库"><WorkspaceIcon name="refresh" /></button>
    </div>
    {locate ? <div className="examiner-toolbar bank-locate">
      <span>从导入记录定位</span>
      <button type="button" className="text-action" onClick={() => { setExpanded(''); onScope(scope); }}>
        {term || kind || status ? '恢复原筛选' : '查看全部题目'}
      </button>
    </div> : <div className="examiner-toolbar bank-filters">
      <label className="search-field"><WorkspaceIcon name="search" />
        <input type="search" aria-label="搜索题目" placeholder="搜索题名、仓库或版本" value={search}
          onKeyDown={e => { if (e.key === 'Enter') e.preventDefault(); }} onChange={e => update({ search: e.target.value })} /></label>
      <select aria-label="题型" value={kind} onChange={e => update({ kind: e.target.value })}>
        <option value="">全部题型</option>
        {Object.entries(kinds).map(([value, label]) => <option value={value} key={value}>{label}</option>)}
      </select>
      {!readyOnly && <select aria-label="准备状态" value={status} onChange={e => update({ status: e.target.value })}>
        <option value="">全部状态</option>
        {Object.entries(statuses).filter(([value]) => scope !== 'public' || value !== 'validating').map(([value, label]) => <option value={value} key={value}>{label}</option>)}
      </select>}
      {(term || kind || status) && !!matches.length && <button type="button" className="text-action" onClick={clear}>清除筛选</button>}
      {current && !current.error && <small className="bank-count" aria-live="polite">{matches.length} 道题</small>}
    </div>}
    {!locate && status === 'ready' && Object.values(blocked).some(Boolean) &&
      <p className="flow-note" role="status">详情校验失败的题目已从可组卷列表移除。
        <button type="button" className="text-action" onClick={() => update({ status: '' })}>查看全部状态</button>
      </p>}
    {full && <p className="flow-note" role="status">已达 16 题上限，移除题目后可继续添加。</p>}
    {!current ? <p className="empty-state" role="status">正在读取题目…</p> : current.error
      ? <div className="room-error"><p role="alert">{current.error}</p><button type="button" onClick={refresh}>重新读取题库</button></div>
      : locate && !matches.length ? <div className="empty-state" role="status">
        <strong>当前题库里找不到这个可用版本</strong>
        <p>请刷新题库，或回到出题任务核对导入记录。</p>
      </div> : !current.items.length ? <div className="empty-state">
        <strong>{readyOnly ? '当前题库没有就绪的题目' : '当前题库还没有题目'}</strong>
        {scope === 'public' ? <button type="button" className="text-action" onClick={() => onScope('mine')}>查看我的题库 <WorkspaceIcon name="forward" /></button>
          : <p>{readyOnly ? '组卷只显示已就绪的版本，可在题库查看准备状态。' : '出题后上传题包，通过校验的题目会显示在这里。'}</p>}
      </div> : matches.length === 0 ? <div className="empty-state"><strong>没有匹配的题目</strong><button type="button" className="text-action" onClick={clear}>清除筛选</button></div>
      : <>
        {!readyOnly && <div className="bank-header" aria-hidden="true">
          <span>题目</span><span>题型</span><span>仓库</span><span>准备状态</span>{actions && <span>操作</span>}
        </div>}
        <ul className="bank-items" aria-label={filterReady ? '可选题目' : '题目列表'}>{matches.map(q => {
          const id = q.question_version_id;
          const open = expanded === id;
          const hint = hintFor(q);
          const name = hint ? q.title + ' · ' + hint : q.title;
          const count = selected.filter(item => item.question_version_id === id).length;
          const selectable = q.import_status === 'ready';
          return <li key={id} data-picked={count > 0}>
            <div className="bank-line">
              <button type="button" className="question-title" aria-label={'题目版本 ' + name} aria-expanded={open}
                onClick={() => setExpanded(open ? '' : id)}>
                <span>{q.title}<small className="variant-note">{q.question_id && q.question_id + ' · '}{id.replace(/^(authq_|release-|fixed-)/, '').slice(0, 8)}</small>{hint && <small className="variant-note">{hint}</small>}</span><WorkspaceIcon name="collapse" />
              </button>
              <span className="bank-kind">{kinds[q.kind] ?? q.kind}</span>
              <span className="bank-repo">{q.repository_name || q.repository_id}</span>
              {!readyOnly && <span className="bank-status" data-status={blocked[id] ? 'failed' : q.import_status}>
                {blocked[id] ? '暂不可用' : scope === 'public' && q.import_status === 'validating' ? '' : statuses[q.import_status] ?? '尚未就绪'}
              </span>}
              <div className="bank-add">
                {count > 0 && <small><WorkspaceIcon name="check" /> 已选 {count} 次</small>}
                {onSelect && selectable && (readyOnly || !full) && <button type="button" className="text-action" disabled={full || blocked[id]}
                  aria-label={action + ' ' + name} onClick={() => onSelect(q)}>
                  <WorkspaceIcon name="add" />{readyOnly ? (count ? '再添加' : '添加') : draftId ? '加入本卷' : '用此题组卷'}
                </button>}
              </div>
            </div>
            {!selectable && (!open || !q.question_id) && <Availability question={q} mine={scope === 'mine'} />}
            {blocked[id] && !open && <p className="bank-issue" data-failed="true">当前版本暂不可用，展开题目重试或刷新题库。</p>}
            {open && <QuestionDetail item={q} onExpired={onExpired} block={block}
              records={!readyOnly && scope === 'mine' && id.startsWith('authq_')
                ? authoringUrl(bankUrl('mine', draftId), id) : null} />}
          </li>;
        })}</ul>
      </>}
  </div>;
}
