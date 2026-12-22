import { useEffect, useState } from 'react';
import { ApiError } from '../../shared/api';
import { EvidenceCard } from './EvidenceCard';
import type { Evidence, EvidencePage } from './reviewModel';
import { request } from './roomModel';

// The conversation API has no editor or test events. Keep its filters separate
// and page through the sealed evidence using the server's unfiltered cursor.
export default function CandidateActivity({ receipt, onExpired }: { receipt: string; onExpired: () => void }) {
  const [items, setItems] = useState<Evidence[]>([]);
  const [cursor, setCursor] = useState<number | null>(0);
  const [page, setPage] = useState({ after: 0 });
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState('');

  useEffect(() => {
    let active = true;
    setBusy(true);
    setError('');
    void request<EvidencePage>(`submissions/${encodeURIComponent(receipt)}/four-stage/evidence?after=${page.after}`)
      .then(value => {
        if (!active) return;
        const manual = value.items.filter(e => e.actor === 'candidate' && ['edit', 'test_run', 'terminal', 'command'].includes(e.kind));
        setItems(old => [...old, ...manual]);
        setCursor(value.next_cursor);
      }).catch(e => {
        if (!active) return;
        if (e instanceof ApiError && e.status === 401) onExpired();
        else setError(e instanceof Error ? e.message : '读取编程记录失败');
      }).finally(() => { if (active) setBusy(false); });
    return () => { active = false; };
  }, [onExpired, page, receipt]);

  return <section className="candidate-activity">
    <h3>考生编程操作</h3>
    {items.map(item => <EvidenceCard key={item.id} event={item} busy={busy} />)}
    {!items.length && !error && !busy && <p className="flow-note">
      {cursor == null ? '没有保存的手动编辑、命令或测试记录。' : '已读取的操作中没有考生手动编辑、命令或测试。'}
    </p>}
    {busy && <p role="status">正在读取编程操作…</p>}
    {error && <p role="alert">{error}</p>}
    {cursor !== null && !busy && <button onClick={() => setPage({ after: cursor })}>
      {error ? '重新读取编程操作' : '加载更多编程操作'}
    </button>}
  </section>;
}
