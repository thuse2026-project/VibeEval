import { useEffect, useRef, useState } from 'react';
import { ModelOptions } from './StudioModels';
import { initialChoice, selectedModel, type Models } from './studioPricing';
import { useStudioInput } from './studioInput';
import { ApiError } from '../../shared/api';
import { WorkspaceIcon } from '../../shared/components/WorkspaceIcon';
import { questionKinds } from './questionLabels';
import { isCode, short, studioRequest, type Detail, type Form, type Inventory, type Original, type Source } from './studioModel';

const kinds = [
  ['auto', '由 Agent 推荐', '先探索源码，再确认题型'],
  ['repository_understanding', questionKinds.repository_understanding, '探索 20 分钟 · 独立五问 15 分钟'],
  ['code_review', questionKinds.code_review, '阅读 20 分钟 · 审阅报告 10 分钟'],
  ['feature_extension', questionKinds.feature_extension, '编程 50 分钟 · 冻结问答 10 分钟'],
  ['bug_fix', questionKinds.bug_fix, '修复 40 分钟 · 冻结问答 10 分钟'],
];
const hints: Record<string, string> = {
  auto: '希望考生展示哪种能力？可以先说一个模块或使用场景。',
  repository_understanding: '例如，想考查新人能否读懂请求是怎样被处理的。还没想好具体问题也可以。',
  code_review: '希望考生重点检查哪类问题？可以让 Agent 先读源码，找出值得审阅的行为。',
  feature_extension: '用一句话说清谁需要什么功能。具体接口、边界情况和用例可以稍后讨论。',
  bug_fix: '描述一个已知现象或提供复现线索。修复版本可另选，仅供平台核验。',
};
const tabs = { github: 'GitHub', upload: '上传源码 ZIP', saved: '已有快照' };
type Mode = keyof typeof tabs;

type Assessment = { level: 'supported' | 'needs_input' | 'draft'; notes: string[]; suggested_files?: string[] };
const conclusions = { supported: '文件检查完成', needs_input: '还需核对运行条件', draft: '当前仅可分析与保存方案' };

function Preflight({ task, source, selection, expire, add, busy }: {
  task: string; source: string; selection: string; expire: () => void; add: (files: string[]) => void; busy: boolean;
}) {
  const [result, setResult] = useState<Assessment>();
  const [error, setError] = useState('');
  useEffect(() => {
    let live = true;
    const timer = window.setTimeout(() => {
      void studioRequest<Assessment>(task, '/sources/' + source + '/preflight', JSON.parse(selection))
        .then(v => { if (live) setResult(v); })
        .catch(e => {
          if (!live) return;
          if (e instanceof ApiError && e.status === 401) expire();
          else setError(e.message);
        });
    }, 280);
    return () => { live = false; window.clearTimeout(timer); };
  }, [task, source, selection, expire]);

  const suggestions = result?.suggested_files ?? [];
  return <div role="status" className={error || (result && result.level !== 'supported') ? 'studio-problem' : 'studio-info'}>
    <strong>环境预检 · {error ? '暂时无法判断' : result ? conclusions[result.level] : '正在检查所选文件…'}</strong>
    {error && <p>{error}</p>}
    {!!suggestions.length && <div className="studio-imports">
      <p>所选源码还引用了以下文件。若要实测这些功能，建议先补选并核对授权。</p>
      {suggestions.map(path => <button type="button" className="studio-text" disabled={busy}
        key={path} onClick={() => add([path])}>＋ 补选 <code>{path}</code></button>)}
      {suggestions.length > 1 && <button type="button" className="studio-accent" disabled={busy}
        onClick={() => add(suggestions)}>补选以上 {suggestions.length} 个文件</button>}
    </div>}
    {result?.notes.map(note => <p key={note}>{note}</p>)}
    <small>此处只检查文件。授权后，平台会在隔离环境核对 Python 运行条件。</small>
  </div>;
}

function SourceInfo({ source }: { source: Inventory }) {
  const skipped = Object.entries(source.excluded);
  const labels: Record<string, string> = { restricted: '受限', binary: '非文本', sensitive: '疑似凭据', large: '超长' };
  return <div className="studio-info">
    <strong>{source.repository}</strong>
    <span>{source.count} 个可用文件 · {Math.ceil(source.bytes / 1024)} KB</span>
    <code>{source.version}</code>
    {skipped.length > 0 && <small>已排除 {skipped.map(([k, n]) => (labels[k] || k) + ' ' + n).join(' · ')}</small>}
  </div>;
}

// A collapsed <details> still has a password field in the DOM. Password
// managers can fill it and the preceding branch input as a login pair.
// Mount a separate, single-use credential form only after explicit opt-in.
function GitHubRead({ busy, disabled, loading, reference = false, read }: {
  busy: boolean; disabled: boolean; loading: boolean; reference?: boolean; read: (token?: string) => void;
}) {
  const [privateMode, setPrivateMode] = useState(false);
  const secret = useRef<HTMLInputElement>(null);
  const action = reference ? '读取修复对照' : '读取固定版本';
  const authorization = reference ? '修复对照的私有授权' : '私有仓库授权';
  return <div className="studio-github-read">
    <button type="button" className="studio-text" disabled={busy} aria-expanded={privateMode}
      onClick={() => setPrivateMode(!privateMode)}><WorkspaceIcon name="lock" />{privateMode && '收起'}{authorization}</button>
    {privateMode ? <form autoComplete="off" onSubmit={event => {
      event.preventDefault();
      if (busy || disabled || !secret.current) return;
      const token = secret.current.value.trim();
      secret.current.value = '';
      read(token);
    }}>
      <label>一次性使用的只读令牌
        <input ref={secret} type="password" autoComplete="new-password" required maxLength={512}
          placeholder="请粘贴 GitHub 令牌，勿填考官密码" disabled={busy} />
      </label>
      <small>仅用于本次 GitHub 下载，提交或收起后清空。私有源码快照将保存在当前账号下。</small>
      <button type="submit" className="studio-accent" disabled={busy || disabled}>
        <WorkspaceIcon name="files" />{loading ? '正在读取…' : '使用令牌' + action}</button>
    </form> : <button type="button" className="studio-accent" disabled={busy || disabled}
      onClick={() => read()}><WorkspaceIcon name="files" />{loading ? '正在读取…' : action}</button>}
  </div>;
}

type Props = {
  task: string; models?: Models; detail?: Detail; original?: Original; sources: Source[]; pending: boolean;
  registered: (source: Source) => void; cancel?: () => void; expire: () => void;
  inputId: string;
  submit: (value: Form, run: boolean) => Promise<boolean>;
};

export default function StudioSetup({ task, models, inputId, detail, original, sources, pending, registered, cancel, expire, submit }: Props) {
  const scope = detail?.content.scope;
  const [kind, setKind] = useState(original?.kind ?? detail?.kind ?? 'auto');
  const input = useStudioInput(inputId, { text: detail?.content.goal ?? (original ? '保留《' + original.title + '》的考点与约束，按原题补齐考试材料。' : '') });
  const goal = input.text;
  const [mode, setMode] = useState<Mode>(scope ? 'saved' : 'github');
  const [repo, setRepo] = useState(original?.repository ?? scope?.repository ?? '');
  const [ref, setRef] = useState(original?.source_version ?? '');
  const [source, setSource] = useState<Inventory>();
  const [filter, setFilter] = useState('');
  const [selected, setSelected] = useState<string[]>(scope?.files ?? []);
  const [writable, setWritable] = useState<string[]>(scope?.writable ?? []);
  const [reference, setReference] = useState(scope?.reference?.id ?? '');
  const [fix, setFix] = useState('');
  const [consent, setConsent] = useState(false);
  const [choice, setChoice] = useState(() => initialChoice(models, detail?.choice));
  const selectedOption = selectedModel(models, choice);
  const external = selectedOption?.provider === 'aihubmix';
  const unavailable = !!models && !selectedOption;
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(!!scope);
  const [preview, setPreview] = useState<{ path: string; content: string }>();
  const [upload, setUpload] = useState<File>();
  const fixed = isCode(kind);
  const limit = fixed ? 199 : 200;
  const writablePath = (p: string) => p.endsWith('.py') && !p.startsWith('tests/');
  const filtered = (source?.files ?? []).filter(p => p.toLowerCase().includes(filter.toLowerCase()));
  const recommended = filtered.filter(p => writablePath(p) &&
    !p.split('/').some(n => /^(tests?|examples?|docs?|scripts|benchmarks?|fixtures?|samples?)$/i.test(n)) &&
    !/^(setup|conftest|tests?|test_.+|.+_tests?|manage)\.py$/i.test(p.split('/').at(-1) ?? ''));
  const alternatives = sources.filter(s => s.repository === source?.repository && s.version !== source?.version);
  const missingFix = kind === 'bug_fix' && !!fix.trim() && !reference;
  const needsWritable = fixed && selected.some(writablePath) && !writable.length;
  const missing = !source || !selected.length || !consent || needsWritable || missingFix;
  const selection = JSON.stringify({ kind, files: selected, writable: fixed ? writable : [] });
  const busy = loading || pending;

  useEffect(() => {
    if (!scope) return;
    let live = true;
    void studioRequest<Inventory>(task, '/sources/' + scope.id).then(value => {
      if (live) setSource(value);
    }).catch(e => {
      if (live && e instanceof ApiError && e.status === 401) expire();
      else if (live) setError(e.message);
    }).finally(() => { if (live) setLoading(false); });
    return () => { live = false; };
  }, [scope, task, expire]);

  async function load(action: () => Promise<void>) {
    setLoading(true); setError('');
    try { await action(); }
    catch (e) {
      if (e instanceof ApiError && e.status === 401) expire();
      else setError(e instanceof Error ? e.message : '读取失败，请重试。');
    } finally { setLoading(false); }
  }

  function choose(s?: Inventory) {
    setSource(s); setFilter(''); setPreview(undefined); setSelected([]);
    setWritable([]); setReference(''); setFix(''); setConsent(false); setError('');
  }
  function changeMode(next: Mode) {
    if (next === mode) return;
    choose();
    setUpload(undefined);
    setMode(next);
  }
  async function fetchSource(asReference = false, token?: string) {
    await load(async () => {
      let data: Inventory;
      if (mode === 'upload' && !asReference) {
        if (!upload || !repo.trim()) throw new Error('请选择源码 ZIP 并填写仓库名。');
        if (upload.size > 16 * 1024 ** 2) throw new Error('源码 ZIP 不能超过 16 MiB。');
        data = await studioRequest(task, '/sources?repository=' + encodeURIComponent(repo.trim()), upload);
      } else {
        if (token !== undefined && (token.length < 12 || !/^(?:github_pat_|gh[pous]_)[A-Za-z0-9_.-]+$/.test(token))) {
          throw new Error('请使用 GitHub 只读访问令牌，不能填写登录密码。公开仓库可收起私有授权后直接读取。');
        }
        data = await studioRequest(task, '/github', {
          repository: (asReference ? source?.repository : repo.trim()), ref: (asReference ? fix : ref).trim() || 'HEAD',
          ...(token !== undefined && { token }),
        });
      }
      registered(data);
      if (asReference) {
        if (data.version === source?.version) throw new Error('修复对照与缺陷版本相同，请核对提交号。');
        setReference(data.id); setConsent(false);
      } else choose(data);
    });
  }

  function select(paths: string[]) {
    if (paths.length > limit) { setError('请缩小范围，当前最多选 ' + limit + ' 个文件。'); return; }
    setSelected(paths); setWritable(writable.filter(p => paths.includes(p))); setConsent(false); setError('');
  }
  function save(start: boolean) {
    if (!goal.trim()) { setError('请先简单描述要考查的能力。'); return; }
    if ((original || scope) && !source) { setError('请先重新选择源码。'); return; }
    if (source && missing) { setError('请核对考生文件、可编辑范围和授权。'); return; }
    if (source && (selected.length > limit || (fixed && selected.includes('tests/test_public.py')))) {
      setError('请为平台的 tests/test_public.py 预留一个文件位置，并移除同名文件。'); return;
    }
    if (unavailable) { setError('请先选择可用的命题模型和档位。'); return; }
    void submit({ kind, goal: goal.trim(), ...(choice && { choice: { ...choice, allow_aihubmix: external && !!source && consent },
        model_version: detail?.choice?.version }), ...(original && { from_item: original.item_key }),
      ...(source && { selection: { source_id: source.id, consent: true, files: selected,
        writable: fixed ? writable : [], ...(kind === 'bug_fix' && reference && { reference_id: reference }) } }) }, start)
      .then(saved => { if (saved) input.clear(); });
  }

  return <section className="studio-setup studio-panel" aria-label="设置命题范围">
    <div className="studio-row">
      <div><h2>{detail ? '调整命题范围' : original ? '补齐考试材料' : '添加题目'}</h2>
        <p>{original ? '从已上传的原题生成新题号，保留原件。' :
          detail ? '保留历史版本。只在原快照补选文件时，会沿用你的命题要求，重新确认方案和验证。' : '从一个想法开始。选好源码后，Agent 会阅读仓库，和你一起确定考点。'}</p>
      </div>
      {cancel && <button type="button" disabled={busy} onClick={() => { input.clear(); cancel(); }}>取消</button>}
    </div>
    <label className="studio-brief">
      <span className="studio-row">考查目标与边界<small aria-hidden="true">{goal.length} / 6000</small></span>
      <textarea rows={8} value={goal} onChange={e => input.update({ text: e.target.value })} maxLength={6000}
        placeholder={hints[kind]} disabled={busy} />
    </label>
    {input.restored && <small>已恢复此标签页的目标文字，请重新核对题型、源码范围与授权。</small>}
    <div className="studio-form">
      <div className="studio-column">
        <fieldset disabled={busy || !!original || !!detail?.content.original} className="studio-kinds">
          <legend>题型</legend>
          {kinds.map(([id, name, description]) => <label key={id} data-selected={kind === id}>
            <input type="radio" name="kind" value={id} checked={kind === id}
              onChange={() => { setKind(id); setConsent(false); }} />
            <span>{name}</span><small>{description}</small>
          </label>)}
        </fieldset>
        <div className="studio-aside-note">
          <WorkspaceIcon name={fixed ? 'terminal' : 'book'} />
          <div><strong>{fixed ? 'Python 3.12 · 隔离运行' : '固定版本 · 只读源码'}</strong>
            <p>{fixed ? '当前支持无需安装依赖、能用函数或方法调用检验的项目。需指定可编辑的 Python 文件。' :
              '文字题支持多种语言的 UTF-8 源文件。自动行为检查目前支持无需额外依赖的 Python 项目。'}</p>
          </div>
        </div>
      </div>
      <div className="studio-column">
        <strong>源码快照</strong>
        {original && <div className="studio-info">原仓库 {original.repository}<code>{original.source_version}</code></div>}
        <div className="studio-switch" role="group" aria-label="源码来源">
          {(Object.keys(tabs) as Mode[]).map(k => <button key={k} type="button" aria-pressed={mode === k}
            disabled={busy} onClick={() => changeMode(k)}>{tabs[k]}</button>)}
        </div>
        {mode === 'saved' ? <label>选择当前账号的快照
          <select disabled={busy} value={source?.id ?? ''} onChange={e => {
            const id = e.target.value;
            if (id) { choose(); void load(async () => choose(await studioRequest<Inventory>(task, '/sources/' + id))); }
          }}>
            <option value="" disabled>{sources.length ? '选择快照' : '还没有快照，请从 GitHub 读取或上传 ZIP'}</option>
            {sources.map(s => <option key={s.id} value={s.id}>{s.repository} · {short(s.version)} · {s.count} 文件</option>)}
          </select>
        </label> : <>
          <label>{mode === 'github' ? 'GitHub 仓库' : '仓库名称'}
            <input name="source-repository" value={repo} onChange={e => { choose(); setRepo(e.target.value); }} disabled={busy} autoComplete="off"
              autoCapitalize="none" spellCheck={false}
              placeholder={mode === 'github' ? 'owner/repo 或 GitHub 仓库地址' : '组织名/项目名'} maxLength={150} />
          </label>
          {mode === 'github' ? <label>分支、标签或提交号
            <input name="github-revision" type="search" autoComplete="off" autoCapitalize="none" spellCheck={false}
              value={ref} onChange={e => { choose(); setRef(e.target.value); }} placeholder="留空时读取默认分支的当前提交" maxLength={140} disabled={busy} />
          </label> : <label>源码 ZIP
            <input type="file" accept=".zip" disabled={busy} onChange={e => { choose(); setUpload(e.target.files?.[0]); }} />
            <small>最多 16 MiB，请将代码放在 ZIP 根目录。平台会按压缩包内容固定版本。</small></label>}
          {mode === 'github' ? <GitHubRead key={JSON.stringify([repo, ref, source?.id])}
            busy={busy} loading={loading} disabled={!repo.trim()} read={token => void fetchSource(false, token)} />
            : <button type="button" className="studio-accent" disabled={busy || !repo.trim() || !upload}
              onClick={() => void fetchSource()}><WorkspaceIcon name="upload" />
              {loading ? '正在读取…' : '上传并检查源码'}</button>}
        </>}
        {!source && <div className="studio-empty-source"><WorkspaceIcon name="lock" />
          <p>选择文件并确认授权后，Agent 才会读取。请先移除密钥、个人信息和无关配置。</p>
        </div>}
        {source && <SourceInfo source={source} />}
      </div>
    </div>
    {source && <>
      <div className="studio-scope-title studio-row">
        <h3>考生可读文件 <small>{selected.length} / {limit}{fixed && ' · 可编辑 ' + writable.length}</small></h3>
        <input type="search" aria-label="筛选源码文件" placeholder="输入路径筛选" value={filter} onChange={e => setFilter(e.target.value)} />
      </div>
      <div className="studio-select-actions">
        <button disabled={busy || !filtered.length} onClick={() => select([...new Set([...selected, ...filtered])])}>
          选择当前列表 ({filtered.length})</button>
        {!!recommended.length && <button disabled={busy} onClick={() => select([...new Set([...selected, ...recommended])])}>
          选择主要 Python 文件 ({recommended.length})</button>}
        <button disabled={busy || !selected.length} onClick={() => select([])}>清空</button>
      </div>
      {!!selected.length && <details className="studio-selected"><summary>查看已选的 {selected.length} 个文件</summary>
        <div>{selected.map(path => <button key={path} disabled={busy} aria-label={'移除 ' + path}
          onClick={() => select(selected.filter(p => p !== path))}><code>{path}</code> ×</button>)}</div>
      </details>}
      <div className="studio-paths">{filtered.length ? filtered.map(path =>
        <div key={path} className="studio-path">
          <label><input type="checkbox" disabled={busy} checked={selected.includes(path)} onChange={e => select(e.target.checked ? [...selected, path] : selected.filter(v => v !== path))} />
            <code>{path}</code></label>
          {fixed && writablePath(path) && <label><input type="checkbox" disabled={busy || !selected.includes(path)} checked={writable.includes(path)}
            aria-label={path + ' 可编辑'} onChange={e => { setConsent(false); setWritable(e.target.checked ? [...writable, path] : writable.filter(v => v !== path)); }} />可编辑</label>}
          <button type="button" disabled={busy} onClick={() => void load(async () =>
            setPreview(await studioRequest(task, '/sources/' + source.id + '/file?path=' + encodeURIComponent(path))))}>查看</button>
        </div>) : <p>没有匹配的文件</p>}</div>
      {preview && <section className="studio-preview-file"><div className="studio-row"><code>{preview.path}</code>
        <button onClick={() => setPreview(undefined)}>关闭预览</button></div><pre>{preview.content}</pre></section>}
      {kind === 'bug_fix' && <div className="studio-reference">
        <label>修复对照 · 仅供平台验证
          <select value={reference} disabled={busy} onChange={e => { setReference(e.target.value); setFix(''); setConsent(false); }}>
            <option value="">由 Agent 提交参考补丁</option>
            {alternatives.map(s => <option key={s.id} value={s.id}>{s.repository} · {short(s.version)}</option>)}
          </select>
        </label>
        {source.origin.includes('github') && <div className="studio-github-reference">
          <input name="github-fix-revision" type="search" autoComplete="off" autoCapitalize="none" spellCheck={false}
            value={fix} disabled={busy} aria-label="修复提交号" placeholder="输入修复提交号" onChange={e => { setReference(''); setConsent(false); setFix(e.target.value); }} />
          <GitHubRead key={JSON.stringify([source.id, fix, reference])} reference
            busy={busy} loading={loading} disabled={!fix.trim()} read={token => void fetchSource(true, token)} />
        </div>}
      </div>}
      {!!selected.length && <Preflight key={source.id + selection} task={task} source={source.id} selection={selection} expire={expire}
        busy={busy} add={paths => select([...new Set([...selected, ...paths])])} />}
    </>}
    {models && <ModelOptions models={models} choice={choice} disabled={busy} change={value => {
      if (selectedOption?.provider !== selectedModel(models, value)?.provider) setConsent(false);
      setChoice(value);
    }} />}
    {source &&
      <label className="studio-consent"><input type="checkbox" disabled={busy || !selected.length} checked={consent} onChange={e => setConsent(e.target.checked)} />
        <span>我有权使用这些材料，已检查可见范围，同意将所选文件{(original || detail?.content.original) && '、原题私有材料'}、对话与命题内容交给服务器上的 OpenCode、{external && 'AIHubMix、Google 和 '}DeepSeek 处理。<small>选中的源码会对考生开放，避免选入参考实现、答案或私有测试。</small></span>
      </label>}
    {error && <div role="alert" className="studio-problem">{error}</div>}
    <footer className="studio-row">
      <span>{missingFix ? '请读取修复对照或清空提交号。' : !source ? (scope || original ? '请重新选择源码并核对范围。' : '可先保存目标，稍后再添加源码。') : needsWritable ? '请勾选可编辑的 Python 文件。' : '每道题独立保存版本与审核记录。'}</span>
      <div><button type="button" disabled={busy || unavailable || !goal.trim() || (!!source && missing) || ((!!original || !!scope) && !source)}
        onClick={() => save(false)}>{detail ? '保存范围' : '先保存'}</button>
        <button type="button" className="studio-primary" disabled={busy || unavailable || !goal.trim() || missing} onClick={() => save(true)}>
          <WorkspaceIcon name="agent" />{pending ? '正在提交…' : '让 Agent 分析'}</button></div>
    </footer>
  </section>;
}
