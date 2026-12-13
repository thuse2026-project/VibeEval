import { lazy, Suspense, StrictMode, useCallback, useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import Login from '../admin/login/Login';
import Entry from '../candidate/entry/Entry';
import Overview from '../admin/submissions/Overview';
import Detail from '../admin/submissions/Detail';
import StageReview from '../admin/submissions/StageReview';
import ExaminerRooms from '../admin/submissions/ExaminerRooms';
import QuestionBank from '../admin/submissions/QuestionBank';
import QuestionAuthoring from '../admin/submissions/QuestionAuthoring';
import { bankPath } from '../admin/submissions/paperDraft';
import { api, ApiError, type Examiner } from '../shared/api';
import './style.css';
import { CandidateAppearance } from '../shared/components/CandidateAppearance';
import { CandidateFrame } from '../shared/components/CandidateFrame';
import '../candidate/entry/candidateFlow.css';
import '../admin/examiner.css';

const CandidateWorkspace = lazy(() => import('../candidate/workspace/CandidateWorkspace'));
const MultiStage = lazy(() => import('../candidate/multistage/MultiStage'));
const FourStageReview = lazy(() => import('../admin/submissions/FourStageReview'));

function App() {
  const [user, setUser] = useState<Examiner | null>(null);
  const [loading, setLoading] = useState(true);
  const [connectionError, setConnectionError] = useState('');
  const [notice, setNotice] = useState('');
  const [logoutError, setLogoutError] = useState('');
  const [loggingOut, setLoggingOut] = useState(false);
  const [location, setLocation] = useState(() => window.location.pathname + window.location.search);
  const authRequest = useRef(0);
  const navigate = useCallback((url: string, replace = false) => {
    if (url.startsWith('/admin/r2/four/')) {
      window.location.assign(url);
      return;
    }
    if (replace) window.history.replaceState(null, '', url);
    else window.history.pushState(null, '', url);
    setLocation(window.location.pathname + window.location.search);
  }, []);
  useEffect(() => {
    const onPop = () => setLocation(window.location.pathname + window.location.search);
    window.addEventListener('popstate', onPop);
    return () => window.removeEventListener('popstate', onPop);
  }, []);
  const pathname = location.split('?')[0];
  const search = location.includes('?') ? location.slice(location.indexOf('?')) : '';
  const detailMatch = pathname.match(/^\/admin\/submissions\/([^/]+)$/);
  const detailId = detailMatch?.[1] ?? null;
  const stagedAdmin = pathname === '/admin/r2' || pathname.startsWith('/admin/r2/');
  const fourId = pathname.match(/^\/admin\/r2\/four\/([^/]+)$/)?.[1] ?? null;
  const roomId = pathname.match(/^\/admin\/r2\/rooms\/([^/]+)$/)?.[1] ?? null;
  const bankAdmin = pathname === bankPath;
  const authoringTask = pathname.match(/^\/admin\/r2\/authoring\/(author_[a-f0-9]{32})$/)?.[1] ?? null;
  const authoringAdmin = pathname === '/admin/r2/authoring' || authoringTask !== null;
  const homeAdmin = pathname === '/admin/r2' || (pathname === '/admin' && !search);
  const roomAdmin = pathname === '/admin/r2/rooms' || roomId !== null;
  const stagedId = pathname.match(/^\/admin\/r2\/submissions\/([^/]+)$/)?.[1] ?? null;
  const submissionsAdmin = pathname === '/admin/r2/submissions' || stagedId !== null;
  const pageTitle = homeAdmin ? '考官工作台' : authoringTask ? '出题任务' : authoringAdmin ? '出题任务列表' : bankAdmin ? '题库'
    : roomId ? '房间详情' : roomAdmin ? '考试房间' : fourId ? '逐题阅卷'
    : stagedId || detailId ? '答卷详情' : submissionsAdmin ? '历史答卷' : stagedAdmin ? '页面不存在' : '管理首页';
  const source = new URLSearchParams(search).get('source') === 'demo' ? 'demo' : 'live';
  const expireSession = useCallback(() => {
    authRequest.current++;
    setUser(null);
    setNotice('登录已过期，请重新登录。');
  }, []);

  const checkSession = useCallback(async () => {
    const request = ++authRequest.current;
    setLoading(true);
    setConnectionError('');
    try {
      const examiner = await api<Examiner>('me');
      if (request === authRequest.current) setUser(examiner);
    }
    catch (error) {
      if (request !== authRequest.current) return;
      setUser(null);
      if (!(error instanceof ApiError && error.status === 401)) setConnectionError((error as Error).message);
    } finally { if (request === authRequest.current) setLoading(false); }
  }, []);

  useEffect(() => { void checkSession(); }, [checkSession]);
  useEffect(() => {
    document.title = user ? pageTitle + ' · VibeEval' : '考官登录 · VibeEval';
    if (loading || connectionError || detailId || stagedAdmin) return;
    if (user && pathname === '/admin/login') navigate(search ? `/admin${search}` : '/admin/r2', true);
    else if (!user && pathname !== '/admin/login') navigate(`/admin/login${search}`, true);
  }, [user, loading, connectionError, detailId, stagedAdmin, pageTitle, pathname, search, navigate]);

  useEffect(() => {
    if (!user) return;
    let cancelled = false;
    const expiresIn = Math.max(0, user.expires_at - user.server_time) * 1000;
    const started = performance.now();
    const expire = expireSession;
    const timer = window.setTimeout(expire, expiresIn);
    async function onFocus() {
      if (performance.now() - started >= expiresIn) { expire(); return; }
      try {
        const refreshed = await api<Examiner>('me');
        if (!cancelled) setUser(refreshed);
      }
      catch (error) {
        if (!cancelled && error instanceof ApiError && error.status === 401) expire();
      }
    }
    window.addEventListener('focus', onFocus);
    return () => { cancelled = true; window.clearTimeout(timer); window.removeEventListener('focus', onFocus); };
  }, [user, expireSession]);

  async function logout() {
    setLoggingOut(true);
    setLogoutError('');
    try {
      await api('logout', {}); authRequest.current++; setUser(null);
      setNotice('已安全退出登录。'); navigate('/admin/login', true);
    }
    catch (error) { setLogoutError((error as Error).message); }
    finally { setLoggingOut(false); }
  }

  const content = loading ? <div className="status-panel" role="status">正在确认登录状态…</div>
        : connectionError ? <div className="status-panel"><h1>暂时无法连接服务</h1><p role="alert">{connectionError}</p><button className="primary" onClick={() => void checkSession()}>重新连接</button></div>
        : user ? homeAdmin
          ? <section className="examiner-home">
              <h1>考官工作台</h1>
              <nav aria-label="考官功能">
                <a href="/admin/r2/rooms" aria-labelledby="examiner-home-review">
                  <strong id="examiner-home-review">阅卷</strong>
                  <span>查看考试房间、考生答卷和评分结果</span>
                </a>
                <a href="/admin/r2/authoring" aria-labelledby="examiner-home-authoring">
                  <strong id="examiner-home-authoring">出题</strong>
                  <span>创建出题任务、导入题目和查看题库</span>
                </a>
              </nav>
            </section>
          : stagedAdmin
          ? authoringAdmin
            ? <QuestionAuthoring key={user.username + ':' + (authoringTask ?? 'home')} taskId={authoringTask} search={search} onNavigate={navigate} onExpired={expireSession} />
            : bankAdmin
            ? <QuestionBank key={user.username} account={user.username} search={search} onNavigate={navigate} onExpired={expireSession} />
            : roomAdmin
            ? <ExaminerRooms key={user.username + ':' + (roomId ?? new URLSearchParams(search).get('draft') ?? 'list')} account={user.username} roomId={roomId} onNavigate={navigate} onExpired={expireSession} />
            : fourId ? <Suspense fallback={<p className="examiner-frame-alert" role="status">正在加载阅卷工作台…</p>}>
              <FourStageReview key={fourId} sid={fourId} onExpired={expireSession} />
            </Suspense>
            : submissionsAdmin ? <StageReview submissionId={stagedId} search={search} onNavigate={navigate} onExpired={expireSession} />
            : <section className="status-panel"><h1>页面不存在</h1><a href="/admin/r2">返回考官工作台</a></section>
          : detailId
          ? <Detail key={`${source}:${detailId}`} submissionId={detailId} source={source} search={search}
            onNavigate={navigate} onExpired={expireSession} onLogout={() => void logout()}
            loggingOut={loggingOut} logoutError={logoutError} />
          : <Overview user={user} onExpired={expireSession} onLogout={() => void logout()}
            loggingOut={loggingOut} logoutError={logoutError} search={search} onNavigate={navigate} />
          : <Login notice={notice} onLogin={value => {
            authRequest.current++; setUser(value); setNotice(''); setLogoutError('');
          }} />;

  if (homeAdmin || stagedAdmin || !user) return <CandidateFrame
    entryHref="/admin/r2" label={fourId && user ? '阅卷工作台' : '考官工作台'} homeLabel="考官工作台"
    className={`examiner-frame ${user ? (fourId ? 'examiner-workspace-frame' : 'examiner-list-frame') : 'examiner-auth-frame'}`}
    actions={user && <div className="examiner-account"><span>{user.name}</span>
      <button type="button" onClick={() => void logout()} disabled={loggingOut}>{loggingOut ? '正在退出…' : '退出'}</button></div>}
  >
    {logoutError && <p className="flow-error examiner-frame-alert" role="alert">{logoutError}</p>}
    {content}
  </CandidateFrame>;

  return <div className="shell">
    <header className="topbar"><a className="brand" href="/admin">VibeEval<span className="brand-separator">/</span><span className="brand-context">考核管理</span></a><a className="r2-review-entry" href="/admin/r2">返回考官工作台</a></header>
    <main className="dashboard-main">{content}</main>
    <footer>VibeEval · 考官管理端</footer>
  </div>;
}

const candidateEntry = window.location.pathname === '/' || window.location.pathname === '/entry' || window.location.pathname === '/entry/';
const workspace = window.location.pathname === '/workspace' || window.location.pathname === '/workspace/';
const multiStage = window.location.pathname === '/r2-workspace';
const loadingWorkspace = <p role="status">正在加载工作台…</p>;
createRoot(document.getElementById('root')!).render(
  candidateEntry || multiStage ? <CandidateAppearance>
    {candidateEntry ? <Entry /> : <Suspense fallback={<CandidateFrame>{loadingWorkspace}</CandidateFrame>}><MultiStage /></Suspense>}
  </CandidateAppearance> : workspace ? <Suspense fallback={loadingWorkspace}><CandidateWorkspace /></Suspense> : <StrictMode><CandidateAppearance><App /></CandidateAppearance></StrictMode>
);
