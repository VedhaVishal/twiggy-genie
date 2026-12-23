import { useState } from 'react'
import { store } from './api.js'
import Auth from './Auth.jsx'
import Chat from './Chat.jsx'
import Connect from './Connect.jsx'
import Group from './Group.jsx'
import { codeFromPath } from './group.js'

export default function App() {
  const [token, setToken] = useState(() => store.get('genie_token'))
  // /g/<code> is a group link (served by the frontend fallback). Guests sign in first, then
  // land on the group, not on the chat.
  const [code, setCode] = useState(() => codeFromPath(location.pathname))

  function signIn(t) {
    store.set('genie_token', t)
    setToken(t)
  }
  function signOut() {
    store.set('genie_token', null)
    store.set('genie_conversation', null)
    setToken(null)
  }
  function openGroup(c) {
    history.pushState({}, '', `/g/${c}`)
    setCode(c)
  }
  function leaveGroup() {
    history.pushState({}, '', '/')
    setCode(null)
  }

  if (!token) return <Auth onToken={signIn} />
  if (location.pathname === '/connect') return <Connect token={token} onSignOut={signOut} />
  if (code) return <Group code={code} token={token} onBack={leaveGroup} />
  return <Chat token={token} onSignOut={signOut} onOpenGroup={openGroup} />
}
