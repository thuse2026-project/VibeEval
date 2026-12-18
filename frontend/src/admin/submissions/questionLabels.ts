export const questionKinds: Record<string, string> = {
  repository_understanding: '仓库理解',
  code_review: '代码审阅',
  feature_extension: '业务拓展',
  bug_fix: '历史 Bug 修复',
};
export const questionStatuses: Record<string, string> = {
  ready: '可组卷', fixed_only: '仅固定卷可用', validating: '待完善', failed: '校验失败',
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
    case 'RELEASE_UNAVAILABLE': return field === 'grading'
      ? '缺少评分文件，请补齐发布目录后重新校验。'
      : field === 'source.commit'
      ? '尚缺发布版本的源码来源，请核对提交或发布快照。'
      : field === 'binding.manifest'
      ? '平台尚未登记此版本的运行资源。登记完成后可重新校验。'
      : '本题的运行材料暂不可用。请核对发布版本后重新校验。';
    case 'GRADING_UNAVAILABLE': return '评分材料暂不可用。请核对评分版本后重新校验。';
    case 'MATERIAL_MISMATCH': return (mismatch[field] || '题目材料') +
      '与平台发布的版本不一致。请核对发布配置。修改此题请从版本信息新建修订任务。';
    case 'VERSION_CONFLICT': return '该版本已绑定其他材料。请核对版本。修订原题请新建任务并沿用题目编号。';
    default: return message;
  }
}

type VersionedTitle = { title: string; question_version_id: string | null };

// Different versions may have the same title and even the same upstream commit.
// Show a short discriminator only for ambiguous titles. Repeating a version is valid.
export function versionHints(items: VersionedTitle[]) {
  const groups = new Map<string, Set<string>>();
  const hints = new Map<string, string>();
  for (const { title, question_version_id: id } of items) {
    if (!id || !title) continue;
    const group = groups.get(title) ?? new Set<string>();
    group.add(id);
    groups.set(title, group);
  }
  for (const ids of groups.values()) {
    if (ids.size < 2) continue;
    const keys = [...ids].map(id => [id, id.replace(/^authq_(?=[a-f0-9]{64}$)/, '')] as const);
    // Use a common length within the group, including when prefixes collide.
    let length = 8;
    while (length < 16 && new Set(keys.map(([, key]) => key.slice(0, length))).size !== ids.size) length += 4;
    const unique = new Set(keys.map(([, key]) => key.slice(0, length))).size === ids.size;
    for (const [id, key] of keys) hints.set(id, '版本 ' + (unique ? key.slice(0, length) : id));
  }
  return (item: VersionedTitle) => hints.get(item.question_version_id ?? '') ?? '';
}
