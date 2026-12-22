import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { EvidenceDiff } from '../../shared/components/EvidenceDiff'
import { renderMarkdown } from '../../shared/markdown'
import { useCandidateTheme } from '../../shared/candidateTheme'
import { AnswerWorkspace } from './AnswerWorkspace'
import type { FileEntry } from '../../shared/types'
import { locationKey, recall, remember, type ReferenceTab } from './answerLocation'
import { TestRunRecord } from './TestRunRecord'
import { isReviewTestSample } from './testRun'
import { ReadonlyFiles } from './ReadonlyFiles'
import { command, current, examRequest, RequestError, type Attempt, type Receipt, v2 } from './api'

type Question = { id: string; title: string; body: string; answer_schema?: { maxLength?: number } }
type SavedDraft = { revision: number; value: unknown }
type Draft = { value: string; revision: number; status: 'saved' | 'dirty' | 'saving' | 'conflict' | 'error'; message?: string; serverValue?: string }
type FrozenCode = { workspace_id: string; sha256: string; coding_phase_id: string; closed_at: number }
type EvidenceItem = { id: string; kind: 'message' | 'approval' | 'edit' | 'test_run' | 'terminal' | 'command'; actor: 'candidate' | 'agent' | 'system'; at: number; data: Record<string, unknown> }
type EvidencePage = { coding_phase_id: string; sha256: string; completeness: 'complete' | 'partial'; reason: string | null; items: EvidenceItem[]; next_cursor: string | null }

const actorName = { candidate: '本人', agent: 'Agent', system: '系统' }
const kindName = { message: '消息', approval: '审批', edit: '文件改动', test_run: '测试运行', terminal: '终端回显', command: 'Agent 命令' }

function display(value: unknown) {
  if (value === null || value === undefined || value === '') return '无'
  if (typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean') return String(value)
  return JSON.stringify(value, null, 2)
}

type EvidenceProps = {
  phase: string
  frozen: FrozenCode
  viewKey: string | null
  visible: boolean
  filePaths: Set<string>
  openFile: (path: string) => void
}

function EvidenceView({ phase, frozen, viewKey, visible, filePaths, openFile }: EvidenceProps) {
  const themed = useCandidateTheme() !== null
  const key = viewKey && viewKey + ':' + frozen.sha256
  const [result, setResult] = useState<{ page: EvidencePage | null; items: EvidenceItem[]; count: number }>({
    page: null, items: [], count: 0,
  })
  const { page, items, count } = result
  const [requested, setRequested] = useState(() => Math.max(1, Number.parseInt(recall(key, 'pages'), 10) || 1))
  const [error, setError] = useState('')
  const [expanded, setExpanded] = useState(() => {
    try {
      const saved: unknown = JSON.parse(recall(key, 'details') || '[]')
      return new Set<string>(Array.isArray(saved) ? saved.filter(id => typeof id === 'string') : [])
    } catch { return new Set<string>() }
  })
  function toggleDetails(id: string) {
    const next = new Set(expanded)
    if (next.has(id)) next.delete(id)
    else next.add(id)
    setExpanded(next)
    remember(key, 'details', JSON.stringify([...next]))
  }
  const pane = useRef<HTMLElement>(null)
  const restored = useRef(false)
  const needsPage = requested > count && (!page || Boolean(page.next_cursor))
  const loading = needsPage && !error

  useEffect(() => {
    if (!loading) return
    const abort = new AbortController()
    const query = new URLSearchParams({ limit: '50' })
    if (page?.next_cursor) query.set('cursor', page.next_cursor)
    examRequest<EvidencePage>(`${v2}/phases/${phase}/evidence?${query}`, 'GET', undefined, abort.signal).then(next => {
      if (abort.signal.aborted) return
      if (next.sha256 !== frozen.sha256 || next.coding_phase_id !== frozen.coding_phase_id)
        throw new Error('证据与冻结代码不属于同一快照，请停止作答并联系考官。')
      setResult(previous => ({ page: next, items: [...previous.items, ...next.items], count: previous.count + 1 }))
    }).catch(failure => { if (!abort.signal.aborted) setError((failure as Error).message) })
    return () => abort.abort()
  }, [loading, page, frozen.coding_phase_id, frozen.sha256, phase])

  useLayoutEffect(() => {
    if (!visible) { restored.current = false; return }
    if (!key || !pane.current || !page || restored.current || loading) return
    pane.current.scrollTop = Number(recall(key, 'scroll')) || 0
    restored.current = true
  }, [key, loading, page, visible])
  const completedRuns = new Set(items.filter(item => item.kind === 'test_run' && item.data.status !== 'started').map(item => item.data.run_id))
  const reason = page?.reason === 'COLLECTION_NOT_CONNECTED' ? '操作记录采集尚未接通，请考官复核。'
    : page?.reason === 'CAPTURE_GAP' ? '平台检测到部分操作记录缺失，请考官复核。' : page?.reason
  return <section ref={pane} className="r2-evidence" aria-label="本题操作记录" tabIndex={viewKey ? 0 : undefined}
    onScroll={event => {
      if (visible && restored.current) remember(key, 'scroll', String(event.currentTarget.scrollTop))
    }}>
    <div className="r2-section-heading">{themed ? <span>编程阶段 · {items.length} 条记录</span> : <><h2>操作记录</h2><span>{items.length} 条</span></>}</div>
    {page?.completeness === 'partial' && <p className="r2-evidence-warning" role="status">记录不完整：{reason ?? '原因未知，请考官复核。'}</p>}
    {error && <p role="alert">{error} <button onClick={() => setError('')}>重试</button></p>}
    {!loading && !error && items.length === 0 && <p className="r2-muted">本题没有已收录的操作记录。</p>}
    <ol className="r2-evidence-list">{items.map(item => {
      if (!viewKey && item.kind === 'test_run' && isReviewTestSample(item.data)) return <li key={item.id}>
        <header><strong>预览示例 · 测试未执行</strong><time>{new Date(item.at * 1000).toLocaleString()}</time></header>
        <p className="r2-muted">当时的预览服务只返回了示例输出。</p>
      </li>
      const unfinished = page && !page.next_cursor && item.kind === 'test_run' && item.data.status === 'started' && !completedRuns.has(item.data.run_id)
      if (viewKey && item.kind === 'test_run') return <li key={item.id}>
        <TestRunRecord data={item.data} at={item.at * 1000} unfinished={Boolean(unfinished)}
          expanded={expanded.has(item.id)} toggleDetails={() => toggleDetails(item.id)} />
      </li>
      if (themed && item.kind === 'terminal' && typeof item.data.output === 'string') {
        const output = item.data.output
        const promptOnly = !item.data.truncated && !output.replace(/bash-\d+(?:\.\d+)*\$/g, '').trim()
        const time = new Date(item.at * 1000).toLocaleString()
        const original = <details open={expanded.has(item.id)}><summary onClick={event => {
          event.preventDefault()
          toggleDetails(item.id)
        }}>{promptOnly ? '终端提示符 · ' + time : '原始终端记录'}</summary><EvidenceFields data={item.data} /></details>
        return <li key={item.id}>
          {!promptOnly && <>
            <header><strong>{actorName[item.actor]} · {kindName[item.kind]}</strong><time>{time}</time></header>
            <div className="evidence-summary"><pre>{output.trim()}</pre></div>
            {item.data.truncated === true && <p className="r2-unfinished">仅保留部分终端回显</p>}
          </>}
          {original}
        </li>
      }
      const showSummary = themed && (item.kind === 'edit' || item.kind === 'test_run')
      const path = item.data.path
      const fields = Object.fromEntries(Object.entries(item.data).filter(([name]) => name !== 'diff' && (item.kind !== 'message' || name !== 'text')))
      const fileLink = viewKey && item.kind === 'edit' && typeof path === 'string' && filePaths.has(path)
      return <li key={item.id}><header><strong>{actorName[item.actor]} · {kindName[item.kind]}</strong><time>{new Date(item.at * 1000).toLocaleString()}</time></header>
        {item.kind === 'message' && typeof item.data.text === 'string' && <div className="agent-markdown" dangerouslySetInnerHTML={renderMarkdown(item.data.text, true)} />}
        {typeof item.data.diff === 'string' && <EvidenceDiff diff={item.data.diff}
          label={item.data.status === 'succeeded' || item.actor === 'candidate' ? '代码差异' : '拟议差异'}
          path={typeof item.data.path === 'string' ? item.data.path : undefined} truncated={item.data.diff_truncated === true} />}
        {unfinished && <p className="r2-unfinished">截止时未完成</p>}
        {showSummary && <div className="evidence-summary">
          {fileLink && <button className="evidence-file-link" aria-label={'查看冻结文件 ' + path}
            onClick={() => openFile(path)}>{path}<span aria-hidden="true"> →</span></button>}
          {['path', 'command', 'output'].map(field => item.data[field] != null && !(fileLink && field === 'path')
            && <pre key={field}>{display(item.data[field])}</pre>)}
        </div>}
        {showSummary
          ? <details open={key ? expanded.has(item.id) : undefined}><summary onClick={key ? event => {
              event.preventDefault()
              toggleDetails(item.id)
            } : undefined}>记录详情</summary><EvidenceFields data={fields} /></details>
          : <EvidenceFields data={fields} />}
      </li>
    })}</ol>
    {page?.next_cursor && <button disabled={needsPage} onClick={() => {
      remember(key, 'pages', String(count + 1))
      setRequested(count + 1)
    }}>{loading ? '正在读取…' : '加载更多记录'}</button>}
  </section>
}

function EvidenceFields({ data }: { data: Record<string, unknown> }) {
  return <dl>{Object.entries(data).map(([key, value]) => <div key={key}><dt>{key}</dt><dd><pre>{display(value)}</pre></dd></div>)}</dl>
}

export function QuestionStage({ state, remaining, refresh }: { state: Attempt; remaining: number; refresh: () => Promise<void> }) {
  const phase = state.current_phase.id
  const prefix = `${v2}/phases/${phase}`
  const themed = useCandidateTheme() !== null
  const [questions, setQuestions] = useState<Question[]>([])
  const [drafts, setDrafts] = useState<Record<string, Draft>>({})
  const draftsRef = useRef<Record<string, Draft>>({})
  const timers = useRef(new Map<string, number>())
  const pending = useRef(new Map<string, Promise<void>>())
  const [active, setActive] = useState('')
  const [notes, setNotes] = useState<string | null>(null)
  const [frozen, setFrozen] = useState<FrozenCode | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const submissionKey = useRef<string | null>(null)
  const canReadNotes = state.capabilities.includes('read_notes')
  const canReadFrozen = state.capabilities.includes('read_frozen_code')

  const viewKey = locationKey(state)
  const [tab, setTab] = useState<ReferenceTab>(() => {
    const saved = recall(viewKey, 'tab')
    if (saved === 'notes' && canReadNotes) return 'notes'
    if (saved === 'evidence' && canReadFrozen) return 'evidence'
    return 'files'
  })
  const [file, setFile] = useState(() => recall(viewKey, 'file'))
  const [frozenFiles, setFrozenFiles] = useState<FileEntry[]>([])
  const filePaths = useMemo(() => new Set(frozenFiles.map(item => item.path)), [frozenFiles])
  const picker = useRef<HTMLSelectElement>(null)

  function changeTab(value: ReferenceTab) {
    setTab(value)
    remember(viewKey, 'tab', value)
  }

  function chooseFile(path: string) {
    setFile(path)
    remember(viewKey, 'file', path)
  }

  function update(id: string, change: Partial<Draft>) {
    const next = { ...draftsRef.current[id], ...change }
    draftsRef.current = { ...draftsRef.current, [id]: next }
    setDrafts(draftsRef.current)
  }

  async function write(id: string, draft: Draft) {
    const sent = draft.value
    update(id, { status: 'saving', message: undefined })
    try {
      const result = await examRequest<SavedDraft>(`${prefix}/answers/${encodeURIComponent(id)}`, 'PUT', { expected_revision: draft.revision, value: sent })
      const latest = draftsRef.current[id]
      update(id, { revision: result.revision, status: latest.value === sent ? 'saved' : 'dirty' })
    } catch (failure) {
      if (failure instanceof RequestError && failure.code === 'REVISION_CONFLICT') {
        update(id, { status: 'conflict', serverValue: undefined, message: '版本冲突。请重新获取服务器答案后核对。' })
        const latest = (await examRequest<Record<string, SavedDraft>>(`${prefix}/answers`))[id]
        if (latest?.value === sent) {
          update(id, { revision: latest.revision, status: draftsRef.current[id].value === sent ? 'saved' : 'dirty', message: undefined })
          return
        }
        update(id, { revision: latest?.revision ?? draft.revision, serverValue: String(latest?.value ?? ''), status: 'conflict', message: '另一窗口已保存新版本。请核对后选择要保留的答案。' })
      } else update(id, { status: 'error', message: (failure as Error).message })
      throw failure
    }
  }

  async function save(id: string) {
    while (true) {
      const running = pending.current.get(id)
      if (running) { await running; continue }
      const draft = draftsRef.current[id]
      if (!draft || draft.status === 'saved') return
      if (draft.status === 'conflict') throw new Error('请先处理答案的版本冲突。')
      const next = write(id, draft).finally(() => pending.current.delete(id))
      pending.current.set(id, next)
      await next
    }
  }

  function edit(id: string, value: string) {
    update(id, { value, status: draftsRef.current[id]?.status === 'conflict' ? 'conflict' : 'dirty' })
    window.clearTimeout(timers.current.get(id))
    if (draftsRef.current[id].status === 'conflict') return
    timers.current.set(id, window.setTimeout(() => { timers.current.delete(id); void save(id).catch(() => undefined) }, 1200))
  }

  useEffect(() => {
    const abort = new AbortController()
    const timerMap = timers.current
    void (async () => {
      const [questionPage, saved] = await Promise.all([
        examRequest<{ items: Question[] }>(`${prefix}/questions`, 'GET', undefined, abort.signal),
        examRequest<Record<string, SavedDraft>>(`${prefix}/answers`, 'GET', undefined, abort.signal),
      ])
      if (abort.signal.aborted) return
      const initial = Object.fromEntries(questionPage.items.map(question => [question.id, {
        value: typeof saved[question.id]?.value === 'string' ? saved[question.id].value as string : '',
        revision: saved[question.id]?.revision ?? 0, status: 'saved' as const,
      }]))
      draftsRef.current = initial; setDrafts(initial); setQuestions(questionPage.items)
      const savedQuestion = recall(viewKey, 'question')
      setActive(questionPage.items.find(q => q.id === savedQuestion)?.id ?? questionPage.items[0]?.id ?? '')
      if (canReadNotes) {
        const value = await examRequest<{ value: string | null }>(`${prefix}/notes`, 'GET', undefined, abort.signal)
        if (!abort.signal.aborted) setNotes(value.value ?? '')
      }
      if (canReadFrozen) {
        const value = await examRequest<FrozenCode>(`${prefix}/frozen-code`, 'GET', undefined, abort.signal)
        if (!abort.signal.aborted) setFrozen(value)
      }
    })().catch(failure => { if (!abort.signal.aborted) setError((failure as Error).message) })
    return () => { abort.abort(); for (const timer of timerMap.values()) window.clearTimeout(timer) }
  }, [canReadFrozen, canReadNotes, prefix, viewKey])

  async function submit() {
    setBusy(true); setError('')
    try {
      for (const timer of timers.current.values()) window.clearTimeout(timer)
      timers.current.clear()
      for (const question of questions) await save(question.id)
      if (Object.values(draftsRef.current).some(draft => draft.status !== 'saved')) throw new Error('仍有回答未保存，请核对冲突或网络错误后重试。')
      const latest = await current()
      if (latest.current_phase.id !== phase || latest.current_phase.status !== 'active') {
        await refresh()
        return
      }
      if (!submissionKey.current) submissionKey.current = crypto.randomUUID()
      await command<Receipt>(`/stages/${latest.current_stage.id}/submit`, latest, {}, submissionKey.current)
      await refresh()
    } catch (failure) { setError((failure as Error).message) }
    finally { setBusy(false) }
  }

  const selected = questions.find(question => question.id === active)
  const questionBody = selected?.body
  const document = useMemo(() => themed && questionBody ? renderMarkdown(questionBody, true) : null, [themed, questionBody])
  const draft = active ? drafts[active] : undefined
  return <AnswerWorkspace state={state} remaining={remaining}
    busy={busy || !questions.length} submit={submit} questions={questions} active={active} select={id => {
      setActive(id)
      remember(viewKey, 'question', id)
    }} reference={viewKey ? { tab, select: changeTab } : undefined}
    answered={id => Boolean(drafts[id]?.value.trim())} alerts={error && <p className="r2-page-alert" role="alert">{error}</p>}
    notes={notes} files={viewKey ? frozen && <ReadonlyFiles phase={phase} sha={frozen.sha256} pickerRef={picker} viewKey={viewKey}
      selectedPath={file || recall(locationKey(state, frozen.coding_phase_id), 'file')}
      onSelectPath={chooseFile} onList={setFrozenFiles} /> : <ReadonlyFiles phase={phase} sha={frozen?.sha256} />}
    evidence={frozen && <EvidenceView phase={phase} frozen={frozen} viewKey={viewKey}
      visible={tab === 'evidence'} filePaths={filePaths} openFile={path => {
        chooseFile(path)
        changeTab('files')
        requestAnimationFrame(() => picker.current?.focus())
      }} />}>
      <section className="r2-answer-panel">
        {selected ? <><h1>{selected.title}</h1>{
          document ? <div className="r2-question-body task-document" dangerouslySetInnerHTML={document} />
            : <p className="r2-question-body">{selected.body}</p>}
          <label htmlFor="r2-answer">你的回答</label><textarea id="r2-answer" rows={14} maxLength={selected.answer_schema?.maxLength ?? 1500} disabled={busy || remaining <= 0} value={draft?.value ?? ''} onChange={event => edit(selected.id, event.target.value)} />
          <div className="r2-answer-status"><span>{draft?.value.length ?? 0} / {selected.answer_schema?.maxLength ?? 1500}</span><span>{draft?.status === 'saving' ? '正在保存…' : draft?.status === 'saved' ? '已保存' : draft?.status === 'conflict' ? '版本冲突，草稿已保留' : '尚未保存'}</span></div>
          {draft?.message && <div role="alert">{draft.message}
            {draft.status === 'conflict' && draft.serverValue !== undefined && <>
              <details><summary>查看服务器答案</summary><pre>{draft.serverValue}</pre></details>
              <button disabled={busy} onClick={() => update(selected.id, { value: draft.serverValue ?? '', status: 'saved', message: undefined })}>使用服务器答案</button>
            </>}
            <button disabled={busy} onClick={() => {
              update(selected.id, { status: 'dirty' })
              void save(selected.id).catch(failure => setError((failure as Error).message))
            }}>{draft.status === 'conflict' && draft.serverValue !== undefined ? '保留我的答案' : '重试保存'}</button>
          </div>}
        </> : <p>正在读取题目…</p>}
      </section>
  </AnswerWorkspace>
}
