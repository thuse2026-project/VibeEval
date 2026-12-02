import { useLayoutEffect, useMemo, useRef } from 'react'
import { renderMarkdown } from '../../shared/markdown'
import { restoreReadingPosition, type ReadingPosition } from '../../shared/components/readingPosition'
import { WorkspaceIcon } from '../../shared/components/WorkspaceIcon'

export type PinnedDocument = { path: string | null; position: ReadingPosition }

export function PinnedReader({ document, source, hidden }: { document: PinnedDocument; source: string; hidden: boolean }) {
  const body = useRef<HTMLDivElement>(null)
  const rendered = useMemo(() => renderMarkdown(source, true), [source])
  useLayoutEffect(() => {
    if (!body.current) return
    restoreReadingPosition(body.current, document.position)
    body.current.focus({ preventScroll: true })
  }, [document])
  const title = document.path ?? '编程题目'
  return <section className="pinned-document" hidden={hidden} aria-label="已固定的参考文档">
    <div className="pinned-document-path"><WorkspaceIcon name="pin" /><span title={title}>{title}</span></div>
    <div className="markdown-reader" ref={body} aria-label={title} role="region" tabIndex={0}>
      <article dangerouslySetInnerHTML={rendered} />
    </div>
  </section>
}
