import '@fontsource-variable/dm-sans'
import { mount } from 'svelte'
import App from './App.svelte'
import Selector from './Selector.svelte'
import './app.css'
import './themes.css'
import { restoreTheme } from './theme.svelte'

const root = document.getElementById('app')!
const selector = location.hash === '#selector'
if (!selector) restoreTheme()
mount(selector ? Selector : App, { target: root })
