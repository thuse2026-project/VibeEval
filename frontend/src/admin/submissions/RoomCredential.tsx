import { useRef, useState } from 'react';
import { WorkspaceIcon } from '../../shared/components/WorkspaceIcon';
import { minute, type Creation } from './roomModel';

export default function RoomCredential({ value, onClose, created }: {
  value: Creation; onClose: () => void; created: boolean;
}) {
  const [notice, setNotice] = useState('');
  const [manual, setManual] = useState('');
  const input = useRef<HTMLTextAreaElement>(null);
  const entry = new URL(value.entry_url, location.origin).href;
  const full = [entry, '入场凭证：' + value.token, '截止：' + minute(value.room.admission_expires_at)].join('\n');

  async function copy(all: boolean) {
    const message = all ? full : value.token;
    if (!message) return;
    setNotice('');
    try {
      await navigator.clipboard.writeText(message);
      setManual('');
      setNotice(all ? '已复制入场信息' : '已复制凭证');
    } catch {
      setManual(message);
      requestAnimationFrame(() => { input.current?.focus(); input.current?.select(); });
    }
  }

  return <section className="room-credential" aria-label="考生入场信息">
    <div className="credential-heading">
      <strong>{created ? '房间已创建' : '入场凭证'} · {value.room.candidate_name}</strong>
      <button type="button" className="tool-action" onClick={onClose} aria-label="收起入场凭证" title="收起入场凭证"><WorkspaceIcon name="close" /></button>
    </div>
    {value.token ? <>
      <code>{value.token}</code>
      <div className="credential-actions">
        <button type="button" className="flow-primary" onClick={() => void copy(true)}><WorkspaceIcon name="copy" />复制入场信息</button>
        <button type="button" onClick={() => void copy(false)}>复制凭证</button>
        <a href={value.entry_url} target="_blank" rel="noopener noreferrer">打开考生入口 <span aria-hidden="true">↗</span></a>
      </div>
      {notice && <p role="status">{notice}</p>}
      {manual && <label className="manual-copy">无法自动复制，请手动复制下方内容。
        <textarea aria-label="手动复制入场信息" ref={input} readOnly rows={3} value={manual} />
      </label>}
    </> : <p role="status">这间房间已入场或已过期，凭证不再可用。</p>}
  </section>;
}
