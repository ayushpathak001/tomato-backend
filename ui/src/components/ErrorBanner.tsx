import { AlertTriangle, X } from 'lucide-react'
import { useState } from 'react'
import { ApiError, detailMessage } from '../api/client'

export function ErrorBanner({
  error,
  onDismiss,
}: {
  error: unknown
  onDismiss?: () => void
}) {
  const [dismissed, setDismissed] = useState(false)
  if (!error || dismissed) return null

  const apiError = error instanceof ApiError ? error : null
  const title = apiError
    ? {
        unauthorized: 'Sign in required',
        forbidden: 'Access not allowed',
        'not-found': 'Not found',
        conflict: 'Conflict',
        validation: 'Check the submitted fields',
        unavailable: 'Service unavailable',
        network: 'API connection failed',
        request: 'Request failed',
      }[apiError.kind]
    : 'Something went wrong'
  const message =
    apiError?.kind === 'conflict'
      ? `${detailMessage(apiError.detail)} (409 Conflict)`
      : apiError
        ? detailMessage(apiError.detail)
        : error instanceof Error
          ? error.message
          : 'The request could not be completed.'

  return (
    <div className="error-banner" role="alert">
      <AlertTriangle size={18} aria-hidden="true" />
      <div className="error-banner-copy">
        <strong>{title}</strong>
        <p>{message}</p>
      </div>
      <button
        aria-label="Dismiss error"
        className="icon-button error-dismiss"
        onClick={() => {
          setDismissed(true)
          onDismiss?.()
        }}
        type="button"
      >
        <X size={16} />
      </button>
    </div>
  )
}
