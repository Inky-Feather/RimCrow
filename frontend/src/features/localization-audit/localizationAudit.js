const CATEGORY_FILTERS = new Set(['builtin_zh', 'covered_by_pack', 'localization_pack', 'missing_zh', 'no_l10n'])
const CONFIDENCE_RANK = { high: 0, medium: 1, low: 2 }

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

export const countAuditItems = (items, options) => {
  const counts = { all: 0, disabled: 0, with_problems: 0, has_candidates: 0 }
  for (const item of filterAuditItems(items, { ...options, filter: 'all', showDisabled: true })) {
    if (item.disabled) {
      counts.disabled++
      if (!options.showDisabled) continue
    }
    counts.all++
    if (CATEGORY_FILTERS.has(item.category)) counts[item.category] = (counts[item.category] || 0) + 1
    if (item.candidates?.length) counts.has_candidates++
    if (item.problems?.length) counts.with_problems++
  }
  return counts
}

const bestCandidateRank = (item) => {
  const candidates = item?.candidates || []
  if (!candidates.length) return 3
  return Math.min(...candidates.map(candidate => CONFIDENCE_RANK[candidate?.confidence] ?? 2))
}

const bestCandidateScore = (item) => {
  const candidates = item?.candidates || []
  if (!candidates.length) return 0
  const rank = bestCandidateRank(item)
  return Math.max(...candidates.filter(candidate => (CONFIDENCE_RANK[candidate?.confidence] ?? 2) === rank)
    .map(candidate => Number(candidate?.score) || 0))
}

// 查询完成后排序：有候选的模组排在最前（高置信度优先，其次分数），其余保持原有顺序。
export const sortAuditItems = (items) => {
  const list = Array.isArray(items) ? items : []
  return list
    .map((item, index) => ({ item, index }))
    .sort((left, right) => {
      const hasLeft = (left.item?.candidates || []).length > 0 ? 0 : 1
      const hasRight = (right.item?.candidates || []).length > 0 ? 0 : 1
      if (hasLeft !== hasRight) return hasLeft - hasRight
      if (hasLeft === 0) {
        const rankDiff = bestCandidateRank(left.item) - bestCandidateRank(right.item)
        if (rankDiff !== 0) return rankDiff
        const scoreDiff = bestCandidateScore(right.item) - bestCandidateScore(left.item)
        if (scoreDiff !== 0) return scoreDiff
      }
      return left.index - right.index
    })
    .map(entry => entry.item)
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
