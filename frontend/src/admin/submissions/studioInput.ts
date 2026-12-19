import { useState } from 'react';

// Only unsent text and its editing context live in this tab. Never persist
// repository credentials, file grants, checkboxes or a permission to run.
type Input = { text: string; mode?: 'discuss' | 'draft' | 'plan'; target?: string };
const prefix = (account: string) => 'vibeeval:authoring:input:' + encodeURIComponent(account) + ':';

export function inputKey(account: string, ...scope: (string | number | undefined)[]) {
  return prefix(account) + JSON.stringify(scope);
}

export function clearStudioInputs(account: string) {
  try {
    for (const key of Object.keys(sessionStorage)) {
      if (key.startsWith(prefix(account))) sessionStorage.removeItem(key);
    }
  } catch { /* Storage may be unavailable. */ }
}

function read(key: string, initial: Input) {
  try {
    const saved = JSON.parse(sessionStorage.getItem(key) ?? 'null');
    if (typeof saved?.text === 'string' && saved.text.length <= 6000 &&
        (saved.mode === undefined || ['discuss', 'draft', 'plan'].includes(saved.mode)) &&
        (saved.target === undefined || (typeof saved.target === 'string' && /^(all|[1-5])$/.test(saved.target)))) {
      return { ...initial, text: saved.text, mode: saved.mode ?? initial.mode, target: saved.target } as Input;
    }
  } catch { /* Continue editing in memory. */ }
  return initial;
}

// The parent keys the composer by account, task, item and immutable revision.
// Write synchronously so even a refresh in the same keystroke keeps the text.
export function useStudioInput(key: string, initial: Input) {
  const [value, setValue] = useState(() => read(key, initial));
  const [restored, setRestored] = useState(value !== initial);
  function update(patch: Partial<Input>) {
    const next = { ...value, ...patch };
    setValue(next);
    setRestored(false);
    try {
      if (next.text.trim() && next.text !== initial.text) sessionStorage.setItem(key, JSON.stringify(next));
      else sessionStorage.removeItem(key);
    } catch { /* A storage quota must never prevent sending the message. */ }
  }
  return { ...value, restored, update, clear: () => update({ text: '', target: undefined }) };
}
