import { AppearanceSettings } from '../../shared/components/CandidateAppearance'
import { BrandIcon } from '../../shared/components/BrandIcon'
import { AnswerLayout } from '../../shared/components/AnswerLayout'
import type { ReferenceTab } from './answerLocation'
import { useState, type ReactNode } from 'react'
import { renderMarkdown } from '../../shared/markdown'
import { stageTitle, type Attempt } from './api'

type Props = {
  state: Attempt; remaining: number; busy: boolean; submit: () => Promise<void>
  questions: { id: string; title: string }[]; active: string; select: (id: string) => void
  reference?: { tab: ReferenceTab; select: (tab: ReferenceTab) => void }
  answered: (id: string) => boolean; navigation?: ReactNode; alerts?: ReactNode; children: ReactNode; files: ReactNode; notes?: string | null; initialNotes?: boolean; evidence?: ReactNode
}

export function AnswerWorkspace({ state, remaining, busy, submit, questions, active, select,
  answered, navigation, alerts, children, files, notes, initialNotes, evidence, reference }: Props) {
  const [localTab, setLocalTab] = useState<ReferenceTab>(initialNotes ? 'notes' : 'files')
  const source = reference?.tab ?? localTab
  const setSource = reference?.select ?? setLocalTab
  const [sending, setSending] = useState(false)
  const index = questions.findIndex(q => q.id === active)
  return <div className="answer-studio">
    <header className="answer-bar"><strong><BrandIcon /> VibeEval</strong>
      <span className="answer-stage">{stageTitle(state)} · {state.current_phase.title}</span>
      <time aria-label="当前环节剩余时间">{sending ? '正在提交…' : `剩余 ${Math.floor(remaining / 60)}:${String(remaining % 60).padStart(2, '0')}`}</time>
      <AppearanceSettings />
      <button disabled={sending || busy || remaining <= 0} onClick={async () => { setSending(true); try { await submit() } finally { setSending(false) } }}>{state.next_action === 'submit_exam' ? '提交整场考试' : '提交本题'}</button>
    </header>
    {alerts}
    <AnswerLayout referenceTab={reference?.tab} navigationLabel="问题导航" navigation={navigation ?? <><h2>本题作答</h2>
        <p>{questions.filter(q => answered(q.id)).length} / {questions.length} 已填写</p>
        {questions.map((q,i) => <button key={q.id} aria-current={q.id === active ? 'page' : undefined}
          onClick={() => select(q.id)}><b>{String(i+1).padStart(2,'0')}</b><span>{q.title}</span>
          <small aria-label={answered(q.id) ? '已填写' : '未填写'}>{answered(q.id) ? '●' : '○'}</small></button>)}
      </>} reference={<>
        {(notes != null || evidence) && <div className="reference-tabs">
          {notes != null && <button aria-pressed={source==='notes'} onClick={() => setSource('notes')}>笔记</button>}
          <button aria-pressed={source==='files'} onClick={() => setSource('files')}>{state.capabilities.includes('read_frozen_code') ? '冻结代码' : '只读源码'}</button>
          {evidence && <button aria-pressed={source==='evidence'} onClick={() => setSource('evidence')}>操作记录</button>}
        </div>}
        {source === 'notes' && <article className="reference-markdown" tabIndex={0} dangerouslySetInnerHTML={renderMarkdown(notes || '笔记为空', true)} />}
        <div hidden={source !== 'files'}>{files}</div>
        {evidence && <div hidden={source !== 'evidence'}>{evidence}</div>}
      </>}>
      {children}
      {questions.length > 1 && <footer><button disabled={index <= 0} onClick={() => select(questions[index-1].id)}>上一问</button>
        {index >= 0 && index + 1 < questions.length && <button onClick={() => select(questions[index + 1].id)}>下一问</button>}</footer>}
    </AnswerLayout>
  </div>
}
