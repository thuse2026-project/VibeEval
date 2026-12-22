import { useEffect, useState } from 'react';
import RoomList from './RoomList';
import RoomComposer from './RoomComposer';
import RoomResult from './RoomResult';
import { composeUrl, loadDraft, removeDraft, roomsPath, saveDraft, type PaperDraft } from './paperDraft';
import { saveRoomView, type RoomMeta, type RoomProps, type Creation } from './roomModel';
import './examiner-rooms.css';

export default function ExaminerRooms({ roomId, ...props }: RoomProps & { roomId: string | null }) {
  const { account, onNavigate } = props;
  const params = new URLSearchParams(location.search);
  const id = params.get('draft');
  const draft = !roomId && id ? loadDraft(account, id) : null;
  const [created, setCreated] = useState<Creation | null>(null);
  const [meta, setMeta] = useState<RoomMeta | null>(null);
  const [error, setError] = useState('');
  useEffect(() => { window.scrollTo(0, 0); }, [id, roomId]);

  function start(custom: boolean, current: RoomMeta) {
    const nextId = crypto.randomUUID();
    const next: PaperDraft = {
      name: '', expiry: '', requestKey: crypto.randomUUID(), fixed: !custom,
      templateVersion: current.current_template?.version,
      selection: { items: [], sameRepository: null },
    };
    try {
      saveDraft(account, nextId, next);
      setError('');
      setMeta(current);
      setCreated(null);
      onNavigate(composeUrl(nextId, 'public'), !!id);
    } catch (e) { setError((e as Error).message); }
  }

  function close(result?: Creation) {
    removeDraft(account, id);
    if (result) saveRoomView(account, null);
    setCreated(result ?? null);
    setMeta(null);
    onNavigate(roomsPath, true);
  }

  if (roomId) return <RoomResult roomId={roomId} {...props} />;
  if (draft && id) return <RoomComposer {...props} key={id} id={id} draft={draft} initialMeta={meta}
    scope={params.get('scope') === 'mine' ? 'mine' : 'public'} onClose={close} />;
  return <RoomList {...props} onStart={start} created={created} onDismiss={() => setCreated(null)}
    notice={id ? '当前标签页没有这份组卷草稿，可以重新创建房间。' : ''} storageError={error} />;
}
