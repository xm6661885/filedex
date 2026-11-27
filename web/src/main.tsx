import { render } from 'preact'
import { App } from './App'
import './styles/base.css'
import './styles/layout.css'
import './styles/files.css'
import './styles/pages.css'
import './styles/motion.css'

render(<App />, document.getElementById('app')!)

const splash = document.getElementById('splash')
if (splash) { splash.style.transition = 'opacity .25s'; splash.style.opacity = '0'; setTimeout(() => splash.remove(), 300) }

// iOS Safari ignores user-scalable=no; block pinch zoom explicitly.
document.addEventListener('gesturestart', (e) => e.preventDefault())
