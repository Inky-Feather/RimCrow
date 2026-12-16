import test from 'node:test'
import assert from 'node:assert/strict'

import { countAuditItems, canEnablePack, filterAuditItems, getEnablePackTargets, sortAuditItems } from '../src/features/localization-audit/localizationAudit.js'

const items = [
  { package_id: 'a.mod', name: 'Big Mod', category: 'missing_zh', active: true, disabled: false, candidates: [], problems: [] },
  { package_id: 'a.pack', name: 'Big Mod 汉化', category: 'localization_pack', active: false, disabled: false, is_language_pack: true, targets: [{ package_id: 'a.mod', name: 'Big Mod' }], candidates: [], problems: [] },
  { package_id: 'a.builtin', name: 'Builtin', category: 'builtin_zh', active: true, disabled: false, candidates: [], problems: [{ type: 'partial_zh', params: {} }] },
  { package_id: 'a.disabled', name: 'Disabled Mod', category: 'missing_zh', active: false, disabled: true, candidates: [], problems: [] },
  { package_id: 'a.covered', name: 'Covered', category: 'covered_by_pack', active: true, disabled: false, effective_pack: null, packs: [{ package_id: 'a.pack2', name: 'Covered 汉化', active: false }, { package_id: 'a.pack3', name: 'Other', active: false }], candidates: [{ workshop_id: '123', title: 'Covered 中文汉化' }], problems: [] },
  { package_id: 'a.found', name: 'Found', category: 'missing_zh', active: true, disabled: false, candidates: [{ workshop_id: '456', title: 'Found 汉化' }], problems: [] },
  { package_id: 'a.notext', name: 'FSharp.Core', category: 'no_l10n', active: true, disabled: false, needs_localization: false, candidates: [], problems: [] },
]

test('filterAuditItems filters by category, problems, candidates and disabled', () => {
  assert.deepEqual(filterAuditItems(items).map(i => i.package_id), ['a.mod', 'a.pack', 'a.builtin', 'a.covered', 'a.found', 'a.notext'])
  assert.deepEqual(filterAuditItems(items, { filter: 'missing_zh' }).map(i => i.package_id), ['a.mod', 'a.found'])
  assert.deepEqual(filterAuditItems(items, { filter: 'no_l10n' }).map(i => i.package_id), ['a.notext'])
  assert.deepEqual(filterAuditItems(items, { filter: 'with_problems' }).map(i => i.package_id), ['a.builtin'])
  assert.deepEqual(filterAuditItems(items, { filter: 'has_candidates' }).map(i => i.package_id), ['a.covered', 'a.found'])
  assert.deepEqual(filterAuditItems(items, { filter: 'disabled' }).map(i => i.package_id), ['a.disabled'])
  assert.deepEqual(filterAuditItems(items, { showDisabled: true }).map(i => i.package_id), ['a.mod', 'a.pack', 'a.builtin', 'a.disabled', 'a.covered', 'a.found', 'a.notext'])
})

test('filterAuditItems searches name, package id and candidate titles', () => {
  assert.deepEqual(filterAuditItems(items, { query: 'found 汉化' }).map(i => i.package_id), ['a.found'])
  assert.deepEqual(filterAuditItems(items, { query: 'a.pack' }).map(i => i.package_id), ['a.pack'])
  assert.deepEqual(filterAuditItems(items, { query: '456' }).map(i => i.package_id), ['a.found'])
  assert.deepEqual(filterAuditItems(items, { query: 'nothing' }), [])
})

test('getEnablePackTargets returns inactive pack for unmatched targets and pack rows', () => {
  assert.equal(canEnablePack(items[0]), false)
  assert.deepEqual(getEnablePackTargets(items[1]).map(t => t.package_id), ['a.pack'])
  assert.equal(canEnablePack(items[1]), true)
  assert.deepEqual(getEnablePackTargets(items[4]).map(t => t.package_id), ['a.pack2', 'a.pack3'])
  // 已生效或已禁用时不可一键启用
  assert.equal(canEnablePack({ ...items[1], active: true }), false)
  assert.equal(canEnablePack({ ...items[1], disabled: true }), false)
  assert.equal(canEnablePack({ ...items[4], effective_pack: { package_id: 'a.pack2', name: 'Covered 汉化' } }), false)
})

test('sortAuditItems puts mods with candidates first, ordered by confidence then score', () => {
  const sorted = sortAuditItems([
    { package_id: 'plain', category: 'missing_zh', candidates: [] },
    { package_id: 'medium', category: 'missing_zh', candidates: [{ workshop_id: '1', confidence: 'medium', score: 9.5 }] },
    { package_id: 'high-low-score', category: 'missing_zh', candidates: [{ workshop_id: '2', confidence: 'high', score: 7.1 }] },
    { package_id: 'high-high-score', category: 'missing_zh', candidates: [{ workshop_id: '3', confidence: 'high', score: 8.9 }] },
    { package_id: 'other', category: 'no_l10n', candidates: [] },
  ])
  assert.deepEqual(sorted.map(i => i.package_id), ['high-high-score', 'high-low-score', 'medium', 'plain', 'other'])
  // 空输入与非数组输入安全
  assert.deepEqual(sortAuditItems(null), [])
})

test('card counts agree with filtered rows including inactive and disabled mods', () => {
  for (const showDisabled of [true, false]) {
    for (const query of ['', 'Big', '中文']) {
      const counts = countAuditItems(items, { showDisabled, query })
      for (const filter of ['all', 'missing_zh', 'localization_pack', 'disabled', 'has_candidates', 'with_problems']) {
        assert.equal(counts[filter] || 0, filterAuditItems(items, { showDisabled, query, filter }).length)
      }
    }
  }
})

test('a lower confidence score cannot break a high confidence tie', () => {
  const first = { candidates: [{ confidence: 'high', score: 7 }] }
  const second = { candidates: [{ confidence: 'high', score: 6 }, { confidence: 'medium', score: 10 }] }
  assert.deepEqual(sortAuditItems([second, first]), [first, second])
})
