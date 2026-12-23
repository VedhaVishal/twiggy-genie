// Browser-only voice helpers (Web Speech API). No server of ours and no API cost. A spoken
// request is sent after a short, cancellable pause (D74). The server cannot tell a spoken "yes"
// from a typed one, so canAutoSend holds back anything that could confirm or cancel an order.

export const LANGS = [
  { code: 'en-IN', label: 'English' },
  { code: 'hi-IN', label: 'हिन्दी / Hinglish' },
]

/** What this browser can do. Firefox has no SpeechRecognition, for example. */
export function speechSupport(win) {
  const w = win || {}
  return {
    recognition: Boolean(w.SpeechRecognition || w.webkitSpeechRecognition),
    synthesis: Boolean(w.speechSynthesis && w.SpeechSynthesisUtterance),
  }
}

export function recognitionCtor(win) {
  return win?.SpeechRecognition || win?.webkitSpeechRecognition || null
}

/** Why voice is missing, in one plain sentence (or null when everything works). */
export function unsupportedMessage(support) {
  if (support.recognition && support.synthesis) return null
  if (!support.recognition && !support.synthesis) {
    return 'Voice isn’t supported in this browser. Try Chrome or Edge; typing works everywhere.'
  }
  if (!support.recognition) {
    return 'Speaking to Genie isn’t supported in this browser (Firefox, for example). Replies can still be read aloud.'
  }
  return 'Reading replies aloud isn’t supported in this browser. The microphone still works.'
}

export const RATE = 1.2
export const SEND_DELAY = 2000 // ms to read the words and press Cancel
export const REOPEN_DELAY = 400 // ms after Genie stops talking, so the mic doesn't hear it

/** May spoken words be sent without a tap? Never while an order preview is open, never right
 * after a reload (the server may still hold a preview the screen no longer shows), never for a
 * cancellation, and never when the recogniser disagreed about veg or non veg. */
export function canAutoSend(state, text, disputedDiet = false) {
  if (state.restored || disputedDiet) return false
  if (state.messages.some((m) => m.preview?.status === 'open')) return false
  return !/cancel|कैंसल|रद्द/i.test(text || '')
}

/** True when the top guess says veg and another guess says non veg. */
export function disputedDiet(result) {
  const all = Array.from({ length: result?.length || 0 }, (_, i) => result[i]?.transcript || '')
  const nonVeg = /\bnon[\s-]?veg\b/i
  return /\bveg\b/i.test(all[0] || '') && !nonVeg.test(all[0]) && all.some((t) => nonVeg.test(t))
}

// The browser doesn't say whether a voice is male, so we go by the names the usual engines use.
const MALE = /\b(male|prabhat|ravi|madhur|hemant|david|mark|guy|ryan|george|rishi|aaron|daniel)\b/i

/** A male voice for this language if the device has one, else another English male, else none. */
export function pickVoice(voices, lang) {
  const all = voices || []
  const same = all.filter((v) => v.lang?.replace('_', '-') === lang)
  const male = (list) => list.find((v) => MALE.test(v.name) && !/female/i.test(v.name))
  const near = male(same) || male(all.filter((v) => v.lang?.startsWith(lang.slice(0, 2))))
  if (near || same[0]) return near || same[0]
  return lang === 'en-IN' ? null : pickVoice(all, 'en-IN') // no voice for this language at all
}

/** Sentence-sized pieces: long utterances stutter or stop half way in Chrome. */
export function chunks(text, max = 180) {
  const out = []
  for (const sentence of String(text || '').split(/(?<=[.!?।])\s+/)) {
    let rest = sentence.trim()
    while (rest.length > max) {
      const cut = rest.lastIndexOf(' ', max) > 0 ? rest.lastIndexOf(' ', max) : max
      out.push(rest.slice(0, cut))
      rest = rest.slice(cut).trim()
    }
    if (!rest) continue
    const last = out[out.length - 1]
    if (last && last.length + rest.length < max) out[out.length - 1] = `${last} ${rest}`
    else out.push(rest)
  }
  return out
}

/** Recognition offers several guesses; prefer one that names veg or non veg over a mishearing. */
export function bestAlternative(result) {
  const all = Array.from({ length: result?.length || 0 }, (_, i) => result[i]?.transcript || '')
  return all.find((t) => /\bnon[\s-]?veg\b/i.test(t)) || all[0] || ''
}

const DEVANAGARI = /[ऀ-ॿ]/

/** Pick the voice language for a reply: Hindi script reads as hi-IN, everything else en-IN. */
export function speechLang(text, preferred) {
  if (DEVANAGARI.test(text)) return 'hi-IN'
  return preferred === 'hi-IN' ? 'hi-IN' : 'en-IN'
}

/** Text for the speaker: no markdown marks, tables or emoji; money said as rupees. */
export function speakable(text) {
  return String(text || '')
    .replace(/\|[-:\s|]+\|/g, ' ') // table rulers
    .replace(/[*_`#>|]+/g, ' ')
    .replace(/₹\s?(\d[\d,]*)/g, (_, n) => `${n.replace(/,/g, '')} rupees`)
    .replace(/\p{Extended_Pictographic}/gu, ' ')
    .replace(/\s+/g, ' ')
    .trim()
}

/** Join what was already typed with a spoken phrase, never losing either. */
export function withTranscript(existing, spoken) {
  const a = (existing || '').trim()
  const b = (spoken || '').trim()
  return a && b ? `${a} ${b}` : a || b
}

/** Reduce one recognition result event to {final, interim} strings. */
export function readResults(event) {
  let final = ''
  let interim = ''
  const results = event?.results || []
  for (let i = event?.resultIndex || 0; i < results.length; i++) {
    const alt = bestAlternative(results[i])
    if (results[i].isFinal) final += alt
    else interim += alt
  }
  const disputed = Array.from(results).some((r) => r.isFinal && disputedDiet(r))
  return { final: final.trim(), interim: interim.trim(), ...(disputed && { disputed }) }
}

const ERRORS = {
  'not-allowed': 'Microphone access was blocked. Allow it in the browser’s site settings, or type instead.',
  'service-not-allowed': 'Microphone access was blocked. Allow it in the browser’s site settings, or type instead.',
  'no-speech': 'I didn’t hear anything. Tap the microphone and try again.',
  'audio-capture': 'No microphone was found.',
  network: 'Speech recognition needs a network connection here (the browser sends the audio to its own speech service).',
}

export function recognitionError(code) {
  return ERRORS[code] || 'Voice input stopped. You can type instead.'
}

const STOP_WORDS = new Set(['stop', 'ruko', 'ruk', 'bas', 'wait', 'chup', 'स्टॉप', 'स्टाप', 'वेट', 'रुको', 'रुक', 'बस', 'चुप'])
const words = (t) => String(t || '').toLowerCase().match(/[\p{L}\p{M}]+/gu) || []

/** Did the user ask Genie to stop reading? The mic also hears Genie, so a stop word that is in
 * the reply being read is ignored (D82). */
export function isStopCommand(heard, reply) {
  const said = new Set(words(reply))
  return words(heard).some((w) => STOP_WORDS.has(w) && !said.has(w))
}
