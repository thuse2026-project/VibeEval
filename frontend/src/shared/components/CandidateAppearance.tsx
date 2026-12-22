import { WorkspaceIcon } from './WorkspaceIcon'
import { useEffect, useId, useState, type CSSProperties, type ReactNode } from 'react'
import { CandidateThemeContext, fontSizes, palettes, useCandidateTheme, type CandidateFontSize, type CandidateTheme } from '../candidateTheme'

const storageKey = 'vibeeval.candidate.appearance'
const sizeKey = 'vibeeval.candidate.font-size'

function storedOption<T extends string>(key: string, options: Record<T, unknown>, fallback: T): T {
  try {
    const saved = localStorage.getItem(key)
    if (saved && Object.hasOwn(options, saved)) return saved as T
  } catch { /* Use the default when preferences cannot be read. */ }
  return fallback
}
export function CandidateAppearance({ children, legacyWorkspace = false }: { children: ReactNode; legacyWorkspace?: boolean }) {
  const [theme, setTheme] = useState(() => storedOption<CandidateTheme>(storageKey, palettes, 'cool'))
  const [fontSize, setFontSize] = useState(() => storedOption<CandidateFontSize>(sizeKey, fontSizes, 'standard'))
  useEffect(() => {
    document.documentElement.style.colorScheme = theme === 'graphite' ? 'dark' : 'light'
    const meta = document.querySelector<HTMLMetaElement>('meta[name="theme-color"]')
    if (meta) meta.content = palettes[theme].surface
    const sync = (event: StorageEvent) => {
      if (event.key === storageKey || event.key === null) setTheme(storedOption(storageKey, palettes, 'cool'))
      if (event.key === sizeKey || event.key === null) setFontSize(storedOption(sizeKey, fontSizes, 'standard'))
    }
    window.addEventListener('storage', sync)
    return () => window.removeEventListener('storage', sync)
  }, [theme])
  function selectFontSize(value: CandidateFontSize) {
    setFontSize(value)
    try { localStorage.setItem(sizeKey, value) } catch { /* Keep the session preference. */ }
  }
  function select(value: CandidateTheme) {
    setTheme(value)
    try { localStorage.setItem(storageKey, value) } catch { /* Keep the session preference. */ }
  }
  const palette = palettes[theme]
  const style = { '--surface': palette.surface, '--ink': palette.ink, '--muted': palette.muted,
    '--accent': palette.accent, '--selection': palette.selection, '--font-adjust': fontSizes[fontSize].offset + 'px' } as CSSProperties
  return <CandidateThemeContext.Provider value={{ theme, select, fontSize, selectFontSize, legacyWorkspace }}>
    <div data-candidate-theme={theme} data-legacy-workspace={legacyWorkspace || undefined} style={style}>{children}</div>
  </CandidateThemeContext.Provider>
}

export function AppearanceSettings() {
  const appearance = useCandidateTheme()
  const id = useId()
  if (!appearance) return null
  return <div className="appearance-settings">
    <button type="button" popoverTarget={id} aria-label="设置" title="设置"><WorkspaceIcon name="settings" /></button>
    <div id={id} popover="auto" className="appearance-menu">
      <label>界面主题<select value={appearance.theme} onChange={event => appearance.select(event.target.value as CandidateTheme)}>
        {Object.entries(palettes).map(([key, palette]) => <option key={key} value={key}>{palette.label}</option>)}
      </select></label>
      <label>字体大小<select value={appearance.fontSize} onChange={event => appearance.selectFontSize(event.target.value as CandidateFontSize)}>
        {Object.entries(fontSizes).map(([key, size]) => <option key={key} value={key}>{size.label}</option>)}
      </select></label>
    </div>
  </div>
}
