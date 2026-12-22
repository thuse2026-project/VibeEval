import { createContext, useContext } from 'react'

export const palettes = {
  cool: { label: '冷白', surface: '#ffffff', ink: '#222b38', muted: '#556477', accent: '#265bab', selection: '#dfebfb' },
  graphite: { label: '石墨深色', surface: '#202329', ink: '#e2e5ec', muted: '#acb4c2', accent: '#9cc4ff', selection: '#33445e' },
  mint: { label: '雾青', surface: '#f4faf8', ink: '#203731', muted: '#45655c', accent: '#22655b', selection: '#d9ede6' },
  warm: { label: '暖白', surface: '#fcf9f3', ink: '#302c29', muted: '#696057', accent: '#514a92', selection: '#eae5f4' },
} as const
export type CandidateTheme = keyof typeof palettes
export const fontSizes = {
  small: { label: '小', offset: -1 },
  standard: { label: '标准', offset: 0 },
  large: { label: '大', offset: 2 },
  largest: { label: '特大', offset: 4 },
} as const
export type CandidateFontSize = keyof typeof fontSizes
export const CandidateThemeContext = createContext<{
  theme: CandidateTheme
  legacyWorkspace: boolean
  select: (theme: CandidateTheme) => void
  fontSize: CandidateFontSize
  selectFontSize: (size: CandidateFontSize) => void
} | null>(null)
export const useCandidateTheme = () => useContext(CandidateThemeContext)
