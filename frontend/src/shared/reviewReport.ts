export const findingLabels = {
  location: '位置',
  trigger: '触发条件或操作',
  actual: '实际行为',
  expected: '期望行为',
  cause: '根因解释',
}

export const conclusionLabels = {
  undecided: '未完成判断',
  found: '发现问题',
  none: '未发现问题',
}

export type Finding = Record<keyof typeof findingLabels, string>
export type Report = { conclusion: keyof typeof conclusionLabels; reports: Finding[] }
export const findingFields = Object.keys(findingLabels) as (keyof Finding)[]

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

export function isReviewReport(value: unknown): value is Report {
  return isRecord(value) && Object.keys(value).length === 2 &&
    typeof value.conclusion === 'string' && Object.hasOwn(conclusionLabels, value.conclusion) &&
    Array.isArray(value.reports) && value.reports.every(row =>
      isRecord(row) && Object.keys(row).length === findingFields.length &&
      findingFields.every(field => typeof row[field] === 'string'))
}
