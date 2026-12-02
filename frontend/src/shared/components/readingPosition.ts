// Use the visible paragraph rather than a pixel offset when moving between different pane widths.
const blocks = 'h1,h2,h3,h4,h5,h6,p,li,pre,blockquote,table'

export type ReadingPosition = { index: number; fraction: number }

export function readingPosition(reader: HTMLElement | null): ReadingPosition {
  if (!reader || reader.scrollTop === 0) return { index: 0, fraction: 0 }
  const top = reader.getBoundingClientRect().top
  const elements = Array.from(reader.querySelectorAll('article :is(' + blocks + ')'))
  const index = elements.findIndex(element => element.getBoundingClientRect().bottom > top)
  if (index < 0) return { index: elements.length - 1, fraction: 1 }
  const rect = elements[index].getBoundingClientRect()
  return { index, fraction: Math.max(0, (top - rect.top) / Math.max(1, rect.height)) }
}

export function restoreReadingPosition(reader: HTMLElement, position: ReadingPosition) {
  reader.scrollTop = 0
  if (position.index === 0 && position.fraction === 0) return
  const element = reader.querySelectorAll('article :is(' + blocks + ')')[position.index]
  if (!element) return
  const rect = element.getBoundingClientRect()
  reader.scrollTop = rect.top - reader.getBoundingClientRect().top + position.fraction * rect.height
}
