import { useRef } from 'react';
import './welcome.css';

// Orthographic drawing of a terminal above two layers of source files.
function Blueprint() {
  return <svg className="ve-drawing" viewBox="0 0 600 410" aria-hidden="true">
    <defs>
      <pattern id="ve-hatch" width="5" height="5" patternUnits="userSpaceOnUse">
        <path d="M0 5 5 0" stroke="currentColor" strokeWidth="1" />
      </pattern>
      <linearGradient id="ve-screen" x2=".85" y2=".85">
        <stop stopColor="#4773fe"/><stop offset="1" stopColor="#183ecb"/>
      </linearGradient>
    </defs>
    <g fill="none" stroke="currentColor" strokeWidth="1">
      <path strokeDasharray="4 5" opacity=".55" d="M12 213 376 410M70 373 560 104M112 48V331M474 26V342M42 119 540 390M48 283 526 23"/>
      <ellipse cx="301" cy="237" rx="274" ry="101" transform="rotate(-17 301 237)" opacity=".42"/>
      <path d="M39 229h20m-10-10v20M505 60h20m-10-10v20M436 363h18m-9-9v18M91 91h16m-8-8v16"/>
    </g>
    <g stroke="currentColor" strokeWidth="2" strokeLinejoin="round">
      <path fill="url(#ve-hatch)" stroke="none" d="m105 279 181-99 214 113-182 102Z"/>
      {[0,-26].map(y => <g key={y} transform={'translate(0 '+y+')'}>
        <path fill="#c3d3ff" d="m106 251 211 111 177-97v10l-177 98-211-112Z"/>
        <path fill="#fff" d="m106 251 179-97 209 111-177 97Z"/>
        <path fill="#e2eaff" d="m142 252 144-78 170 91-141 76Z"/>
        <path d="M317 362v11m17-35 126-69" />
      </g>)}
      <g className="ve-terminal">
        <path fill="#c3d3ff" d="m165 22 16-8 234 122v166l-16 9-234-123Z"/>
        <g transform="matrix(1 .52 0 1 165 22)">
          <rect width="234" height="167" rx="6" fill="#fff"/>
          <path d="M0 24h234M178 12h38" />
          {[13,25,37].map(x => <circle key={x} cx={x} cy="12" r="2.7" fill="currentColor"/>)}
          <rect x="9" y="33" width="216" height="125" fill="url(#ve-screen)"/>
          <path stroke="#fff" strokeWidth="8" fill="none" d="m85 75-26 20 26 20m64-40 26 20-26 20m-19-54-26 69"/>
        </g>
        <path d="m400 144 15-8"/>
      </g>
      <g transform="matrix(1 -.54 0 1 392 171)">
        <rect x="6" y="5" width="116" height="85" rx="5" fill="currentColor"/>
        <rect width="116" height="85" rx="5" fill="white"/>
        <path strokeWidth="5" d="M14 18h32m6 0h16M25 34h74M25 50h38m5 0h16M14 66h31"/>
      </g>
      <g transform="matrix(1 .52 0 1 86 131)">
        <rect width="65" height="65" rx="8" fill="#fff"/>
        <path strokeWidth="6" fill="none" d="m15 33 12 12 23-27"/>
      </g>
      <circle cx="541" cy="143" r="5" fill="currentColor"/>
      <circle cx="127" cy="352" r="6" fill="white"/>
    </g>
  </svg>;
}

export default function Welcome() {
  const help = useRef<HTMLDialogElement>(null);
  return <div className="ve-cover">
    <header><strong><img alt="" width="27" height="27" src="/favicon.svg"/>VibeEval</strong>
      <button type="button" onClick={() => help.current?.showModal()}>使用说明 <span aria-hidden="true">?</span></button>
    </header>
    <main>
      <section className="ve-intro">
        <div><h1>Vibe<em>Eval</em></h1><p>AI 辅助编程能力考核平台</p></div>
        <Blueprint/>
      </section>
      <nav aria-label="选择身份">
        {[
          ['/admin/r2', 'EXAMINER', '考官入口', '登录后出题、组卷、管理房间和阅卷'],
          ['/entry?mode=r2', 'CANDIDATE', '考生入口', '使用入场凭证参加考试，或恢复作答'],
        ].map(([url, role, title, description]) => <a key={role} href={url}>
          <small aria-hidden="true">{role}</small><strong>{title}</strong><span>{description}</span>
          <svg aria-hidden="true" viewBox="0 0 48 48" fill="none"><path d="M10 38 37 11M11 11h26v26" stroke="currentColor" strokeWidth="3"/></svg>
        </a>)}
      </nav>
    </main>
    <dialog ref={help} aria-labelledby="guide-title">
      <h2 id="guide-title">使用说明</h2>
      <h3>考官</h3><p>使用考官账号登录。在考试房间中创建试卷，生成凭证后，将入场信息单独发给对应考生。</p>
      <h3>考生</h3><p>首次入场请使用考官发给你的凭证。恢复作答时，请用原设备和浏览器重新进入考生入口，保留本站数据。</p>
      <form method="dialog"><button>返回首页</button></form>
    </dialog>
  </div>;
}
