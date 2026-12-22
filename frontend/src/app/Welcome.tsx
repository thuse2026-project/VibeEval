import { BrandIcon } from '../shared/components/BrandIcon';
import { AppearanceSettings } from '../shared/components/CandidateAppearance';
import { WorkspaceIcon } from '../shared/components/WorkspaceIcon';
import { useRef } from 'react';
import './welcome.css';

export default function Welcome() {
  const help = useRef<HTMLDialogElement>(null);
  return <div className="ve-cover">
    <header className="ve-bar">
      <strong><BrandIcon />VibeEval</strong>
      <div className="ve-tools">
        <button type="button" onClick={() => help.current?.showModal()}>使用说明</button>
        <AppearanceSettings />
      </div>
    </header>
    <main className="ve-cover-main">
      <section className="ve-gateway">
        <div className="ve-intro">
          <h1>VibeEval</h1>
          <p>AI 辅助编程能力考核平台</p>
        </div>
        <nav aria-label="选择身份" className="ve-roles">
          <a href="/admin/r2" className="ve-role ve-examiner">
            <WorkspaceIcon name="clipboard" />
            <strong>考官入口</strong>
          </a>
          <a href="/entry?mode=r2" className="ve-role ve-candidate">
            <WorkspaceIcon name="edit" />
            <strong>考生入口</strong>
          </a>
        </nav>
      </section>
    </main>
    <dialog ref={help} aria-labelledby="guide-title">
      <h2 id="guide-title">使用说明</h2>
      <h3>考官</h3><p>使用考官账号登录。在考试房间中创建试卷，生成凭证后，将入场信息单独发给对应考生。</p>
      <h3>考生</h3><p>首次入场请使用考官发给你的凭证。恢复作答时，请用原设备和浏览器重新进入考生入口，保留本站数据。</p>
      <form method="dialog"><button>返回首页</button></form>
    </dialog>
  </div>;
}
