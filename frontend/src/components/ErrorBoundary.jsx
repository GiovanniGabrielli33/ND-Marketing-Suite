/**
 * ErrorBoundary — a crash in one screen shows a message instead of a blank page.
 *
 * Used twice: around each page (inside the layout, so the menu keeps working and
 * the error clears when the user navigates elsewhere: `resetKey` = pathname) and
 * around the whole app as a last resort.
 * After a new deploy, an open tab may ask for a page chunk that no longer exists
 * ("Failed to fetch dynamically imported module"): then reloading is the fix.
 */
import { Component } from 'react'
import { AlertTriangle, RefreshCw, RotateCcw } from 'lucide-react'

const isChunkError = (error) =>
  /dynamically imported module|Importing a module script failed|ChunkLoadError|Loading chunk/i.test(String(error?.message || error))

export default class ErrorBoundary extends Component {
  constructor(props) {
    super(props)
    this.state = { error: null }
  }

  static getDerivedStateFromError(error) {
    return { error }
  }

  componentDidCatch(error, info) {
    console.error('[ErrorBoundary]', error, info?.componentStack)
  }

  componentDidUpdate(prev) {
    if (this.state.error && prev.resetKey !== this.props.resetKey) this.setState({ error: null })
  }

  render() {
    const { error } = this.state
    if (!error) return this.props.children
    const chunk = isChunkError(error)
    return (
      <div role="alert" className={this.props.fullPage ? 'min-h-screen flex items-center justify-center p-6 bg-slate-50' : 'p-6'}>
        <div className="max-w-lg mx-auto bg-white rounded-xl border border-red-100 shadow-card p-6 text-center">
          <AlertTriangle size={32} className="mx-auto text-red-500 mb-3" />
          <h2 className="text-lg font-semibold text-gray-900">
            {chunk ? 'Hay una versión nueva de la aplicación' : 'Algo falló en esta pantalla'}
          </h2>
          <p className="text-sm text-gray-500 mt-1">
            {chunk
              ? 'Recarga la página para cargarla.'
              : 'Tu trabajo guardado no se perdió. Puedes reintentar o recargar la página; si se repite, avísanos qué estabas haciendo.'}
          </p>
          {import.meta.env.DEV && !chunk && (
            <pre className="mt-3 text-left text-xs text-red-700 bg-red-50 rounded-lg p-3 overflow-auto max-h-40">{String(error?.stack || error)}</pre>
          )}
          <div className="flex justify-center gap-2 mt-5">
            {!chunk && (
              <button type="button" onClick={() => this.setState({ error: null })}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-slate-300 text-sm text-slate-700 hover:bg-slate-50">
                <RotateCcw size={14} /> Reintentar
              </button>
            )}
            <button type="button" onClick={() => window.location.reload()}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-primary-600 text-white text-sm hover:bg-primary-700">
              <RefreshCw size={14} /> Recargar página
            </button>
          </div>
        </div>
      </div>
    )
  }
}
