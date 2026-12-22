import { useState } from 'react'
import { store } from './api.js'
import Auth from './Auth.jsx'
import Chat from './Chat.jsx'

export default function App() {
  const [token, setToken] = useState(() => store.get('genie_token'))

  function signIn(t) {
    store.set('genie_token', t)
    setToken(t)
  }
  function signOut() {
    store.set('genie_token', null)
    store.set('genie_conversation', null)
    setToken(null)
  }

  return token ? <Chat token={token} onSignOut={signOut} /> : <Auth onToken={signIn} />
}
