import { createRoot } from 'react-dom/client'
import App from './App'
import { Pictures } from './views/Pictures'
import { Settings } from './views/Settings'
import { MAC } from '@shared/system'
import '@shared/questionnaire/questionnaire.css'
import './styles/global.css'

// Elsewhere the window has a title bar of its own.
document.documentElement.classList.toggle('is-framed', !MAC)

// Chromium's Undo reaches the last box that was typed in, even when nobody is typing any more.
window.addEventListener('beforeinput', (event) => {
  if (event.inputType.startsWith('history') && !document.activeElement?.matches('textarea, input.input, input.q-field')) event.preventDefault()
})

const pages: Record<string, React.JSX.Element> = { '#settings': <Settings />, '#pictures': <Pictures /> }
createRoot(document.getElementById('root')!).render(pages[window.location.hash] ?? <App />)
