import test from 'node:test'
import assert from 'node:assert/strict'

import { canEnablePack, filterAuditItems, getEnablePackTargets } from '../src/features/localization-audit/localizationAudit.js'

const items = [
  { package_id: 'a.mod', name: 'Big Mod', category: 'missing_zh', active: true, disabled: false, candidates: [], problems: [] },
  { package_id: 'a.pack', name: 'Big Mod 汉化', category: 'localization_pack', active: false, disabled: false, is_language_pack: true, targets: [{ package_id: 'a.mod', name: 'Big Mod' }], candidates: [], problems: [] },
  { package_id: 'a.builtin', name: 'Builtin', category: 'builtin_zh', active: true, disabled: false, candidates: [], problems: [{ type: 'partial_zh', params: {} }] },
  { package_id: 'a.disabled', name: 'Disabled Mod', category: 'missing_zh', active: false, disabled: true, candidates: [], problems: [] },
  { package_id: 'a.covered', name: 'Covered', category: 'covered_by_pack', active: true, disabled: false, effective_pack: null, packs: [{ package_id: 'a.pack2', name: 'Covered 汉化', active: false }, { package_id: 'a.pack3', name: 'Other', active: false }], candidates: [{ workshop_id: '123', title: 'Covered 中文汉化' }], problems: [] },
  { package_id: 'a.found', name: 'Found', category: 'missing_zh', active: true, disabled: false, candidates: [{ workshop_id: '456', title: 'Found 汉化' }], problems: [] },
]

test('filterAuditItems filters by category, problems, candidates and disabled', () => {
  assert.deepEqual(filterAuditItems(items).map(i => i.package_id), ['a.mod', 'a.pack', 'a.builtin', 'a.covered', 'a.found'])
  assert.deepEqual(filterAuditItems(items, { filter: 'missing_zh' }).map(i => i.package_id), ['a.mod', 'a.found'])
  assert.deepEqual(filterAuditItems(items, { filter: 'with_problems' }).map(i => i.package_id), ['a.builtin'])
  assert.deepEqual(filterAuditItems(items, { filter: 'has_candidates' }).map(i => i.package_id), ['a.covered', 'a.found'])
  assert.deepEqual(filterAuditItems(items, { filter: 'disabled' }).map(i => i.package_id), ['a.disabled'])
  assert.deepEqual(filterAuditItems(items, { showDisabled: true }).map(i => i.package_id), ['a.mod', 'a.pack', 'a.builtin', 'a.disabled', 'a.covered', 'a.found'])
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
