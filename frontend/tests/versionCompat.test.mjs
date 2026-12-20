import assert from 'node:assert/strict'
import test from 'node:test'
import {
  classifyVersionSupport,
  compareVersionTuple,
  displayVersionContains,
  extractCurrentShortVersion,
  isAllVersion,
  isVersionCompatible,
  normalizeVersionKey,
  normalizeVersionList,
  parseVersionTuple,
  selectEffectiveVersion,
} from '../src/shared/lib/versionCompat.js'
import {
  buildVersionPreferenceScore,
  getVersionInfo,
  getVersionSortMeta,
  normalizeVersion,
  normalizeVersions,
} from '../src/features/mod/lib/versioning.js'

test('parseVersionTuple 解析完整版本串与带 v 前缀', () => {
  assert.deepEqual(parseVersionTuple('1.7.5041 rev1065'), [1, 7])
  assert.deepEqual(parseVersionTuple('v1.10.3'), [1, 10])
})

test('parseVersionTuple 支持仅主版本并返回新数组', () => {
  assert.deepEqual(parseVersionTuple('2'), [2, 0])
  const first = parseVersionTuple('1.6')
  first[0] = 99
  assert.deepEqual(parseVersionTuple('1.6'), [1, 6])
})

test('parseVersionTuple 对空值与不可解析串返回非法元组', () => {
  for (const value of [undefined, null, '', '   ', 'all', 'Weird']) {
    assert.deepEqual(parseVersionTuple(value), [-1, -1])
  }
})

test('compareVersionTuple 按数值比较主版本与次版本', () => {
  assert.equal(compareVersionTuple([1, 10], [1, 9]) > 0, true)
  assert.equal(compareVersionTuple([2, 0], [1, 99]) > 0, true)
  assert.equal(compareVersionTuple([1, 7], [1, 7]), 0)
  assert.equal(compareVersionTuple([1, 6], [1, 7]) < 0, true)
})

test('normalizeVersionKey 规范成 major.minor，无效返回空串', () => {
  assert.equal(normalizeVersionKey('1.7.5041 rev1065'), '1.7')
  assert.equal(normalizeVersionKey('v1.10'), '1.10')
  assert.equal(normalizeVersionKey('all'), '')
  assert.equal(normalizeVersionKey(null), '')
})

test('normalizeVersionList 去空白、去重并保留原顺序', () => {
  assert.deepEqual(normalizeVersionList([' 1.7 ', '1.6', '1.7', '', 'all', 'ALL']), ['1.7', '1.6', 'all', 'ALL'])
})

test('normalizeVersionList 支持单值并对空输入返回空数组', () => {
  assert.deepEqual(normalizeVersionList(' 1.6.4633 '), ['1.6.4633'])
  assert.deepEqual(normalizeVersionList(null), [])
  assert.deepEqual(normalizeVersionList(undefined), [])
  assert.deepEqual(normalizeVersionList([]), [])
})

test('isAllVersion 忽略大小写与两侧空白', () => {
  assert.equal(isAllVersion('all'), true)
  assert.equal(isAllVersion(' ALL '), true)
  assert.equal(isAllVersion('allright'), false)
  assert.equal(isAllVersion(null), false)
})

test('selectEffectiveVersion：1.7 完整版本继承 1.6-only', () => {
  assert.equal(selectEffectiveVersion('1.7.5041 rev1065', ['1.6']), '1.6')
  assert.equal(selectEffectiveVersion('1.7.5041 rev1065', ['1.6.4633 rev99']), '1.6')
})

test('selectEffectiveVersion：声明同时含 1.6 与 1.7 时精确取 1.7', () => {
  assert.equal(selectEffectiveVersion('1.7.5041 rev1065', ['1.6', '1.7']), '1.7')
  assert.equal(selectEffectiveVersion('1.7', ['1.6.1', '1.7.5041 rev1065']), '1.7')
})

test('selectEffectiveVersion：声明同时含较低与较高版本时取 <= 当前的最大者', () => {
  assert.equal(selectEffectiveVersion('1.7.5041 rev1065', ['1.6', '1.8']), '1.6')
  assert.equal(selectEffectiveVersion('1.8', ['1.6', '1.7', '1.9']), '1.7')
})

test('selectEffectiveVersion：仅声明更高版本时不生效', () => {
  assert.equal(selectEffectiveVersion('1.7.5041 rev1065', ['1.8']), null)
  assert.equal(selectEffectiveVersion('1.10', ['2.0']), null)
})

test('selectEffectiveVersion：空声明或含 all 恒为 all', () => {
  assert.equal(selectEffectiveVersion('1.7', []), 'all')
  assert.equal(selectEffectiveVersion('1.7', ['', '  ']), 'all')
  assert.equal(selectEffectiveVersion('1.7', ['all']), 'all')
  assert.equal(selectEffectiveVersion('1.7', ['1.6', 'ALL']), 'all')
})

test('selectEffectiveVersion：requirements 为 null/undefined 返回 null', () => {
  assert.equal(selectEffectiveVersion('1.7', null), null)
  assert.equal(selectEffectiveVersion('1.7', undefined), null)
})

test('selectEffectiveVersion：当前版本为空串按未知当前放行为 all', () => {
  assert.equal(selectEffectiveVersion('', ['1.6']), 'all')
  assert.equal(selectEffectiveVersion('  ', ['1.8']), 'all')
})

test('selectEffectiveVersion：当前版本非空但不可解析时不兼容', () => {
  assert.equal(selectEffectiveVersion('Weird', ['1.6', 'all']), 'all')
  assert.equal(selectEffectiveVersion('Weird', ['all']), 'all')
  assert.equal(selectEffectiveVersion('Weird', ['1.6']), null)
})

test('selectEffectiveVersion：只有无效声明时返回 null', () => {
  assert.equal(selectEffectiveVersion('1.7', ['abc', '']), null)
  assert.equal(selectEffectiveVersion('1.7', 'abc'), null)
})

test('selectEffectiveVersion：1.10 按数值大于 1.9', () => {
  assert.equal(selectEffectiveVersion('1.10', ['1.9']), '1.9')
  assert.equal(selectEffectiveVersion('1.9', ['1.10']), null)
  assert.equal(selectEffectiveVersion('1.10', ['1.10.3']), '1.10')
})

test('selectEffectiveVersion：单值声明也按规范化列表处理', () => {
  assert.equal(selectEffectiveVersion('1.7.5041 rev1065', '1.6'), '1.6')
  assert.equal(selectEffectiveVersion('1.7', 'all'), 'all')
})

test('isVersionCompatible 与生效口径一致', () => {
  assert.equal(isVersionCompatible('1.7.5041 rev1065', ['1.6']), true)
  assert.equal(isVersionCompatible('1.7.5041 rev1065', ['1.6', '1.8']), true)
  assert.equal(isVersionCompatible('1.7.5041 rev1065', ['1.8']), false)
  assert.equal(isVersionCompatible('', ['1.8']), true)
  assert.equal(isVersionCompatible('Weird', ['1.8']), false)
})

test('extractCurrentShortVersion 只取可识别的主次版本', () => {
  assert.equal(extractCurrentShortVersion('1.7.5041 rev1065'), '1.7')
  assert.equal(extractCurrentShortVersion('  v1.10 '), '1.10')
  assert.equal(extractCurrentShortVersion(''), '')
  assert.equal(extractCurrentShortVersion('Weird'), '')
})

test('displayVersionContains 单标签按规范版本匹配', () => {
  assert.equal(displayVersionContains('1.6', '1.6'), true)
  assert.equal(displayVersionContains('1.6.4633 rev123', '1.6'), true)
  assert.equal(displayVersionContains('1.6', '1.7'), false)
  assert.equal(displayVersionContains('1.10', '1.9'), false)
})

test('displayVersionContains 合并区间按数值端点判断', () => {
  assert.equal(displayVersionContains('1.6 - 1.9', '1.7'), true)
  assert.equal(displayVersionContains('1.6 - 1.9', '1.9'), true)
  assert.equal(displayVersionContains('1.6 - 1.9', '1.6'), true)
  assert.equal(displayVersionContains('1.6 - 1.9', '1.10'), false)
  assert.equal(displayVersionContains('1.6 - 1.9', '1.5'), false)
})

test('displayVersionContains 容忍降序展示区间与 1.10 数值', () => {
  assert.equal(displayVersionContains('1.10 - 1.7', '1.7'), true)
  assert.equal(displayVersionContains('1.10 - 1.7', '1.8'), true)
  assert.equal(displayVersionContains('1.10 - 1.7', '1.10'), true)
  assert.equal(displayVersionContains('1.10 - 1.7', '1.11'), false)
  assert.equal(displayVersionContains('1.10 - 1.7', '1.6'), false)
})

test('displayVersionContains 的 all 与无效输入', () => {
  assert.equal(displayVersionContains('all', '1.7'), true)
  assert.equal(displayVersionContains('', '1.7'), false)
  assert.equal(displayVersionContains('bad - 1.9', '1.7'), false)
  assert.equal(displayVersionContains('1.6 - bad', '1.7'), false)
  assert.equal(displayVersionContains('1.6', ''), false)
})

test('classifyVersionSupport 区分 unknown', () => {
  assert.equal(classifyVersionSupport('', ['1.6']), 'unknown')
  assert.equal(classifyVersionSupport('1.7', []), 'unknown')
})

test('classifyVersionSupport 区分 exact / inherited / 通用兼容 all', () => {
  assert.equal(classifyVersionSupport('1.7.5041 rev1065', ['1.6', '1.7']), 'exact')
  assert.equal(classifyVersionSupport('1.7.5041 rev1065', ['1.6']), 'inherited')
  assert.equal(classifyVersionSupport('1.7.5041 rev1065', ['1.6', '1.8']), 'inherited')
  assert.equal(classifyVersionSupport('1.7', ['all']), 'exact')
  assert.equal(classifyVersionSupport('1.7', ['ALL', '1.6']), 'exact')
  assert.equal(classifyVersionSupport('Weird', ['all']), 'exact')
})

test('classifyVersionSupport 区分 higher_only 与 incompatible', () => {
  assert.equal(classifyVersionSupport('1.7', ['1.8']), 'higher_only')
  assert.equal(classifyVersionSupport('1.7', ['abc']), 'incompatible')
  assert.equal(classifyVersionSupport('Weird', ['1.7']), 'higher_only')
})

test('normalizeVersion 保留 1.10 的完整数值信息，不再 slice(0,3)', () => {
  assert.equal(normalizeVersion('1.10'), '1.10')
  assert.equal(normalizeVersion('1.10.3'), '1.10')
  assert.equal(normalizeVersion('1.7.5041 rev1065'), '1.7')
  assert.equal(normalizeVersion('v1.6'), '1.6')
})

test('normalizeVersion 对 all、大小写与无效输入保留兜底', () => {
  assert.equal(normalizeVersion('all'), 'all')
  assert.equal(normalizeVersion('ALL'), 'all')
  assert.equal(normalizeVersion('Weird'), 'weird')
  assert.equal(normalizeVersion(''), '')
  assert.equal(normalizeVersion(), '')
})

test('normalizeVersions 规范化并去重', () => {
  assert.deepEqual(normalizeVersions(['1.6.1', '1.6.2', '1.10', 'v1.7']), ['1.6', '1.10', '1.7'])
  assert.deepEqual(normalizeVersions(['all', '', 'ALL']), ['all'])
  assert.deepEqual(normalizeVersions(null), [])
})

test('getVersionSortMeta：精确命中为 tier 3 并取最大元组', () => {
  assert.deepEqual(getVersionSortMeta('1.7.5041 rev1065', ['1.7', '1.6']), {
    tier: 3, maxTuple: [1, 7], count: 2,
  })
})

test('getVersionSortMeta：继承较低版本为 tier 2，混合时仍高于仅更高', () => {
  const inherited = getVersionSortMeta('1.7', ['1.6'])
  const mixed = getVersionSortMeta('1.7', ['1.6', '1.8'])
  const higherOnly = getVersionSortMeta('1.7', ['1.8'])
  assert.deepEqual(inherited, { tier: 2, maxTuple: [1, 6], count: 1 })
  assert.deepEqual(mixed, { tier: 2, maxTuple: [1, 8], count: 2 })
  assert.deepEqual(higherOnly, { tier: 1, maxTuple: [1, 8], count: 1 })
})

test('getVersionSortMeta：仅更高为 tier 1', () => {
  assert.deepEqual(getVersionSortMeta('1.7.5041 rev1065', ['1.8']), {
    tier: 1, maxTuple: [1, 8], count: 1,
  })
})

test('getVersionSortMeta：无有效声明返回空兜底 tier 1', () => {
  for (const versions of [[], ['bad'], null]) {
    assert.deepEqual(getVersionSortMeta('1.7', versions), {
      tier: 1, maxTuple: [-1, -1], count: 0,
    })
  }
  assert.deepEqual(getVersionSortMeta('1.7.5041 rev1065', ['all']), {
    tier: 1, maxTuple: [-1, -1], count: 0,
  })
})

test('getVersionSortMeta：当前版本不可解析时有效声明落入 tier 0', () => {
  assert.deepEqual(getVersionSortMeta('Weird', ['1.6']), {
    tier: 0, maxTuple: [1, 6], count: 1,
  })
  assert.equal(getVersionSortMeta('', ['1.6']).tier, 0)
})

test('getVersionSortMeta：1.10 与 1.9 按数值排序', () => {
  assert.deepEqual(getVersionSortMeta('1.10', ['1.9', '1.10']), {
    tier: 3, maxTuple: [1, 10], count: 2,
  })
  assert.deepEqual(getVersionSortMeta('1.9', ['1.10']), {
    tier: 1, maxTuple: [1, 10], count: 1,
  })
})

test('getVersionInfo：当前版本为空或声明为空时保持 muted', () => {
  const emptyCurrent = getVersionInfo('', ['1.7'])
  assert.equal(emptyCurrent.tone, 'muted')
  assert.equal(emptyCurrent.label, '版本未注明')
  const emptyDeclared = getVersionInfo('1.7', [])
  assert.equal(emptyDeclared.tone, 'muted')
  assert.equal(emptyDeclared.label, '版本未注明')
})

test('getVersionInfo：精确命中 success 且文案为支持当前版本', () => {
  const info = getVersionInfo('1.7.5041 rev1065', ['1.6', '1.7'])
  assert.equal(info.tone, 'success')
  assert.equal(info.label, '支持当前版本')
  assert.deepEqual(info.versions, ['1.6', '1.7'])
})

test('getVersionInfo：1.6-only 在 1.7 下 success 且中文为继承文案', () => {
  const info = getVersionInfo('1.7.5041 rev1065', ['1.6.4633 rev99'])
  assert.equal(info.tone, 'success')
  assert.equal(info.label, '继承较低版本，可用')
  assert.deepEqual(info.versions, ['1.6'])
})

test('getVersionInfo：混合声明继承最近较低版本仍 success', () => {
  const info = getVersionInfo('1.7.5041 rev1065', ['1.6', '1.8'])
  assert.equal(info.tone, 'success')
  assert.equal(info.label, '继承较低版本，可用')
})

test('getVersionInfo：任意更低声明都属于继承成功档', () => {
  const info = getVersionInfo('1.7', ['1.5'])
  assert.equal(info.tone, 'success')
  assert.equal(info.label, '继承较低版本，可用')
})

test('getVersionInfo：all 与未知当前版本成功路径保持 success', () => {
  const all = getVersionInfo('1.8', ['all'])
  assert.equal(all.tone, 'success')
  assert.equal(all.label, '继承较低版本，可用')
  const unknown = getVersionInfo('Weird', ['all'])
  assert.equal(unknown.tone, 'success')
  assert.equal(unknown.label, '继承较低版本，可用')
})

test('getVersionInfo：仅更高声明保持 danger', () => {
  const info = getVersionInfo('1.7.5041 rev1065', ['1.8', '1.9'])
  assert.equal(info.tone, 'danger')
  assert.equal(info.label, '可能不支持当前版本')
})

test('getVersionInfo：不可解析当前版本或无效声明保持 danger', () => {
  const invalidCurrent = getVersionInfo('Weird', ['1.6'])
  assert.equal(invalidCurrent.tone, 'danger')
  assert.equal(invalidCurrent.label, '可能不支持当前版本')
  const invalidDeclared = getVersionInfo('1.7', ['abc'])
  assert.equal(invalidDeclared.tone, 'danger')
  assert.equal(invalidDeclared.label, '可能不支持当前版本')
})

test('buildVersionPreferenceScore：沿用旧公式锁定四档数值与核心排序', () => {
  const exact = buildVersionPreferenceScore('1.7', ['1.7'])
  const exactMixed = buildVersionPreferenceScore('1.7', ['1.6', '1.7'])
  const inherited = buildVersionPreferenceScore('1.7', ['1.6'])
  const higherOnly = buildVersionPreferenceScore('1.7', ['1.8'])
  const empty = buildVersionPreferenceScore('1.7', [])
  const other = buildVersionPreferenceScore('Weird', ['1.6'])
  assert.equal(exact, 3281)
  assert.equal(exactMixed, 3282)
  assert.equal(inherited, 2271)
  assert.equal(higherOnly, 1291)
  assert.equal(empty, 1000)
  assert.equal(other, 271)
  assert.ok(exact > inherited)
  assert.ok(inherited > higherOnly)
  assert.ok(higherOnly > empty)
  assert.ok(empty > other)
})

test('buildVersionPreferenceScore：旧公式按四档 meta 与 maxTuple 加权', () => {
  const lower = buildVersionPreferenceScore('1.7', ['1.5'])
  const higher = buildVersionPreferenceScore('1.7', ['1.6'])
  assert.equal(lower, 2261)
  assert.equal(higher, 2271)
  assert.ok(higher > lower)
  const mixedHigherMax = buildVersionPreferenceScore('1.7', ['1.6', '1.8'])
  const singleLower = buildVersionPreferenceScore('1.7', ['1.6'])
  const higherOnly = buildVersionPreferenceScore('1.7', ['1.8'])
  assert.equal(mixedHigherMax, 2292)
  assert.equal(higherOnly, 1291)
  assert.ok(mixedHigherMax > singleLower)
  assert.ok(singleLower > lower)
  assert.ok(lower > higherOnly)
})

test('buildVersionPreferenceScore：沿用旧十进制加权的既有碰撞边界', () => {
  assert.equal(buildVersionPreferenceScore('1.10', ['1.10']), 3311)
  assert.equal(buildVersionPreferenceScore('1.9', ['1.9']), 3301)
  assert.ok(buildVersionPreferenceScore('1.10', ['1.10']) > buildVersionPreferenceScore('1.9', ['1.9']))
  assert.equal(buildVersionPreferenceScore('3.0', ['2.0']), 2311)
  assert.equal(buildVersionPreferenceScore('3.0', ['1.10']), 2311)
})

test('buildVersionPreferenceScore：同版本同档按偏好加分与数量排序', () => {
  const base = buildVersionPreferenceScore('1.7', ['1.6'])
  const workshop = buildVersionPreferenceScore('1.7', ['1.6'], { preferWorkshop: true })
  const replacement = buildVersionPreferenceScore('1.7', ['1.6'], { preferReplacement: true })
  const both = buildVersionPreferenceScore('1.7', ['1.6'], { preferWorkshop: true, preferReplacement: true })
  assert.equal(base, 2271)
  assert.equal(workshop, 2291)
  assert.equal(replacement, 2281)
  assert.equal(both, 2301)
  assert.equal(workshop - base, 20)
  assert.equal(replacement - base, 10)
  assert.equal(both - base, 30)
  assert.equal(buildVersionPreferenceScore('1.7', ['1.6', '1.5']), 2272)
  assert.ok(buildVersionPreferenceScore('1.7', ['1.6', '1.5']) > base)
})

test('buildVersionPreferenceScore：偏好加分可跨越 minor 差并保留既有行为', () => {
  const preferredLower = buildVersionPreferenceScore('1.7', ['1.5'], { preferWorkshop: true })
  const plainHigher = buildVersionPreferenceScore('1.7', ['1.6'])
  assert.equal(preferredLower, 2281)
  assert.equal(plainHigher, 2271)
  assert.ok(preferredLower > plainHigher)
})
