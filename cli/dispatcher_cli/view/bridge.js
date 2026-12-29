import { render as mountWorker } from 'preact'
import { useState as stateOf, useEffect as onView, useRef as refOf } from 'preact/hooks'
const useWorker = (kind, limit = 1) => {
    const [records, setRecords] = stateOf([])
    const [busy, setBusy] = stateOf(false)
    const [error, setError] = stateOf('')
    const [progress, setProgress] = stateOf('')
    const [loaded, setLoaded] = stateOf(false)
    const running = refOf(false)
    const timer = refOf(null)
    const bridge = window.dispatcher
    const stop = (message = '') => {
        clearTimeout(timer.current)
        running.current = false
        setBusy(false)
        setProgress('')
        setError(message)
    }
    const refresh = async () => {
        const data = await bridge.records({ kind, limit })
        setRecords(data)
        return data
    }
    const poll = (previous, key = '') => {
        const start = Date.now()
        let failures = 0
        const check = async () => {
            if (!running.current) return
            try {
                const [head] = await bridge.records({ limit: 1 })
                const elapsed = Date.now() - start
                const matches = (r) => r && (!key || r.payload?.request === key)
                const isProgress = head?.kind === 'progress' && matches(head)
                if (isProgress && Date.parse(head.ts) > start - 60000)
                    setProgress(head.payload?.text || head.title)
                const latest =
                    head?.kind === kind
                        ? head
                        : !isProgress && (head?.kind === 'reply' || elapsed > 12000)
                          ? (await bridge.records({ kind, limit: 1 }))[0]
                          : null
                if (matches(latest) && latest.id !== previous) {
                    if (limit === 1) setRecords([latest])
                    else await refresh()
                    stop()
                    return
                }
                if (elapsed > 30000 && (!isProgress || elapsed > 90000)) {
                    const s = await bridge.status()
                    if (['failed', 'crashed', 'error', 'needs_setup'].includes(s.status))
                        return stop('Run stopped. Check the worker status for details.')
                    if (elapsed > 90000 && ['exited', 'stopped'].includes(s.status))
                        return stop('Run ended without a new report. Refresh to check for delayed results.')
                }
                failures = 0
            } catch {
                if (++failures >= 3) return stop('Lost contact with Dispatcher. Refresh to check this run.')
            }
            if (Date.now() - start > 480000)
                return stop('Still waiting. Refresh to check for a completed run.')
            if (running.current) timer.current = setTimeout(check, document.hidden ? 20000 : 5000)
        }
        timer.current = setTimeout(check, 3000)
    }
    const run = async (text, key = '') => {
        if (running.current) return false
        running.current = true
        setBusy(true)
        setError('')
        setProgress('Starting…')
        try {
            await bridge.run(text)
            poll(records[0]?.id, key)
            return true
        } catch (e) {
            stop(e.message || 'Could not start this worker.')
            return false
        }
    }
    onView(() => {
        Promise.all([refresh(), bridge.status().catch(() => ({}))])
            .then(([data, status]) => {
                if (status.running || status.status === 'created') {
                    running.current = true
                    setBusy(true)
                    setProgress('Checking for results…')
                    poll(data[0]?.id)
                }
            })
            .catch(() => setError('Could not load recent results. Refresh to retry.'))
            .finally(() => setLoaded(true))
        return () => {
            clearTimeout(timer.current)
            running.current = false
        }
    }, [])
    onView(() => {
        if (loaded) window.dispatcher.ready?.()
    }, [loaded])
    const download = async (name) => {
        try {
            await bridge.download(name)
        } catch {
            setError('Download unavailable. Refresh and try again.')
        }
    }
    return { records, busy, loaded, error, progress, run, refresh, download, setError }
}
const showWorker = (App) => mountWorker(<App />, document.getElementById('root'))
