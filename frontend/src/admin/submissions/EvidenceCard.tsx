import { EvidenceDiff } from "../../shared/components/EvidenceDiff";
import { renderMarkdown } from "../../shared/markdown";
import type { Evidence } from "./reviewModel";
import "./evidence-card.css";

const eventLabels: Record<string, string> = {
  message: "消息", approval: "审批", command: "执行命令", edit: "文件改动",
  terminal: "终端记录", test_run: "运行测试",
};
const actorLabels: Record<string, string> = { candidate: "考生", agent: "Agent", system: "系统" };

export function EvidenceCard({ event, busy, jump, openFile }: {
  event: Evidence; busy: boolean; jump?: (id: string) => void; openFile?: (file: string) => void;
}) {
  const d = event.data;
  const output = [d.output, d.stdout, d.stderr].filter(v => typeof v === "string" && v).join("\n");
  const command = Array.isArray(d.argv) ? d.argv.map(String).join(" ") : typeof d.command === "string" ? d.command : "";
  const labels: Record<string, string> = {
    approved: "已批准", rejected: "已拒绝", succeeded: "成功", failed: "失败",
    completed: "完成", started: "开始", timed_out: "超时", denied: "未执行", cancelled: "已取消", expired: "已过期",
  };
  const file = typeof d.path === "string" ? d.path : "";
  const status = typeof d.status === "string" ? labels[d.status] ?? d.status : "";
  const preview = [d.path, d.text, command, output].find(v => typeof v === "string" && v.trim());
  return <details id={event.id} className="review-event" data-actor={event.actor} tabIndex={-1}>
    <summary><strong>{actorLabels[event.actor] ?? event.actor}</strong> · {eventLabels[event.kind] ?? event.kind}
      {typeof d.version === "number" && <span> · 版本 {d.version}</span>}
      {status && <span> · {status}</span>}{event.at != null && <time>{new Date(event.at * 1000).toLocaleTimeString("zh-CN")}</time>}
      {typeof preview === "string" && <span className="review-event-preview">{preview.trim().replace(/\s+/g, " ").slice(0, 110)}</span>}
    </summary>
    {jump && !!event.related?.length && <div className="review-event-related">
      {event.related.map(ref => <button type="button" key={ref.id} disabled={busy} onClick={() => jump(ref.id)}>
        关联{eventLabels[ref.kind] ?? ref.kind}{ref.status && " · " + (labels[ref.status] ?? ref.status)}
      </button>)}
    </div>}
    {typeof d.text === "string" && <div className="agent-markdown" dangerouslySetInnerHTML={renderMarkdown(d.text, true)} />}
    {command && <pre>{command}</pre>}
    {typeof d.exit_code === "number" && <small>退出码 {d.exit_code}</small>}
    {event.kind === "test_run" && typeof d.code_version === "string" && <details className="review-run-id">
      <summary>测试时的代码版本</summary><code>{d.code_version}</code>
      {typeof d.run_id === "string" && <p>运行编号 <code>{d.run_id}</code></p>}
    </details>}
    {output && <pre>{output}</pre>}
    {(d.truncated === true || d.output_truncated === true || d.stdout_preview_has_more === true || d.stderr_preview_has_more === true) && <small>已保存输出的预览</small>}
    {file && typeof d.diff !== "string" && <p>{file}</p>}
    {file && openFile && <button type="button" onClick={() => openFile(file)}>查看最终封存文件</button>}
    {typeof d.diff === "string" && <EvidenceDiff diff={d.diff}
      label={d.status === "succeeded" || event.actor === "candidate" ? "代码差异" : "拟议差异"}
      path={typeof d.path === "string" ? d.path : undefined} truncated={d.diff_truncated === true} />}
  </details>;
}
