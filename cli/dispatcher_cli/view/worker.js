import { useState } from 'preact/hooks'
const App = () => {
    const { records, busy, error, progress, run, loaded } = useWorker('report')
    const [text, setText] = useState('')
    const [last] = records
    const submit = async (e) => {
        e.preventDefault()
        if (text.trim() && (await run(text.trim()))) setText('')
    }
    return (
        <section>
            <form onSubmit={submit}>
                <input
                    aria-label="Request"
                    placeholder="What should I look into?"
                    value={text}
                    onInput={(e) => setText(e.target.value)}
                />
                <button disabled={!loaded || busy || !text.trim()}>Run</button>
            </form>
            {busy && <p role="status">{progress}</p>}
            {error && <p role="alert">{error}</p>}
            {last && (
                <article>
                    <time>{new Date(last.ts).toLocaleString()}</time>
                    <h2>{last.title}</h2>
                    <div>{last.payload.report_md || last.payload.text || last.payload.summary}</div>
                </article>
            )}
        </section>
    )
}
showWorker(App)
