<template>
  <CommonModalShell
    :show="appStore.uiState.showModVaultModal"
    :title="t('dialog.mod_vault.title', '防下架本地保险箱')"
    :description="t('dialog.mod_vault.description', '独立保存工坊模组的增量快照（不污染模组列表）。工坊模组突然下架或更新引发红字时，可一键复活或回滚到本地安全目录，防止坏档。')"
    size="page"
    :z-index="126"
    accent="primary"
    content-class="h-full"
    @close="closeModal"
  >
    <template #header-actions>
      <button
        class="rounded-lg border border-accent-primary/35 bg-accent-primary/15 px-3 py-2 text-xs font-bold text-accent-primary transition-colors hover:bg-accent-primary/25 disabled:opacity-50"
        :disabled="vault.summary.is_snapshotting || vault.isLoading"
        v-tooltip="t('dialog.mod_vault.snapshot_active_tip', '对当前环境已启用的工坊模组执行增量留档，未变动的模组自动跳过')"
        @click="triggerSnapshot('active')"
      >
        <ShieldPlus class="mr-1 inline size-3.5" />
        {{ t('dialog.mod_vault.snapshot_active', '留档已启用') }}
      </button>
      <button
        class="rounded-lg border border-border-base/15 bg-bg-overlay/5 px-3 py-2 text-xs font-bold text-text-main transition-colors hover:bg-bg-overlay/15 disabled:opacity-50"
        :disabled="vault.summary.is_snapshotting || vault.isLoading"
        v-tooltip="t('dialog.mod_vault.snapshot_all_tip', '对全部已安装的 Steam 工坊模组执行增量留档')"
        @click="triggerSnapshot('all')"
      >
        <Archive class="mr-1 inline size-3.5" />
        {{ t('dialog.mod_vault.snapshot_all', '留档全部工坊') }}
      </button>
      <button
        v-if="vault.summary.delisted_count > 0"
        class="rounded-lg border border-accent-danger/40 bg-accent-danger/15 px-3 py-2 text-xs font-bold text-accent-danger transition-colors hover:bg-accent-danger/25 disabled:opacity-50"
        :disabled="vault.isRestoring"
        v-tooltip="t('dialog.mod_vault.restore_all_delisted_tip', '将所有已下架/丢失的工坊模组一键复活到本地安全目录')"
        @click="restoreAllDelisted"
      >
        <RotateCcw class="mr-1 inline size-3.5" />
        {{ t('dialog.mod_vault.restore_all_delisted', '一键复活全部下架 ({count})', { count: vault.summary.delisted_count }) }}
      </button>
      <button
        class="rounded-lg border border-border-base/10 bg-bg-overlay/5 px-3 py-2 text-xs font-bold text-text-main transition-colors hover:bg-bg-overlay/10 disabled:opacity-50"
        :disabled="vault.isLoading"
        v-tooltip="t('dialog.mod_vault.refresh_tip', '重新核对工坊模组与保险箱备份状态')"
        @click="appStore.refreshModVaultOverview({ silent: false })"
      >
        <RefreshCw class="mr-1 inline size-3.5" :class="{ 'animate-spin': vault.isLoading }" />
        {{ t('common.action.refresh', '刷新') }}
      </button>
      <button
        v-if="vault.summary.vault_dir"
        class="rounded-lg border border-border-base/10 bg-bg-overlay/5 px-3 py-2 text-xs font-bold text-text-dim transition-colors hover:text-text-main hover:bg-bg-overlay/10"
        v-tooltip="t('dialog.mod_vault.open_dir_tip', '打开保险箱存储目录')"
        @click="appStore.openPath(vault.summary.vault_dir)"
      >
        <FolderOpen class="mr-1 inline size-3.5" />
        {{ t('dialog.mod_vault.open_dir', '目录') }}
      </button>
    </template>

    <div class="flex h-full min-h-0 flex-col overflow-hidden">
      <!-- 顶部汇总与筛选栏 -->
      <div class="flex flex-wrap items-center justify-between gap-3 border-b border-border-base/10 bg-bg-muted px-5 py-3">
        <div class="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-text-dim">
          <span>{{ t('dialog.mod_vault.summary_total', '已留档 {count} 个', { count: vault.summary.item_count || 0 }) }}</span>
          <span v-if="vault.summary.delisted_count > 0" class="font-bold text-accent-danger">
            {{ t('dialog.mod_vault.summary_delisted', '已下架可复活 {count} 个', { count: vault.summary.delisted_count }) }}
          </span>
          <span v-if="vault.summary.modified_count > 0" class="font-bold text-accent-warn">
            {{ t('dialog.mod_vault.summary_modified', '工坊已变动可回滚 {count} 个', { count: vault.summary.modified_count }) }}
          </span>
          <span>{{ t('dialog.mod_vault.summary_size', '占用 {size}', { size: formatBytes(vault.summary.total_bytes || 0) }) }}</span>
          <span v-if="vault.summary.restore_target_dir" class="truncate max-w-xs" :title="vault.summary.restore_target_dir">
            {{ t('dialog.mod_vault.summary_target', '复活目录: {dir}', { dir: vault.summary.restore_target_dir }) }}
          </span>
        </div>

        <div class="flex flex-wrap items-center gap-2">
          <div class="flex items-center rounded-lg border border-border-base/10 bg-bg-surface/60 p-0.5 text-xs">
            <button
              v-for="tab in filterTabs"
              :key="tab.value"
              type="button"
              class="rounded-md px-2.5 py-1 font-bold transition-colors"
              :class="activeFilter === tab.value ? 'bg-accent-primary/20 text-accent-primary' : 'text-text-dim hover:text-text-main'"
              @click="activeFilter = tab.value"
            >
              {{ tab.label }}
            </button>
          </div>
          <input
            v-model.trim="searchQuery"
            type="text"
            :placeholder="t('dialog.mod_vault.search_placeholder', '搜索模组名 / 包名 / 工坊ID...')"
            class="w-56 rounded-lg border border-border-base/15 bg-bg-surface/80 px-3 py-1.5 text-xs text-text-main placeholder:text-text-dim/60 focus:border-accent-primary/50 focus:outline-none"
          />
        </div>
      </div>

      <!-- 主体列表 -->
      <div v-if="vault.isLoading && vault.items.length === 0" class="flex min-h-0 flex-1 items-center justify-center gap-3 text-sm text-text-dim">
        <Loader2 class="size-5 animate-spin text-accent-primary" />
        {{ t('dialog.mod_vault.loading', '正在核对保险箱快照状态...') }}
      </div>

      <div v-else-if="filteredItems.length === 0" class="flex min-h-0 flex-1 flex-col items-center justify-center gap-3 px-6 text-center text-sm text-text-dim">
        <ShieldCheck class="size-14 opacity-40" />
        <p v-if="vault.items.length === 0">
          {{ t('dialog.mod_vault.empty', '防下架保险箱还是空的。点击右上角「留档已启用」或顶部「暂停更新」即可为当前模组建立安全快照。') }}
        </p>
        <p v-else>
          {{ t('dialog.mod_vault.empty_filtered', '当前筛选条件下没有匹配的保险箱记录') }}
        </p>
      </div>

      <div v-else class="min-h-0 flex-1 overflow-y-auto px-5 py-4">
        <div class="space-y-2">
          <div
            v-for="item in filteredItems"
            :key="item.workshop_id"
            class="flex items-center justify-between gap-4 rounded-lg border border-border-base/10 bg-bg-muted/60 px-4 py-3 transition-colors hover:border-border-base/25"
          >
            <div class="min-w-0 flex-1">
              <div class="flex flex-wrap items-center gap-2">
                <span class="truncate text-sm font-bold text-text-main">{{ item.name }}</span>
                <span
                  class="rounded px-1.5 py-0.5 text-[11px] font-bold"
                  :class="statusBadgeClass(item.status)"
                >
                  {{ statusLabel(item.status) }}
                </span>
                <span v-if="item.is_active" class="rounded bg-accent-primary/15 px-1.5 py-0.5 text-[11px] font-bold text-accent-primary">
                  {{ t('dialog.mod_vault.tag_active', '当前启用') }}
                </span>
              </div>
              <div class="mt-1 flex flex-wrap items-center gap-x-4 gap-y-0.5 text-xs text-text-dim">
                <span v-if="item.package_id" class="font-mono">{{ item.package_id }}</span>
                <span>ID: {{ item.workshop_id }}</span>
                <span>{{ formatBytes(item.total_bytes) }}</span>
                <span v-if="item.snapshot_time">{{ t('dialog.mod_vault.snapshot_at', '留档于 {time}', { time: formatTime(item.snapshot_time) }) }}</span>
              </div>
            </div>

            <div class="flex shrink-0 items-center gap-2">
              <button
                type="button"
                class="rounded-lg border px-3 py-1.5 text-xs font-bold transition-colors disabled:opacity-50"
                :class="item.status === 'delisted_recoverable'
                  ? 'border-accent-danger/45 bg-accent-danger/15 text-accent-danger hover:bg-accent-danger/25'
                  : 'border-accent-primary/35 bg-accent-primary/10 text-accent-primary hover:bg-accent-primary/20'"
                :disabled="vault.isRestoring"
                v-tooltip="item.status === 'delisted_recoverable'
                  ? t('dialog.mod_vault.restore_delisted_tip', '工坊目录已丢失，点击将其复活到本地安全目录防止坏档')
                  : t('dialog.mod_vault.restore_rollback_tip', '将保险箱中的留档版本还原到本地目录，覆盖或接管新版')"
                @click="restoreSingle(item)"
              >
                <RotateCcw class="mr-1 inline size-3.5" />
                {{ item.status === 'delisted_recoverable'
                  ? t('dialog.mod_vault.action_revive', '复活到本地')
                  : t('dialog.mod_vault.action_rollback', '还原到本地') }}
              </button>
              <button
                type="button"
                class="rounded-lg border border-border-base/15 bg-bg-overlay/5 p-1.5 text-text-dim transition-colors hover:border-accent-danger/40 hover:text-accent-danger disabled:opacity-50"
                :disabled="vault.isDeleting"
                v-tooltip="t('dialog.mod_vault.delete_tip', '从保险箱删除此留档以释放空间')"
                @click="deleteSingle(item)"
              >
                <Trash2 class="size-3.5" />
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  </CommonModalShell>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import CommonModalShell from '../../shared/components/modal/CommonModalShell.vue'
import { useAppStore } from '../../app/stores/appStore'
import { Archive, FolderOpen, Loader2, RefreshCw, RotateCcw, ShieldCheck, ShieldPlus, Trash2 } from 'lucide-vue-next'
import { t } from '../../shared/i18n.js'

const appStore = useAppStore()
const vault = computed(() => appStore.modVaultState)
const activeFilter = ref('all')
const searchQuery = ref('')

const filterTabs = computed(() => [
  { value: 'all', label: t('dialog.mod_vault.filter_all', '全部') },
  { value: 'delisted_recoverable', label: t('dialog.mod_vault.filter_delisted', '已下架') },
  { value: 'modified_recoverable', label: t('dialog.mod_vault.filter_modified', '已变动') },
  { value: 'protected', label: t('dialog.mod_vault.filter_protected', '保护中') },
])

const filteredItems = computed(() => {
  const q = searchQuery.value.toLowerCase()
  return (vault.value.items || []).filter((item) => {
    if (activeFilter.value !== 'all' && item.status !== activeFilter.value) return false
    if (!q) return true
    return (
      String(item.name || '').toLowerCase().includes(q)
      || String(item.package_id || '').toLowerCase().includes(q)
      || String(item.workshop_id || '').toLowerCase().includes(q)
    )
  })
})

const statusLabel = (status) => {
  if (status === 'delisted_recoverable') return t('dialog.mod_vault.status_delisted', '工坊已下架 · 可复活')
  if (status === 'modified_recoverable') return t('dialog.mod_vault.status_modified', '工坊已变动 · 可回滚')
  if (status === 'restored_local') return t('dialog.mod_vault.status_restored', '已在本地复活')
  return t('dialog.mod_vault.status_protected', '已留档保护')
}

const statusBadgeClass = (status) => {
  if (status === 'delisted_recoverable') return 'bg-accent-danger/20 text-accent-danger'
  if (status === 'modified_recoverable') return 'bg-accent-warn/20 text-accent-warn'
  if (status === 'restored_local') return 'bg-accent-special/20 text-accent-special'
  return 'bg-bg-overlay/15 text-text-dim'
}

const formatBytes = (bytes) => {
  const n = Number(bytes || 0)
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  if (n < 1024 * 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MB`
  return `${(n / (1024 * 1024 * 1024)).toFixed(2)} GB`
}

const formatTime = (ms) => {
  if (!ms) return ''
  try {
    return new Date(ms).toLocaleString()
  } catch {
    return ''
  }
}

const closeModal = () => {
  appStore.uiState.showModVaultModal = false
}

const triggerSnapshot = async (scope) => {
  await appStore.createModVaultSnapshot(scope)
}

const restoreSingle = async (item) => {
  await appStore.restoreModVaultItems([item.workshop_id])
}

const restoreAllDelisted = async () => {
  const wids = (vault.value.items || [])
    .filter((item) => item.status === 'delisted_recoverable')
    .map((item) => item.workshop_id)
  if (wids.length > 0) {
    await appStore.restoreModVaultItems(wids)
  }
}

const deleteSingle = async (item) => {
  await appStore.deleteModVaultItems([item.workshop_id])
}

onMounted(() => {
  if (appStore.uiState.showModVaultModal) {
    void appStore.refreshModVaultOverview({ silent: true })
  }
})

watch(
  () => appStore.uiState.showModVaultModal,
  (visible) => {
    if (visible) {
      void appStore.refreshModVaultOverview({ silent: true })
    }
  }
)
</script>
