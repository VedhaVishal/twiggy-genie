# web/src/voice.js (used by Chat.jsx `useVoice`)
Owner: genie · Status: built, unit-tested; checked in Chrome with a faked recognizer (a real microphone needs a person) · Decisions: D34, D40, D41

## What it does
Browser-only voice: Web Speech API `SpeechRecognition` for the microphone (en-IN or hi-IN) and `speechSynthesis` to read Genie's replies aloud (a toggle). No server code and no API cost.

## Key lines
- **A transcript only fills the text box; it is never sent.** `useVoice` has no path to `/api/chat`. The user reads the text and presses Send, so a spoken "yes" (or "haan ₹2450") is a normal message through the same yes-gate (D34, D40), and is always visible first. Checked in the browser: after a faked "haan ji" the box held "haan ji" and zero chat requests had been made.
- `speechSupport()` feature-detects: Chrome/Edge have both; Firefox has no recognition. `unsupportedMessage()` says what is missing in one sentence, the mic button is hidden when recognition is missing, and typing always works.
- `readResults()` keeps interim words on screen ("Listening… kuch spicy") and appends only the final phrase to what was typed (`withTranscript`), never replacing it.
- Read-aloud speaks the finished reply once (when `busy` goes true → false), not word by word, strips markdown/tables/emoji and says "₹2,450" as "2450 rupees" (`speakable`); Devanagari text is read as hi-IN. It stops when the user sends or toggles off, and the mic cancels speech first so Genie doesn't hear itself.
- `recognitionError()` turns browser error codes into plain sentences (blocked microphone, no speech, offline).

## Limits (write these down)
- Chrome's recognizer sends audio to Google's speech service, so it needs a network and isn't private; this is a browser behaviour, not ours.
- Recognition quality for Hinglish varies. The hi-IN setting gives Devanagari or Roman text depending on the engine; both are accepted by the gate and the prompt.
- Not tested with a real microphone in CI; the pure helpers have tests (`voice.test.js`).

## Examiner questions
- **Q:** Can a voice "yes" order by itself? **A:** No. It lands in the text box first; only pressing Send submits it, then the gate decides like any typed yes. The server's single-use confirmation id is still the final lock.
- **Q:** What if the browser doesn't support it? **A:** The mic and language picker disappear and a message explains, with typing unaffected.
