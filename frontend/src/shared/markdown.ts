import DOMPurify from 'dompurify'
import { Marked } from 'marked'

// Markdown otherwise strips both pairs of underscores from Python's special
// method names. Keep emphasis on ordinary words and fenced/code spans intact.
const specialName = /__(?:init(?:_subclass)?|new|del|call|hash|repr|str|bytes|format|len|iter|next|contains|get(?:attr|attribute|item)|set(?:attr|item)|del(?:attr|item)|enter|exit|eq|ne|lt|le|gt|ge|bool|dict|class|name|main|file|all|slots|version|args|module|doc|annotations|await|aiter|anext|copy|deepcopy|reduce|index|int|float|add|sub|mul|truediv|and|or|invert)__(?![a-zA-Z0-9_])/

const markdown = new Marked({
  extensions: [{
    name: 'specialName',
    level: 'inline',
    start: src => src.search(specialName),
    tokenizer(src) {
      const raw = src.match(specialName)
      if (raw?.index === 0) return { type: 'specialName', raw: raw[0] }
    },
    renderer: token => '<code>' + token.raw + '</code>',
  }],
  gfm: true,
  renderer: {
    html: token => token.text.replace(/[&<>"']/g, character => ({
      '&': '&amp;',
      '<': '&lt;',
      '>': '&gt;',
      '"': '&quot;',
      "'": '&#39;',
    })[character]!),
  },
})

export function renderMarkdown(source: string, localOnly = false) {
  return { __html: DOMPurify.sanitize(markdown.parse(source) as string, localOnly ? { FORBID_TAGS: ['img', 'video', 'audio', 'source'] } : {}) }
}

