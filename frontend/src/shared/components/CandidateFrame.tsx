import type { ReactNode } from 'react'
import { AppearanceSettings } from './CandidateAppearance'
import { BrandIcon } from './BrandIcon'

export function CandidateFrame({ children, entryHref = '/entry?mode=r2', label = '考生工作台', homeLabel = '考生入场', className, actions }: {
  children: ReactNode; entryHref?: string; label?: string; homeLabel?: string; className?: string; actions?: ReactNode
}) {
  return <div className={className ? `candidate-frame ${className}` : 'candidate-frame'}>
    <header className="candidate-frame-bar">
      <a href={entryHref} aria-label={`VibeEval ${homeLabel}`}><BrandIcon />VibeEval</a>
      <span>{label}</span>
      <AppearanceSettings />
      {actions}
    </header>
    <main className="candidate-frame-main">{children}</main>
  </div>
}
