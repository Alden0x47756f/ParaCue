import '@fontsource-variable/dm-sans'
import { mount } from 'svelte'
import App from './App.svelte'
import Selector from './Selector.svelte'
import './app.css'
import './themes.css'
import { restoreTheme } from './theme.svelte'
import { restoreLanguage } from './i18n.svelte'

const root = document.getElementById('app')!
const selector = location.hash === '#selector'
restoreLanguage()
if (!selector) restoreTheme()
mount(selector ? Selector : App, { target: root })
