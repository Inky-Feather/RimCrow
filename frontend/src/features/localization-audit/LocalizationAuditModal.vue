<template>
  <CommonModalShell :show="appStore.uiState.showLocalizationAuditModal" :show-header="false" size="page" :z-index="100" accent="highlight" content-class="h-full flex flex-col" @close="closeModal">
    <div class="flex h-full w-full flex-col overflow-hidden">
      <header class="shrink-0 border-b border-border-base/5 bg-[linear-gradient(135deg,rgba(var(--rgb-bg-deep),0.88),rgba(var(--rgb-bg-inset),0.96))] px-6 py-2">
        <div class="flex items-center justify-between gap-3">
          <h2 class="flex min-w-0 shrink-0 items-center gap-3 text-2xl font-black tracking-wider text-text-main">
            <Languages class="h-6 w-6 text-accent-highlight" />
            <span>{{ t('dialog.localization_audit.title', '模组汉化体检') }}</span>
            <span v-tooltip="helpText" class="inline-flex size-5 cursor-help items-center justify-center text-lg font-bold text-text-dim hover:text-text-main">?</span>
          </h2>
          <div class="mx-2 min-w-0 flex-1 truncate text-xs text-text-dim">{{ gameInfoText }}</div>
          <div class="flex shrink-0 items-center gap-2">
            <button @click="loadAudit()" :disabled="busy" :aria-label="t('dialog.localization_audit.refresh', '重新体检')" v-tooltip="t('dialog.localization_audit.refresh', '重新体检')"
              class="rounded-lg border border-border-base/10 bg-bg-overlay/5 p-2 text-text-dim transition hover:text-text-main disabled:opacity-50">
              <RefreshCw class="h-4 w-4" :class="{ 'animate-spin': isLoading }" />
            </button>
            <button @click="closeModal" class="modal-close-button" :aria-label="t('common.action.close', '关闭')">
              <X class="h-5 w-5" />
            </button>
          </div>
        </div>
      </header>

      <!-- 统计卡片（点击筛选） -->
      <div class="grid shrink-0 grid-cols-4 gap-2 px-6 py-3 xl:grid-cols-9">
        <button v-for="card in cards" :key="card.key" @click="selectCard(card.key)"
          class="rounded-xl border px-3 py-2 text-left transition-all"
          :class="activeFilter === card.key ? 'border-accent-highlight/50 bg-accent-highlight/10' : 'border-border-base/8 bg-bg-surface/60 hover:border-border-base/20'">
          <div class="text-[0.7rem] font-bold text-text-dim">{{ card.label }}</div>
          <div class="mt-0.5 font-mono text-xl font-black" :class="card.tone">{{ card.value }}</div>
        </button>
      </div>

      <!-- 工具栏 -->
      <div class="toolbar-surface shrink-0 px-6 py-3">
        <div class="flex flex-wrap items-center gap-2">
          <div class="input-glass flex min-w-48 flex-1 items-center gap-1 px-2 py-2">
            <Search class="h-4 w-4 shrink-0 text-text-dim" />
            <input v-model.trim="searchQuery" type="text" class="min-w-0 flex-1 bg-transparent text-xs text-text-main outline-none"
              :placeholder="t('dialog.localization_audit.search_placeholder', '筛选模组名称、包 ID 或候选汉化')" />
          </div>
          <CommonSwitch mini :label="t('dialog.localization_audit.include_disabled', '含已禁用')" v-model="showDisabled" />
          <CommonSwitch mini :disabled="isQuerying || isEnabling" :label="t('dialog.localization_audit.option.allow_outdated', '允许过时汉化')" v-model="options.allowOutdatedZh"
            :description="t('dialog.localization_audit.option.allow_outdated_desc', '版本标注低于当前游戏主版本的汉化包不再提示版本不匹配。')" />
          <CommonSwitch mini :disabled="isQuerying || isEnabling" :label="t('dialog.localization_audit.option.allow_traditional', '允许仅繁中')" v-model="options.allowTraditionalOnly"
            :description="t('dialog.localization_audit.option.allow_traditional_desc', '只有繁体中文的模组不再提示仅有繁体中文。')" />
          <CommonSwitch mini :disabled="isQuerying || isEnabling" :label="t('dialog.localization_audit.option.allow_partial', '允许疑似部分汉化')" v-model="options.allowPartialZh"
            :description="t('dialog.localization_audit.option.allow_partial_desc', '中文条目明显少于英文条目的自带中文模组不再提示疑似部分汉化。')" />
        </div>
        <div class="mt-2 flex flex-wrap items-center gap-2">
          <button @click="isQuerying ? cancelQuery() : queryCandidates()" :disabled="!isQuerying && (busy || missingActiveItems.length === 0)"
            class="flex items-center gap-1 rounded-lg bg-accent-primary/20 px-3 py-1.5 text-xs font-bold text-accent-primary transition hover:bg-accent-primary/30 disabled:cursor-not-allowed disabled:opacity-50">
            <Loader2 v-if="isQuerying" class="h-3.5 w-3.5 animate-spin" />
            <Search v-else class="h-3.5 w-3.5" />
            {{ isQuerying ? t('common.action.cancel', '取消') : t('dialog.localization_audit.query_button', '查询工坊候选（{count}）', { count: missingActiveItems.length }) }}
          </button>
          <button @click="exportReport('markdown')" :disabled="busy || !audit"
            class="flex items-center gap-1 rounded-lg border border-border-base/10 bg-bg-overlay/5 px-3 py-1.5 text-xs font-bold text-text-dim transition hover:text-text-main disabled:cursor-not-allowed disabled:opacity-50">
            <FileText class="h-3.5 w-3.5" />
            {{ t('dialog.localization_audit.export_markdown', '导出 Markdown') }}
          </button>
          <button @click="exportReport('json')" :disabled="busy || !audit"
            class="flex items-center gap-1 rounded-lg border border-border-base/10 bg-bg-overlay/5 px-3 py-1.5 text-xs font-bold text-text-dim transition hover:text-text-main disabled:cursor-not-allowed disabled:opacity-50">
            <Download class="h-3.5 w-3.5" />
            {{ t('dialog.localization_audit.export_json', '导出 JSON') }}
          </button>
          <span class="ml-auto text-xs text-text-dim">{{ t('dialog.localization_audit.list_count', '共 {count} 个模组', { count: filteredItems.length }) }}</span>
          <span v-if="lastQueryMessage" class="max-w-full truncate text-xs italic text-accent-tip" :title="lastQueryMessage">{{ lastQueryMessage }}</span>
        </div>
      </div>

      <!-- 模组列表 -->
      <div class="relative min-h-0 flex-1 overflow-hidden">
        <div v-if="isLoading && !audit" class="absolute inset-0 flex flex-col items-center justify-center gap-3 text-text-dim">
          <Loader2 class="h-10 w-10 animate-spin opacity-60" />
          <p class="text-sm">{{ t('dialog.localization_audit.loading', '正在体检…') }}</p>
        </div>
        <div v-else-if="filteredItems.length === 0" class="absolute inset-0 flex flex-col items-center justify-center text-text-disabled">
          <Inbox class="mb-4 h-16 w-16 opacity-50" />
          <p>{{ t('dialog.localization_audit.empty', '没有符合条件的模组。') }}</p>
        </div>
        <DynamicScroller v-else :items="filteredItems" :min-item-size="88" key-field="package_id" class="h-full min-h-0 px-3 py-2"
          v-slot="{ item, index, active }">
          <DynamicScrollerItem :item="item" :active="active" :data-index="index" :size-dependencies="rowSizeDependencies(item)">
            <div class="pb-1.5">
              <div class="rounded-xl border border-border-base/8 bg-bg-surface/70 px-4 py-3">
                <div class="flex items-start gap-3">
                  <div class="min-w-0 flex-1">
                    <div class="flex flex-wrap items-center gap-2">
                      <span class="truncate text-sm font-bold text-text-main" :title="item.name">{{ item.name }}</span>
                      <span class="rounded px-1.5 py-0.5 text-[0.65rem] font-bold" :class="categoryBadgeClass(item.category)">{{ categoryLabel(item.category) }}</span>
                      <span v-if="!item.active && !item.disabled" class="rounded bg-accent-warning/15 px-1.5 py-0.5 text-[0.65rem] font-bold text-accent-warning">
                        {{ t('dialog.localization_audit.badge.not_enabled', '未启用') }}
                      </span>
                      <span v-if="item.disabled" class="rounded bg-bg-overlay/10 px-1.5 py-0.5 text-[0.65rem] font-bold text-text-dim">
                        {{ t('dialog.localization_audit.badge.disabled', '已禁用') }}
                      </span>
                      <span v-if="item.outdated_allowed" class="rounded bg-accent-secondary/15 px-1.5 py-0.5 text-[0.65rem] font-bold text-accent-secondary">
                        {{ t('dialog.localization_audit.badge.outdated_allowed', '过时汉化（已允许）') }}
                      </span>
                    </div>
                    <div class="mt-0.5 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[0.7rem] text-text-dim">
                      <span class="font-mono">{{ item.package_id }}</span>
                      <span v-if="item.workshop_id" class="font-mono">#{{ item.workshop_id }}</span>
                      <span v-if="item.author" class="truncate">{{ item.author }}</span>
                    </div>
                    <div class="mt-1 text-xs leading-relaxed text-text-soft">{{ displayNote(item) }}</div>
                    <div v-if="(item.problems || []).length" class="mt-1 flex flex-col gap-0.5">
                      <div v-for="(problem, pIndex) in item.problems" :key="pIndex" class="flex items-start gap-1 text-xs text-accent-warning">
                        <AlertTriangle class="mt-0.5 h-3.5 w-3.5 shrink-0" />
                        <span>{{ displayProblem(problem) }}</span>
                      </div>
                    </div>

                    <!-- 工坊候选 -->
                    <div v-if="(item.candidates || []).length" class="mt-2 flex flex-col gap-1">
                      <div v-for="candidate in item.candidates" :key="candidate.workshop_id"
                        class="flex flex-wrap items-center gap-2 rounded-lg border border-border-base/8 bg-bg-inset/50 px-2.5 py-1.5">
                        <span class="shrink-0 rounded px-1.5 py-0.5 text-[0.65rem] font-bold" :class="confidenceClass(candidate.confidence)">{{ confidenceLabel(candidate.confidence) }}</span>
                        <span class="min-w-0 flex-1 truncate text-xs font-bold text-text-main" :title="candidate.title">{{ candidate.title }}</span>
                        <span class="shrink-0 text-[0.7rem] text-text-dim">{{ t('dialog.localization_audit.subscriptions', '{count} 订阅', { count: formatCount(candidate.subscriptions) }) }}</span>
                        <button @click="openWorkshop(candidate.workshop_id)"
                          class="shrink-0 rounded-md border border-border-base/10 bg-bg-overlay/5 px-2 py-1 text-[0.7rem] font-bold text-text-dim transition hover:text-text-main">
                          {{ t('dialog.localization_audit.open_workshop', '打开工坊') }}
                        </button>
                        <button @click="subscribeCandidate(candidate)" :disabled="!!subscribingId"
                          class="shrink-0 rounded-md bg-accent-primary/20 px-2 py-1 text-[0.7rem] font-bold text-accent-primary transition hover:bg-accent-primary/30 disabled:opacity-50">
                          {{ t('dialog.localization_audit.subscribe', '订阅') }}
                        </button>
                      </div>
                    </div>
                  </div>

                  <div v-if="canEnablePack(item)" class="flex shrink-0 flex-col items-end">
                    <button @click="enablePack(item)" :disabled="busy"
                      class="rounded-lg bg-accent-primary/20 px-3 py-1.5 text-xs font-bold text-accent-primary transition hover:bg-accent-primary/30 disabled:opacity-50">
                      {{ t('dialog.localization_audit.enable_pack', '启用汉化包') }}
                    </button>
                  </div>
                </div>
              </div>
            </div>
          </DynamicScrollerItem>
        </DynamicScroller>
      </div>
    </div>
  </CommonModalShell>
</template>

<script setup>
import { computed, onMounted, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { DynamicScroller, DynamicScrollerItem } from 'vue-virtual-scroller'
import { AlertTriangle, Download, FileText, Inbox, Languages, Loader2, RefreshCw, Search, X } from 'lucide-vue-next'
import CommonModalShell from '../../shared/components/modal/CommonModalShell.vue'
import CommonSwitch from '../../shared/components/input/CommonSwitch.vue'
import { useAppStore } from '../../app/stores/appStore'
import { useModStore } from '../mod/stores/modStore'
import { useConfirmStore } from '../../shared/components/modal/confirmStore'
import { checkResult, showUserErrorToast, toast } from '../../shared/lib/common'
import { t } from '../../shared/i18n.js'
import { countAuditItems, canEnablePack, filterAuditItems, getEnablePackTargets, sortAuditItems } from './localizationAudit.js'

const appStore = useAppStore()
const modStore = useModStore()
const confirmStore = useConfirmStore()

const isLoading = ref(false)
const isQuerying = ref(false)
const isExporting = ref(false)
const isEnabling = ref(false)
const subscribingId = ref('')
const busy = computed(() => isLoading.value || isQuerying.value || isEnabling.value || isExporting.value)
let loadVersion = 0
let queryId = ''
let disposed = false
const audit = ref(null)
const activeFilter = ref('all')
const searchQuery = ref('')
const showDisabled = ref(false)
const lastQueryMessage = ref('')

const options = reactive({
  allowOutdatedZh: false,
  allowTraditionalOnly: false,
  allowPartialZh: false,
})

const summary = computed(() => audit.value?.summary || {})
const listSeparator = computed(() => String(appStore.settings?.language || '').toLowerCase().startsWith('en') ? ', ' : '、')
const helpText = computed(() => t('dialog.localization_audit.help', '基于当前环境的模组扫描结果做只读体检：识别自带简体中文、已装汉化包、仅繁中、疑似部分汉化与缺失汉化的模组，并可查询工坊候选汉化包、订阅候选或一键启用已安装未启用的汉化包。\n没有语言文件的纯代码/贴图/补丁模组归为「无需汉化」，不参与缺失汉化统计与工坊候选查询。\n宽松判定开关只取消对应的问题提示，不改变模组状态，仅对本次体检生效。\n汉化包与原模组的关联优先使用依赖与归属推断，其次按名称或包 ID 包含关系兜底；多个启用汉化包并存时，最后加载的生效。'))
const gameInfoText = computed(() => {
  const data = audit.value
  if (!data) return ''
  return t('dialog.localization_audit.game_info', '游戏版本：{version}（主版本 {major}）· 生效模组 {total} 个', {
    version: data.game_version || t('dialog.localization_audit.version_unknown', '未检测到'),
    major: data.game_major || t('dialog.localization_audit.version_unknown', '未知'),
    total: summary.value.total || 0,
  })
})

const counts = computed(() => countAuditItems(audit.value?.items || [], {
  query: searchQuery.value,
  showDisabled: showDisabled.value,
}))

const cards = computed(() => [
  { key: 'all', label: t('dialog.localization_audit.card.all', '全部模组'), value: counts.value.all || 0, tone: 'text-text-main' },
  { key: 'builtin_zh', label: t('dialog.localization_audit.category.builtin_zh', '自带中文'), value: counts.value.builtin_zh || 0, tone: 'text-accent-tip' },
  { key: 'covered_by_pack', label: t('dialog.localization_audit.category.covered_by_pack', '已装汉化包'), value: counts.value.covered_by_pack || 0, tone: 'text-accent-primary' },
  { key: 'localization_pack', label: t('dialog.localization_audit.category.localization_pack', '汉化包'), value: counts.value.localization_pack || 0, tone: 'text-accent-special' },
  { key: 'missing_zh', label: t('dialog.localization_audit.category.missing_zh', '缺失汉化'), value: counts.value.missing_zh || 0, tone: 'text-accent-warning' },
  { key: 'no_l10n', label: t('dialog.localization_audit.category.no_l10n', '无需汉化'), value: counts.value.no_l10n || 0, tone: 'text-text-dim' },
  { key: 'has_candidates', label: t('dialog.localization_audit.card.has_candidates', '工坊有候选'), value: counts.value.has_candidates || 0, tone: 'text-accent-secondary' },
  { key: 'with_problems', label: t('dialog.localization_audit.card.with_problems', '待处理'), value: counts.value.with_problems || 0, tone: 'text-accent-danger' },
  { key: 'disabled', label: t('dialog.localization_audit.card.disabled', '已禁用'), value: counts.value.disabled || 0, tone: 'text-text-dim' },
])

const missingActiveItems = computed(() => (audit.value?.items || []).filter(item => (
  item.category === 'missing_zh' && item.active && !item.disabled && item.queryable
)))

const filteredItems = computed(() => filterAuditItems(audit.value?.items || [], {
  filter: activeFilter.value,
  query: searchQuery.value,
  showDisabled: showDisabled.value,
}))

const categoryLabel = (category) => {
  if (category === 'official') return t('dialog.localization_audit.category.official', '官方')
  if (category === 'builtin_zh') return t('dialog.localization_audit.category.builtin_zh', '自带中文')
  if (category === 'covered_by_pack') return t('dialog.localization_audit.category.covered_by_pack', '已装汉化包')
  if (category === 'localization_pack') return t('dialog.localization_audit.category.localization_pack', '汉化包')
  if (category === 'missing_zh') return t('dialog.localization_audit.category.missing_zh', '缺失汉化')
  if (category === 'no_l10n') return t('dialog.localization_audit.category.no_l10n', '无需汉化')
  return category || ''
}
const categoryBadgeClass = (category) => {
  if (category === 'official') return 'bg-bg-overlay/10 text-text-dim'
  if (category === 'builtin_zh') return 'bg-accent-tip/15 text-accent-tip'
  if (category === 'covered_by_pack') return 'bg-accent-primary/15 text-accent-primary'
  if (category === 'localization_pack') return 'bg-accent-special/15 text-accent-special'
  if (category === 'missing_zh') return 'bg-accent-warning/15 text-accent-warning'
  if (category === 'no_l10n') return 'bg-bg-overlay/10 text-text-dim'
  return 'bg-bg-overlay/10 text-text-dim'
}
const confidenceLabel = (confidence) => {
  if (confidence === 'high') return t('dialog.localization_audit.confidence.high', '高')
  if (confidence === 'medium') return t('dialog.localization_audit.confidence.medium', '中')
  return t('dialog.localization_audit.confidence.low', '低')
}
const confidenceClass = (confidence) => {
  if (confidence === 'high') return 'bg-accent-tip/15 text-accent-tip'
  if (confidence === 'medium') return 'bg-accent-primary/15 text-accent-primary'
  return 'bg-bg-overlay/10 text-text-dim'
}
const formatCount = (value) => Number(value || 0).toLocaleString()

const joinNames = (names, max) => {
  const list = (names || []).map(name => String(name || '').trim()).filter(Boolean)
  if (!list.length) return ''
  if (list.length <= max) return list.join(listSeparator.value)
  return t('dialog.localization_audit.join_more', '{names} 等 {count} 个', {
    names: list.slice(0, max).join(listSeparator.value),
    count: list.length,
  })
}

const displayNote = (item) => {
  const category = item.category
  if (category === 'official') return t('dialog.localization_audit.note.official', '官方内容 · 内置简体中文')
  if (category === 'builtin_zh') {
    const parts = [t('dialog.localization_audit.note.builtin_base', '内置简体中文 · {files} 个文件 · 条目 {entries}', {
      files: item.zh_files || 0,
      entries: item.zh_entries || 0,
    })]
    if (item.has_english && item.en_entries > 0) {
      parts.push(t('dialog.localization_audit.note.builtin_ratio', '英文语言包 {en_entries} 条（{percent}%）', {
        en_entries: item.en_entries,
        percent: item.zh_percent ?? 0,
      }))
    }
    if (item.has_traditional) parts.push(t('dialog.localization_audit.note.traditional', '另有繁中'))
    return parts.join(' · ')
  }
  if (category === 'localization_pack') {
    const targets = item.targets || []
    let note = targets.length
      ? t('dialog.localization_audit.note.pack_targets', '语言包 → {targets}', { targets: joinNames(targets.map(target => target.name), 3) })
      : t('dialog.localization_audit.note.pack_unmatched', '语言包 · 未匹配到原模组')
    if (item.outdated_allowed) note += ` · ${t('dialog.localization_audit.badge.outdated_allowed', '过时汉化（已允许）')}`
    return note
  }
  if (category === 'covered_by_pack') {
    const packs = item.packs || []
    if (item.effective_pack) {
      let note = t('dialog.localization_audit.note.covered', '汉化来自：{name}（生效）', { name: item.effective_pack.name })
      const enabledCount = packs.filter(pack => pack.active).length
      const disabledCount = packs.filter(pack => !pack.active).length
      if (enabledCount > 1) note += ` · ${t('dialog.localization_audit.note.more_enabled', '另有 {count} 个启用', { count: enabledCount - 1 })}`
      if (disabledCount > 0) note += ` · ${t('dialog.localization_audit.note.more_disabled', '{count} 个已安装未启用', { count: disabledCount })}`
      return note
    }
    return t('dialog.localization_audit.note.pack_disabled', '汉化包已安装但未启用：{packs}', { packs: joinNames(packs.map(pack => pack.name), 2) })
  }
  if (category === 'no_l10n') return t('dialog.localization_audit.note.no_l10n', '未发现语言文件 · 无需汉化')
  return t('dialog.localization_audit.note.missing', '缺失简体中文')
}

const displayProblem = (problem) => {
  const type = problem?.type || ''
  const params = problem?.params || {}
  if (type === 'multi_pack') {
    return t('dialog.localization_audit.problem.multi_pack', '多汉化包并存：{count} 个已启用（生效：{effective}）', {
      count: params.count || 0,
      effective: params.effective || '',
    })
  }
  if (type === 'pack_disabled') {
    return t('dialog.localization_audit.problem.pack_disabled', '汉化包已安装但未启用：{packs}', { packs: params.packs || '' })
  }
  if (type === 'pack_unmatched') return t('dialog.localization_audit.problem.pack_unmatched', '汉化包未匹配到原模组')
  if (type === 'traditional_only') return t('dialog.localization_audit.problem.traditional_only', '仅有繁体中文，无简体')
  if (type === 'partial_zh') {
    return t('dialog.localization_audit.problem.partial_zh', '疑似部分汉化：中文条目 {zh_entries} / 英文条目 {en_entries}（相对英文语言包 {percent}%）', {
      zh_entries: params.zh_entries || 0,
      en_entries: params.en_entries || 0,
      percent: params.percent || 0,
    })
  }
  if (type === 'pack_version_mismatch') {
    return t('dialog.localization_audit.problem.pack_version_mismatch', '汉化包可能不适用于当前游戏版本 {game_major}（标注支持 {supported}）', {
      game_major: params.game_major || '',
      supported: (params.supported || []).join(listSeparator.value),
    })
  }
  return type
}

const rowSizeDependencies = (item) => [
  (item.problems || []).length,
  (item.candidates || []).length,
  item.note || '',
]

const closeModal = () => {
  appStore.uiState.showLocalizationAuditModal = false
}

const selectCard = (key) => {
  activeFilter.value = key
  if (key === 'disabled') showDisabled.value = true
}

watch(showDisabled, value => {
  if (!value && activeFilter.value === 'disabled') activeFilter.value = 'all'
})

const loadAudit = async ({ silent = false } = {}) => {
  if (!window.pywebview) return
  const version = ++loadVersion
  isLoading.value = true
  try {
    const res = await window.pywebview.api.localization_audit({ ...options })
    if (version !== loadVersion) return
    if (checkResult(res, t('check.localization_audit.load', '汉化体检'), false, { silent })) {
      const data = res.data || null
      audit.value = data ? { ...data, items: sortAuditItems(data.items || []) } : null
      if (!audit.value?.items?.some(item => (item.candidates || []).length)) lastQueryMessage.value = ''
    }
  } catch (e) {
    if (!silent && version === loadVersion) showUserErrorToast(e, t('toast.localization_audit.load_failed', '汉化体检失败。请确认当前环境已正确扫描模组后重试。'))
  } finally {
    if (version === loadVersion) isLoading.value = false
  }
}

watch(options, () => {
  void loadAudit()
})

const cancelQuery = () => {
  if (!queryId) return
  const id = queryId
  queryId = ''
  void window.pywebview.api.localization_cancel_query(id).catch(error => {
    if (!disposed) showUserErrorToast(error, t('common.action.cancel', '取消'))
  })
}

onBeforeUnmount(() => {
  disposed = true
  loadVersion++
  cancelQuery()
})

const queryCandidates = async () => {
  if (isQuerying.value || !window.pywebview) return
  if (!missingActiveItems.value.length) return
  const id = Array.from(crypto.getRandomValues(new Uint32Array(4))).join('-')
  queryId = id
  isQuerying.value = true
  lastQueryMessage.value = ''
  try {
    const res = await window.pywebview.api.localization_query_candidates(null, { ...options }, id)
    if (queryId !== id) return
    if (!checkResult(res, t('check.localization_audit.query_candidates', '查询工坊候选'))) return
    const data = res.data || {}
    const results = data.results || {}
    const items = audit.value?.items || []
    items.forEach(item => {
      const entry = results[item.package_id]
      if (entry && Array.isArray(entry.candidates)) item.candidates = entry.candidates
    })
    if (audit.value) {
      audit.value.items = sortAuditItems(items)
      if (data.summary) audit.value.summary = data.summary
    }
    const entries = Object.values(results)
    const found = entries.filter(entry => (entry.candidates || []).length).length
    const errors = entries.filter(entry => entry.error).length
    let message = errors
      ? t('dialog.localization_audit.query_done_with_errors', '已查询 {queried} 个模组，{found} 个有候选，{errors} 个失败', { queried: entries.length, found, errors })
      : t('dialog.localization_audit.query_done', '已查询 {queried} 个模组，{found} 个有候选', { queried: entries.length, found })
    if (data.source === 'cache_fallback') {
      message += ` · ${t('dialog.localization_audit.query_fallback', '在线搜索失败，已回退到本地工坊缓存')}`
    } else if (data.source === 'cache') {
      message += ` · ${t('dialog.localization_audit.query_source_cache_hint', '未配置 Steam Web API Key，仅搜索本地工坊缓存')}`
    }
    lastQueryMessage.value = message
  } catch (e) {
    if (queryId === id) showUserErrorToast(e, t('toast.localization_audit.query_failed', '查询工坊汉化候选失败。请检查网络连接、Steam Web API Key 或本地工坊缓存后重试。'))
  } finally {
    queryId = ''
    isQuerying.value = false
  }
}

const exportReport = async (format) => {
  if (isExporting.value || !window.pywebview) return
  isExporting.value = true
  try {
    const res = await window.pywebview.api.localization_export_report(format, { ...options })
    if (res?.status === 'warning') return
    if (checkResult(res, t('check.localization_audit.export_report', '导出汉化体检报告'))) {
      toast.success(t('toast.localization_audit.report_exported', '报告已导出：{path}', { path: res.data?.path || '' }))
    }
  } catch (e) {
    showUserErrorToast(e, t('toast.localization_audit.export_failed', '导出汉化体检报告失败。请检查目标目录权限后重试。'))
  } finally {
    isExporting.value = false
  }
}

const openWorkshop = async (workshopId) => {
  if (!window.pywebview || !workshopId) return
  try {
    const res = await window.pywebview.api.steam_open_workshop_page(String(workshopId))
    checkResult(res, t('check.localization_audit.open_workshop', '打开工坊页面'))
  } catch (e) {
    showUserErrorToast(e, t('toast.localization_audit.open_workshop_failed', '无法打开工坊页面。请确认 Steam 已启动后重试。'))
  }
}

const subscribeCandidate = async (candidate) => {
  if (!window.pywebview || subscribingId.value) return
  subscribingId.value = candidate.workshop_id
  try {
    const res = await window.pywebview.api.steam_subscribe([String(candidate.workshop_id)])
    checkResult(res, t('check.localization_audit.subscribe', '订阅汉化包'), true)
  } catch (e) {
    showUserErrorToast(e, t('toast.localization_audit.subscribe_failed', '订阅请求未发送。请确认 Steam 已启动并登录后重试。'))
  } finally {
    subscribingId.value = ''
  }
}

const enablePack = async (item) => {
  if (isEnabling.value || !window.pywebview) return
  const dirtyWarning = () => toast.warning(t('dialog.localization_audit.unsaved_order', '加载顺序有未保存的更改，请先保存或撤销。'))
  if (modStore.isDirty) return dirtyWarning()
  const baseline = { ...modStore.activeLoadVersionToken }
  const pendingPacks = getEnablePackTargets(item)
  const ids = pendingPacks.map(pack => pack.package_id).filter(Boolean)
  if (!ids.length) return
  const names = pendingPacks.map(pack => pack.name).join(listSeparator.value)
  const ok = await confirmStore.confirmAction(
    t('dialog.localization_audit.confirm_enable_title', '启用汉化包'),
    t('dialog.localization_audit.confirm_enable_message', '将把「{names}」插入当前启用列表并保存到 ModsConfig.xml。是否继续？', { names }),
    {
      type: 'info',
      confirmText: t('dialog.localization_audit.enable_pack', '启用汉化包'),
      cancelText: t('common.action.cancel', '取消'),
    },
  )
  if (!ok || disposed || busy.value) return
  if (modStore.isDirty) return dirtyWarning()
  isEnabling.value = true
  try {
    const res = await window.pywebview.api.localization_enable_packs(ids, baseline)
    const success = checkResult(res, t('check.localization_audit.enable_pack', '启用汉化包'))
    if (!success && !res?.data?.saved) return
    if (modStore.isDirty) return dirtyWarning()
    const data = res.data || {}
    const nextActive = Array.isArray(data.active_ids) ? data.active_ids : []
    if (nextActive.length) {
      modStore.setListIds('active', nextActive)
      modStore.setActiveLoadBaseline(nextActive, data.modify_time || Date.now(), data.version_token || {})
      modStore.updateInactiveIds?.()
      void modStore.updateModTime?.()
    }
    void appStore.refreshModEnrichment?.({ silent: true })
    if (success) toast.success(t('toast.localization_audit.packs_enabled', '已启用汉化包并保存加载顺序'))
    if (!disposed) await loadAudit({ silent: true })
  } catch (e) {
    showUserErrorToast(e, t('toast.localization_audit.enable_failed', '启用汉化包失败。请检查目标汉化包状态、规则配置和 ModsConfig.xml 写入权限。'))
  } finally {
    isEnabling.value = false
  }
}

onMounted(() => {
  void loadAudit()
})
</script>
