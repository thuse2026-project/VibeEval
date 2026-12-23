import { useState, type FormEvent } from 'react';
import { api, type Examiner } from '../../shared/api';

export default function Login({ onLogin, notice }: { onLogin: (user: Examiner) => void; notice: string }) {
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [showPassword, setShowPassword] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    if (!username.trim() || !password) { setError('请输入账号和密码。'); return; }
    setBusy(true);
    setError('');
    try { onLogin(await api<Examiner>('login', { username: username.trim(), password })); }
    catch (failure) { setError((failure as Error).message); }
    finally { setBusy(false); }
  }

  return <section className="entry-form examiner-login" aria-labelledby="login-title">
    <h1 id="login-title">考官登录</h1>
    <p className="flow-intro">登录后可组卷、管理考试和评阅答卷。</p>
    {notice && <p className="flow-note" role="status">{notice}</p>}
    <form onSubmit={submit}>
      <label htmlFor="username">账号</label>
      <input id="username" name="username" autoComplete="username" required maxLength={64}
        value={username} onChange={event => setUsername(event.target.value)} placeholder="请输入考官账号" disabled={busy} />
      <label htmlFor="password">密码</label>
      <div className="examiner-password">
        <input id="password" name="password" type={showPassword ? 'text' : 'password'} autoComplete="current-password"
          required maxLength={128} value={password} onChange={event => setPassword(event.target.value)}
          placeholder="请输入密码" disabled={busy} aria-describedby={error ? 'login-error' : undefined} />
        <button type="button" className="flow-link" onClick={() => setShowPassword(!showPassword)}
          aria-label={showPassword ? '隐藏密码' : '显示密码'} aria-pressed={showPassword}>{showPassword ? '隐藏' : '显示'}</button>
      </div>
      {error && <p id="login-error" className="flow-error" role="alert">{error}</p>}
      <button className="flow-primary" disabled={busy}>{busy ? '正在登录…' : '登录'}</button>
    </form>
    <aside className="entry-help"><p>登录有效期为 3 小时。获取账号请联系项目维护者。</p></aside>
    <a className="flow-link" href="/">返回身份选择</a>
  </section>;
}
