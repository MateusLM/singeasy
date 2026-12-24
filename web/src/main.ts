import '@fontsource/alegreya-sans/latin-400.css'
import '@fontsource/alegreya-sans/latin-700.css'
import '@fontsource/alegreya-sans/latin-ext-400.css'
import '@fontsource/alegreya-sans/latin-ext-700.css'
import '@fontsource/alegreya/latin-500.css'
import '@fontsource/alegreya/latin-ext-500.css'
import './app.css'
import { mount } from 'svelte'
import App from './App.svelte'

if (import.meta.env.PROD && 'serviceWorker' in navigator) void navigator.serviceWorker.register('./sw.js')
mount(App, { target: document.getElementById('app')! })
