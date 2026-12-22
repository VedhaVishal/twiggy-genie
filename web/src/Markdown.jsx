import { Fragment } from 'react'
import { parseMarkdown } from './markdown.js'

function Inline({ tokens }) {
  return tokens.map((t, i) => {
    if (t.t === 'b') return <strong key={i}>{t.v}</strong>
    if (t.t === 'i') return <em key={i}>{t.v}</em>
    if (t.t === 'code') return <code key={i}>{t.v}</code>
    return <Fragment key={i}>{t.v}</Fragment>
  })
}

// Renders the parsed subset. Text goes through React children only (escaped); never HTML.
export default function Markdown({ text }) {
  return (
    <div className="md">
      {parseMarkdown(text).map((b, i) => {
        if (b.type === 'ul') return <ul key={i}>{b.items.map((it, j) => <li key={j}><Inline tokens={it} /></li>)}</ul>
        if (b.type === 'ol') return <ol key={i}>{b.items.map((it, j) => <li key={j}><Inline tokens={it} /></li>)}</ol>
        if (b.type === 'table') {
          return (
            <div className="tablewrap" key={i}>
              <table>
                <thead><tr>{b.head.map((c, j) => <th key={j}><Inline tokens={c} /></th>)}</tr></thead>
                <tbody>{b.rows.map((r, j) => <tr key={j}>{r.map((c, k) => <td key={k}><Inline tokens={c} /></td>)}</tr>)}</tbody>
              </table>
            </div>
          )
        }
        return (
          <p key={i}>
            {b.lines.map((l, j) => (
              <Fragment key={j}>{j > 0 && <br />}<Inline tokens={l} /></Fragment>
            ))}
          </p>
        )
      })}
    </div>
  )
}
