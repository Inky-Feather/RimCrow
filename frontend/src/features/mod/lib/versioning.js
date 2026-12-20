import { t } from '../../../shared/i18n.js'
import {
  compareVersionTuple,
  isAllVersion,
  normalizeVersionKey,
  parseVersionTuple,
  selectEffectiveVersion,
} from '../../../shared/lib/versionCompat.js'

export { compareVersionTuple, parseVersionTuple }

// 版本号保留完整数值信息，只截到 `主版本.次版本`；无效输入保留小写原文供旧调用方兜底。
export const normalizeVersion = (value = '') => (
  normalizeVersionKey(value) || String(value ?? '').trim().toLowerCase()
)

export const normalizeVersions = (values = []) => [...new Set(
  (values || [])
    .map(normalizeVersion)
    .filter(Boolean)
)]

// 排序元信息用于缺失安装候选的优先级选择：精确 > 继承较低版本 > 仅更高 > 其它。
export const getVersionSortMeta = (currentVersion = '', versions = []) => {
  const normalizedVersions = normalizeVersions(versions)
  const currentTuple = parseVersionTuple(currentVersion)
  const tuples = normalizedVersions
    .map(parseVersionTuple)
    .filter(tuple => tuple[0] >= 0)
    .sort(compareVersionTuple)
  if (tuples.length === 0) {
    return {
      tier: 1,
      maxTuple: [-1, -1],
      count: 0,
    }
  }
  const maxTuple = tuples[tuples.length - 1]
  const supportsCurrent = tuples.some(tuple => compareVersionTuple(tuple, currentTuple) === 0)
  const inheritsLower = !supportsCurrent
    && currentTuple[0] >= 0
    && tuples.some(tuple => compareVersionTuple(tuple, currentTuple) < 0)
  const supportsHigher = currentTuple[0] >= 0 && compareVersionTuple(maxTuple, currentTuple) > 0
  return {
    tier: supportsCurrent ? 3 : inheritsLower ? 2 : supportsHigher ? 1 : 0,
    maxTuple,
    count: tuples.length,
  }
}

// 面向 UI 的简化状态：精确、继承较低版本与 all 都可用；仅更高声明只给危险态。
export const getVersionInfo = (currentVersion = '', versions = []) => {
  const normalizedVersions = normalizeVersions(versions)
  if (!normalizeVersion(currentVersion) || normalizedVersions.length === 0) {
    return { tone: 'muted', label: t('ui.version.unknown', '版本未注明'), versions: normalizedVersions }
  }
  const effective = selectEffectiveVersion(currentVersion, normalizedVersions)
  if (effective === null) {
    return { tone: 'danger', label: t('ui.version.unsupported', '可能不支持当前版本'), versions: normalizedVersions }
  }
  if (effective === 'all' || effective !== normalizeVersionKey(currentVersion)) {
    return {
      tone: 'success',
      label: t('ui.version.supported_inherited', '继承较低版本，可用'),
      versions: normalizedVersions,
    }
  }
  return { tone: 'success', label: t('ui.version.supported', '支持当前版本'), versions: normalizedVersions }
}

// 沿用既有十进制加权公式与排序语义（偏好加分可跨越 minor 差），仅档位来自新的四档 getVersionSortMeta。
export const buildVersionPreferenceScore = (
  currentVersion = '',
  versions = [],
  { preferWorkshop = false, preferReplacement = false } = {}
) => {
  const meta = getVersionSortMeta(currentVersion, versions)
  return (meta.tier * 1000) + ((meta.maxTuple[0] + 1) * 100) + ((meta.maxTuple[1] + 1) * 10) + meta.count + (preferWorkshop ? 20 : 0) + (preferReplacement ? 10 : 0)
}

export { isAllVersion }
