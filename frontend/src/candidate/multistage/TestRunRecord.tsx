import { isReviewTestSample } from './testRun'

type Props = {
  data: Record<string, unknown>
  at: number
  received?: boolean
  expanded?: boolean
  toggleDetails?: () => void
  unfinished?: boolean
}

function outcome(data: Record<string, unknown>) {
  if (data.status === 'started') return '测试已开始'
  if (data.status === 'timed_out') return '测试超时'
  if (data.status === 'completed' && data.exit_code === 0) return '测试通过'
  if (data.status === 'failed' && data.exit_code == null && data.error_code) return '测试执行出错'
  if (data.status === 'failed' || (data.status === 'completed' && typeof data.exit_code === 'number')) return '测试未通过'
  return '测试运行'
}

const labels: Record<string, string> = {
  run_id: '运行编号', code_version: '代码版本', command: '测试命令',
  error_code: '错误代码', timed_out: '超时', evidence_recorded: '已记录',
  status: '运行状态',
}

export function TestRunRecord({ data, at, received, expanded, toggleDetails, unfinished }: Props) {
  const sample = isReviewTestSample(data)
  const label = sample ? '测试未执行' : outcome(data)
  const date = new Date(at)
  const output = typeof data.output === 'string' ? data.output : ''
  const fields = Object.entries(data).filter(([key, value]) =>
    value != null && !['output', 'output_truncated', 'exit_code'].includes(key)
    && (key !== 'status' || label === '测试运行') && (key !== 'timed_out' || value === true))
  return <section className="test-run-record" aria-label="测试运行">
    <header data-passed={label === '测试通过'} data-outcome={label}>
      <strong>{label}</strong>
      {!sample && typeof data.exit_code === 'number' && <span>退出码 {data.exit_code}</span>}
      {Number.isFinite(date.getTime()) && <time dateTime={date.toISOString()} title={(received ? '本机收到结果' : '操作记录时间') + ' · ' + date.toLocaleString()}>
        {received && '收到 '}{date.toLocaleTimeString('zh-CN', { hour12: false })}
      </time>}
    </header>
    {sample && <p className="r2-muted">预览服务只返回了示例输出。</p>}
    {!sample && output && <pre className="test-transcript" tabIndex={0} aria-label="测试输出">{output}</pre>}
    {!sample && !output && typeof data.exit_code === 'number' && <p className="r2-muted">无输出</p>}
    {data.output_truncated === true && <p className="r2-muted">输出已截断</p>}
    {data.evidence_recorded === false && <p>阶段已关闭，结果未进入冻结证据。</p>}
    {unfinished && <p className="r2-unfinished">截止时未完成</p>}
    {!sample && fields.length > 0 && <details open={expanded}>
      <summary onClick={toggleDetails ? event => { event.preventDefault(); toggleDetails() } : undefined}>技术详情</summary>
      <dl>{fields.map(([key, value]) => <div key={key}><dt>{labels[key] ?? key}</dt>
        <dd>{typeof value === 'boolean' ? (value ? '是' : '否') : (typeof value === 'object' ? JSON.stringify(value) : String(value))}</dd>
      </div>)}</dl>
    </details>}
  </section>
}
