// A deliberately small markdown subset for Genie's replies: **bold**, *italic*, `code`,
// "- " / "* " bullets, "1. " lists, simple pipe tables and line breaks. It returns DATA
// (blocks and inline tokens), and React renders that as elements, so every character of
// the text is escaped by React. There is no raw HTML path: "<img onerror=...>" shows as
// text, and links/images are never made clickable (the text stays as written).

const INLINE = /\*\*([^*\n]+?)\*\*|\*([^*\s][^*\n]*?)\*|`([^`\n]+)`|(?<![\w])_([^_\s][^_\n]*?)_(?![\w])/g

export function parseInline(text) {
  const out = []
  let last = 0
  for (const m of text.matchAll(INLINE)) {
    if (m.index > last) out.push({ t: 'text', v: text.slice(last, m.index) })
    if (m[1] !== undefined) out.push({ t: 'b', v: m[1] })
    else if (m[2] !== undefined) out.push({ t: 'i', v: m[2] })
    else if (m[3] !== undefined) out.push({ t: 'code', v: m[3] })
    else out.push({ t: 'i', v: m[4] })
    last = m.index + m[0].length
  }
  if (last < text.length) out.push({ t: 'text', v: text.slice(last) })
  return out
}

const BULLET = /^\s*[-*•]\s+(.*)$/
const NUMBERED = /^\s*\d+[.)]\s+(.*)$/
const TABLE_ROW = /^\s*\|.*\|\s*$/
const TABLE_RULE = /^\s*\|?[\s:|-]+\|[\s:|-]*$/

function cells(line) {
  return line.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map((c) => c.trim())
}

export function parseMarkdown(text) {
  const lines = String(text || '').replace(/\r\n?/g, '\n').split('\n')
  const blocks = []
  let i = 0
  while (i < lines.length) {
    const line = lines[i]
    if (!line.trim()) {
      i++
      continue
    }
    if (TABLE_ROW.test(line) && i + 1 < lines.length && TABLE_RULE.test(lines[i + 1]) && lines[i + 1].includes('-')) {
      const head = cells(line).map(parseInline)
      i += 2
      const rows = []
      while (i < lines.length && TABLE_ROW.test(lines[i])) rows.push(cells(lines[i++]).map(parseInline))
      blocks.push({ type: 'table', head, rows })
      continue
    }
    const kind = BULLET.test(line) ? 'ul' : NUMBERED.test(line) ? 'ol' : null
    if (kind) {
      const re = kind === 'ul' ? BULLET : NUMBERED
      const items = []
      while (i < lines.length && re.test(lines[i])) items.push(parseInline(lines[i++].match(re)[1]))
      blocks.push({ type: kind, items })
      continue
    }
    // A paragraph: consecutive plain lines, kept as line breaks.
    const para = []
    while (
      i < lines.length &&
      lines[i].trim() &&
      !BULLET.test(lines[i]) &&
      !NUMBERED.test(lines[i]) &&
      !(TABLE_ROW.test(lines[i]) && lines[i + 1] && TABLE_RULE.test(lines[i + 1]))
    ) {
      para.push(parseInline(lines[i++]))
    }
    blocks.push({ type: 'p', lines: para })
  }
  return blocks
}
