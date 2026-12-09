import { useEffect, useRef, useState } from 'react';
import { api, ApiError } from '../../shared/api';
import './examiner-rooms.css';

const base = '/api/v1/admin/r2';
const authoring = 'authoring';
const page = '/admin/r2/authoring';
const kinds: Record<string, string> = {
  repository_understanding: '仓库理解',
  code_review: '代码审阅',
  feature_extension: '业务拓展',
  bug_fix: '历史 Bug 修复',
};

type Task = { id: string; created_at: number };
type Item = {
  task_id: string; item_key: string; title: string; kind: string; repository: string;
  source_version: string; status: 'imported' | 'failed'; message: string; selectable: boolean; question_version_id: string | null;
};
type Home = { tasks: Task[]; questions: Item[] };
type Detail = Task & { items: Item[] };
const date = (seconds: number) => new Date(seconds * 1000).toLocaleString('zh-CN');

async function transfer(path: string, file?: File) {
  try {
    return await fetch(`${base}/${authoring}/${path}`, {
      method: file ? 'POST' : 'GET',
      credentials: 'same-origin',
      headers: { 'X-VibeEval-Request': '1', ...(file && { 'Content-Type': 'application/zip' }) },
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

function safeReturn(search: string) {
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
  const [reload, setReload] = useState(0);
  const requestKey = useRef('');
  const uploadInput = useRef<HTMLInputElement>(null);
  const instructions = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    let live = true;
    const path = taskId ? `${authoring}/${taskId}` : authoring;
    void api<Home | Detail>(path, undefined, base).then(value => {
      if (!live) return;
      if ('items' in value) setTask(value);
      else setHome(value);
    }).catch((value: unknown) => {
      if (!live) return;
      if (value instanceof ApiError && value.status === 401) onExpired();
      else setError(value instanceof Error ? value.message : '暂时无法读取出题任务。');
    });
    return () => { live = false; };
  }, [taskId, onExpired, reload]);

  async function run(action: () => Promise<void>) {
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

  const returnTo = safeReturn(search);
  const returnQuery = returnTo ? `?${new URLSearchParams({ return_to: returnTo })}` : '';
  const recordedItems = task?.items.map(item =>
    `- ${item.item_key} · ${item.status === 'imported' ? '已入库，新增题目请换编号' : '待修正，原因见任务页'}`
  ).join('\n');
  const launch = taskId
    ? `请读取命题 Skill 中的 SKILL.md，帮我规划本次出题。\n任务编号：${taskId}\n上传页面：${window.location.origin}${page}/${taskId}${returnQuery}\n我会告诉你想用的仓库、版本和考查内容。每道题使用独立题目编号，完成后单独成包。修正上传失败的题时沿用原编号。${recordedItems ? `\n\n以下是平台状态记录：\n${recordedItems}` : ''}`
    : '';

  const fromPaper = returnTo && new URL(returnTo, window.location.origin).pathname === '/admin/r2/rooms';
  return <section className={taskId ? 'examiner-rooms authoring-page' : 'examiner-rooms authoring-page authoring-home'}>
    <div className="examiner-heading">
      <div><h1>{taskId ? '出题任务' : '命题工作台'}</h1>
        <p>{taskId ? '在自己的 Agent 中完成命题，再回到这里逐题上传。' : '创建出题任务，或继续处理此前上传的题目。'}</p>
      </div>
      <a className="room-review-entry" href={taskId ? page + returnQuery : returnTo || '/admin/r2/questions?scope=mine'}>{taskId ? '返回出题任务列表' : fromPaper ? '返回组卷' : '返回我的题库'}</a>
    </div>
    {error && <p role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {!(taskId ? task : home) && (error
      ? <button type="button" onClick={() => { setError(''); setReload(value => value + 1); }}>重新读取</button>
      : <p role="status">正在读取…</p>)}
    {!taskId && home && <>
      <p><button type="button" className="flow-primary" disabled={busy} onClick={() => void run(async () => {
        requestKey.current ||= crypto.randomUUID();
        const value = await api<Task>(authoring, { request_key: requestKey.current }, base);
        requestKey.current = '';
        onNavigate(`${page}/${value.id}${returnQuery}`);
      })}>新建出题任务</button></p>
      <section className="examiner-card">
        <h2>出题任务</h2>
        {home.tasks.length ? <ul>{home.tasks.map(item => <li key={item.id}>
          <a href={`${page}/${item.id}${returnQuery}`}>继续任务 · {date(item.created_at)}</a> <small>{item.id.slice(-8)}</small>
        </li>)}</ul> : <p>还没有出题任务。</p>}
      </section>
      <section className="examiner-card">
        <h2>已入库的题目</h2>
        {home.questions.length ? <ul>{home.questions.map(item => <li key={`${item.task_id}/${item.item_key}`}>
          <a href={`${page}/${item.task_id}${returnQuery}`}>{item.title}</a> · {kinds[item.kind]} · {item.selectable ? '可组卷' : '待接入组卷'}
        </li>)}</ul> : <p>还没有通过导入检查的题目。</p>}
      </section>
    </>}
    {taskId && task && <>
      <section className="examiner-card">
        <h2>1. 把任务交给你的 Agent</h2>
        <p>首次使用时下载并解压 Skill。已有 Skill 时，复制本次任务说明即可。</p>
        <div className="examiner-toolbar">
          <button type="button" disabled={busy} onClick={() => void run(() => download('kit', 'vibeeval-question-authoring.zip'))}>下载命题 Skill</button>
          <button type="button" disabled={busy} onClick={() => void run(async () => {
            if (!navigator.clipboard) {
              instructions.current?.focus();
              instructions.current?.select();
              setNotice('已选中任务说明，可以手动复制。');
              return;
            }
            await navigator.clipboard.writeText(launch);
            setNotice('已复制任务说明。');
          })}>复制任务说明</button>
        </div>
        <p><textarea readOnly rows={5} cols={56} aria-label="本次任务说明" ref={instructions} value={launch} style={{ maxWidth: '100%' }} /></p>
      </section>
      <section className="examiner-card">
        <h2>2. 逐题上传</h2>
        <p>每次上传一个 ZIP。修正后保留同一题目编号就能更新这条失败记录。</p>
        <form className="examiner-toolbar" onSubmit={event => {
          event.preventDefault();
          const file = uploadInput.current?.files?.[0];
          if (!file) return;
          void run(async () => {
            const response = await transfer(`${taskId}/items`, file);
            if (!response.ok && response.status !== 422) await readFailure(response);
            const result = await response.json() as Item & { detail?: string };
            if (!result.item_key) throw new ApiError(response.status, result.detail ?? '无法识别这个题目包。');
            setTask(previous => {
              if (!previous) return previous;
              const exists = previous.items.some(item => item.item_key === result.item_key);
              const items = exists ? previous.items.map(item => item.item_key === result.item_key ? result : item) : [...previous.items, result];
              return { ...previous, items };
            });
            if (result.status === 'failed') setError(result.message);
            else {
              setNotice(`「${result.title}」已入库。`);
              if (uploadInput.current) uploadInput.current.value = '';
            }
          });
        }}>
          <label>题目 ZIP <input ref={uploadInput} type="file" accept=".zip,application/zip" required disabled={busy} /></label>
          <button type="submit" className="flow-primary" disabled={busy}>{busy ? '处理中…' : '上传题目'}</button>
        </form>
      </section>
      <section className="examiner-card">
        <div className="examiner-heading"><h2>3. 查看导入结果</h2>
          {returnTo && task.items.some(item => item.status === 'imported') && <a href={returnTo}>{new URL(returnTo, window.location.origin).pathname === '/admin/r2/questions' ? '返回题库' : '返回组卷'}</a>}
        </div>
        {task.items.length ? <ul>{task.items.map(item => <li key={item.item_key}>
          <div><strong>{item.title}</strong>{item.kind && ` · ${kinds[item.kind]}`} · <code>{item.item_key}</code></div>
          {item.repository && <small>{item.repository} · <code title={item.source_version}>{item.source_version.slice(0, 12)}</code></small>}
          <div>{item.status === 'imported' ? (item.selectable ? '已入库 · 可组卷' : '已入库 · 待接入组卷') : `待修正 — ${item.message}`}</div>
          {item.status === 'imported' && !item.selectable && <p>{item.message}</p>}
          {item.question_version_id && <small>题目版本 <code>{item.question_version_id}</code></small>}
          {item.status === 'imported' && <button type="button" disabled={busy} onClick={() => void run(() => download(
            `${taskId}/items/${item.item_key}/package`, `${item.item_key}.zip`,
          ))}>下载已入库题包</button>}
        </li>)}</ul> : <p>还没有可识别的上传记录。完成任意一道题后就可以回来上传。</p>}
      </section>
    </>}
  </section>;
}
