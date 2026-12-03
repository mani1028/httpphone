// Accessible pagination adapted from the ui.aibzr.com "Pagination" pattern:
// first / previous / numbered pages with ellipsis collapsing / next / last.
// Page numbers are 1-based. Without a known page count only previous/next are shown.

import { activityPageCount, MAX_ACTIVITY_OFFSET, pageList } from './pagination'

type PagerProps = {
  label: string
  page: number
  pageCount?: number
  hasNext: boolean
  disabled?: boolean
  onPage: (page: number) => void
}

function Chevron({ direction, double = false }: { direction: 'left' | 'right'; double?: boolean }) {
  const flip = direction === 'left' ? 'scale(-1 1) translate(-24 0)' : undefined
  return <svg className="pager-icon" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor"
    strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
    <g transform={flip}>
      {double ? <><path d="m6 6 6 6-6 6" /><path d="m13 6 6 6-6 6" /></> : <path d="m9 6 6 6-6 6" />}
    </g>
  </svg>
}

export function Pager({ label, page, pageCount, hasNext, disabled = false, onPage }: PagerProps) {
  const known = pageCount !== undefined
  const canPrev = page > 1 && !disabled
  const canNext = hasNext && !disabled
  const last = known ? Math.max(1, pageCount) : undefined
  return <nav className="pager" aria-label={label}>
    {last !== undefined && last > 2 && <button type="button" className="pager-step pager-edge" disabled={!canPrev}
      aria-label="First page" title="First page" onClick={() => onPage(1)}><Chevron direction="left" double /></button>}
    <button type="button" className="pager-step" disabled={!canPrev}
      aria-label="Previous page" title="Previous page" onClick={() => onPage(page - 1)}><Chevron direction="left" /></button>
    {last === undefined
      ? <span className="pager-current" aria-current="page">Page {page}</span>
      : pageList(page, last).map(item => typeof item === 'string'
        ? <span key={item} className="pager-gap" aria-hidden="true">…</span>
        : <button key={item} type="button" className={`pager-page${item === page ? ' on' : ''}`}
          aria-label={`Page ${item}`} aria-current={item === page ? 'page' : undefined}
          disabled={disabled && item !== page} onClick={() => item !== page && onPage(item)}>{item}</button>)}
    {last !== undefined && <span className="pager-current pager-compact" aria-current="page">Page {page} of {last}</span>}
    <button type="button" className="pager-step" disabled={!canNext}
      aria-label="Next page" title="Next page" onClick={() => onPage(page + 1)}><Chevron direction="right" /></button>
    {last !== undefined && last > 2 && <button type="button" className="pager-step pager-edge" disabled={!canNext}
      aria-label="Last page" title="Last page" onClick={() => onPage(last)}><Chevron direction="right" double /></button>}
  </nav>
}

export function ActivityPager({ label, offset, pageSize, count, total, hasMore, loading, onOffset, onPageSize }: {
  label: string; offset: number; pageSize: number; count: number; total?: number; hasMore: boolean; loading: boolean
  onOffset: (offset: number) => void; onPageSize: (size: number) => void
}) {
  const page = Math.floor(offset / pageSize) + 1
  const pageCount = total === undefined ? undefined : activityPageCount(total, pageSize)
  const hasNext = offset + pageSize <= MAX_ACTIVITY_OFFSET && (pageCount === undefined ? hasMore : page < pageCount)
  return <div className="console-foot activity-pagination">
    <p className="foot-meta" role="status">{loading ? `Loading page ${page}…`
      : count === 0 ? '0 results' : `Showing ${offset + 1}–${offset + count}${total === undefined ? '' : ` of ${total}`}`}</p>
    {(offset > 0 || hasNext) && <Pager label={label} page={page} pageCount={pageCount} hasNext={hasNext}
      disabled={loading} onPage={target => onOffset((target - 1) * pageSize)} />}
    <label className="activity-page-size">Rows per page
      <select value={pageSize} onChange={event => onPageSize(Number(event.target.value))}>
        {[10, 20, 50].map(size => <option key={size} value={size}>{size}</option>)}
      </select>
    </label>
  </div>
}
