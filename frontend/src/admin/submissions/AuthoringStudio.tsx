import { useCallback, useEffect, useId, useRef, useState } from 'react';
import { ApiError } from '../../shared/api';
import { WorkspaceIcon } from '../../shared/components/WorkspaceIcon';
import { questionKinds } from './questionLabels';
import { bankUrl } from './paperDraft';
import { safeReturn } from './QuestionAuthoring';
import { download, labels, readStream, short, studioRequest, taskPath,
  type Action, type Change, type Detail, type Form, type Original, type Progress, type Run, type Source, type Task } from './studioModel';
import StudioConversation from './StudioConversation';
import StudioFees from './StudioFees';
import { ModelPicker } from './StudioModels';
import type { Choice } from './studioPricing';
import StudioEditor from './StudioEditor';
import StudioMaterials from './StudioMaterials';
import StudioSetup from './StudioSetup';
import { inputKey } from './studioInput';
import './studio.css';
import './studioPricing.css';

type Props = {
  account: string; taskId: string; search: string; onNavigate: (url: string, replace?: boolean) => void; onExpired: () => void;
};

export default function AuthoringStudio({ account, taskId, search, onNavigate, onExpired }: Props) {
  const path = taskPath(taskId);
  const params = new URLSearchParams(search);
  const returnTo = safeReturn(search);
  const requested = params.get('item');
  const from = params.get('from');
  const destination = returnTo || bankUrl('mine', null);
  const back = returnTo ? '?' + new URLSearchParams({ return_to: returnTo }) : '';
  const [task, setTask] = useState<Task>();
  const [item, setItem] = useState<Detail>();
  const [original, setOriginal] = useState<Original>();
  const [sources, setSources] = useState<Source[]>([]);
  const [events, setEvents] = useState<Progress[]>([]);
  const [error, setError] = useState('');
  const [rejoining, setRejoining] = useState(false);
  const [pending, setPending] = useState(false);
  const [sourcing, setSourcing] = useState(false);
  const [editing, setEditing] = useState(false);
  const [compactMaterials, setCompactMaterials] = useState('');
  const [verifyAll, setVerifyAll] = useState('');
  const [stale, setStale] = useState(false);
  const sequence = useRef(0);
  const usageFetch = useRef(0);
  const [meterStale, setMeterStale] = useState(false);
  const keys = useRef(new Map<string, string>());
  const locked = useRef(false);

  const report = useCallback((e: unknown) => {
    if (e instanceof ApiError && e.status === 401) onExpired();
    else setError(e instanceof Error ? e.message : '暂时无法读取命题进度。');
  }, [onExpired]);

  const refresh = useCallback(async (selected?: string) => {
    const id = ++sequence.current;
    try {
      const state = await studioRequest<Task>(taskId, '/studio');
      if (from && requested && requested !== 'new') throw new Error('请从原题进入补齐材料，或仅选择一个在线题号。');
      if (id !== sequence.current) return;
      const key = selected || requested || (from ? 'new' : state.items[0]?.item_key);
      if (key && key !== 'new' && !state.items.some(i => i.item_key === key)) throw new Error('未找到该题，请从本任务重新选择。');
      const [detail, previous] = await Promise.all([
        key && key !== 'new' ? studioRequest<Detail>(taskId, '/drafts/' + encodeURIComponent(key)) : undefined,
        from ? studioRequest<{ items: Original[] }>(taskId, '') : undefined,
      ]);
      if (id !== sequence.current) return;
      const source = previous?.items.find(x => x.item_key === from);
      if (from && !source) throw new Error('原题不存在或当前账号无权查看。');
      usageFetch.current++;
      setOriginal(source); setItem(detail); setTask(state); setStale(false); setMeterStale(false);
    } catch (e) {
      if (id === sequence.current) report(e);
    }
  }, [taskId, requested, from, report]);

  useEffect(() => {
    const gate = sequence;
    let live = true;
    queueMicrotask(() => {
      if (!live) return;
      void refresh();
      void studioRequest<{ sources: Source[] }>(taskId, '/sources').then(r => {
        if (live) setSources(r.sources);
      }).catch(e => { if (live) report(e); });
    });
    return () => { live = false; gate.current++; };
  }, [refresh, report, taskId]);

  const active = task?.active;
  const taskSequence = task?.sequence ?? 0;
  const hasFees = !!task?.fees;
  const settling = !!task?.fees?.settling;
  const updateFees = useCallback(() => {
    if (!hasFees) return;
    const id = ++usageFetch.current;
    void studioRequest<Pick<Task, 'fees' | 'models' | 'sequence'>>(taskId, '/usage').then(value => {
      if (id !== usageFetch.current) return;
      setMeterStale(false);
      // The stream owns the task cursor. Updating it here could skip a terminal event.
      setTask(prev => prev && value.sequence >= prev.sequence
        ? { ...prev, fees: value.fees, models: value.models } : prev);
    }).catch(e => {
      if (id !== usageFetch.current) return;
      if (e instanceof ApiError && e.status === 401) onExpired();
      else setMeterStale(true);
    });
  }, [hasFees, taskId, onExpired]);
  useEffect(() => {
    if (!hasFees) return;
    const gate = usageFetch;
    const tick = () => { if (!document.hidden) updateFees(); };
    const timer = window.setInterval(tick, settling && !active ? 3500 : active || meterStale ? 12000 : 60000);
    window.addEventListener('focus', tick);
    return () => { gate.current++; window.removeEventListener('focus', tick); window.clearInterval(timer); };
  }, [active, hasFees, settling, meterStale, updateFees]);
  useEffect(() => {
    if (!active) return;
    const control = new AbortController();
    let cursor = taskSequence;
    let timer: number | undefined;
    let terminal = false;
    const reload = () => {
      if (control.signal.aborted || terminal) return;
      terminal = true;
      setRejoining(false);
      void refresh();
    };
    async function watch() {
      while (!terminal && !control.signal.aborted) {
        try {
          await readStream(taskId, cursor, control.signal, value => {
            if (control.signal.aborted || terminal || value.sequence <= cursor) return;
            cursor = value.sequence; setRejoining(false);
            setEvents(old => [...old.slice(-19), value]);
            if (value.kind === 'request' || value.kind === 'usage') {
              window.clearTimeout(timer);
              timer = window.setTimeout(updateFees, 180);
            }
            if (value.job_id === active?.id && ['failed', 'done', 'paused', 'cancelled'].includes(value.kind)) reload();
          });
          if (!terminal && !control.signal.aborted) reload();
        } catch (e) {
          if (control.signal.aborted) return;
          if (e instanceof ApiError && e.status === 401) { onExpired(); return; }
          setRejoining(true);
          await new Promise(resolve => window.setTimeout(resolve, 2200));
          reload();
        }
      }
    }
    void watch();
    return () => { control.abort(); window.clearTimeout(timer); };
  }, [taskId, active, taskSequence, refresh, onExpired, updateFees]);

  useEffect(() => {
    const focus = () => {
      if (!editing && !sourcing && !locked.current && item && !active) void refresh();
    };
    window.addEventListener('focus', focus);
    return () => window.removeEventListener('focus', focus);
  }, [item, active, editing, sourcing, refresh]);

  function select(key: string, replace = false) {
    const next = new URLSearchParams(back);
    next.set('item', key);
    setError(''); setItem(undefined); setOriginal(undefined); setSourcing(false); setEditing(false);
    onNavigate(path + '/studio?' + next, replace);
    if (key === requested) void refresh();
  }

  async function operate(fn: () => Promise<void>) {
    if (locked.current) return false;
    locked.current = true; setPending(true); setError('');
    try { await fn(); return true; }
    catch (e) {
      if (e instanceof ApiError && e.status === 409) setStale(true);
      report(e); return false;
    } finally { locked.current = false; setPending(false); }
  }
  async function mutate<T>(endpoint: string, body: object, method: 'POST' | 'PATCH' = 'POST') {
    const request = method + endpoint + JSON.stringify(body);
    const key = keys.current.get(request) ?? crypto.randomUUID();
    keys.current.set(request, key);
    const result = await studioRequest<T>(taskId, endpoint, { ...body, request_key: key }, method);
    keys.current.delete(request);
    return result;
  }
  async function queue(row: Detail, action: Action) {
    const route = '/drafts/' + row.item_key;
    const endpoint = action.resume_id ? '/runs' : action.action === 'draft' ? '/decisions/' + action.decision_id + '/answer' :
      action.action === 'plan' || action.action === 'discuss' ? '/runs' : '/' + action.action;
    const result = await mutate<Run>(route + endpoint, { ...action, revision: row.revision, model_version: row.choice?.version });
    setTask(prev => prev ? { ...prev, active: result } : prev);
    setEvents([]);
  }
  async function submit(form: Form, start: boolean) {
    return operate(async () => {
      const row = sourcing && item
        ? await mutate<Detail>('/drafts/' + item.item_key, { ...form, revision: item.revision }, 'PATCH')
        : await mutate<Detail>('/drafts', form);
      try { if (start) await queue(row, { action: 'plan' }); }
      finally {
        if (sourcing) { setSourcing(false); await refresh(row.item_key); }
        else select(row.item_key, true);
      }
    });
  }
  const applyModel = (choice: Choice) => operate(async () => {
    if (!item?.choice) return;
    const saved = await studioRequest<Detail>(taskId, '/drafts/' + item.item_key + '/model',
      { choice, revision: item.revision, model_version: item.choice.version });
    setItem(saved);
    setStale(false);
  });
  const perform = (action: Action) => operate(async () => {
    if (!item) return;
    await queue(item, action);
    await refresh();
  });
  const save = (change: Change) => operate(async () => {
    if (!item) return;
    const saved = await mutate<Detail>('/drafts/' + item.item_key, { ...change, revision: item.revision }, 'PATCH');
    if (saved.discussions && (change.document || change.variants || change.restore) &&
        saved.content.document && saved.content.preliminary?.verdict === '通过') {
      try { await queue(saved, { action: 'validate' }); }
      catch (e) { report(e); }
    }
    await refresh();
  });
  const cancel = (job: Run) => {
    if (job.action === 'release' && !window.confirm('暂停试考入库？已返回的用量仍计入参考费用，当前不收费。')) return;
    void operate(async () => {
      await studioRequest(taskId, '/drafts/' + job.item_key + '/runs/' + job.id + '/cancel', {});
      await refresh();
    });
  };

  const setup = sourcing || !!from || requested === 'new' || (!task?.items.length && !requested);
  const disabled = task?.read_only || pending || !!active || !item || ['published', 'local'].includes(item.stage);
  const usage = task?.usage;
  const usageId = useId();
  const showList = !!task?.items.length || !!usage?.requests;
  const modern = !setup && item?.discussions !== undefined;
  const currentView = [taskId, item?.item_key, item?.revision, item?.digest].join('/');
  const showingMaterials = compactMaterials === currentView;
  const allChecks = verifyAll === currentView;
  return <div className="studio" data-workbench={modern}>
    <header className="studio-heading studio-row">
      <div><a href={'/admin/r2/authoring' + back} className="studio-crumb">← 命题任务</a>
        <h1>在线命题 <small>#{taskId.slice(-8)}</small></h1></div>
      <div className="studio-actions">
        <a href={path + back}>本地 Skill 与上传</a>
        <a href={destination}>{returnTo ? '返回原页面' : '我的题库'} <WorkspaceIcon name="forward" /></a>
      </div>
    </header>
    {!editing && error && <div className="studio-problem studio-row" role="alert">
      <span>{error}{stale && ' 重新读取后可在修订记录中对比。'}</span>
      <button onClick={() => { setError(''); void refresh(); }}>重新读取</button>
    </div>}
    {!task && !error && <p role="status">正在读取命题任务…</p>}
    {task && <div className="studio-layout">
      {showList && <aside className="studio-side studio-panel">
        <header className="studio-row">{modern ? <select aria-label="切换本次任务的题目" disabled={pending || task.items.length === 1}
          value={item?.item_key} onChange={e => select(e.target.value)}>
          {task.items.map(row => <option key={row.item_key} value={row.item_key}>
            {row.item_key.toUpperCase()} · {row.title}</option>)}
        </select> : <h2>本次任务 <small>{task.items.length}</small></h2>}
          <button className="studio-text" aria-label="添加题目" disabled={pending || !!active || setup || task.read_only} onClick={() => select('new')}><WorkspaceIcon name="add" />添加</button>
        </header>
        {!modern && <div className="studio-list">
          {task.items.map(row => <button key={row.item_key} aria-current={item?.item_key === row.item_key && !setup ? 'step' : undefined}
            disabled={pending} onClick={() => select(row.item_key)}>
            <span className="studio-row"><b>{row.item_key.toUpperCase()}</b>
              <small data-stage={row.status}>{labels[row.status] ?? row.status}</small></span>
            <strong>{row.title}</strong><small>{questionKinds[row.kind] ?? '待推荐'}</small>
          </button>)}
          {setup && <div className="studio-add-placeholder"><WorkspaceIcon name="edit" />{sourcing ? '重新确认范围' : original ? '补齐题目' : '待添加题目'}</div>}
        </div>}
        {!setup && item?.choice && task.models && <ModelPicker key={item.item_key + '-' + item.choice.version}
          current={item.choice} models={task.models} scoped={!!item.content.scope}
          disabled={!!task.read_only || pending || !!active || item.stage === 'local'} running={!!active} apply={applyModel}
          archived={item.stage === 'published'} refresh={updateFees} />}
        {task.fees ? <StudioFees key={item?.item_key} fees={task.fees} currency={task.models?.currency}
          item={setup ? undefined : item?.item_key} items={task.items} refresh={updateFees} stale={meterStale} />
        : usage && <div className="studio-meter">
          <button type="button" className="studio-text" popoverTarget={usageId}>任务用量 · {usage.requests} 次</button>
          <div className="studio-usage-detail" popover="auto" id={usageId} role="region" aria-label="命题用量明细">
            <div className="studio-row">
              <strong>命题用量 · {usage.requests} 次请求</strong>
              <button type="button" className="studio-text" popoverTarget={usageId} popoverTargetAction="hide"
                aria-label="关闭用量明细"><WorkspaceIcon name="close" /></button>
            </div>
            <p>共输入 {usage.input.toLocaleString()} · 输出 {usage.output.toLocaleString()} Token</p>
            <small>其中缓存命中 {usage.cached.toLocaleString()}</small>
            {task.model_usage?.map(row => <div className="studio-model-usage" key={row.name}>
              <strong>{row.name} · {row.requests} 次</strong>
              <span>输入 {row.input.toLocaleString()} · 输出 {row.output.toLocaleString()}</span>
              {!!row.uncertain && <span>{row.uncertain} 次用量待核对</span>}
            </div>)}
            {!task.model_usage?.length && !!usage.uncertain && <p>{usage.uncertain} 次用量待核对</p>}
            <small>仅统计在线命题的模型请求。试考和考试评分另计。</small>
          </div>
        </div>}
      </aside>}
      <div className="studio-main">
        {task.read_only && <div className="studio-note">在线命题已暂停。你可以查看或导出已保存的材料，也可以转到本地继续命题。</div>}
        {rejoining && <div className="studio-note" role="status">进度连接暂时中断，正在核对服务器记录…</div>}
        {active && active.item_key !== item?.item_key && <div className="studio-note studio-row">
          <span>{active.item_key.toUpperCase()} 正在运行，同一任务一次处理一道题。</span>
          <button onClick={() => select(active.item_key)}>查看进度</button></div>}
        {setup && task.read_only ? <a href={path + back}>前往本地命题与上传</a> : setup ? <StudioSetup key={(sourcing ? 'scope' : 'add') + (original?.item_key ?? '')}
          inputId={inputKey(account, taskId, 'goal', sourcing ? currentView : original?.item_key)}
          task={taskId} models={task.models} detail={sourcing ? item : undefined} original={original}
          sources={sources} registered={s => setSources(old => [s, ...old.filter(x => x.id !== s.id)])}
          pending={pending || !!active} expire={onExpired} submit={submit}
          cancel={task.items.length ? () => select(item?.item_key ?? task.items[0].item_key) : undefined} />
        : item ? <>
          <div className="studio-item-title studio-row">
            <div>{!modern && <h2>{item.title}</h2>}
              <small>{modern && '第 ' + item.revision + ' 版 · '}{questionKinds[item.kind] ?? '待推荐题型'}{item.content.scope &&
                ' · ' + item.content.scope.repository + ' @ ' + short(item.content.scope.version)}</small></div>
            <span className="studio-state" data-stage={item.status}>{active?.item_key === item.item_key && active.action === 'discuss' ? '正在回复' :
              active?.item_key === item.item_key && active.action === 'plan' ? '分析中' : labels[item.status] ?? item.status}</span>
          </div>
          <div className="studio-workspace" key={item.item_key + ':' + item.revision}
            data-pane={modern ? showingMaterials ? 'materials' : 'talk' : undefined}>
            {modern && <div className="studio-pane-choice" role="group" aria-label="切换工作区">
              <button aria-pressed={!showingMaterials} onClick={() => setCompactMaterials('')}>
                <WorkspaceIcon name="agent" />命题对话
              </button>
              <button aria-pressed={showingMaterials} onClick={() => setCompactMaterials(currentView)}>
                <WorkspaceIcon name="book" />{item.content.document ? '题目材料' : '方案与源码'}
              </button>
            </div>}
            <StudioConversation key={'talk:' + (item.proof?.hash ?? item.digest)} item={item} readOnly={!!task.read_only} active={task.active} pending={pending} events={events} save={save} run={perform}
              inputId={inputKey(account, currentView, item.proof?.hash)}
              allChecks={allChecks} setAllChecks={value => setVerifyAll(value ? currentView : '')}
              cancel={cancel} local={path + back} returnTo={returnTo} revise={() => setSourcing(true)}
              download={() => void operate(() => download(taskId, item.item_key))} />
            <StudioMaterials item={item} key={'materials:' + (item.proof?.hash ?? item.digest)} disabled={disabled} save={save} allChecks={allChecks}
              expire={onExpired} edit={() => { setError(''); setEditing(true); }} />
          </div>
          {editing && <StudioEditor detail={item} pending={pending} save={save} error={error}
            close={() => { setEditing(false); if (stale) void refresh(); }} />}
        </> : !error && <p role="status">正在打开题目…</p>}
      </div>
    </div>}
  </div>;
}
