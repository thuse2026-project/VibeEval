import { lazy, Suspense, StrictMode, useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import Login from '../admin/login/Login';
import Welcome from './Welcome';
import Entry from '../candidate/entry/Entry';
import Overview from '../admin/submissions/Overview';
import Detail from '../admin/submissions/Detail';
import StageReview from '../admin/submissions/StageReview';
import { ExaminerHome, ExaminerNav } from '../admin/submissions/ExaminerHome';
import ExaminerRooms from '../admin/submissions/ExaminerRooms';
import QuestionBank from '../admin/submissions/QuestionBank';
import QuestionAuthoring from '../admin/submissions/QuestionAuthoring';
import type { ReviewDraft } from '../admin/submissions/reviewModel';
import { bankPath, clearFilters } from '../admin/submissions/paperDraft';
import { saveRoomView } from '../admin/submissions/roomModel';
import { api, ApiError, setActiveExaminer, type Examiner } from '../shared/api';
import { clearStudioInputs } from '../admin/submissions/studioInput';
import './style.css';
import { AppearanceSettings, CandidateAppearance } from '../shared/components/CandidateAppearance';
import { CandidateFrame } from '../shared/components/CandidateFrame';
import { BrandIcon } from '../shared/components/BrandIcon';
import '../candidate/entry/candidateFlow.css';
import '../admin/examiner.css';

const CandidateWorkspace = lazy(() => import('../candidate/workspace/CandidateWorkspace'));
const MultiStage = lazy(() => import('../candidate/multistage/MultiStage'));
const AuthoringStudio = lazy(() => import('../admin/submissions/AuthoringStudio'));
const FourStageReview = lazy(() => import('../admin/submissions/FourStageReview'));

function App() {
  const [user, setUser] = useState<Examiner | null>(null);
  useLayoutEffect(() => {
    setActiveExaminer(user?.username);
    return () => setActiveExaminer();
  }, [user?.username]);
  const [loading, setLoading] = useState(true);
  const [connectionError, setConnectionError] = useState('');
  const [notice, setNotice] = useState('');
  const [logoutError, setLogoutError] = useState('');
  const [loggingOut, setLoggingOut] = useState(false);
  const [location, setLocation] = useState(() => window.location.pathname + window.location.search);
  const authRequest = useRef(0);
  const unsavedReview = useRef<ReviewDraft | null>(null);
  const [interrupted, setInterrupted] = useState<ReviewDraft | null>(null);
  const rememberReview = useCallback((draft: ReviewDraft | null) => { unsavedReview.current = draft; }, []);
  const clearInterrupted = useCallback(() => setInterrupted(null), []);
  const navigate = useCallback((url: string, replace = false) => {
    // Start grading in its own document so browser Back also triggers the unsaved-review guard.
    if (url.startsWith('/admin/r2/four/')) {
      if (replace) window.location.replace(url);
      else window.location.assign(url);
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
  const path = location.split('?')[0];
  const pathname = path.startsWith('/admin/r2/') ? path.replace(/\/$/, '') : path;
  const search = location.includes('?') ? location.slice(location.indexOf('?')) : '';
  const detailMatch = pathname.match(/^\/admin\/submissions\/([^/]+)$/);
  const detailId = detailMatch?.[1] ?? null;
  const roomHome = (pathname === '/admin' || pathname === '/admin/r2') && !search;
  const stagedAdmin = roomHome || pathname === '/admin/r2' || pathname.startsWith('/admin/r2/');
  useEffect(() => {
    if (!stagedAdmin) return;
    // Do not revive cached admission tokens or editable forms after publication or logout.
    const revalidate = (event: PageTransitionEvent) => { if (event.persisted) window.location.reload(); };
    window.addEventListener('pageshow', revalidate);
    return () => window.removeEventListener('pageshow', revalidate);
  }, [stagedAdmin]);
  const fourId = pathname.match(/^\/admin\/r2\/four\/([^/]+)$/)?.[1] ?? null;
  const roomId = pathname.match(/^\/admin\/r2\/rooms\/([^/]+)$/)?.[1] ?? null;
  const bankAdmin = pathname === bankPath;
  const authoringTask = pathname.match(/^\/admin\/r2\/authoring\/(author_[a-f0-9]{32})$/)?.[1] ?? null;
  const studioId = pathname.match(/^\/admin\/r2\/authoring\/(author_[a-f0-9]{32})\/studio$/)?.[1] ?? null;
  const authoringAdmin = pathname === '/admin/r2/authoring' || authoringTask !== null || studioId !== null;
  const home = roomHome || (pathname === '/admin/r2' && !new URLSearchParams(search).has('draft'));
  const roomAdmin = pathname === '/admin/r2' || pathname === '/admin/r2/rooms' || roomId !== null;
  const stagedId = pathname.match(/^\/admin\/r2\/submissions\/([^/]+)$/)?.[1] ?? null;
  const submissionsAdmin = pathname === '/admin/r2/submissions' || stagedId !== null;
  const source = new URLSearchParams(search).get('source') === 'demo' ? 'demo' : 'live';
  const expireSession = useCallback(() => {
    authRequest.current++;
    setUser(null);
    const draft = unsavedReview.current;
    if (draft) setInterrupted(draft);
    setNotice(draft ? '登录已过期。请在本页用原账号登录，核对未保存的评定。' : '登录已过期，请重新登录。');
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
    let title = '管理首页';
    if (!user) title = '考官登录';
    else if (home) title = '考官工作台';
    else if (roomAdmin && !roomId && new URLSearchParams(search).get('view') === 'review') title = '阅卷';
    else if (roomAdmin) title = roomId ? '考试结果' : new URLSearchParams(search).has('draft') ? '创建房间' : '考试房间';
    else if (bankAdmin) title = '题库';
    else if (authoringAdmin) title = studioId ? '在线命题' : authoringTask ? '出题任务' : '命题工作台';
    else if (fourId) title = '阅卷工作台';
    else if (stagedId || detailId) title = '答卷详情';
    else if (submissionsAdmin) title = '历史答卷与评分';
    else if (stagedAdmin) title = '页面不存在';
    document.title = title + ' · VibeEval';
    if (loading || connectionError || detailId || stagedAdmin) return;
    if (user && pathname === '/admin/login') navigate(search ? `/admin${search}` : '/admin/r2', true);
    else if (!user && pathname !== '/admin/login') navigate(`/admin/login${search}`, true);
  }, [user, loading, connectionError, detailId, stagedAdmin, home, bankAdmin, roomAdmin, roomId, fourId, stagedId, submissionsAdmin, authoringAdmin, authoringTask, studioId, pathname, search, navigate]);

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
    if (unsavedReview.current && !window.confirm('退出会丢失本题尚未保存的评定，确定退出？')) return;
    setLoggingOut(true);
    setLogoutError('');
    try {
      await api('logout', {});
      if (user) {
        saveRoomView(user.username, null);
        saveRoomView(user.username, null, true);
        clearFilters(user.username);
        clearStudioInputs(user.username);
      }
      authRequest.current++; setUser(null);
      clearInterrupted();
      setNotice('已安全退出登录。'); navigate(stagedAdmin ? '/admin/r2' : '/admin/login', true);
    }
    catch (error) {
      if (error instanceof ApiError && error.status === 401) expireSession();
      else setLogoutError((error as Error).message);
    }
    finally { setLoggingOut(false); }
  }

  const content = loading ? <div className="status-panel" role="status">正在确认登录状态…</div>
        : connectionError ? <div className="status-panel"><h1>暂时无法连接服务</h1><p role="alert">{connectionError}</p><button className="primary" onClick={() => void checkSession()}>重新连接</button></div>
        : user ? stagedAdmin
          ? home ? <ExaminerHome key={user.username} account={user.username} onExpired={expireSession} />
            : studioId
            ? <Suspense fallback={<p className="examiner-frame-alert" role="status">正在加载在线命题…</p>}>
              <AuthoringStudio key={[user.username, studioId, search].join(':')} taskId={studioId} search={search}
                account={user.username} onNavigate={navigate} onExpired={expireSession} />
            </Suspense>
            : authoringAdmin
            ? <QuestionAuthoring key={[user.username, authoringTask ?? 'home', new URLSearchParams(search).get('revise')].join(':')}
              taskId={authoringTask} search={search} onNavigate={navigate} onExpired={expireSession} />
            : bankAdmin
            ? <QuestionBank key={user.username} account={user.username} search={search} onNavigate={navigate} onExpired={expireSession} />
            : roomAdmin
            ? <ExaminerRooms key={user.username + ':' + (roomId ?? 'list')} account={user.username} roomId={roomId} onNavigate={navigate} onExpired={expireSession} />
            : fourId ? <Suspense fallback={<p className="examiner-frame-alert" role="status">正在加载阅卷工作台…</p>}>
              <FourStageReview key={user.username + ':' + fourId} sid={fourId} account={user.username}
                onExpired={expireSession} rememberReview={rememberReview} clearInterrupted={clearInterrupted}
                interrupted={interrupted?.account === user.username && interrupted.sid === fourId ? interrupted : null} />
            </Suspense>
            : submissionsAdmin ? <StageReview key={user.username + ':' + (stagedId ?? 'archive')} submissionId={stagedId} search={search} onNavigate={navigate} onExpired={expireSession} />
            : <section className="examiner-rooms unknown-page">
              <h1>页面不存在</h1>
              <p>请检查链接，或从考试房间重新进入。</p>
              <a href="/admin/r2">← 返回考官工作台</a>
            </section>
          : detailId
          ? <Detail key={`${source}:${detailId}`} submissionId={detailId} source={source} search={search}
            onNavigate={navigate} onExpired={expireSession} onLogout={() => void logout()}
            loggingOut={loggingOut} logoutError={logoutError} />
          : <Overview user={user} onExpired={expireSession} onLogout={() => void logout()}
            loggingOut={loggingOut} logoutError={logoutError} search={search} onNavigate={navigate} />
          : <Login notice={notice} onLogin={value => {
            if (value.username !== interrupted?.account || fourId !== interrupted?.sid) clearInterrupted();
            authRequest.current++; setUser(value); setNotice(''); setLogoutError('');
          }} />;

  if (stagedAdmin || !user) return <CandidateFrame
    entryHref="/admin/r2" label={fourId && user ? '阅卷工作台' : '考官工作台'} homeLabel="考官工作台"
    className={`examiner-frame ${user && stagedAdmin && !authoringAdmin ? 'examiner-studio-frame ' : ''}${user ? (fourId ? 'examiner-workspace-frame' : 'examiner-list-frame') : 'examiner-auth-frame'}`}
    actions={user && <div className="examiner-account"><span>{user.name}</span>
      <button type="button" onClick={() => void logout()} disabled={loggingOut}>{loggingOut ? '正在退出…' : '退出'}</button></div>}
  >
    {logoutError && <p className="flow-error examiner-frame-alert" role="alert">{logoutError}</p>}
    {user && stagedAdmin && !home && !fourId && <ExaminerNav account={user.username} path={pathname} search={search} />}
    {content}
  </CandidateFrame>;

  return <div className="shell">
    <header className="topbar"><a className="brand" href="/admin?source=live"><BrandIcon />VibeEval<span className="brand-separator">/</span><span className="brand-context">考核管理</span></a><a className="r2-review-entry" href="/admin/r2">返回考官工作台</a><AppearanceSettings /></header>
    <main className="dashboard-main">{content}</main>
    <footer>VibeEval · 考官管理端</footer>
  </div>;
}

const welcome = window.location.pathname === '/' && !new URLSearchParams(window.location.search).has('mode');
const candidateEntry = window.location.pathname === '/' || window.location.pathname === '/entry' || window.location.pathname === '/entry/';
const workspace = window.location.pathname === '/workspace' || window.location.pathname === '/workspace/';
const multiStage = window.location.pathname === '/r2-workspace';
const loadingWorkspace = <p role="status">正在加载工作台…</p>;
createRoot(document.getElementById('root')!).render(
  <CandidateAppearance legacyWorkspace={workspace}>
    {welcome ? <Welcome /> : candidateEntry ? <Entry /> : multiStage
      ? <Suspense fallback={<CandidateFrame>{loadingWorkspace}</CandidateFrame>}><MultiStage /></Suspense>
      : workspace ? <Suspense fallback={loadingWorkspace}><CandidateWorkspace /></Suspense> : <StrictMode><App /></StrictMode>}
  </CandidateAppearance>
);
