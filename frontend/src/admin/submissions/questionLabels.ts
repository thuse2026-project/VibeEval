export const questionKinds: Record<string, string> = {
  repository_understanding: '仓库理解',
  code_review: '代码审阅',
  feature_extension: '业务拓展',
  bug_fix: '历史 Bug 修复',
};
export const questionStatuses: Record<string, string> = {
  ready: '可组卷', validating: '待绑定资源', failed: '资源绑定失败',
};

// Some backends only supply a display message. Keep the original in the
// version details for support when a binding error can be explained.
const mismatch: Record<string, string> = {
  'binding.manifest': '资源清单', 'source.repository': '来源仓库', 'source.commit': '源码版本',
  'candidate.task': '公开题面', 'candidate.interview': '独立问答', 'candidate.public_test': '公开测试',
  'workspace.files': '工作区文件', 'workspace.writable': '可编辑文件', 'grading.profile': '评分规则',
};

export function bindingMessage(message?: string) {
  const match = message?.match(/^题目资源绑定未完成（([A-Z_]+) · (.+)）$/);
  if (!match) return message;
  const [, code, field] = match;
  switch (code) {
    case 'SANDBOX_UNAVAILABLE': return '运行环境暂不可用。恢复后可重新校验。';
    case 'RELEASE_UNAVAILABLE': return field === 'binding.manifest'
      ? '平台尚未登记此版本的运行资源。登记完成后可重新校验。'
      : '本题的运行材料暂不可用。请核对发布版本后重新校验。';
    case 'GRADING_UNAVAILABLE': return '评分材料暂不可用。请核对评分版本后重新校验。';
    case 'MATERIAL_MISMATCH': return (mismatch[field] || '题目材料') +
      '与平台发布的版本不一致。请核对发布配置，如需修改题包，请换新题目编号。';
    case 'VERSION_CONFLICT': return '该版本已绑定其他材料。请核对版本，修改后的题包需使用新题目编号。';
    default: return message;
  }
}
