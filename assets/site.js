/* HTTPPhone marketing site — progressive enhancement only. The page is fully readable without this file.
   Checks the same-origin APK when configured. No third-party scripts. */
(() => {
  'use strict'

  const $ = (selector, root = document) => root.querySelector(selector)
  const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector))

  /* Mobile navigation */
  const menuButton = $('.menu-btn')
  const nav = $('#nav')
  if (menuButton && nav) {
    const setOpen = open => {
      menuButton.setAttribute('aria-expanded', String(open))
      nav.classList.toggle('open', open)
    }
    menuButton.addEventListener('click', () => setOpen(menuButton.getAttribute('aria-expanded') !== 'true'))
    nav.addEventListener('click', event => { if (event.target.closest('a')) setOpen(false) })
    document.addEventListener('keydown', event => {
      if (event.key === 'Escape' && menuButton.getAttribute('aria-expanded') === 'true') {
        setOpen(false)
        menuButton.focus()
      }
    })
  }

  /* Tabs (ARIA tabs pattern: arrows, Home and End move between tabs) */
  $$('[data-tabs]').forEach(group => {
    const list = $('[role="tablist"]', group)
    const tabs = $$('[role="tab"]', group)
    const panels = tabs.map(tab => document.getElementById(tab.getAttribute('aria-controls')))
    if (!list || tabs.length === 0 || panels.some(panel => !panel)) return
    const select = (index, focus) => {
      tabs.forEach((tab, position) => {
        const active = position === index
        tab.setAttribute('aria-selected', String(active))
        tab.tabIndex = active ? 0 : -1
        panels[position].hidden = !active
      })
      if (focus) tabs[index].focus()
    }
    tabs.forEach((tab, index) => tab.addEventListener('click', () => select(index, false)))
    list.addEventListener('keydown', event => {
      const current = tabs.findIndex(tab => tab.getAttribute('aria-selected') === 'true')
      const target = {
        ArrowRight: (current + 1) % tabs.length,
        ArrowLeft: (current - 1 + tabs.length) % tabs.length,
        Home: 0,
        End: tabs.length - 1,
      }[event.key]
      if (target !== undefined) {
        event.preventDefault()
        select(target, true)
      }
    })
  })

  /* Copy buttons */
  const live = $('#live-region')
  const announce = message => { if (live) live.textContent = message }
  const selectText = element => {
    const range = document.createRange()
    range.selectNodeContents(element)
    const selection = window.getSelection()
    selection.removeAllRanges()
    selection.addRange(range)
  }
  $$('[data-copy]').forEach(button => {
    const label = $('.copy-label', button)
    const original = label ? label.textContent : ''
    button.addEventListener('click', async () => {
      const source = document.getElementById(button.dataset.copy)
      if (!source) return
      let message = 'Copied to clipboard'
      try {
        await navigator.clipboard.writeText(source.textContent.trim())
      } catch {
        selectText(source)
        message = 'Selected. Press Ctrl or Cmd + C to copy'
      }
      if (label) label.textContent = message.startsWith('Copied') ? 'Copied' : 'Selected'
      announce(message)
      window.setTimeout(() => { if (label) label.textContent = original }, 2000)
    })
  })

  /* Repository links.
     On <owner>.github.io the repository is derived from the URL; for a custom domain set
     <meta name="repository" content="https://github.com/OWNER/REPO"> in index.html.
     Without a known repository, doc links stay relative and the repository button stays hidden. */
  const repoPattern = /^https:\/\/github\.com\/[\w.-]+\/[\w.-]+$/
  const configured = ($('meta[name="repository"]')?.content ?? '').trim().replace(/\/$/, '')
  let repository = repoPattern.test(configured) ? configured : ''
  if (!repository && location.hostname.endsWith('.github.io')) {
    const owner = location.hostname.slice(0, -'.github.io'.length)
    const first = location.pathname.split('/').filter(Boolean)[0] ?? ''
    const name = first && !first.includes('.') ? first : `${owner}.github.io`
    const candidate = `https://github.com/${owner}/${name}`
    if (repoPattern.test(candidate)) repository = candidate
  }
  if (repository) {
    $$('[data-doc]').forEach(link => {
      link.href = `${repository}/blob/HEAD/${link.dataset.doc}`
      link.target = '_blank'
      link.rel = 'noopener noreferrer'
    })
    $$('[data-repo]').forEach(link => {
      link.href = repository
      link.target = '_blank'
      link.rel = 'noopener noreferrer'
      link.hidden = false
    })
  }

  const configuredUrl = (name, hosts) => {
    try {
      const url = new URL($(`meta[name="${name}"]`)?.content.trim())
      return url.protocol === 'https:' && !url.username && !url.password &&
        hosts.includes(url.hostname) ? url : null
    } catch {
      return null
    }
  }
  /* Direct 9.3 MB APK. The same relative file works on GitHub Pages (once it is committed),
     from file://, and under the local gateway's /site/ (the gateway serves that path).
     The older GitHub release asset is a different, larger build, so it is not used here. */
  const localApk = 'frontend/public/downloads/HTTPPhone.apk'
  $$('[data-apk-download]').forEach(link => {
    link.href = localApk
    link.setAttribute('download', 'HTTPPhone.apk')
  })

  const store = configuredUrl('android-appstore', [
    'www.phonepeappstore.com', 'phonepeappstore.com', 'www.indusappstore.com', 'indusappstore.com',
  ])
  const storeLink = $('[data-appstore-download]')
  if (store && store.pathname.replaceAll('/', '') && storeLink) {
    storeLink.href = store
    storeLink.hidden = false
  }

  /* Open the workspace URL supplied by the user. */
  const portal = $('[data-portal-launch]')
  if (portal) {
    const address = $('#portal-url', portal)
    portal.hidden = false
    address.addEventListener('input', () => address.setCustomValidity(''))
    portal.addEventListener('submit', event => {
      event.preventDefault()
      let url
      try {
        url = new URL(address.value)
      } catch {
        url = null
      }
      const localHttp = url && url.protocol === 'http:' &&
        (/^(localhost|127\.\d+\.\d+\.\d+|10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+|172\.(1[6-9]|2\d|3[01])\.\d+\.\d+)$/.test(url.hostname) || url.hostname.endsWith('.local'))
      if (!url || (url.protocol !== 'https:' && !localHttp) || url.username || url.password) {
        address.setCustomValidity('Enter your gateway address (https://, or http:// for your computer on the local Wi-Fi) without a username or password.')
        address.reportValidity()
        return
      }
      location.assign(url.href)
    })
  }

  /* Highlight the nav link of the section in view */
  const links = $$('.nav a[href^="#"]')
  const sections = $$('main section[id]')
  if ('IntersectionObserver' in window && sections.length) {
    const observer = new IntersectionObserver(entries => {
      entries.forEach(entry => {
        if (!entry.isIntersecting) return
        links.forEach(link => {
          if (link.getAttribute('href') === `#${entry.target.id}`) link.setAttribute('aria-current', 'true')
          else link.removeAttribute('aria-current')
        })
      })
    }, { rootMargin: '-45% 0px -50% 0px' })
    sections.forEach(section => observer.observe(section))
  }

  /* Scroll reveal: adds .is-in as elements enter the viewport. Without JS or
     IntersectionObserver nothing is hidden, so the page stays fully readable. */
  const revealables = $$('.reveal')
  const reduceMotion = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches
  if (revealables.length && 'IntersectionObserver' in window && !reduceMotion) {
    document.documentElement.classList.add('reveal-ready')
    const revealer = new IntersectionObserver(entries => {
      entries.forEach(entry => {
        if (!entry.isIntersecting) return
        entry.target.classList.add('is-in')
        revealer.unobserve(entry.target)
      })
    }, { rootMargin: '0px 0px -8% 0px', threshold: 0.1 })
    revealables.forEach(el => revealer.observe(el))
  }

  /* Only when the local gateway serves this page at /site/ does "Open portal" jump to that gateway's portal (/).
     On GitHub Pages (*.github.io) or file://, "/" would not be a portal, so the link stays on #quickstart. */
  const openPortal = $('[data-open-portal]')
  const servedByGateway = (location.protocol === 'http:' || location.protocol === 'https:') &&
    !location.hostname.endsWith('.github.io') &&
    (location.pathname === '/site' || location.pathname.startsWith('/site/'))
  if (openPortal && servedByGateway) {
    openPortal.href = '/'
    openPortal.textContent = 'Open portal'
  }
})()
