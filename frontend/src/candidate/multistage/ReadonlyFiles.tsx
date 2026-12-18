import { MarkdownViewSwitch } from '../../shared/components/MarkdownViewSwitch'
import { memo, useEffect, useMemo, useState, type CSSProperties, type Ref } from 'react'
import { renderMarkdown } from '../../shared/markdown'
import type { FileContentResponse, FileEntry } from '../../shared/types'
import { examRequest, v2 } from './api'
import { recall, remember } from './answerLocation'
import { firstReadingFile } from './readingFile'

const NumberedSource = memo(function NumberedSource({ content, wrap, frozen }: { content: string; wrap: boolean; frozen: boolean }) {
  const lines = useMemo(() => content.split(/\r\n|\n|\r/), [content])
  return <pre className="source-preview numbered-source" data-wrap={wrap} tabIndex={0} aria-label={frozen ? '冻结文件内容' : '只读文件内容'}
    style={{ '--line-digits': String(lines.length).length + 'ch' } as CSSProperties}>
    <code>{lines.map((line, i) => <span className="source-line" key={i} data-line={i + 1}>
      {line || (i < lines.length - 1 && <br />)}
    </span>)}</code>
  </pre>
})

type Props = {
  phase: string
  sha?: string
  initialPath?: string
  selectedPath?: string
  onSelectPath?: (path: string) => void
  onList?: (files: FileEntry[]) => void
  pickerRef?: Ref<HTMLSelectElement>
  viewKey?: string
}

export function ReadonlyFiles({ phase, sha, initialPath, selectedPath, onSelectPath, onList, pickerRef, viewKey }: Props) {
  const [files, setFiles] = useState<FileEntry[]>([])
  const [localPath, setLocalPath] = useState('')
  const preferred = selectedPath || localPath || initialPath
  const selected = files.find(f => f.path === preferred)?.path
    ?? firstReadingFile(files)?.path ?? ''
  const [content, setContent] = useState('')
  const [error, setError] = useState('')
  const [preview, setPreview] = useState(false)
  const [wrap, setWrap] = useState(() => recall(viewKey ?? null, 'source-wrap') === 'on')

  useEffect(() => {
    const abort = new AbortController()
    examRequest<{files: FileEntry[]}>(v2+'/phases/'+phase+'/files', 'GET', undefined, abort.signal).then(tree => {
      if (abort.signal.aborted) return
      const paths = tree.files.filter(f => !f.is_dir)
      setFiles(paths)
      onList?.(paths)
    }).catch(e => { if (!abort.signal.aborted) setError(String(e)) })
    return () => abort.abort()
  }, [phase, onList])
  useEffect(() => {
    const abort = new AbortController()
    setContent('')
    if (selected) setError('')
    if (selected) examRequest<FileContentResponse>(v2+'/phases/'+phase+'/file?path='+encodeURIComponent(selected), 'GET', undefined, abort.signal)
      .then(f => { if (!abort.signal.aborted) setContent(f.content) }).catch(e => { if (!abort.signal.aborted) setError(String(e)) })
    return () => abort.abort()
  }, [phase, selected])
  const isMarkdown = /\.(md|markdown)$/i.test(selected)
  const markdown = useMemo(() => preview && isMarkdown ? renderMarkdown(content, true) : null, [isMarkdown, preview, content])
  return <section className="r2-frozen-files" aria-label={sha ? '冻结代码' : '只读源码'}>
    <div className="r2-section-heading"><span>{sha ? '编程结束时封存 · 只读' : '只读源码'}</span>{sha && <code title={sha}>{sha.slice(0, 12)}</code>}</div>
    {error && <p role="alert">{error}</p>}
    <label className="reference-file">文件<select ref={pickerRef} value={selected}
      onChange={e => { setPreview(false); (onSelectPath ?? setLocalPath)(e.target.value) }}>
      {files.map(f => <option key={f.path}>{f.path}</option>)}</select></label>
    {(isMarkdown || viewKey) && <div className="reference-view">
      {viewKey && !markdown && <label className="source-wrap"><input type="checkbox" checked={wrap}
        onChange={event => {
          setWrap(event.target.checked)
          remember(viewKey, 'source-wrap', event.target.checked ? 'on' : 'off')
        }} />自动换行</label>}
      {isMarkdown && <MarkdownViewSwitch readOnly preview={preview} change={setPreview} />}
    </div>}
    {markdown ? <article className="reference-markdown" tabIndex={0} dangerouslySetInnerHTML={markdown} />
      : viewKey ? <NumberedSource content={content} wrap={wrap} frozen={!!sha} /> : <pre className="source-preview" tabIndex={0}>{content}</pre>}
  </section>
}
