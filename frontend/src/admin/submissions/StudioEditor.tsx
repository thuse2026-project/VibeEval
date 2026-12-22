import { useEffect, useRef, useState } from 'react';
import { WorkspaceIcon } from '../../shared/components/WorkspaceIcon';
import type { Detail, Document, Save } from './studioModel';

type Props = { detail: Detail; save: Save; close: () => void; pending: boolean; error: string };

const show = (value: unknown) => JSON.stringify(value, null, 2);
export default function StudioEditor({ detail, save, close, pending, error }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const base = detail.content.document!;
  const [doc, setDoc] = useState<Document>(base);
  const [selected, setSelected] = useState(0);
  const [advanced, setAdvanced] = useState('');
  const [invalid, setInvalid] = useState('');
  const dirty = !!advanced || doc !== base;

  useEffect(() => {
    const control = dialog.current!;
    control.showModal();
    return () => control.close();
  }, []);
  useEffect(() => {
    if (!dirty) return;
    function warn(e: BeforeUnloadEvent) { e.preventDefault(); e.returnValue = true; }
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [dirty]);

  function exit() {
    if (!pending && (!dirty || window.confirm('尚有未保存的修改，确认放弃吗？'))) close();
  }
  function raw() {
    if (!advanced) return { document: doc, variants: detail.content.variants };
    const body = JSON.parse(advanced);
    if (!body?.document?.questions || !body.variants) throw new Error();
    return { document: body.document, variants: body.variants };
  }
  async function submit() {
    setInvalid('');
    try { if (await save(raw())) close(); }
    catch { setInvalid('请检查 JSON 的引号、逗号、document 和 variants 字段。'); }
  }
  const q = doc.questions[selected - 1];
  function change(patch: Partial<typeof q>) {
    setDoc({ ...doc, questions: doc.questions.map((x, i) => i === selected - 1 ? { ...x, ...patch } : x) });
  }

  return <dialog ref={dialog} aria-labelledby="studio-edit" className="studio-editor"
    onCancel={e => { e.preventDefault(); exit(); }}>
    <header className="studio-row"><h2 id="studio-edit">编辑草稿 · 第 {detail.revision} 版</h2>
      <button type="button" disabled={pending} onClick={exit} aria-label="关闭编辑"><WorkspaceIcon name="close" /></button>
    </header>
    <div className="studio-editor-body">
      {advanced ? <label>完整材料与对照实现
        <small>允许修改试考答案、检查步骤、代码对照和证据。源码快照、时长和权限请在工作台重新确认。</small>
        <textarea spellCheck={false} rows={22} className="studio-mono" value={advanced} onChange={e => setAdvanced(e.target.value || ' ')} />
      </label> : <>
        <div className="studio-switch" role="group" aria-label="选择编辑部分">
          {['探索或编程', ...doc.questions.map((_, i) => '第 ' + (i + 1) + ' 问')].map((name, i) =>
            <button key={i} onClick={() => setSelected(i)} aria-pressed={selected === i}>{name}</button>)}
        </div>
        {!selected ? <>
          <label>题目名称<input maxLength={120} value={doc.title} onChange={e => setDoc({ ...doc, title: e.target.value })} /></label>
          <label>第一阶段公开材料<textarea rows={12} value={doc.first} onChange={e => setDoc({ ...doc, first: e.target.value })} /></label>
        </> : <>
          <label>小问标题<input maxLength={120} value={q.title} onChange={e => change({ title: e.target.value })} /></label>
          <label>第二阶段题干<textarea rows={4} value={q.body} onChange={e => change({ body: e.target.value })} /></label>
          <h3><WorkspaceIcon name="lock" /> 仅考官与评分服务可见</h3>
          <label>参考结论与等价解释<textarea rows={5} value={q.reference} onChange={e => change({ reference: e.target.value })} /></label>
          {doc.kind !== 'code_review' && <label>试考作答<textarea rows={4} value={q.sample ?? ''} maxLength={1500} onChange={e => change({ sample: e.target.value })} /></label>}
          {q.findings?.map((finding, i) => <fieldset key={i}><legend>试考发现 {i + 1}</legend>
            {Object.entries({ location: '位置', trigger: '触发条件', actual: '实际行为', expected: '正确行为', cause: '根因' }).map(([k, label]) =>
              <label key={k}>{label}<textarea rows={2} value={finding[k]} onChange={e => change({
                findings: q.findings?.map((v, j) => j === i ? { ...v, [k]: e.target.value } : v),
              })} /></label>)}
          </fieldset>)}
          <h3>评分项 · 共 {q.marks.reduce((sum, m) => sum + m.points, 0)} 分</h3>
          {q.marks.map((mark, i) => <div className="studio-mark-editor" key={mark.key}>
            <label>第 {i + 1} 项<input type="number" min={1} max={100} value={mark.points} onChange={e => change({
              marks: q.marks.map((m, j) => j === i ? { ...m, points: Number(e.target.value) } : m),
            })} /></label>
            <label>具体判分依据<textarea rows={2} value={mark.anchor} onChange={e => change({
              marks: q.marks.map((m, j) => j === i ? { ...m, anchor: e.target.value } : m),
            })} /></label>
          </div>)}
        </>}
        <button className="studio-text" onClick={() => setAdvanced(show(raw()))}>高级编辑 · 测试、补丁与证据 JSON</button>
      </>}
    </div>
    {(error || invalid) && <p className="studio-problem" role="alert">{invalid || error}</p>}
    <footer className="studio-row"><small>保存后生成新修订，{detail.discussions && detail.content.preliminary?.verdict === '通过' ? '自动重新验证' : '需要重新验证'}。</small>
      <div><button disabled={pending} onClick={exit}>取消</button>
        <button className="studio-primary" disabled={!dirty || pending} onClick={() => void submit()}>保存修改</button></div>
    </footer>
  </dialog>;
}
