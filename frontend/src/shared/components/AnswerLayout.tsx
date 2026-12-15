import { useState, type CSSProperties, type ReactNode } from 'react'
import { PaneResize } from './PaneResize'

export function AnswerLayout({ navigation, navigationLabel, children, reference, referenceTab, referenceLabel = '参考材料', initialReferenceWidth = 32 }: {
  navigation: ReactNode; navigationLabel: string; children: ReactNode; reference: ReactNode; referenceLabel?: string; referenceTab?: string; initialReferenceWidth?: number
}) {
  const [width, setWidth] = useState(initialReferenceWidth)
  return <div className="answer-layout" style={{ '--reference-width': width + '%' } as CSSProperties}>
    <nav className="answer-index" aria-label={navigationLabel}>{navigation}</nav>
    <section className="answer-sheet"><div className="answer-paper">{children}</div></section>
    <PaneResize label={`调整${referenceLabel}宽度`} min={25} max={52} value={width} change={setWidth} />
    <aside className={referenceTab ? 'answer-reference resume-reference' : 'answer-reference'} data-reference-tab={referenceTab} aria-label={referenceLabel}>{reference}</aside>
  </div>
}
