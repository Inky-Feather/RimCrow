// 版本兼容口径的共享纯函数；与 backend/utils/versioning.py 保持同一规则。

const VERSION_PATTERN = /(\d+)(?:\.(\d+))?/
const INVALID_TUPLE = [-1, -1]

export const parseVersionTuple = (value) => {
  if (value === null || value === undefined) return [...INVALID_TUPLE]
  const match = String(value).trim().match(VERSION_PATTERN)
  if (!match) return [...INVALID_TUPLE]
  return [Number(match[1]), Number(match[2] || 0)]
}

export const compareVersionTuple = (left = INVALID_TUPLE, right = INVALID_TUPLE) => {
  const leftMajor = Number.isFinite(left?.[0]) ? left[0] : -1
  const rightMajor = Number.isFinite(right?.[0]) ? right[0] : -1
  if (leftMajor !== rightMajor) return leftMajor - rightMajor
  const leftMinor = Number.isFinite(left?.[1]) ? left[1] : -1
  const rightMinor = Number.isFinite(right?.[1]) ? right[1] : -1
  return leftMinor - rightMinor
}

export const normalizeVersionKey = (value) => {
  const tuple = parseVersionTuple(value)
  return tuple[0] >= 0 ? `${tuple[0]}.${tuple[1]}` : ''
}

export const normalizeVersionList = (values) => {
  const source = values === null || values === undefined ? [] : (Array.isArray(values) ? values : [values])
  const result = []
  const seen = new Set()
  for (const item of source) {
    const text = String(item ?? '').trim()
    if (!text || seen.has(text)) continue
    seen.add(text)
    result.push(text)
  }
  return result
}

export const isAllVersion = (value) => String(value ?? '').trim().toLowerCase() === 'all'

// 返回生效口径：'all' | 'major.minor' | null（不兼容）。
export const selectEffectiveVersion = (currentVersion, versions) => {
  if (versions === null || versions === undefined) return null
  const declared = normalizeVersionList(versions)
  if (declared.length === 0 || declared.some(isAllVersion)) return 'all'

  const rawCurrent = String(currentVersion ?? '').trim()
  if (!rawCurrent) return 'all'
  const currentTuple = parseVersionTuple(rawCurrent)
  if (currentTuple[0] < 0) return null

  const candidates = declared
    .map(parseVersionTuple)
    .filter(tuple => tuple[0] >= 0)
  if (candidates.length === 0) return null

  if (candidates.some(tuple => compareVersionTuple(tuple, currentTuple) === 0)) {
    return normalizeVersionKey(rawCurrent)
  }
  const lower = candidates.filter(tuple => compareVersionTuple(tuple, currentTuple) < 0)
  if (lower.length === 0) return null
  const best = lower.reduce((current, tuple) => (
    compareVersionTuple(tuple, current) > 0 ? tuple : current
  ))
  return `${best[0]}.${best[1]}`
}

export const isVersionCompatible = (currentVersion, versions) => (
  selectEffectiveVersion(currentVersion, versions) !== null
)

export const isVersionRequirementCompatible = isVersionCompatible

export const extractCurrentShortVersion = (currentVersion) => normalizeVersionKey(currentVersion)

// ModDetails 的合并展示标签可能是 "a - b" 区间，按端点数值判断当前生效版本是否落在其中。
export const displayVersionContains = (displayItem, effectiveKey) => {
  const text = String(displayItem ?? '').trim()
  if (!text) return false
  if (isAllVersion(text)) return true
  const effectiveTuple = parseVersionTuple(effectiveKey)
  if (effectiveTuple[0] < 0) return false
  const rangeMatch = text.match(/^(.+?)\s+-\s+(.+)$/)
  if (rangeMatch) {
    const left = parseVersionTuple(rangeMatch[1])
    const right = parseVersionTuple(rangeMatch[2])
    if (left[0] < 0 || right[0] < 0) return false
    const low = compareVersionTuple(left, right) <= 0 ? left : right
    const high = compareVersionTuple(left, right) <= 0 ? right : left
    return compareVersionTuple(low, effectiveTuple) <= 0 && compareVersionTuple(effectiveTuple, high) <= 0
  }
  return normalizeVersionKey(text) === normalizeVersionKey(effectiveKey)
}

// 分类：unknown（当前/声明为空）、exact（含精确与 all 通用兼容）、inherited、higher_only、incompatible。
export const classifyVersionSupport = (currentVersion, versions) => {
  const declared = normalizeVersionList(versions)
  const rawCurrent = String(currentVersion ?? '').trim()
  if (!rawCurrent || declared.length === 0) return 'unknown'
  const effective = selectEffectiveVersion(rawCurrent, declared)
  if (effective === null) {
    return declared.some(item => parseVersionTuple(item)[0] >= 0) ? 'higher_only' : 'incompatible'
  }
  if (effective === 'all' || effective === normalizeVersionKey(rawCurrent)) return 'exact'
  return 'inherited'
}
