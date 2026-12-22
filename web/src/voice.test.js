import test from 'node:test'
import assert from 'node:assert/strict'
import {
  speechSupport,
  unsupportedMessage,
  speechLang,
  speakable,
  withTranscript,
  readResults,
  recognitionError,
} from './voice.js'

test('support detection: Chrome has both, Firefox has synthesis only, bare has none', () => {
  const chrome = { webkitSpeechRecognition: function () {}, speechSynthesis: {}, SpeechSynthesisUtterance: function () {} }
  const firefox = { speechSynthesis: {}, SpeechSynthesisUtterance: function () {} }
  assert.deepEqual(speechSupport(chrome), { recognition: true, synthesis: true })
  assert.deepEqual(speechSupport(firefox), { recognition: false, synthesis: true })
  assert.deepEqual(speechSupport({}), { recognition: false, synthesis: false })
  assert.deepEqual(speechSupport(undefined), { recognition: false, synthesis: false })
})

test('a graceful message names what is missing, and is null when all works', () => {
  assert.equal(unsupportedMessage({ recognition: true, synthesis: true }), null)
  assert.match(unsupportedMessage({ recognition: false, synthesis: true }), /Firefox/)
  assert.match(unsupportedMessage({ recognition: true, synthesis: false }), /aloud/)
  assert.match(unsupportedMessage({ recognition: false, synthesis: false }), /typing works/)
})

test('Devanagari replies are read in hi-IN, others in the chosen language', () => {
  assert.equal(speechLang('आपका ऑर्डर तैयार है', 'en-IN'), 'hi-IN')
  assert.equal(speechLang('Done! Order placed', 'en-IN'), 'en-IN')
  assert.equal(speechLang('Theek hai, order nahi kiya', 'hi-IN'), 'hi-IN')
})

test('speakable strips markdown and emoji and says rupees', () => {
  const out = speakable('**Total:** ₹2,450 | 1 × Dosa 👍\n|---|---|')
  assert.ok(!out.includes('*') && !out.includes('|') && !out.includes('👍'))
  assert.match(out, /2450 rupees/)
  assert.equal(speakable(null), '')
})

test('a transcript is added to what was typed, never replacing it', () => {
  assert.equal(withTranscript('', 'haan ji'), 'haan ji')
  assert.equal(withTranscript('two naan', 'please'), 'two naan please')
  assert.equal(withTranscript('  ', ''), '')
})

test('readResults separates final from interim text', () => {
  const ev = {
    resultIndex: 0,
    results: [
      Object.assign([{ transcript: 'kuch spicy ' }], { isFinal: true }),
      Object.assign([{ transcript: 'veg chahiye' }], { isFinal: false }),
    ],
  }
  assert.deepEqual(readResults(ev), { final: 'kuch spicy', interim: 'veg chahiye' })
  assert.deepEqual(readResults(undefined), { final: '', interim: '' })
})

test('recognition errors map to plain sentences, with a fallback', () => {
  assert.match(recognitionError('not-allowed'), /blocked/)
  assert.match(recognitionError('no-speech'), /didn’t hear/)
  assert.match(recognitionError('weird'), /type instead/)
})
