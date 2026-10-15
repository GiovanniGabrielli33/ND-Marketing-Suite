import { Loader2 } from 'lucide-react'
import { clsx } from 'clsx'

// Accepts a pixel number or a named size (several pages pass "sm"/"lg"; lucide
// needs a number — a string ended up as an invalid <svg width="sm">).
const NAMED_SIZES = { xs: 12, sm: 14, md: 20, lg: 32 }

export function Spinner({ size = 20, className }) {
  const px = typeof size === 'number' ? size : NAMED_SIZES[size] ?? 20
  return <Loader2 size={px} className={clsx('animate-spin text-primary-600', className)} />
}

export function FullPageSpinner() {
  return (
    <div className="fixed inset-0 flex items-center justify-center bg-white/80 z-50">
      <Spinner size={32} />
    </div>
  )
}
