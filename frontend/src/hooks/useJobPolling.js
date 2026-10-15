/**
 * useJobPolling — polls GET /jobs/:jobId every `intervalMs` until the job
 * reaches status "completed" or "failed".
 *
 * Usage:
 *   const { job, isDone, isError } = useJobPolling(jobId, {
 *     onProgress: (pct) => ..., onComplete: (job) => ..., onError: (msg) => ...,
 *   })
 *
 * Notes:
 *  - Callbacks are read through a ref, so passing inline functions does NOT
 *    restart the polling loop on every render (it previously did, turning a
 *    2s poll into a request storm).
 *  - State resets whenever jobId changes, so the same component can poll
 *    several jobs in sequence (previously a second job never polled).
 *  - Uses a setTimeout chain: the next poll is scheduled only after the
 *    previous request finishes — no overlapping requests.
 */
import { useEffect, useRef, useState } from 'react'
import { jobsApi } from '@/api/axios'

export function useJobPolling(jobId, { onComplete, onError, onProgress, intervalMs = 2000 } = {}) {
  const [job,     setJob]     = useState(null)
  const [isDone,  setIsDone]  = useState(false)
  const [isError, setIsError] = useState(false)

  const callbacks = useRef({ onComplete, onError, onProgress })
  callbacks.current = { onComplete, onError, onProgress }

  useEffect(() => {
    setJob(null)
    setIsDone(false)
    setIsError(false)
    if (!jobId) return

    let cancelled = false
    let timer = null

    const poll = async () => {
      try {
        const { data } = await jobsApi.get(jobId)
        if (cancelled) return
        setJob(data)
        if (typeof data.progress === 'number') callbacks.current.onProgress?.(data.progress)

        if (data.status === 'completed') {
          setIsDone(true)
          // A bug in a consumer's onComplete must not re-enter the poll loop
          // (an uncaught throw here used to fall through to the catch below,
          // which silently rescheduled another poll against an already-
          // completed job, forever).
          try {
            callbacks.current.onComplete?.(data)
          } catch (callbackErr) {
            console.error('useJobPolling onComplete threw:', callbackErr)
          }
          return
        }
        if (data.status === 'failed') {
          setIsError(true)
          try {
            callbacks.current.onError?.(data.error)
          } catch (callbackErr) {
            console.error('useJobPolling onError threw:', callbackErr)
          }
          return
        }
      } catch (err) {
        if (cancelled) return
        console.error('Job poll error:', err)
      }
      timer = setTimeout(poll, intervalMs)
    }

    poll()
    return () => {
      cancelled = true
      clearTimeout(timer)
    }
  }, [jobId, intervalMs])

  return { job, isDone, isError }
}
