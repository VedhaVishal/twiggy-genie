// Browser-only voice helpers (Web Speech API). No server, no API cost, nothing here sends a
// message: a transcript only fills the text box, and the user presses Send. So a spoken "yes"
// goes through exactly the same gate as a typed one, and is always visible first.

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
    const alt = results[i][0]?.transcript || ''
    if (results[i].isFinal) final += alt
    else interim += alt
  }
  return { final: final.trim(), interim: interim.trim() }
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
