// Two isometric scenes share a drafting grid and the same projection.
export default function DeskArt({ room = false }: { room?: boolean }) {
  const id = room ? 'room-art' : 'paper-art';
  return <svg className="desk-art" viewBox="0 0 280 300" aria-hidden="true" focusable="false">
    <defs>
      <pattern id={id} width="44" height="24" patternUnits="userSpaceOnUse">
        <path d="M0 0 44 24M44 0 0 24" stroke="currentColor" strokeWidth=".65" fill="none" />
      </pattern>
      <linearGradient id={id+'-light'} x2="0.8" y2="1">
        <stop stopColor="#fff" /><stop offset="1" stopColor={room ? '#93edda' : '#b7ceff'} />
      </linearGradient>
      <linearGradient id={id+'-edge'} x2="0.2" y2="1">
        <stop stopColor={room ? '#24c9ac' : '#8aaeff'} /><stop offset="1" stopColor={room ? '#10696f' : '#3146b8'} />
      </linearGradient>
    </defs>
    <path fill={'url(#'+id+')'} opacity=".21" d="M0 0h280v300H0z" />
    <g fill="none" stroke="currentColor" opacity=".65" strokeDasharray="3 5">
      <path d="M44 84v132l110 60 110-60V60L154 0M220 36v168L44 108M88 60l154 84" />
    </g>
    <g strokeLinejoin="round" strokeLinecap="round">
      {room ? <>
        <path fill="#125563" opacity=".16" d="m46 201 117-63 112 60-118 65z" />
        {[0,1,2,3].map(n => <g key={n} transform={'translate('+(n*18)+' '+(-n*19)+')'}>
          <path fill="#137980" d="m51 213 79 43v11l-79-43z" />
          <path fill="#25b8a3" d="m130 256 58-31v10l-58 32z" />
          <path fill="url(#room-art-light)" stroke="#fff" d="m51 213 58-32 79 44-58 31z" />
        </g>)}
        <g className="art-float">
          <path fill="#0b5263" d="M119 146V48l77 42v98z" />
          <path fill="url(#room-art-edge)" d="M119 48 139 37l77 42v98l-20 11V90z" />
          <path fill="#f5fffb" d="M119 48 139 37l77 42-20 11z" />
          <path fill="url(#room-art-light)" d="M129 151V65l57 31v86z" />
          <path fill="#179987" d="M129 65 77 92v87l52-28z" />
          <path fill="url(#room-art-edge)" stroke="#e3fffa" d="m124 68-47 24v87l47-25z" />
          <circle fill="#fff" cx="88" cy="132" r="3.5" />
          <path fill="none" stroke="#10706e" strokeWidth="3.5" d="m145 119 8 12 16-16" />
        </g>
      </> : <>
        {[2,1,0].map(n => <g key={n} className={n ? '' : 'art-float'} transform={'translate(0 '+(n*35)+')'}>
          <path fill="#16287b" opacity=".48" d="m44 120 89-50 125 68-89 50z" />
          <path fill="url(#paper-art-edge)" stroke="#abcaff" d="m44 107 89-49 125 68v9l-89 49-125-68z" />
          <path fill={n ? '#638bfa' : 'url(#paper-art-light)'} stroke="white" d="m44 107 89-49 125 68-89 49z" />
          <path fill="#eaf2ff" d="M44 107v9l125 68v-9z" />
          {!n && <g transform="matrix(.94 .51 -.94 .51 133 72)" fill="#4261d6">
            <rect width="36" height="8" rx="3" />
            <path stroke="#8ca8f4" strokeWidth="4" d="M0 21h103M0 33h66M0 45h83M0 57h52" />
            <rect x="78" y="38" width="32" height="26" rx="4" />
            <path stroke="white" fill="none" strokeWidth="3" d="m89 47-5 5 5 5m10-10 5 5-5 5m-4-12-3 14" />
          </g>}
        </g>)}
        <path fill="#d2ffdf" d="M207 26q3 23 22 26-19 3-22 26-3-23-22-26 19-3 22-26M65 55q2 13 14 15-12 2-14 15-2-13-14-15 12-2 14-15" />
      </>}
    </g>
  </svg>;
}
