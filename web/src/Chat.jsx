import { useEffect, useReducer, useRef, useState } from 'react'
import { api, ApiError, store, streamSSE } from './api.js'
import { fromHistory, initialState, progressLine, reduce } from './chatState.js'
import genie from './assets/genie.webp'
import Browse from './Browse.jsx'
import Discover from './Discover.jsx'
import MapView from './MapView.jsx'
import Profile from './Profile.jsx'
import Markdown from './Markdown.jsx'
import OrderCard, { orderedAt } from './OrderCard.jsx'
import OrderDetails from './OrderDetails.jsx'
import {
  LANGS,
  readResults,
  recognitionCtor,
  canAutoSend,
  isStopCommand,
  SEND_DELAY,
  REOPEN_DELAY,
  recognitionError,
  speakable,
  RATE,
  chunks,
  pickVoice,
  speechLang,
  speechSupport,
  unsupportedMessage,
  withTranscript,
} from './voice.js'

const rupee = (n) => `₹${n}`

function Trace({ rows }) {
  if (!rows.length) return null
  return (
    <ul className="trace" aria-label="What Genie did">
      {rows.map((t) => (
        <li key={t.call_id} className={t.status}>
          <span className="mark" aria-hidden="true">{t.status === 'pending' ? '…' : t.status === 'ok' ? '✓' : '✗'}</span>
          <code>{t.name}</code>
          <span className="muted">{t.summary || 'working'}</span>
        </li>
      ))}
    </ul>
  )
}

function Preview({ p, onConfirm, onChange, busy }) {
  const [ack, setAck] = useState(false)
  const open = p.status === 'open'
  const needsAck = p.requires_high_value_ack
  return (
    <section className={`preview ${open ? '' : 'closed'}`} aria-label="Order preview">
      <h3>Your order</h3>
      <ul>
        {(p.cart?.lines || []).map((l) => (
          <li key={l.dish_id}><span>{l.qty} × {l.name}</span><span>{rupee(l.line_total)}</span></li>
        ))}
      </ul>
      <p className="total"><strong>Total {rupee(p.total)}</strong> · arrives in about {p.eta_minutes} min</p>
      {p.deliver_to && <p className="muted">Deliver to {p.deliver_to}</p>}
      {needsAck && (
        <label className="ack">
          <input type="checkbox" checked={ack} disabled={!open} onChange={(e) => setAck(e.target.checked)} />
          I confirm the amount of {rupee(p.total)}
          {p.reasons?.includes('ABOVE_2000') ? ' (above ₹2,000)' : ''}
          {p.reasons?.includes('OVER_BUDGET') ? ' (over your budget)' : ''}
        </label>
      )}
      {open ? (
        <div className="actions">
          <button className="primary" disabled={busy || (needsAck && !ack)} onClick={() => onConfirm(p.confirmation_id, needsAck && ack)}>Confirm order</button>
          <button disabled={busy} onClick={onChange}>Change</button>
        </div>
      ) : (
        <p className="muted">{p.status === 'placed' ? 'Order placed.' : 'This preview is out of date.'}</p>
      )}
    </section>
  )
}

function CartPanel({ cart, token, busy, onCart }) {
  const [removing, setRemoving] = useState(null)
  const [note, setNote] = useState('')

  async function remove(dishId) {
    setRemoving(dishId)
    setNote('')
    try {
      const r = await api(`/api/cart/items/${dishId}`, { method: 'PATCH', token, body: { quantity: 0 } })
      onCart(r.cart)
    } catch (err) {
      setNote(err.message || 'Could not remove that.')
    } finally {
      setRemoving(null)
    }
  }

  return (
    <section className="panel hot" aria-label="Your cart">
      <h2>🛒 Your cart</h2>
      <div className="split">
        <div>
      {!cart || !cart.lines?.length ? (
        <p className="muted">Empty. Ask Genie for something.</p>
      ) : (
        <>
          <p className="muted">{cart.restaurant_name}</p>
          <ul className="lines">
            {cart.lines.map((l) => (
              <li key={l.dish_id}>
                <span>{l.qty} × {l.name}</span>
                <span>
                  {rupee(l.line_total)}
                  <button type="button" className="remove" disabled={busy || removing !== null} onClick={() => remove(l.dish_id)} aria-label={`Remove ${l.name}`} title="Remove">✕</button>
                </span>
              </li>
            ))}
          </ul>
          {note && <p className="warn">{note}</p>}
          <p className="total"><strong>{rupee(cart.total)}</strong>{cart.eta_minutes ? ` · ${cart.eta_minutes} min` : ''}</p>
          {cart.over_budget && <p className="warn">Over your budget</p>}
          {cart.above_2000 && <p className="warn">Above ₹2,000</p>}
        </>
      )}
        </div>
        {cart?.restaurant_id && <MapView token={token} query={`restaurant_id=${encodeURIComponent(cart.restaurant_id)}`} />}
      </div>
    </section>
  )
}

// Past orders (the Orders tab). Reloaded after each turn.
function OrderHistory({ token, busy }) {
  const [orders, setOrders] = useState(null)
  const [open, setOpen] = useState(null)
  const [note, setNote] = useState('')
  useEffect(() => {
    if (busy) return
    api('/api/orders', { token }).then(setOrders).catch((err) => setNote(err.message || 'Could not load.'))
  }, [token, busy])
  return (
    <section className="panel" aria-label="Order history">
      <h2>Order history</h2>
      {note && <p className="warn">{note}</p>}
      {orders?.length === 0 && <p className="muted">No orders yet.</p>}
      <ul className="lines history">
        {(orders || []).map((o) => (
          <li key={o.order_id}>
            <button type="button" className="order-row" aria-expanded={open === o.order_id} onClick={() => setOpen(open === o.order_id ? null : o.order_id)}>
              <span>{o.restaurant_name}<br /><small className="muted">{orderedAt(o.placed_at)} · {o.status.replaceAll('_', ' ').toLowerCase()}</small></span>
              <strong>{rupee(o.total)} {open === o.order_id ? '▴' : '▾'}</strong>
            </button>
            {open === o.order_id && <OrderDetails token={token} orderId={o.order_id} status={o.status} />}
          </li>
        ))}
      </ul>
    </section>
  )
}

// What Genie knows about you (the Favorites tab).
function Preferences({ token, busy }) {
  const [tastes, setTastes] = useState({ likes: [], dislikes: [] })
  const [note, setNote] = useState('')
  useEffect(() => {
    if (busy) return
    const fail = (err) => setNote(err.message || 'Could not load.')
    api('/api/preferences', { token }).then(setTastes).catch(fail)
  }, [token, busy])

  const forget = (item) =>
    api(`/api/preferences/${encodeURIComponent(item)}`, { method: 'DELETE', token })
      .then(setTastes)
      .catch((err) => setNote(err.message))
  const items = [...tastes.likes.map((i) => [i, 'Likes']), ...tastes.dislikes.map((i) => [i, 'Dislikes'])]
  return (
    <section className="panel" aria-label="Likes and dislikes">
      <h2>Likes and dislikes</h2>
      {note && <p className="warn">{note}</p>}
      <ul className="lines">
        {items.map(([item, kind]) => (
          <li key={item}>
            <span>{kind} {item}</span>
            <button type="button" aria-label={`Forget ${item}`} onClick={() => forget(item)}>✕</button>
          </li>
        ))}
      </ul>
      {!items.length && <p className="muted">Tell Genie what you like or dislike and it appears here.</p>}
    </section>
  )
}

const STEPS_HOW = [
  ['💬', 'You tell me what you want'],
  ['✨', 'I find the best options for you'],
  ['🛍️', 'You approve the order'],
  ['🛵', 'I place it & track the delivery'],
]
const EXAMPLES = [
  ['🥗', 'Healthy lunch under ₹200'],
  ['🍕', 'Comfort food for tonight'],
  ['🏋️', 'High-protein meal'],
  ['🌿', 'Something vegetarian'],
]
const IDEAS = [
  ['🔥 Something spicy', 'Something spicy'],
  ['💪 High protein', 'A high-protein meal'],
  ['🏷️ Under ₹250', 'Something under ₹250'],
]

// Voice (browser only, D74). A spoken phrase fills the box and is sent after a short pause that
// can be cancelled; canAutoSend says when it must wait for a tap instead. With hands-free on,
// the mic reopens once Genie has finished.
function useVoice({ input, setInput, state, onSend, lastReply, tidy }) {
  const busy = state.busy
  const support = speechSupport(typeof window === 'undefined' ? {} : window)
  const [lang, setLang] = useState(() => store.get('genie_voice_lang') || 'en-IN')
  const [listening, setListening] = useState(false)
  const [note, setNote] = useState('')
  const [readAloud, setReadAloud] = useState(() => store.get('genie_read_aloud') === '1')
  const rec = useRef(null)
  const wasBusy = useRef(false)
  const speaking = useRef([]) // Chrome drops utterances that nothing holds on to
  const timer = useRef(null)
  const [sending, setSending] = useState(false) // the countdown before an auto-send
  const [handsFree, setHandsFree] = useState(false) // off on every load
  const hands = useRef(false)
  const sendTimer = useRef(null)
  const reopenTimer = useRef(null)
  const turn = useRef(0) // bumps when speech is cut off, so old "finished talking" events are ignored
  const silences = useRef(0)
  const spokenDraft = useRef(false) // the box holds words that came from the microphone
  const [tidying, setTidying] = useState(false) // the rewrite of what was heard (D81)
  const [reading, setReading] = useState(false)
  const ticket = useRef(0) // bumps when the words being tidied are no longer wanted
  const hold = useRef(false) // tidy them, but leave sending to the user
  const latest = useRef({})
  latest.current = { input, state, onSend, lang, tidy, reply: lastReply } // read by timers and mic callbacks, not old closures

  useEffect(() => {
    window.speechSynthesis?.getVoices?.() // voices load late: ask early
  }, [])

  function chooseLang(code) {
    setLang(code)
    store.set('genie_voice_lang', code)
  }

  function stopHandsFree() {
    hands.current = false
    setHandsFree(false)
  }

  function cancelSend() {
    hold.current = true
    clearTimeout(sendTimer.current)
    setSending(false)
  }

  function hush() {
    turn.current += 1
    clearTimeout(timer.current)
    clearTimeout(reopenTimer.current)
    window.speechSynthesis?.cancel?.()
    setReading(false)
  }

  function stopReading() {
    hush()
    reopen()
  }

  // Anything the user does by hand wins over what voice was about to do.
  function interrupt() {
    ticket.current += 1
    setTidying(false)
    cancelSend()
    hush()
    rec.current?.abort?.()
    rec.current = null
    setListening(false)
  }

  function reopen() {
    clearTimeout(reopenTimer.current)
    reopenTimer.current = setTimeout(() => {
      if (hands.current && !latest.current.state.busy) listen()
    }, REOPEN_DELAY)
  }

  function toggleHandsFree() {
    if (hands.current) {
      stopHandsFree()
      return interrupt()
    }
    hands.current = true
    silences.current = 0
    setHandsFree(true)
    setReadAloud(true)
    store.set('genie_read_aloud', '1')
    if (!latest.current.state.busy) listen()
  }

  function toggleListening() {
    if (listening) {
      stopHandsFree()
      return rec.current?.stop()
    }
    listen()
  }

  function listen() {
    ticket.current += 1
    setTidying(false)
    cancelSend()
    hush()
    rec.current?.abort?.()
    setNote('')
    const Ctor = recognitionCtor(window)
    if (!Ctor) return setNote(unsupportedMessage(support))
    const r = new Ctor()
    r.lang = latest.current.lang
    r.interimResults = true
    r.continuous = false
    r.maxAlternatives = 3
    const boxWasEmpty = !latest.current.input.trim()
    let spoken = ''
    let unsure = false
    r.onresult = (ev) => {
      if (rec.current !== r) return
      const { final, disputed } = readResults(ev)
      if (final) {
        spoken = withTranscript(spoken, final)
        unsure = unsure || disputed
      }
    }
    r.onerror = (ev) => {
      if (rec.current !== r || ev.error === 'aborted') return
      if (ev.error === 'no-speech' && hands.current && ++silences.current < 2) return
      stopHandsFree()
      setNote(recognitionError(ev.error))
    }
    r.onend = () => {
      if (rec.current !== r) return
      setListening(false)
      if (!spoken) return reopen()
      silences.current = 0
      tidyThenSend(spoken, unsure, boxWasEmpty)
    }
    rec.current = r
    setListening(true)
    try {
      r.start()
    } catch {
      setListening(false)
      stopHandsFree()
      setNote(recognitionError('x'))
    }
  }

  // What was heard is shown only after it has been tidied; on any failure, shown as heard.
  async function tidyThenSend(heardText, unsure, boxWasEmpty) {
    const mine = ++ticket.current
    hold.current = false
    setTidying(true)
    let text = heardText
    try {
      text = (await latest.current.tidy(heardText)).text || heardText
    } catch { /* offline or refused: keep the words as heard */ }
    if (ticket.current !== mine) return
    setTidying(false)
    spokenDraft.current = true
    setInput((prev) => withTranscript(prev, text))
    // typed words in the box too, or the user stepped in: leave sending to them
    if (!boxWasEmpty || hold.current) return
    setSending(true)
    sendTimer.current = setTimeout(() => {
      setSending(false)
      const now = latest.current
      if (now.state.busy) return
      if (canAutoSend(now.state, text, unsure)) now.onSend(text)
      else setNote('Check the words, then tap Confirm or press Send.')
    }, SEND_DELAY)
  }

  // While Genie reads with hands-free on, a second recogniser waits for "stop" only (D82).
  useEffect(() => {
    const Ctor = recognitionCtor(window)
    if (!reading || !handsFree || !Ctor) return
    let live = true
    const w = new Ctor()
    w.lang = latest.current.lang
    w.continuous = true
    w.interimResults = true
    w.onresult = (ev) => {
      const said = Array.from(ev.results).slice(ev.resultIndex).map((r) => r[0]?.transcript).join(' ')
      if (live && isStopCommand(said, latest.current.reply)) {
        live = false
        w.abort?.()
        stopReading()
      }
    }
    w.onerror = (ev) => { if (!['no-speech', 'aborted'].includes(ev.error)) live = false }
    w.onend = () => { if (live) try { w.start() } catch { /* already running */ } }
    try { w.start() } catch { /* the button still works */ }
    return () => {
      live = false
      w.abort?.()
    }
  }, [reading, handsFree]) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!reading) return
    const onKey = (e) => e.key === 'Escape' && stopReading()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [reading]) // eslint-disable-line react-hooks/exhaustive-deps

  function toggleReadAloud() {
    const next = !readAloud
    setReadAloud(next)
    store.set('genie_read_aloud', next ? '1' : '0')
    if (!next) {
      hush()
      reopen()
    }
  }

  // Read the reply aloud once the turn is finished (not word by word while it streams).
  useEffect(() => {
    if (wasBusy.current && !busy) {
      const text = readAloud && support.synthesis ? speakable(lastReply) : ''
      const end = state.messages.at(-1)
      if (end?.error || end?.banner) stopHandsFree() // a failed turn must not loop
      if (!text) reopen()
      else {
        const synth = window.speechSynthesis
        hush()
        const mine = turn.current
        const code = speechLang(text, lang)
        let voice = pickVoice(synth.getVoices(), code)
        if (voice && /[\u0900-\u097F]/.test(text) && !voice.lang.startsWith('hi')) voice = null
        speaking.current = chunks(text).map((part) => {
          const u = new window.SpeechSynthesisUtterance(part)
          u.lang = voice?.lang || code
          if (voice) u.voice = voice
          u.rate = RATE
          return u
        })
        const last = speaking.current.at(-1)
        if (last) {
          last.onend = last.onerror = () => {
            if (turn.current !== mine) return
            setReading(false)
            reopen()
          }
          setReading(true)
        }
        // Speaking in the same tick as cancel() clips the first words.
        timer.current = setTimeout(() => speaking.current.forEach((u) => synth.speak(u)), 120)
      }
    }
    wasBusy.current = busy
  }, [busy]) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => () => {
    hands.current = false
    interrupt()
  }, []) // eslint-disable-line react-hooks/exhaustive-deps

  return { support, lang, chooseLang, listening, note, readAloud, toggleListening, toggleReadAloud, sending, cancelSend, handsFree, toggleHandsFree, interrupt, spokenDraft, tidying, reading, stopReading }
}

export default function Chat({ token, onSignOut, onOpenGroup }) {
  const [state, dispatch] = useReducer(reduce, initialState)
  const [input, setInput] = useState('')
  const bottom = useRef(null)
  const inputRef = useRef(null)
  const lastReply = [...state.messages].reverse().find((m) => m.role === 'assistant')?.text || ''
  const tidy = (text) => api('/api/voice/rewrite', { method: 'POST', token, body: { text: text.slice(0, 500) } })
  const voice = useVoice({ input, setInput, state, onSend: sendText, lastReply, tidy })

  // Restore the last conversation after a reload (text only).
  useEffect(() => {
    const id = store.get('genie_conversation')
    if (!id) return
    api(`/api/conversations/${id}`, { token })
      .then((r) => dispatch({ type: 'load', conversationId: id, messages: fromHistory(r.messages) }))
      .catch(() => store.set('genie_conversation', null))
  }, [token])

  const empty = state.messages.length === 0
  useEffect(() => { // on opening the app, and again after New chat
    if (!empty) return
    let live = true
    api('/api/cart', { token }).then((r) => live && dispatch({ type: 'cart_loaded', cart: r.cart })).catch(() => {})
    return () => { live = false }
  }, [empty, token])

  useEffect(() => {
    if (state.conversationId) store.set('genie_conversation', state.conversationId)
  }, [state.conversationId])

  useEffect(() => {
    if (state.messages.length) bottom.current?.scrollIntoView?.({ behavior: 'smooth', block: 'end' })
  }, [state.messages, state.busy])

  async function run(path, body, text) {
    dispatch({ type: 'send', text })
    try {
      await streamSSE(path, {
        method: 'POST',
        body,
        token,
        onEvent: (event, data) => dispatch({ type: 'event', event, data }),
      })
      dispatch({ type: 'event', event: 'done', data: {} }) // a dropped stream must not leave us busy
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) return onSignOut()
      dispatch({ type: 'failed', message: err.message || 'Could not reach Genie.' })
    }
  }

  function send(e) {
    e.preventDefault()
    sendText(input)
  }

  function sendText(raw) {
    const text = raw.trim()
    if (!text || state.busy) return
    voice.interrupt() // drops a pending auto-send and stops reading the previous reply
    const spoken = voice.spokenDraft.current
    voice.spokenDraft.current = false
    setInput('')
    run('/api/chat', { conversation_id: state.conversationId, message: text, voice: spoken }, text)
  }

  function confirm(confirmationId, ack) {
    voice.interrupt()
    if (voice.spokenDraft.current) setInput('') // the held "yes" is answered by this click
    voice.spokenDraft.current = false
    run('/api/chat/confirm', {
      conversation_id: state.conversationId,
      confirmation_id: confirmationId,
      high_value_ack: ack,
    })
  }

  // A chip or "Order my usual" fills the box; the user still presses Send.
  function pick(text) {
    voice.cancelSend()
    voice.spokenDraft.current = false
    setInput(text)
    inputRef.current?.focus()
  }

  async function startGroup() {
    try {
      const r = await api('/api/groups', { method: 'POST', token })
      onOpenGroup?.(r.join_code)
    } catch (err) {
      dispatch({ type: 'failed', message: err.message || 'Could not start a group order.' })
    }
  }

  function change() {
    voice.cancelSend()
    voice.spokenDraft.current = false
    setInput('Change: ')
    inputRef.current?.focus()
  }

  async function rate(messageId, rating) {
    try {
      await api('/api/feedback', { method: 'POST', body: { message_id: messageId, rating }, token })
      dispatch({ type: 'rate', messageId, rating })
    } catch (err) {
      dispatch({ type: 'failed', message: err.message || 'Could not save your rating.' })
    }
  }

  async function deleteChats() {
    if (!window.confirm('Delete all your chats? Your orders are kept.')) return
    try {
      await api('/api/conversations', { method: 'DELETE', token })
      newChat()
    } catch (err) {
      dispatch({ type: 'failed', message: err.message || 'Could not delete your chats.' })
    }
  }

  function newChat() {
    voice.interrupt()
    voice.spokenDraft.current = false
    store.set('genie_conversation', null)
    dispatch({ type: 'reset' })
  }

  const [tab, setTab] = useState('home')
  const [profileVersion, setProfileVersion] = useState(0) // refetch picks after a profile edit
  const fresh = state.messages.length === 0
  // the reply being worked on: an older empty one must not show a progress line again
  const waiting = state.busy ? state.messages.findLast((m) => m.role === 'assistant') : null
  const menu = useRef(null)
  const hasCart = Boolean(state.cart?.lines?.length)

  return (
    <div className="shell" data-view={tab}>
      <header>
        <div className="brand">
          <img src="/logo.png" alt="" width="40" height="40" />
          <h1>Twiggy</h1>
          <span className="tagline">Your Food Genie</span>
        </div>
        <nav aria-label="Sections">
          {[['home', 'Home'], ['orders', 'Orders'], ['favorites', 'Favorites']].map(([id, label]) => (
            <button key={id} type="button" className="tab" aria-current={tab === id ? 'page' : undefined} onClick={() => setTab(id)}>{label}</button>
          ))}
        </nav>
        <details className="account" ref={menu}>
          <summary aria-label="Account" aria-current={tab === 'profile' ? 'page' : undefined}>👤</summary>
          <div>
            <button onClick={() => { setTab('profile'); menu.current.open = false }}>Profile</button>
            <button onClick={deleteChats} disabled={state.busy}>Delete my chats</button>
            <button onClick={onSignOut}>Log out</button>
            <a href="/photo-credits.txt" target="_blank" rel="noreferrer">Photo credits</a>
          </div>
        </details>
      </header>

      <main className="stage">
        <button type="button" className="new-chat" onClick={() => { newChat(); setTab('home') }} disabled={state.busy}>＋ New chat</button>
        <div className="log" aria-live="polite">
          {fresh && (
            <div className="hero">
              <img src={genie} alt="Twiggy, a cheerful genie" />
              <div>
                <h2>Hey! I’m <em>Twiggy</em> ✨</h2>
                <p className="lead">Your AI food genie.</p>
                <p>Tell me what you want to eat, and I’ll find, plan and order it for you.</p>
                <ul className="features">
                  <li><span aria-hidden="true">⚡</span>Find the best meal</li>
                  <li><span aria-hidden="true">🛒</span>Place the order</li>
                  <li><span aria-hidden="true">🕒</span>Track & update</li>
                </ul>
              </div>
            </div>
          )}
          {state.messages.map((m) =>
            m.role === 'note' ? (
              <p key={m.id} className={`note ${m.error ? 'error' : ''} ${m.banner ? 'banner' : ''}`}>{m.text}</p>
            ) : (
              <div key={m.id} className={`msg ${m.role}`}>
                {m.role === 'assistant' && <Trace rows={m.trace} />}
                {m.text && (m.role === 'assistant' ? <Markdown text={m.text} /> : <p>{m.text}</p>)}
                {m.preview && <Preview p={m.preview} busy={state.busy} onConfirm={confirm} onChange={change} />}
                {m.messageId && m.text && (
                  <div className="rate">
                    {[[1, '👍', 'Good reply'], [-1, '👎', 'Bad reply']].map(([value, icon, label]) => (
                      <button key={value} type="button" aria-label={label} aria-pressed={m.rating === value} onClick={() => rate(m.messageId, value)}>{icon}</button>
                    ))}
                  </div>
                )}
                {m === waiting && !m.text && !m.preview && <p className="muted" role="status">{progressLine(m.trace)}</p>}
              </div>
            ),
          )}
          <div ref={bottom} />
        </div>
        <form onSubmit={send} className="composer">
          <span aria-hidden="true">✨</span>
          <input
            ref={inputRef}
            value={input}
            onChange={(e) => { voice.cancelSend(); if (!e.target.value) voice.spokenDraft.current = false; setInput(e.target.value) }}
            placeholder="I want something spicy, under ₹250, in 30 minutes"
            aria-label="Message to Genie"
            disabled={state.busy}
          />
          {voice.support.recognition && (
            <button
              type="button"
              className={`mic ${voice.listening ? 'on' : ''}`}
              onClick={voice.toggleListening}
              disabled={state.busy}
              aria-pressed={voice.listening}
              aria-label={voice.listening ? 'Stop listening' : 'Speak to Genie'}
              title={voice.listening ? 'Stop listening' : 'Speak to Genie'}
            >
              {voice.listening ? '■' : '🎤'}
            </button>
          )}
          <button className="send" aria-label="Send" disabled={state.busy || !input.trim()}>➤</button>
        </form>
        <div className="ideas">
          <span>Quick ideas:</span>
          {IDEAS.map(([label, text]) => (
            <button key={label} type="button" onClick={() => pick(text)}>{label}</button>
          ))}
        </div>
        <div className="voicebar">
          {voice.support.recognition && (
            <select value={voice.lang} onChange={(e) => voice.chooseLang(e.target.value)} aria-label="Voice language">
              {LANGS.map((l) => (
                <option key={l.code} value={l.code}>{l.label}</option>
              ))}
            </select>
          )}
          {voice.support.synthesis && (
            <label>
              <input type="checkbox" checked={voice.readAloud} onChange={voice.toggleReadAloud} /> Read replies aloud
            </label>
          )}
          {voice.support.recognition && voice.support.synthesis && (
            <label>
              <input type="checkbox" checked={voice.handsFree} onChange={voice.toggleHandsFree} /> Hands-free
            </label>
          )}
          {voice.listening && <span className="muted" aria-live="polite">Listening…</span>}
          {voice.tidying && <span className="muted" aria-live="polite">Getting your words…</span>}
          {voice.reading && (
            <span className="muted">
              <button type="button" onClick={voice.stopReading}>■ Stop reading</button>
              {voice.handsFree && ' or say “stop”'}
            </span>
          )}
          {voice.sending && (
            <span className="muted" aria-live="polite">
              Sending… <button type="button" onClick={voice.cancelSend}>Cancel</button>
            </span>
          )}
        </div>
        {(voice.note || unsupportedMessage(voice.support)) && (
          <p className="note">{voice.note || unsupportedMessage(voice.support)}</p>
        )}
      </main>

      <aside>
        {state.order && (tab === 'home' || tab === 'orders') && <OrderCard key={state.order.order_id} order={state.order} token={token} />}
        {tab === 'home' && (
          <>
            {hasCart && (
              <CartPanel cart={state.cart} token={token} busy={state.busy} onCart={(cart) => dispatch({ type: 'event', event: 'cart_updated', data: { cart } })} />
            )}
            {fresh && !hasCart && (
              <>
                <section className="panel how" aria-label="How Twiggy works">
                  <h2>How Twiggy works</h2>
                  <ol>
                    {STEPS_HOW.map(([icon, text]) => (
                      <li key={text}><span aria-hidden="true">{icon}</span>{text}</li>
                    ))}
                  </ol>
                </section>
                <section aria-label="Example requests">
                  <h2>Example requests</h2>
                  <div className="examples">
                    {EXAMPLES.map(([icon, text]) => (
                      <button key={text} type="button" onClick={() => pick(text)}><span aria-hidden="true">{icon}</span>{text}</button>
                    ))}
                  </div>
                </section>
              </>
            )}
            <Discover key={profileVersion} token={token} onPick={pick} onStartGroup={startGroup} />
            <Browse key={`r${profileVersion}`} token={token} onPick={pick} />
          </>
        )}
        {tab === 'orders' && <OrderHistory token={token} busy={state.busy} />}
        {tab === 'profile' && (
          <Profile token={token} onSaved={() => setProfileVersion((n) => n + 1)} />
        )}
        {tab === 'favorites' && (
          <>
            <Discover token={token} onPick={pick} only="usual" />
            <Preferences key={profileVersion} token={token} busy={state.busy} />
          </>
        )}
      </aside>
    </div>
  )
}
