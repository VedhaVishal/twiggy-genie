# web/src/markdown.js (with Markdown.jsx)
Owner: genie · Status: built, 5 unit tests · Found by: a live chat that showed raw `**` asterisks

## What it does
Turns Genie's reply text into data (paragraphs with line breaks, bullet and numbered lists, pipe tables, and bold/italic/code inline), and `Markdown.jsx` renders that data as React elements.

## Key lines
- No raw HTML path: the parser only returns text, bold, italic and code tokens, and React escapes every string. `<img onerror=…>` shows as literal text, and links are never made clickable. Tested.
- Only assistant bubbles use it; the user's own text stays plain.

## Examiner question
- **Q:** Why not a markdown library? **A:** A library that outputs HTML needs a sanitiser; this subset returns data, so there is nothing to sanitise.
