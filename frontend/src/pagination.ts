export const MAX_ACTIVITY_OFFSET = 10_000

export function activityPageCount(total: number, pageSize: number) {
  return Math.max(1, Math.min(Math.ceil(total / pageSize), Math.floor(MAX_ACTIVITY_OFFSET / pageSize) + 1))
}

// Page-number list with ellipsis collapsing. Pure so it can be tested without a DOM.
export function pageList(page: number, total: number): (number | 'gap-start' | 'gap-end')[] {
  if (total <= 7) return Array.from({ length: total }, (_, index) => index + 1)
  const keep = [1, page - 1, page, page + 1, total]
    .filter((value, index, all) => value >= 1 && value <= total && all.indexOf(value) === index)
    .sort((a, b) => a - b)
  const out: (number | 'gap-start' | 'gap-end')[] = []
  let previous = 0
  for (const value of keep) {
    if (previous && value - previous > 1) out.push(previous === 1 ? 'gap-start' : 'gap-end')
    out.push(value)
    previous = value
  }
  return out
}
