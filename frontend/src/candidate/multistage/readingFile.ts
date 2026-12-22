import type { FileEntry } from '../../shared/types'

// A source-only selection often contains a required licence and no README.
// Never infer a path outside the list supplied for the current phase.
export function firstReadingFile(files: FileEntry[]) {
  return files.find(f => !f.is_dir && /^(repository\/)?readme\.(md|markdown|rst)$/i.test(f.path))
    ?? files.find(f => !f.is_dir && /\.(py|[cm]?[jt]sx?|go|rs|java|kt|c|cc|cpp|cs|rb|php|swift|scala|sql)$/i.test(f.path))
    ?? files.find(f => !f.is_dir && !/(^|\/)(licen[cs]e|copying|notice)([.-]|$)/i.test(f.path))
    ?? files.find(f => !f.is_dir)
}
