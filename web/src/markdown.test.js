import test from 'node:test'
import assert from 'node:assert/strict'
import { parseInline, parseMarkdown } from './markdown.js'

const texts = (tokens) => tokens.map((t) => `${t.t}:${t.v}`)

test('bold, italic and code become tokens; the marks are gone', () => {
  assert.deepEqual(texts(parseInline('a **Total:** ₹272 and *fast* `x`')), [
    'text:a ', 'b:Total:', 'text: ₹272 and ', 'i:fast', 'text: ', 'code:x',
  ])
  assert.deepEqual(texts(parseInline('plain 2 * 3 = 6, snake_case_name')), ['text:plain 2 * 3 = 6, snake_case_name'])
})

test('lists, numbered lists and line breaks', () => {
  const b = parseMarkdown('Intro line\nsecond line\n\n- one\n- **two**\n\n1. first\n2. second')
  assert.deepEqual(b.map((x) => x.type), ['p', 'ul', 'ol'])
  assert.equal(b[0].lines.length, 2) // kept as two lines (a <br> in the page)
  assert.deepEqual(texts(b[1].items[1]), ['b:two'])
  assert.equal(b[2].items.length, 2)
  assert.deepEqual(parseMarkdown('* star bullet')[0].type, 'ul')
})

test('a pipe table becomes a table; a lone line with pipes stays a paragraph', () => {
  const t = parseMarkdown('| Dish | Price |\n|---|---|\n| **Dosa** | ₹272 |')
  assert.equal(t[0].type, 'table')
  assert.equal(t[0].head.length, 2)
  assert.deepEqual(texts(t[0].rows[0][0]), ['b:Dosa'])
  assert.equal(parseMarkdown('a | b | c')[0].type, 'p')
})

test('no HTML path: tags stay as literal text and links are not made', () => {
  const evil = '<img src=x onerror=alert(1)> <script>alert(2)</script> [click](javascript:alert(3))'
  const out = JSON.stringify(parseMarkdown(evil))
  // The parser only emits text/b/i/code tokens; React escapes them, and there is no href anywhere.
  assert.ok(!/"t":"(a|html|img|link)"/.test(out))
  assert.ok(out.includes('<script>alert(2)</script>')) // present only as data, rendered as text
  assert.deepEqual(new Set(parseMarkdown(evil).flatMap((b) => b.lines.flat().map((t) => t.t))), new Set(['text']))
})

test('empty and odd input never throws', () => {
  assert.deepEqual(parseMarkdown(''), [])
  assert.deepEqual(parseMarkdown(null), [])
  assert.doesNotThrow(() => parseMarkdown('**unclosed and * lone\n|||\n- '))
})
