// Keep a single timeout while the screen is visible, including across slow requests.
export function visibleRefresh(appState, load, intervalMs) {
  let visible = appState.currentState == null || appState.currentState === 'active'
  let disposed = false
  let pending = false
  let timer

  async function refresh() {
    if (disposed || !visible || pending) return
    pending = true
    try {
      await load()
    } finally {
      pending = false
      if (visible && !disposed) timer = setTimeout(refresh, intervalMs)
    }
  }

  const subscription = appState.addEventListener('change', state => {
    clearTimeout(timer)
    visible = state === 'active'
    if (visible) void refresh()
  })
  void refresh()
  return () => {
    disposed = true
    clearTimeout(timer)
    subscription.remove()
  }
}
