export function EvidenceDiff({ diff, label, path, truncated }: {
  diff: string; label: string; path?: string; truncated: boolean
}) {
  const lines = diff.split('\n')
  const firstHunk = lines.findIndex(line => line.startsWith('@@ '))
  const changes = firstHunk < 0 ? [] : lines.slice(firstHunk + 1)
  const added = changes.filter(line => line.startsWith('+')).length
  const removed = changes.filter(line => line.startsWith('-')).length
  return <details className="evidence-diff">
    <summary>{label}{path && ' · ' + path} <span>+{added} −{removed}{truncated && ' · 预览'}</span></summary>
    <pre>{lines.map((line, index) => <span key={index} className={
      line.startsWith('+') ? 'diff-add' : line.startsWith('-') ? 'diff-remove' : undefined
    }>{line}{'\n'}</span>)}</pre>
    {truncated && <small>仅展示冻结时保存的差异预览</small>}
  </details>
}
