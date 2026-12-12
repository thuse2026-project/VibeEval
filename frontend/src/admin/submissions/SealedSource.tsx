import { memo, useMemo, useState, type CSSProperties } from 'react';
import { EvidenceDiff } from '../../shared/components/EvidenceDiff';
import type { SealedChange } from './reviewModel';
import './sealed-source.css';

type FileRecord = { path: string; content: string };
type Props = {
  files: FileRecord[];
  changes?: SealedChange[] | null;
  hash?: string;
  path: string;
  setPath: (path: string) => void;
};

// Keep newlines as text so selecting or copying the code never includes the gutter.
const SourceText = memo(function SourceText({ file, wrap }: { file: FileRecord; wrap: boolean }) {
  const lines = useMemo(() => {
    // A large generated file can have millions of short lines. Keep it readable as a single text node.
    if (file.content.length > 512_000) return null;
    const chunks = file.content.split(/(?<=\n)/);
    return chunks.length > 5000 ? null : chunks;
  }, [file.content]);
  return <pre className="review-code" data-wrap={wrap} tabIndex={0} aria-label={file.path}
    style={{ '--number-width': (String(lines?.length ?? 0).length + 1) + 'ch' } as CSSProperties}>
    {lines ? lines.map((text, i) => <span data-line={i + 1} key={i}>{text}</span>) : file.content}
  </pre>;
});

export function SealedSource({ files, changes, hash, path, setPath }: Props) {
  const [wrap, setWrap] = useState(false);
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
      <label><input type="checkbox" checked={wrap} onChange={event => setWrap(event.target.checked)} />自动换行</label>
      {hash && <details className="review-hash"><summary>代码摘要</summary><code>{hash}</code></details>}
    </div>
    {change?.diff ? <EvidenceDiff key={file.path} diff={change.diff}
      label="与初始代码对比" truncated={!!change.truncated} /> : change?.truncated
      ? <p className="flow-note">文件较长，仅展示封存原文。</p> : null}
    {changes === null && <p className="flow-note">当前无法核实初始版本，仅展示封存原文。</p>}
    <SourceText key={'source:' + file.path} file={file} wrap={wrap} />
  </div>;
}
