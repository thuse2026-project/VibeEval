import { memo, useEffect, useMemo, useRef, useState, type CSSProperties } from 'react';
import { EvidenceDiff } from '../../shared/components/EvidenceDiff';
import type { SealedChange, SourceTarget } from './reviewModel';
import './sealed-source.css';

type FileRecord = { path: string; content: string };
type Props = {
  files: FileRecord[];
  changes?: SealedChange[] | null;
  hash?: string;
  path: string;
  range?: SourceTarget['range'];
  setPath: (path: string) => void;
};

// Avoid thousands of DOM nodes in a large file. Find just the cited slice.
function offsets(text: string, first: number, last: number) {
  let line = 1;
  let start = 0;
  for (const end of text.matchAll(/\r\n|[\n\r]/g)) {
    const next = end.index + end[0].length;
    if (line === last) return [start, next];
    line++;
    if (line === first) start = next;
  }
  return line === last && text.length && !/[\n\r]$/.test(text) ? [start, text.length] : null;
}

// Keep newlines as text so selecting or copying the code never includes the gutter.
const SourceText = memo(function SourceText({ file, wrap, range }: {
  file: FileRecord; wrap: boolean; range?: SourceTarget['range'];
}) {
  const source = useRef<HTMLPreElement>(null);
  const lines = useMemo(() => {
    if (file.content.length > 512_000) return null;
    const chunks = file.content.split(/(?<=\n)|(?<=\r)(?!\n)/, 5001);
    return chunks.length > 5000 ? null : chunks;
  }, [file.content]);
  const slice = useMemo(() => range && !lines ? offsets(file.content, range.first, range.last) : null,
    [file.content, range, lines]);
  const valid = range && (lines ? range.last <= lines.length && !!file.content : !!slice);
  useEffect(() => {
    if (!source.current || !range) return;
    source.current.focus({ preventScroll: true });
    source.current.scrollLeft = 0;
    const line = source.current.querySelector('[data-cited]') ?? source.current;
    line.scrollIntoView({ block: 'center', inline: 'nearest' });
  }, [range]);
  return <>
    {range && !valid && <p role="status">封存代码中找不到引用行，请核对文件原文。</p>}
    <pre className="review-code" data-wrap={wrap} tabIndex={0} aria-label={file.path} ref={source}
      style={{ '--number-width': (String(lines?.length ?? 0).length + 1) + 'ch' } as CSSProperties}>
      {lines ? lines.map((text, i) => <span data-line={i + 1} key={i}
        data-cited={valid && i + 1 >= range.first && i + 1 <= range.last || undefined}>{text}</span>)
        : slice ? <>{file.content.slice(0, slice[0])}<span data-cited>{file.content.slice(slice[0], slice[1])}</span>{file.content.slice(slice[1])}</>
          : file.content}
    </pre>
  </>;
});

export function SealedSource({ files, changes, hash, path, setPath, range }: Props) {
  const [compact, setCompact] = useState(() => window.matchMedia('(max-width: 600px)').matches);
  const [manualWrap, setManualWrap] = useState<boolean | null>(null);
  const wrap = manualWrap ?? compact;
  useEffect(() => {
    const query = window.matchMedia('(max-width: 600px)');
    const resize = () => setCompact(query.matches);
    query.addEventListener('change', resize);
    return () => query.removeEventListener('change', resize);
  }, []);
  const changed = useMemo(() => new Map(changes?.map(item => [item.path, item])), [changes]);
  // Some older manifests cover only the README. Prefer source without claiming it was edited.
  const file = files.find(f => f.path === path) ?? files.find(f => changed.has(f.path))
    ?? files.find(f => /\.(py|[jt]sx?|go|rs|rb|java|kt|cc|cpp|c|cs|php|sql)$/i.test(f.path))
    ?? files[0];
  if (!file) return <p className="flow-note">本题没有封存文件。</p>;
  const change = changed.get(file.path);
  return <div className="sealed-source">
    <label className="reference-file">查看冻结文件
      <select value={file.path} onChange={event => setPath(event.target.value)}>
        {files.map(item => <option key={item.path} value={item.path}>
          {item.path}{changed.has(item.path) && ' · 已改动'}
        </option>)}
      </select>
    </label>
    <div className="review-source-tools">
      <label><input type="checkbox" checked={wrap} onChange={event => setManualWrap(event.target.checked)} />自动换行</label>
      {hash && <details className="review-hash"><summary>代码摘要</summary><code>{hash}</code></details>}
    </div>
    {change?.diff ? <EvidenceDiff key={file.path} diff={change.diff}
      label="与初始代码对比" truncated={!!change.truncated} /> : change?.truncated
      ? <p className="flow-note">文件较长，仅展示封存原文。</p> : null}
    {changes === null && <p className="flow-note">当前无法核实初始版本，仅展示封存原文。</p>}
    <SourceText key={'source:' + file.path} file={file} wrap={wrap} range={file.path === path ? range : undefined} />
  </div>;
}
