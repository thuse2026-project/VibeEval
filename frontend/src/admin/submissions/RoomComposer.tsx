import { useEffect, useState, type FormEvent } from 'react';
import { ApiError } from '../../shared/api';
import { WorkspaceIcon } from '../../shared/components/WorkspaceIcon';
import PaperPicker, { canCreatePaper } from './PaperPicker';
import { authoringUrl, bankUrl, composeUrl, roomsPath, saveDraft, type PaperDraft, type Scope } from './paperDraft';
import { request, type Creation, type Listing, type RoomMeta, type RoomProps } from './roomModel';

type Props = RoomProps & {
  id: string; scope: Scope; draft: PaperDraft; initialMeta: RoomMeta | null; onClose: (result?: Creation) => void;
};

export default function RoomComposer({ account, id, draft, scope, initialMeta, onClose, onExpired, onNavigate }: Props) {
  const [form, setForm] = useState<PaperDraft>({ ...draft, fixed: draft.fixed ?? false, scope });
  const [meta, setMeta] = useState(initialMeta);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [storageError, setStorageError] = useState('');
  const [retry, setRetry] = useState(0);
  const { fixed, name, expiry, selection, pendingCreation } = form;
  const template = meta?.current_template;
  const outdated = fixed && template && form.templateVersion && form.templateVersion !== template.version;
  const available = !outdated && (fixed ? template?.can_create : meta?.can_create_paper);
  const author = authoringUrl(pendingCreation ? bankUrl('mine', null) : composeUrl(id, 'mine'));
  const ready = (!!available || !!pendingCreation) && (fixed || canCreatePaper(selection));

  useEffect(() => {
    if (initialMeta) return;
    let active = true;
    void request<Listing>('rooms?limit=1').then(r => { if (active) setMeta(r.meta); })
      .catch(e => {
        if (!active) return;
        if (e instanceof ApiError && e.status === 401) onExpired();
        else setError((e as Error).message);
      });
    return () => { active = false; };
  }, [initialMeta, onExpired, retry]);

  function change(values: Partial<PaperDraft>) {
    const next = { ...form, ...values, pendingCreation: false, requestKey: crypto.randomUUID() };
    setForm(next);
    setError('');
    persist(next);
  }

  function persist(next: PaperDraft) {
    try {
      saveDraft(account, id, next);
      setStorageError('');
      return true;
    } catch (e) {
      setStorageError((e as Error).message);
      return false;
    }
  }

  function changeScope(value: Scope) {
    // A different catalogue does not change the idempotent creation request.
    const next = { ...form, scope: value };
    if (!persist(next)) return;
    setForm(next);
    onNavigate(composeUrl(id, value), true);
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!ready || busy) return;
    if (!name.trim()) { setError('请填写考生姓名。'); return; }
    const deadline = new Date(expiry).getTime();
    if (!Number.isFinite(deadline) || (!pendingCreation && (deadline <= Date.now() || deadline > Date.now() + 365 * 86400000))) {
      setError('入场截止须在未来一年内，请核对日期和时间。');
      return;
    }
    // A reload can happen after the server commits but before the response arrives.
    // Preserve the original version and key so the server can return that room even after expiry.
    const attempt = { ...form, pendingCreation: true, templateVersion: form.templateVersion ?? template?.version };
    if (!persist(attempt)) return;
    setForm(attempt);
    setBusy(true);
    setError('');
    try {
      const created = await request<Creation>('rooms', {
        candidate_name: name.trim(), admission_expires_at: Math.floor(deadline / 1000),
        ...(fixed ? { template_version: attempt.templateVersion } : { paper: {
          items: selection.items.map(q => ({ question_version_id: q.question_version_id })),
          same_repository_only: selection.sameRepository,
        } }),
        request_key: form.requestKey,
      });
      onClose(created);
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) onExpired();
      else {
        if (e instanceof ApiError && e.status > 0 && e.status < 500) {
          const rejected = { ...attempt, pendingCreation: false };
          setForm(rejected);
          persist(rejected);
        }
        setError(e instanceof ApiError ? e.message : '未能读取建房结果。');
      }
    } finally { setBusy(false); }
  }

  const admission = <>
    <section className="admission-settings" id="admission">
      <h2>入场设置</h2>
      <p className="flow-note">房间归属当前考官 {account}。</p>
      <div className="admission-fields">
        <label>考生姓名<input required maxLength={80} autoComplete="off" placeholder="填写姓名" value={name}
          onChange={e => change({ name: e.target.value })} /></label>
        <label>入场截止（本地时间）<input required type="datetime-local" value={expiry}
          onChange={e => change({ expiry: e.target.value })} /></label>
      </div>
      <p className="flow-note">请在截止前入场并开始考试。已开始的考试按各阶段时限自动收卷。</p>
    </section>
    {!meta && !error && <p role="status">正在核对建房设置…</p>}
    {meta && !available && !pendingCreation && (outdated
      ? <div className="room-error"><p role="alert">固定卷已更新，请核对试卷后继续。</p>
        <button type="button" onClick={() => change({ templateVersion: template.version })}>使用当前版本</button></div>
      : <p role="alert">{fixed ? '当前固定卷不可用，请核对试卷设置。' : '当前暂不能使用自选卷，请核对题库和凭证配置。'}</p>)}
    {error && <div className="room-error"><p role="alert">{error}</p>
      {!meta && <button type="button" onClick={() => { setError(''); setRetry(n => n + 1); }}>重新读取建房设置</button>}
    </div>}
    {pendingCreation && !busy && <p role="status" className="creation-status">
      上次建房结果尚未确认。用原设置重试，可取回已创建的房间。修改试卷或入场设置后，会按新请求建房。
    </p>}
    <div className="flow-actions">
      <button className="flow-primary" type="submit" disabled={busy || !ready}>{busy ? '正在创建…' : pendingCreation ? '按原设置重试' : '生成凭证'}</button>
      <button type="button" className="text-action" onClick={() => onClose()}>取消</button>
      {busy ? null : !fixed && selection.sameRepository === null && selection.items.length > 0
        ? <span className="flow-note">请先选择仓库范围</span> : null}
    </div>
  </>;

  return <section className={'examiner-rooms room-compose' + (fixed ? ' fixed-paper' : '')}>
    <a href={roomsPath} className="back-trail" onClick={e => {
      e.preventDefault();
      if (!busy && persist(form)) onNavigate(roomsPath);
    }}>← 考试房间</a>
    <header className="examiner-heading">
      <div className="compose-title"><h1>创建房间</h1>
        {!storageError && (name || expiry || selection.items.length > 0) && <span className="flow-note"><WorkspaceIcon name="check" />草稿已保存到本页</span>}
      </div>
      <div className="compose-options">
        {meta && (fixed ? meta.can_create_paper : template?.can_create) && <label>试卷
          <select disabled={busy} value={fixed ? 'fixed' : 'custom'}
            onChange={e => change({ fixed: e.target.value === 'fixed', templateVersion: template?.version })}>
            <option value="fixed">原固定卷</option><option value="custom">自选题目</option>
          </select>
        </label>}
        {!fixed && <>
          <button type="button" disabled={busy} onClick={() => { if (persist(form)) onNavigate(bankUrl(scope, id)); }}><WorkspaceIcon name="book" />从题库选题</button>
          <button type="button" disabled={!author || busy} onClick={() => { if (author && persist(form)) window.location.assign(author); }}>
            <WorkspaceIcon name="edit" />{author ? '出题' : '出题（待接入）'}
          </button>
        </>}
      </div>
    </header>
    {storageError && <p role="alert">{storageError}</p>}
    <form aria-label="创建考试房间" className="examiner-create-form" onSubmit={submit}>
      <fieldset className="paper-fieldset" disabled={busy}>
        {fixed ? <div className="fixed-fields">
          <section className="fixed-title"><h2>考试试卷</h2><span>{template?.title ?? '固定卷'}</span>
            {template?.stage_count && <small>共 {template.stage_count} 题</small>}
          </section>
          {admission}
        </div> :
          <PaperPicker scope={scope} account={account} draftId={id} onScope={changeScope} value={selection} onExpired={onExpired}
            onChange={v => change({ selection: v })}>{admission}</PaperPicker>}
      </fieldset>
    </form>
  </section>;
}
