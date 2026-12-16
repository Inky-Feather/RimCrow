const CATEGORY_FILTERS = new Set(['builtin_zh', 'covered_by_pack', 'localization_pack', 'missing_zh'])

export const filterAuditItems = (items, { filter = 'all', query = '', showDisabled = false } = {}) => {
  const keyword = String(query || '').trim().toLowerCase()
  return (Array.isArray(items) ? items : []).filter(item => {
    if (!item) return false
    if (filter === 'disabled') {
      if (!item.disabled) return false
    } else {
      if (item.disabled && !showDisabled) return false
      if (filter === 'has_candidates' && !(item.candidates || []).length) return false
      if (filter === 'with_problems' && !(item.problems || []).length) return false
      if (CATEGORY_FILTERS.has(filter) && item.category !== filter) return false
    }
    if (!keyword) return true
    const candidateText = (item.candidates || [])
      .map(candidate => `${candidate?.title || ''} ${candidate?.workshop_id || ''}`)
      .join(' ')
    return `${item.name || ''} ${item.package_id || ''} ${item.workshop_id || ''} ${item.author || ''} ${candidateText}`
      .toLowerCase()
      .includes(keyword)
  })
}

export const getEnablePackTargets = (item) => {
  if (!item || item.disabled) return []
  if (item.is_language_pack) {
    if (item.active || !(item.targets || []).length) return []
    return [{ package_id: item.package_id, name: item.name || item.package_id }]
  }
  if (item.category !== 'covered_by_pack' || item.effective_pack) return []
  return (item.packs || [])
    .filter(pack => pack && !pack.active && pack.package_id)
    .map(pack => ({ package_id: pack.package_id, name: pack.name || pack.package_id }))
}

export const canEnablePack = (item) => getEnablePackTargets(item).length > 0
