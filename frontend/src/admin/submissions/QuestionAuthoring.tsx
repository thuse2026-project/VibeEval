import { useEffect, useRef, useState } from 'react';
import { api, ApiError, examinerHeaders } from '../../shared/api';
import { WorkspaceIcon } from '../../shared/components/WorkspaceIcon';
import { composeUrl, bankUrl, roomsPath } from './paperDraft';
import { bindingMessage, questionKinds as kinds, questionStatuses, versionHints } from './questionLabels';
import { minute } from './roomModel';
import './examiner-rooms.css';

const base = '/api/v1/admin/r2';
const authoring = 'authoring';
const page = '/admin/r2/authoring';
type Task = { online?: boolean; studio?: boolean; drafts?: number; id: string; created_at: number; titles?: string[]; imported?: number; failed?: number };
type Item = {
  task_id: string; item_key: string; title: string; kind: string; repository: string;
  source_version: string; binding_status?: string; status: 'imported' | 'failed'; message: string; selectable: boolean; question_version_id: string | null;
};
type Home = { online?: boolean; tasks: Task[]; questions: Item[] };
type Detail = Task & { items: Item[]; source?: Item };
type TaskSection = 'home' | 'instructions' | 'upload' | 'records' | 'revision';
const date = minute;

function importNotice(item: Item, source?: Item) {
  if (!source) return '题目已入库';
  if (item.item_key !== source.item_key) return '题目编号不同，已按上传的编号入库';
  if (!item.question_version_id || !source.question_version_id) return '题目已入库';
  return item.question_version_id === source.question_version_id ? '内容未变化，沿用原版本' : '新版本已入库';
}

function importLabel(item: Item) {
  if (item.status === 'failed') return '待修正';
  if (item.selectable) return questionStatuses.ready;
  return item.binding_status === 'failed' ? questionStatuses.failed : questionStatuses.validating;
}

async function transfer(path: string, file?: Blob) {
  try {
    return await fetch(`${base}/${authoring}/${path}`, {
      method: file ? 'POST' : 'GET',
      credentials: 'same-origin', cache: 'no-store',
      headers: { ...examinerHeaders(), 'X-VibeEval-Request': '1', ...(file && { 'Content-Type': 'application/zip' }) },
      body: file,
      signal: AbortSignal.timeout(15000),
    });
  } catch {
    throw new ApiError(0, '网络连接异常，请重试。');
  }
}

async function readFailure(response: Response) {
  const payload = await response.json().catch(() => ({}));
  throw new ApiError(response.status, typeof payload.detail === 'string' ? payload.detail : '请求未完成，请重试。');
}

// A revision is a new task. Its source is only a navigation aid and must
// come from the signed-in examiner's own original record, even on reload.
async function revisionSource(value: string, task: string) {
  const ref = /^(author_[a-f0-9]{32}):([A-Za-z0-9_-]{1,64})$/.exec(value);
  if (!ref || ref[0] !== value || ref[1] === task) throw new Error('原题引用无效，请从入库记录重新打开。');
  const original = await api<Detail>(authoring + '/' + ref[1], undefined, base, undefined, 'no-store');
  if (original.id !== ref[1]) throw new Error('返回的原任务与记录不一致，请重新读取。');
  const item = original.items.find(q => q.task_id === ref[1] && q.item_key === ref[2] && q.status === 'imported');
  if (!item) throw new Error('未找到原题包，请核对入库记录。');
  return item;
}

export function safeReturn(search: string) {
  const value = new URLSearchParams(search).get('return_to');
  if (!value?.startsWith('/') || value.startsWith('//')) return null;
  try {
    const url = new URL(value, window.location.origin);
    if (url.origin !== window.location.origin || !['/admin/r2', '/admin/r2/rooms', '/admin/r2/questions'].includes(url.pathname)) return null;
    return url.pathname + url.search;
  } catch { return null; }
}

export default function QuestionAuthoring({ taskId, search, onNavigate, onExpired }: {
  taskId: string | null;
  search: string;
  onNavigate: (url: string) => void;
  onExpired: () => void;
}) {
  const [home, setHome] = useState<Home | null>(null);
  const [task, setTask] = useState<Detail | null>(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const [section, setSection] = useState<TaskSection>('home');
  const params = new URLSearchParams(search);
  const revise = taskId ? params.get('revise') || null : null;
  const source = task?.source;
  const homeView = params.get('view') === 'imports' ? 'questions' : 'tasks';
  const version = homeView === 'questions' ? params.get('locate') : null;
  const imports = (home?.questions ?? []).filter(item => !version || item.question_version_id === version);
  const hintFor = versionHints(task?.items ?? home?.questions ?? []);
  const [recordKey, setRecordKey] = useState('');
  const [fileName, setFileName] = useState('');
  const [reload, setReload] = useState(0);
  const requestKeys = useRef(new Map<string, string>());
  const uploadInput = useRef<HTMLInputElement>(null);
  const instructions = useRef<HTMLPreElement>(null);

  useEffect(() => {
    let live = true;
    const path = taskId ? `${authoring}/${taskId}` : authoring;
    void api<Home | Detail>(path, undefined, base, undefined, 'no-store').then(async value => {
      if (!live) return;
      if ('items' in value) {
        if (value.id !== taskId) throw new Error('返回的任务与当前页面不一致，请重新读取。');
        const source = revise ? await revisionSource(revise, value.id) : undefined;
        if (live) setTask({ ...value, source });
      } else setHome(value);
    }).catch((value: unknown) => {
      if (!live) return;
      if (value instanceof ApiError && value.status === 401) onExpired();
      else setError(value instanceof Error ? value.message : '暂时无法读取出题任务。');
    });
    return () => { live = false; };
  }, [taskId, revise, onExpired, reload]);

  useEffect(() => {
    if (version && task?.id) {
      document.querySelector('.import-records [data-located=true]')?.scrollIntoView({ block: 'nearest' });
    }
  }, [version, task?.id]);

  async function run(section: TaskSection, action: () => Promise<void>) {
    setSection(section);
    setBusy(true);
    setError('');
    setNotice('');
    try { await action(); }
    catch (value) {
      if (value instanceof ApiError && value.status === 401) onExpired();
      else setError(value instanceof Error ? value.message : '操作失败，请重试。');
    } finally { setBusy(false); }
  }

  async function download(path: string, name: string) {
    const response = await transfer(path);
    if (!response.ok) await readFailure(response);
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement('a');
    link.href = url;
    link.download = name;
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  async function upload(file: Blob, original?: Item) {
    const response = await transfer(`${taskId}/items`, file);
    if (response.status === 409 && !original) {
      throw new Error('同一任务中已入库的题目不能覆盖。修订原题请在版本信息中新建任务，新增题目请使用不同编号。');
    }
    if (!response.ok && response.status !== 422) await readFailure(response);
    const result = await response.json() as Item & { detail?: string };
    if (!result.item_key) throw new ApiError(response.status, result.detail ?? '无法识别这个题目包。');
    if (result.task_id !== taskId || (original && (result.item_key !== original.item_key ||
        (original.question_version_id && result.question_version_id !== original.question_version_id)))) {
      throw new Error('返回的题目版本与原记录不一致，请刷新任务核对。');
    }
    setTask(previous => {
      if (!previous) return previous;
      const exists = previous.items.some(item => item.item_key === result.item_key);
      const items = exists ? previous.items.map(item => item.item_key === result.item_key ? result : item) : [...previous.items, result];
      return { ...previous, items };
    });
    if (result.status === 'failed') { setError(result.message); return; }
    if (original) {
      if (result.selectable) setNotice('资源校验通过，可以组卷。');
      else if (result.binding_status === 'failed') setError('校验未通过，请核对上述材料。');
      else setNotice('已重新校验，资源仍未就绪。');
      return;
    }
    const label = importNotice(result, source);
    if (result.binding_status === 'failed') setError(label + '，资源绑定失败。请核对导入记录。');
    else setNotice(label + (result.selectable ? '，可以组卷。' : '，请查看校验结果。'));
    if (uploadInput.current) uploadInput.current.value = '';
    setFileName('');
  }

  function recheck(item: Item) {
    setRecordKey(item.item_key);
    void run('records', async () => {
      // Reuse the archived bytes. The upload endpoint verifies owner, task,
      // item and ZIP checksum before retrying the original binding.
      const response = await transfer(`${taskId}/items/${encodeURIComponent(item.item_key)}/package`);
      if (!response.ok) await readFailure(response);
      const file = await response.blob();
      if (!file.size || file.type !== 'application/zip') throw new Error('未能取得原题包，请刷新任务后重试。');
      await upload(file, item);
    });
  }

  const returnTo = safeReturn(search);
  const returnQuery = returnTo ? `?${new URLSearchParams({ return_to: returnTo })}` : '';
  const importsQuery = returnQuery + (returnQuery ? '&' : '?') + 'view=imports';
  const originVersion = taskId && params.has('return_locate') ? params.get('return_locate') : version;
  const recordsQuery = homeView === 'questions'
    ? importsQuery + (originVersion ? '&' + new URLSearchParams({ locate: originVersion }) : '') : returnQuery;
  function createTask(item?: Item, online = false) {
    if (fileName && !window.confirm('已选的 ZIP 尚未上传。离开后需重新选择文件，继续新建任务吗？')) return;
    const ref = item ? item.task_id + ':' + item.item_key : online ? 'online' : '';
    setRecordKey(item?.item_key ?? '');
    void run(item ? 'revision' : 'home', async () => {
      const key = requestKeys.current.get(ref) ?? crypto.randomUUID();
      requestKeys.current.set(ref, key);
      const origin = window.location.href;
      const value = await api<Task>(authoring, { request_key: key }, base);
      if (origin !== window.location.href) return;
      requestKeys.current.delete(ref);
      const next = new URLSearchParams(returnQuery);
      if (item) next.set('revise', ref);
      onNavigate(page + '/' + value.id + (online ? '/studio' : '') + (next.size ? '?' + next : ''));
    });
  }

  const createdAt = new Map(home?.tasks.map(item => [item.id, date(item.created_at)]));
  const byTask = new Map<string, Item[]>();
  for (const item of home?.questions ?? []) {
    const list = byTask.get(item.task_id) ?? [];
    list.push(item);
    byTask.set(item.task_id, list);
  }
  const recordedItems = task?.items.map(item =>
    `- ${item.item_key} · ${item.status === 'imported' ? '已入库，新增题目请换编号' : '待修正，原因见任务页'}`
  ).join('\n');
  const uploadQuery = new URLSearchParams(returnQuery);
  if (source) uploadQuery.set('revise', source.task_id + ':' + source.item_key);
  const revised = source && task?.items.find(item => item.item_key === source.item_key && item.status === 'imported');
  const plan = revised
    ? '本次修订已经入库，继续修订请从入库记录另建任务。新增题目请使用独立题目编号。'
    : source
      ? '请根据我提供的原题包修订题目。保留题目编号 ' + source.item_key + '，改用本次任务编号重新打包。请核对版本、公开材料和私有评分依据。'
      : '我会告诉你想用的仓库、版本和考查内容。每道题使用独立题目编号，完成后单独成包。';
  const launch = taskId
    ? `请读取命题 Skill 中的 SKILL.md，帮我规划本次出题。\n任务编号：${taskId}\n上传页面：${window.location.origin}${page}/${taskId}${uploadQuery.size ? '?' + uploadQuery : ''}\n${plan}修正上传失败的题时沿用原编号。${recordedItems ? `\n\n以下是平台状态记录：\n${recordedItems}` : ''}`
    : '';

  const destination = returnTo ?? '/admin/r2/questions?scope=mine';
  const origin = new URL(destination, window.location.origin);
  const draft = origin.searchParams.get('draft');
  const fromPaper = origin.pathname === roomsPath && !!draft;
  function locate(version: string) {
    const path = fromPaper ? composeUrl(draft!, 'mine') : bankUrl('mine', draft);
    return path + '&' + new URLSearchParams({ locate: version });
  }
  const feedback = error ? <p className="task-feedback" role="alert">{error}</p> : notice ? <p className="task-feedback" role="status">{notice}</p> : null;
  async function copyInstructions() {
    try { await navigator.clipboard.writeText(launch); setNotice('已复制任务说明。'); }
    catch {
      const block = instructions.current;
      if (!block) return;
      const disclosure = block.closest('details');
      if (disclosure) disclosure.open = true;
      block.focus();
      const range = document.createRange();
      range.selectNodeContents(block);
      const selection = window.getSelection();
      selection?.removeAllRanges();
      selection?.addRange(range);
      setNotice('已选中任务说明，可以手动复制。');
    }
  }
  return <section className={taskId ? 'examiner-rooms authoring-page' : 'examiner-rooms authoring-page authoring-home'}>
    <a className="back-trail" href={taskId ? page + recordsQuery : destination}>← {taskId ? homeView === 'questions' ? '返回入库记录' : '返回出题任务列表' : fromPaper ? '返回组卷' : returnTo && !returnTo.startsWith('/admin/r2/questions') ? '返回原页面' : '返回我的题库'}</a>
    <div className="examiner-heading">
      <div><h1>{taskId ? '出题任务' : '命题工作台'}</h1>
        {task && <div className="task-meta">创建于 {date(task.created_at)}
          <details><summary>任务编号</summary><code>{task.id}</code></details>
        </div>}
      </div>
      {taskId && <a className="task-return" href={destination}>{fromPaper ? '返回组卷' : returnTo && !returnTo.startsWith('/admin/r2/questions') ? '返回原页面' : '返回题库'} <WorkspaceIcon name="forward" /></a>}
      {!taskId && home && <div className="examiner-toolbar">
        {home.online && <button type="button" className="flow-primary" disabled={busy} onClick={() => createTask(undefined, true)}>
          <WorkspaceIcon name="agent" />在线命题</button>}
        <button type="button" className={home.online ? '' : 'flow-primary'} disabled={busy} onClick={() => createTask()}>
          <WorkspaceIcon name={home.online ? 'download' : 'add'} />{home.online ? '本地 Skill 命题' : '新建出题任务'}
        </button>
      </div>}
    </div>
    {section === 'home' && feedback}
    {task?.online && !source && <div className="examiner-toolbar">
      <a className="text-action" href={page + '/' + task.id + '/studio' + returnQuery}><WorkspaceIcon name="agent" />打开在线命题</a>
    </div>}
    {!(taskId ? task : home) && (error
      ? <div className="examiner-toolbar">
        <button type="button" onClick={() => { setError(''); setReload(value => value + 1); }}>重新读取</button>
        {revise && <a href={page + '/' + taskId + returnQuery}>仅打开本次任务</a>}
      </div>
      : <p role="status">正在读取…</p>)}
    {!taskId && home && <>
      <p className="desk-guide">新建任务后，将任务说明交给出题 Agent。上传生成的 ZIP 后，题目自动存入我的题库，通过校验即可组卷。</p>
      <div className="ink-tabs" role="group" aria-label="命题记录">
        <button aria-pressed={homeView === 'tasks'} onClick={() => onNavigate(page + returnQuery)}>出题任务 <small>{home.tasks.length}</small></button>
        <button aria-pressed={homeView === 'questions'} onClick={() => onNavigate(page + importsQuery)}>入库记录 <small>{home.questions.length}</small></button>
      </div>
      {homeView === 'tasks' ? <section className="author-records">
        {home.tasks.length ? <ul>{home.tasks.map(item => {
          const imported = byTask.get(item.id) ?? [];
          const title = item.titles?.[0] || imported[0]?.title;
          const success = item.imported ?? imported.length;
          const failed = item.failed ?? 0;
          const count = success + failed + (item.drafts ?? 0);
          return <li key={item.id}>
            <a href={page + '/' + item.id + (item.studio || item.drafts ? '/studio' : '') + returnQuery}>
              <span><strong>{title || '出题任务'}{count > 1 && ' 等 ' + count + ' 题'}</strong>
                <small>{count ? '已入库 ' + success + ' 题' : home.online ? '尚无题目' : '尚未上传'}
                  {!!item.drafts && <span> · 在线草稿 {item.drafts} 题</span>}
                  {failed > 0 && <span className="task-correction"> · 待修正 {failed} 题</span>}
                  {' · #' + item.id.slice(-8)}
                </small>
              </span><time>{date(item.created_at)}</time><WorkspaceIcon name="forward" />
            </a>
          </li>;
        })}</ul> : home.online ? <div className="empty-state">
          <strong>从一句命题想法开始</strong>
          <p>选择“在线命题”，填入仓库地址和版本，勾选允许读取的源码。</p>
          <p>Agent 会先读源码，和你商量考点。确认方案后，它会起草题目并验证。</p>
        </div> : <p className="empty-state">还没有出题任务。新建任务后可下载命题 Skill 并上传题包。</p>}
      </section> : <section className="author-records">
        {version && <div className="examiner-toolbar bank-locate">
          <span>当前版本的入库记录</span>
          <button type="button" className="text-action" onClick={() => onNavigate(page + importsQuery)}>查看全部记录</button>
        </div>}
        {imports.length ? <ul>{imports.map(item => <li key={`${item.task_id}/${item.item_key}`}>
          <a href={`${page}/${item.task_id}${importsQuery}${item.question_version_id ? '&' + new URLSearchParams({ locate: item.question_version_id, return_locate: version ?? '' }) : ''}`}>
            <span><strong>{item.title}</strong>
              <small>{[kinds[item.kind], item.repository, hintFor(item)].filter(Boolean).join(' · ')}
                {createdAt.has(item.task_id) && ' · 任务创建于 ' + createdAt.get(item.task_id)}
              </small>
            </span>
            <small className="import-state" data-status={item.selectable ? 'ready' : item.binding_status ?? 'pending'}>
              {importLabel(item)}
            </small>
            <WorkspaceIcon name="forward" />
          </a>
        </li>)}</ul> : <p className="empty-state">{version ? '没有找到这个版本的入库记录。' : '还没有通过导入检查的题目。'}</p>}
      </section>}
    </>}
    {taskId && task && <>
      {source && <div className="task-source">
        <div><strong>修订 · {source.title}</strong>
          <p>{revised ? '已入库，题目编号 ' : '用本次任务号打包，沿用题目编号 '}<code>{source.item_key}</code>。原试卷不变。</p>
        </div>
        <button type="button" disabled={busy} onClick={() => void run('instructions', () => download(
          `${source.task_id}/items/${source.item_key}/package`, `${source.item_key}-original.zip`,
        ))}><WorkspaceIcon name="download" />下载原题包</button>
      </div>}
      <section className="task-step">
        <div className="step-caption"><span aria-hidden="true">01</span><h2>交给 Agent 命题</h2></div>
        <div className="step-content"><p>首次使用请下载并解压命题 Skill，再把任务说明发给你的 Agent。</p>
        <div className="examiner-toolbar">
          <button type="button" className="flow-primary" disabled={busy} onClick={() => void run('instructions', copyInstructions)}><WorkspaceIcon name="copy" />复制任务说明</button>
          <button type="button" className="text-action" disabled={busy} onClick={() => void run('instructions', () => download('kit', 'vibeeval-question-authoring.zip'))}><WorkspaceIcon name="download" />下载命题 Skill</button>
        </div>
        {section === 'instructions' && feedback}
        <details className="instruction-preview"><summary>查看本次任务说明</summary><pre tabIndex={-1} ref={instructions}>{launch}</pre></details></div>
      </section>
      <section className="task-step">
        <div className="step-caption"><span aria-hidden="true">02</span><h2>上传题包</h2></div>
        <div className="step-content"><p>每题上传一个 ZIP。待修正的题沿用原编号。{(!source || revised) && '修订已入库的题，请从下方版本信息新建任务。'}</p>
        <form className="task-upload" onSubmit={event => {
          event.preventDefault();
          const file = uploadInput.current?.files?.[0];
          if (!file) return;
          void run('upload', () => upload(file));
        }}>
          <label className="file-pick"><WorkspaceIcon name="upload" /><strong>{fileName || '选择 ZIP 文件'}</strong>
            <input ref={uploadInput} type="file" aria-label="题目 ZIP" accept=".zip,application/zip" required disabled={busy}
              onChange={e => {
                setFileName(e.currentTarget.files?.[0]?.name ?? '');
                setError(''); setNotice('');
              }} /></label>
          <button type="submit" className="flow-primary upload-action" disabled={busy || !fileName}>{busy && section === 'upload' ? '上传中…' : '上传题目'}</button>
        </form>{section === 'upload' && feedback}</div>
      </section>
      <section className="task-step">
        <div className="step-caption"><span aria-hidden="true">03</span><h2>导入记录</h2></div>
        <div className="step-content">
        {task.items.length ? <ul className="import-records">{task.items.map(item => <li key={item.item_key} data-located={!!version && item.question_version_id === version}>
          <div className="import-heading">
            {item.selectable && item.question_version_id
              ? <a className="import-locate" href={locate(item.question_version_id)}
                aria-label={(fromPaper ? '在组卷中查看 ' : '在题库中查看 ') + [item.title, hintFor(item)].filter(Boolean).join(' · ')}>
                <strong>{item.title || item.item_key}</strong> · {fromPaper ? '返回选题' : '查看题目'}<WorkspaceIcon name="forward" />
              </a> : <strong>{item.title || item.item_key}</strong>}
            <span className="import-state" data-status={item.status === 'failed' ? 'failed' : item.selectable ? 'ready' : item.binding_status ?? 'pending'}>
              {item.status === 'imported' && '已入库 · '}{importLabel(item)}
            </span></div>
          <small>{[kinds[item.kind], item.repository, hintFor(item)].filter(Boolean).join(' · ')}</small>
          {item.status === 'failed' && <p>{item.message}</p>}
          {item.status === 'imported' && !item.selectable && <p>{bindingMessage(item.message)}</p>}
          {(item.source_version || item.question_version_id || item.item_key) && <details className="question-version"><summary>版本信息</summary>
            <div>题目编号 <code>{item.item_key}</code></div>
            {item.source_version && <div>源码版本 <code>{item.source_version}</code></div>}
            {item.question_version_id && <div>题目版本 <code>{item.question_version_id}</code></div>}
            {!item.selectable && bindingMessage(item.message) !== item.message && <div>{item.message}</div>}
            {item.status === 'imported' && <button type="button" className="text-action revision-action" disabled={busy}
              onClick={() => createTask(item)}>{section === 'revision' && recordKey === item.item_key && busy ? '正在创建…' : '新建修订任务'} <WorkspaceIcon name="forward" /></button>}
          </details>}
          {item.status === 'imported' && <div className="import-actions">
            {task.online && !item.selectable && <a className="text-action" href={page + '/' + task.id + '/studio?' +
              new URLSearchParams({ ...(returnTo && { return_to: returnTo }), from: item.item_key })}><WorkspaceIcon name="agent" />在线补齐考试材料</a>}
            {!item.selectable && <button type="button" disabled={busy} onClick={() => recheck(item)}>
              {busy && section === 'records' && recordKey === item.item_key ? '校验中…' : '重新校验资源'}
            </button>}
            <button type="button" className="text-action" disabled={busy} onClick={() => {
              setRecordKey('');
              void run('records', () => download(`${taskId}/items/${item.item_key}/package`, `${item.item_key}.zip`));
            }}><WorkspaceIcon name="download" />下载已入库题包</button>
          </div>}
          {(section === 'records' || section === 'revision') && recordKey === item.item_key && feedback}
        </li>)}</ul> : <p>上传题包后，在这里查看导入结果。</p>}
        {section === 'records' && !recordKey && feedback}
        </div>
      </section>
    </>}
  </section>;
}
