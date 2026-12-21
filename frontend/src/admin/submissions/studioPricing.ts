export type Choice = { model: string; effort: string; allow_aihubmix?: boolean };
export type SavedChoice = Choice & { audit_model: string; version: number; available: boolean };
export type Rate = {
  currency: string; version: string; period: 'standard' | 'peak' | 'off_peak';
  platform: { input: string; cached: string; output: string };
};
export type Model = {
  model: string; name: string; channel: string; provider: string; positioning: string;
  default_effort: string; efforts: { id: string; label: string }[]; rate: Rate | null;
};
export type Models = {
  currency: string | null; at: number; options: Model[];
  grader: { model: string; name: string; effort: string; rate: Rate | null } | null;
};
export type Summary = {
  requests: number; priced: number; input: number; output: number; cached: number; reasoning: number;
  missing_input: number; missing_output: number; missing_cache: number; missing_reasoning: number;
  pending: number; unknown: number; unpriced: number; gaps: number; reserved_input: number; reserved_output: number;
  amounts: Record<string, string>;
  bounded?: number; ranges?: Record<string, { low: string; high: string }>;
};
export type Breakdown = Summary & {
  revisions?: (Summary & { revision: number })[];
  item: string; phase: string; label: string; model: string; effort: string | null; rate: Rate | null; first_at: number | null;
};
export type Fees = { settling: boolean; total: Summary; items: Record<string, Summary>; details: Breakdown[] };

export function initialChoice(models?: Models, saved?: SavedChoice): Choice | undefined {
  if (saved) return { model: saved.model, effort: saved.effort };
  const model = models?.options[0];
  return model && { model: model.model, effort: model.default_effort };
}

export function selectedModel(models?: Models, choice?: Choice) {
  return models?.options.find(m => m.model === choice?.model && m.efforts.some(e => e.id === choice?.effort));
}

export function effortLabel(label?: string | null) {
  if (!label) return '';
  return label === '关闭' ? '关闭思考' : label + '强度思考';
}

export function currencyLabel(code: string) {
  return code === 'CNY' ? '¥' : code === 'USD' ? 'US$' : code + ' ';
}

// The server totals unrounded decimals across revisions. Round once, for display only.
export function money(code: string, value: string) {
  const [whole, fraction = ''] = value.split('.');
  const scaled = BigInt(whole + fraction.padEnd(4, '0').slice(0, 4)) + (Number(fraction[4]) >= 5 ? 1n : 0n);
  if (!scaled && /[1-9]/.test(value)) return '< ' + currencyLabel(code) + '0.0001';
  const digits = String(scaled).padStart(5, '0');
  return currencyLabel(code) + digits.slice(0, -4) + '.' + digits.slice(-4).replace(/(\d\d)0{1,2}$/, '$1');
}

export function amountLabel(row?: Summary, currency?: string | null) {
  if (!row || (!row.requests && !row.gaps)) return currency ? money(currency, '0') : '暂无消耗';
  const ranges = row.ranges ?? {};
  const currencies = new Set([...Object.keys(row.amounts), ...Object.keys(ranges)]);
  const amounts = Array.from(currencies).sort().map(code => {
    const range = ranges[code];
    if (!range) return money(code, row.amounts[code]);
    const lo = money(code, range.low), hi = money(code, range.high);
    return lo === hi ? '约 ' + hi : lo + ' – ' + hi;
  });
  const missing = row.unknown + row.gaps + row.unpriced - (row.bounded ?? 0);
  if (!amounts.length) return missing ? '待核对' : '等待用量';
  return (missing ? '部分 ' : '') + amounts.join(' + ');
}

export function tokenLabel(value: number, missing: number, row: Summary) {
  if (row.requests <= row.pending + missing) return '—';
  return value.toLocaleString('zh-CN') + (missing || row.gaps ? '（部分）' : '');
}

export const periods = { peak: '高峰', off_peak: '非高峰', standard: '标准' };
