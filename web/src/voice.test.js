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
  pickVoice,
  chunks,
  bestAlternative,
  canAutoSend,
  isStopCommand,
  disputedDiet,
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

test('a male voice is picked by name, never a female one', () => {
  const voices = [
    { name: 'Microsoft Heera - English (India)', lang: 'en-IN' },
    { name: 'Google UK English Female', lang: 'en-GB' },
    { name: 'Microsoft Ravi - English (India)', lang: 'en-IN' },
  ]
  assert.equal(pickVoice(voices, 'en-IN').name, 'Microsoft Ravi - English (India)')
  assert.equal(pickVoice(voices.slice(0, 2), 'en-IN').name, 'Microsoft Heera - English (India)')
  assert.equal(pickVoice([], 'en-IN'), null)
})

test('long replies are cut at sentences and decimals stay whole', () => {
  const parts = chunks('Rated 4.7 stars. ' + 'A very long sentence about food. '.repeat(10), 80)
  assert.ok(parts.length > 1 && parts.every((p) => p.length <= 80))
  assert.match(parts[0], /4\.7 stars/)
})

test('a guess that says non veg wins over a mishearing', () => {
  const result = [{ transcript: 'under 500 on which' }, { transcript: 'under 500 non veg' }]
  assert.equal(bestAlternative(result), 'under 500 non veg')
  assert.equal(bestAlternative([{ transcript: 'two dosa' }]), 'two dosa')
})

test('with no Hindi voice installed, the male Indian English voice stands in', () => {
  const voices = [{ name: 'Microsoft Ravi - English (India)', lang: 'en-IN' }]
  assert.equal(pickVoice(voices, 'hi-IN').name, 'Microsoft Ravi - English (India)')
})

test('spoken words wait for a tap when they could confirm or cancel an order', () => {
  const open = { messages: [{ preview: { status: 'open' } }] }
  const idle = { messages: [{ preview: { status: 'placed' } }] }
  assert.equal(canAutoSend(idle, 'one chicken biryani'), true)
  assert.equal(canAutoSend(open, 'haan kar do'), false)
  assert.equal(canAutoSend({ messages: [], restored: true }, 'yes'), false)
  assert.equal(canAutoSend(idle, 'cancel my order'), false)
  assert.equal(canAutoSend(idle, 'mera order कैंसल karo'), false)
  assert.equal(canAutoSend(idle, 'non veg thali', true), false)
})

test('a veg top guess against a non veg alternative is disputed', () => {
  const alts = (...t) => t.map((transcript) => ({ transcript }))
  assert.equal(disputedDiet(alts('a veg thali', 'a non veg thali')), true)
  assert.equal(disputedDiet(alts('a non veg thali', 'a veg thali')), false)
  assert.equal(disputedDiet(alts('a thali', 'a non veg thali')), false)
})

test('stop words cut the reading, but not when Genie says them itself', () => {
  assert.equal(isStopCommand('ok stop now', 'Your biryani is ready'), true)
  assert.equal(isStopCommand('रुको', 'Your biryani is ready'), true)
  assert.equal(isStopCommand('स्टॉप', 'Your biryani is ready'), true)
  assert.equal(isStopCommand('bas', 'Order placed'), true)
  assert.equal(isStopCommand('stop', 'Say stop to cancel'), false)
  assert.equal(isStopCommand('your biryani is nonstop', 'x'), false)
})
