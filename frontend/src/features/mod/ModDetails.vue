<template>
  <div v-if="selectedMod" class="flex flex-col h-full p-1 bg-bg-surface/50 select-text">
    
    <!-- 1. 顶部大图与标题区 (保持原有设计风格但优化) -->
    <div v-viewer="imageViewerOptions" class="w-full aspect-video opacity-90 backdrop-blur-sm bg-bg-inset/80 rounded-xl overflow-hidden relative border border-border-base/10 shadow-lg group">

      <!-- 图片 (优先显示大图，没有大图时回退显示 store 中的缩略图，防止留白) -->
      <Transition :name="appStore.settings.ui.detail_delay ?'fade': ''">
        <!-- 这里的 key Mod ID，变动时触发动画 -->
        <img v-if="selectedMod.preview_path" :key="selectedMod.package_id" :src="appStore.getLocalUrl(selectedMod.preview_path)"
          class="absolute inset-0 w-full h-full cursor-zoom-in object-cover" loading="lazy"/>
        <!-- 文字提示兜底 -->
        <div v-else class="absolute inset-0 flex items-center justify-center text-text-subtle/70 bg-bg-surface">
          <div class="text-center">
            <div class="text-4xl mb-2 opacity-20">IMG</div>
            <div class="text-xs">{{ t('ui.mod_details.image_missing', '图片不存在') }}</div>
          </div>
        </div>
      </Transition>
      <!-- Mod版本 -->
      <div v-tooltip="t('tooltip.mod_details.mod_version', 'Mod版本')" class="absolute top-1.5 left-2 px-1 py-0.5 rounded text-xs text-text-main font-bold text-shadow-lg bg-bg-surface/20 border border-border-base/5">
        v {{ selectedMod.version ? selectedMod.version : t('common.status.unknown_version', '版本未知') }}
      </div>
      <!-- 支持版本标签 -->
      <div v-tooltip="t('tooltip.mod_details.supported_versions', '支持的游戏版本')" v-if="displayVersions.length" class="absolute p-0 top-1.5 right-2 z-10 pointer-events-none hover:opacity-20">
        <span v-for="versions in displayVersions" :key="versions" :class="versionIsCompatible(versions) ? 'bg-accent-success/70 text-on-accent-success' : 'bg-accent-cool/60 text-on-accent-cool'"
          class="px-1 py-0.4 m-0.5 rounded-md border border-border-base/18 text-xs font-bold text-shadow-2xs shadow-md">
          {{ versions }}
        </span>
      </div>
      <!-- 标题 -->
      <div class="@container absolute bottom-0 inset-x-0 bg-linear-to-t from-bg-deep/90 to-transparent p-2 pt-12">
        <!-- 大小：{{ computedFontSize }}
        字数：{{ selectedMod.name.length }} -->
        <h2 class="font-bold leading-tight line-clamp-2 text-shadow wrap-break-word adaptive-text"
          @contextmenu.prevent.stop="copyDetailValue(t('common.field.name', '名称'), selectedMod.name)"
          :style="{ fontSize: computedFontSize }" v-tooltip="selectedMod.name">{{ selectedMod.name }}</h2>
      </div>
    </div>
    <div v-if="selectedMod.disabled" class="mb-1 rounded-lg border border-accent-danger/25 bg-accent-danger/10 p-2 text-xs text-accent-danger" role="alert">
      <strong>{{ t('ui.mod.status.disabled', '已禁用') }}</strong>
      <p>{{ t('issue.message.disabled_mod', '该模组已被禁用，将不会在游戏中加载。文件仍保留，可在“已禁用”列表中重新启用。') }}</p>
    </div>
    <!-- 2. 内容滚动区 -->
    <div class="flex-1 overflow-y-auto overflow-x-hidden custom-scrollbar pt-3 space-y-4">
      <!-- 包ID -->
      <div class="px-2 text-xs flex items-center justify-between gap-1 text-text-dim tracking-wider border-b border-border-base/5 pb-1" v-tooltip="selectedMod.package_id"
        @contextmenu.prevent.stop="copyDetailValue(t('common.field.package_id', '包名'), selectedMod.package_id_raw || selectedMod.package_id)">
        <div class="flex min-w-0 flex-1 items-center gap-1">
          <svg class="size-4 shrink-0" viewBox="0 0 48 48" fill="none" xmlns="http://www.w3.org/2000/svg"><path d="M44 14L24 4L4 14V34L24 44L44 34V14Z" stroke="currentColor" stroke-width="3" stroke-linejoin="round"/><path d="M4 14L24 24" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/><path d="M24 44V24" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/><path d="M44 14L24 24" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/><path d="M34 9L14 19" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/></svg>
          <span class="truncate flex-1 min-w-0">{{ selectedMod.package_id_raw || selectedMod.package_id }}</span>
        </div>
        <button type="button" class="shrink-0 rounded-md p-1 text-text-dim transition-colors hover:bg-bg-overlay/10 hover:text-accent-primary active:scale-95"
          v-tooltip="t('tooltip.mod_details.locate_current', '定位当前 Mod 所在列表位置')" @click.stop="targetItem(selectedMod.package_id)">
          <Crosshair class="size-4" />
        </button>
      </div>
      <!-- 遍历布局配置 -->
      <template v-for="block in layoutConfig" :key="block.id">
        <!-- 只有当 visible 为 true 时才渲染 -->
        <template v-if="block.visible">

          <!-- 作者信息与路径 -->
          <div v-if="block.id === 'basic_info'" class="p-1 space-y-2">
            <h3 class="text-xs font-bold text-text-dim uppercase tracking-wider border-b border-border-base/5 pb-1">
              {{ appStore.DETAILS_LAYOUT_MAPS[block.id].label }}
            </h3>
            <div class="grid grid-flow-row-dense grid-cols-2 gap-1.5">
              <!-- 作者 -->
              <div class="col-span-2 flex items-center gap-1 bg-bg-overlay/5 rounded-lg p-1.5 border border-border-base/5 space-y-1">
                <svg class="text-text-dim size-6" viewBox="0 0 48 48" fill="none" xmlns="http://www.w3.org/2000/svg"><path d="M24 20C27.866 20 31 16.866 31 13C31 9.13401 27.866 6 24 6C20.134 6 17 9.13401 17 13C17 16.866 20.134 20 24 20Z" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/><path d="M6 40.8V42H42V40.8C42 36.3196 42 34.0794 41.1281 32.3681C40.3611 30.8628 39.1372 29.6389 37.6319 28.8719C35.9206 28 33.6804 28 29.2 28H18.8C14.3196 28 12.0794 28 10.3681 28.8719C8.86278 29.6389 7.63893 30.8628 6.87195 32.3681C6 34.0794 6 36.3196 6 40.8Z" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/></svg>
                <div class="flex-1 min-w-0 m-0 space-y-1">
                  <div class="text-xs text-text-dim uppercase">{{ t('common.field.author', '作者') }}</div>
                  <div class="flex flex-wrap gap-1" v-tooltip="selectedMod.author?.join(', ')">
                    <span v-if="selectedMod.author?.length" v-for="author in selectedMod.author" :key="author"
                      v-tooltip="t('tooltip.mod_details.author_item', '作者：{author}\n[[左键筛选/右键复制]]', { author })"
                      @click.stop="toggleMainListExactFilter('author', author, t('common.field.author', '作者'))"
                      @contextmenu.prevent.stop="copyDetailValue(t('common.field.author', '作者'), author)"
                      class="px-1 rounded bg-accent-highlight/20 text-text-soft text-sm border border-accent-highlight/20 flex items-center gap-1 group cursor-pointer">
                      {{ author }}
                    </span>
                    <span v-else v-tooltip="t('common.status.unknown', '未知')" class="px-1 rounded bg-bg-overlay/10 text-text-dim text-sm border border-border-base/18 flex items-center gap-1 group">
                      {{ t('common.status.unknown', '未知') }}
                    </span>
                  </div>
                </div>
              </div>
              <!-- 支持语言 -->
              <div class="col-span-2 flex items-center gap-1 bg-bg-overlay/5 rounded-lg p-1.5 border border-border-base/5">
                <svg class="text-text-dim size-6" viewBox="0 0 48 48" fill="none" xmlns="http://www.w3.org/2000/svg"><path d="M28.2857 37H39.7143M42 42L39.7143 37L42 42ZM26 42L28.2857 37L26 42ZM28.2857 37L34 24L39.7143 37H28.2857Z" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/><path d="M16 6L17 9" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/><path d="M6 11H28" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/><path d="M10 16C10 16 11.7895 22.2609 16.2632 25.7391C20.7368 29.2174 28 32 28 32" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/><path d="M24 11C24 11 22.2105 19.2174 17.7368 23.7826C13.2632 28.3478 6 32 6 32" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/></svg>
                <div class="flex-1 min-w-0 m-0 space-y-1">
                  <div class="text-xs text-text-dim uppercase">{{ t('common.field.supported_languages', '支持语言') }}</div>
                  <div class="flex flex-wrap gap-1" v-tooltip="selectedMod.supported_languages?.join(', ')">
                    <span v-if="selectedMod.supported_languages?.length" v-for="lang in selectedMod.supported_languages" :key="lang"
                      v-tooltip="t('tooltip.mod_details.language_item', '语言：{lang}\n[[左键筛选/右键复制]]', { lang })"
                      @click.stop="toggleMainListExactFilter('supported_languages', lang, t('common.field.language', '语言'))"
                      @contextmenu.prevent.stop="copyDetailValue(t('common.field.language', '语言'), lang)"
                      class="px-1 rounded bg-accent-secondary/20 text-accent-secondary text-sm border border-accent-secondary/20 flex items-center gap-1 group cursor-pointer">
                      {{ lang }}
                    </span>
                    <span v-else v-tooltip="t('common.status.unknown', '未知')" class="px-1 rounded bg-bg-overlay/10 text-text-dim text-sm border border-border-base/18 flex items-center gap-1 group">
                      {{ t('common.status.unknown', '未知') }}
                    </span>
                  </div>
                </div>
              </div>
              <!-- Url显示 -->
              <div v-tooltip="selectedMod.url" class="flex gap-1 justify-between items-center bg-bg-overlay/5 rounded-lg p-1.5 border border-border-base/5 "
                :class="[selectedMod.source === 'local' || !selectedMod.url ? 'text-text-dim pointer-events-none' : 'cursor-pointer hover:bg-bg-overlay/10']"
                @contextmenu.prevent.stop="copyDetailValue(t('common.field.source_url', '来源地址'), selectedMod.url)"
                @click="openUrl(selectedMod.url)">
                <svg v-if="selectedMod.source==='workshop'" class="fill-current -m-0.5 size-7" viewBox="0 0 640 640" xmlns="http://www.w3.org/2000/svg"><path d="M568 320C568 457 456.8 568 319.6 568C205.8 568 110 491.7 80.6 387.6L175.8 426.9C182.2 459 210.7 483.3 244.7 483.3C283.9 483.3 316.6 450.9 314.9 409.8L399.4 349.6C451.5 350.9 495.2 308.7 495.2 256.1C495.2 204.5 453.2 162.6 401.5 162.6C349.8 162.6 307.8 204.6 307.8 256.1L307.8 257.3L248.6 343C233.1 342.1 217.9 346.4 205.1 355.1L72 300.1C82.2 172.4 189.1 72 319.6 72C456.8 72 568 183 568 320zM227.7 448.3L197.2 435.7C202.8 447.3 212.5 456.5 224.4 461.5C251.3 472.7 282.2 459.9 293.4 433.1C298.8 420.1 298.9 405.8 293.5 392.8C288.1 379.8 278 369.6 265 364.2C252.1 358.8 238.3 359 226.1 363.6L257.6 376.6C277.4 384.8 286.8 407.5 278.5 427.3C270.2 447.2 247.5 456.5 227.7 448.3zM401.5 193.8C435.9 193.8 463.8 221.7 463.8 256.1C463.8 290.5 435.9 318.4 401.5 318.4C367.1 318.4 339.2 290.5 339.2 256.1C339.2 221.7 367.1 193.8 401.5 193.8zM401.6 302.8C427.4 302.8 448.4 281.8 448.4 256C448.4 230.2 427.4 209.2 401.6 209.2C375.8 209.2 354.8 230.2 354.8 256C354.8 281.8 375.8 302.8 401.6 302.8z"/></svg>
                <svg v-else-if="selectedMod.source==='github'" class="fill-current -m-0.5 size-7" viewBox="0 0 640 640" xmlns="http://www.w3.org/2000/svg"><path d="M237.9 461.4C237.9 463.4 235.6 465 232.7 465C229.4 465.3 227.1 463.7 227.1 461.4C227.1 459.4 229.4 457.8 232.3 457.8C235.3 457.5 237.9 459.1 237.9 461.4zM206.8 456.9C206.1 458.9 208.1 461.2 211.1 461.8C213.7 462.8 216.7 461.8 217.3 459.8C217.9 457.8 216 455.5 213 454.6C210.4 453.9 207.5 454.9 206.8 456.9zM251 455.2C248.1 455.9 246.1 457.8 246.4 460.1C246.7 462.1 249.3 463.4 252.3 462.7C255.2 462 257.2 460.1 256.9 458.1C256.6 456.2 253.9 454.9 251 455.2zM316.8 72C178.1 72 72 177.3 72 316C72 426.9 141.8 521.8 241.5 555.2C254.3 557.5 258.8 549.6 258.8 543.1C258.8 536.9 258.5 502.7 258.5 481.7C258.5 481.7 188.5 496.7 173.8 451.9C173.8 451.9 162.4 422.8 146 415.3C146 415.3 123.1 399.6 147.6 399.9C147.6 399.9 172.5 401.9 186.2 425.7C208.1 464.3 244.8 453.2 259.1 446.6C261.4 430.6 267.9 419.5 275.1 412.9C219.2 406.7 162.8 398.6 162.8 302.4C162.8 274.9 170.4 261.1 186.4 243.5C183.8 237 175.3 210.2 189 175.6C209.9 169.1 258 202.6 258 202.6C278 197 299.5 194.1 320.8 194.1C342.1 194.1 363.6 197 383.6 202.6C383.6 202.6 431.7 169 452.6 175.6C466.3 210.3 457.8 237 455.2 243.5C471.2 261.2 481 275 481 302.4C481 398.9 422.1 406.6 366.2 412.9C375.4 420.8 383.2 435.8 383.2 459.3C383.2 493 382.9 534.7 382.9 542.9C382.9 549.4 387.5 557.3 400.2 555C500.2 521.8 568 426.9 568 316C568 177.3 455.5 72 316.8 72zM169.2 416.9C167.9 417.9 168.2 420.2 169.9 422.1C171.5 423.7 173.8 424.4 175.1 423.1C176.4 422.1 176.1 419.8 174.4 417.9C172.8 416.3 170.5 415.6 169.2 416.9zM158.4 408.8C157.7 410.1 158.7 411.7 160.7 412.7C162.3 413.7 164.3 413.4 165 412C165.7 410.7 164.7 409.1 162.7 408.1C160.7 407.5 159.1 407.8 158.4 408.8zM190.8 444.4C189.2 445.7 189.8 448.7 192.1 450.6C194.4 452.9 197.3 453.2 198.6 451.6C199.9 450.3 199.3 447.3 197.3 445.4C195.1 443.1 192.1 442.8 190.8 444.4zM179.4 429.7C177.8 430.7 177.8 433.3 179.4 435.6C181 437.9 183.7 438.9 185 437.9C186.6 436.6 186.6 434 185 431.7C183.6 429.4 181 428.4 179.4 429.7z"/></svg>
                <svg v-else-if="selectedMod.source==='local'" class="fill-current size-6" viewBox="0 0 640 640" xmlns="http://www.w3.org/2000/svg"><path d="M73 39.1C63.6 29.7 48.4 29.7 39.1 39.1C29.8 48.5 29.7 63.7 39 73.1L567 601.1C576.4 610.5 591.6 610.5 600.9 601.1C610.2 591.7 610.3 576.5 600.9 567.2L478.9 445.2C483.1 441.8 487.2 438.1 491 434.3L562.1 363.2C591.4 333.9 607.9 294.1 607.9 252.6C607.9 166.2 537.9 96.1 451.4 96.1C414.1 96.1 378.3 109.4 350.1 133.3C370.4 143.4 388.8 156.8 404.6 172.8C418.7 164.5 434.8 160.1 451.4 160.1C502.5 160.1 543.9 201.5 543.9 252.6C543.9 277.1 534.2 300.6 516.8 318L445.7 389.1C441.8 393 437.6 396.5 433.1 399.6L385.6 352.1C402.1 351.2 415.3 337.7 415.8 321C415.8 319.7 415.8 318.4 415.8 317.1C415.8 230.8 345.9 160.2 259.3 160.2C240.1 160.2 221.4 163.7 203.8 170.4L73 39.1zM257.9 224C258.5 224 259 224 259.6 224C274.7 224 289.1 227.7 301.7 234.2C303.5 235.4 305.3 236.5 307.2 237.3C334 253.6 352 283.2 352 316.9C352 317.3 352 317.7 352 318.1L257.9 224zM378.2 480L224 325.8C225.2 410.4 293.6 478.7 378.1 479.9zM171.7 273.5L126.4 228.2L77.8 276.8C48.5 306.1 32 345.9 32 387.4C32 473.8 102 543.9 188.5 543.9C225.7 543.9 261.6 530.6 289.8 506.7C269.5 496.6 251 483.2 235.2 467.2C221.2 475.4 205.1 479.8 188.5 479.8C137.4 479.8 96 438.4 96 387.3C96 362.8 105.7 339.3 123.1 321.9L171.7 273.3z"/></svg>
                <svg v-else="selectedMod.source==='other'" class="fill-current size-6" viewBox="0 0 640 640" xmlns="http://www.w3.org/2000/svg"><path d="M451.5 160C434.9 160 418.8 164.5 404.7 172.7C388.9 156.7 370.5 143.3 350.2 133.2C378.4 109.2 414.3 96 451.5 96C537.9 96 608 166 608 252.5C608 294 591.5 333.8 562.2 363.1L491.1 434.2C461.8 463.5 422 480 380.5 480C294.1 480 224 410 224 323.5C224 322 224 320.5 224.1 319C224.6 301.3 239.3 287.4 257 287.9C274.7 288.4 288.6 303.1 288.1 320.8C288.1 321.7 288.1 322.6 288.1 323.4C288.1 374.5 329.5 415.9 380.6 415.9C405.1 415.9 428.6 406.2 446 388.8L517.1 317.7C534.4 300.4 544.2 276.8 544.2 252.3C544.2 201.2 502.8 159.8 451.7 159.8zM307.2 237.3C305.3 236.5 303.4 235.4 301.7 234.2C289.1 227.7 274.7 224 259.6 224C235.1 224 211.6 233.7 194.2 251.1L123.1 322.2C105.8 339.5 96 363.1 96 387.6C96 438.7 137.4 480.1 188.5 480.1C205 480.1 221.1 475.7 235.2 467.5C251 483.5 269.4 496.9 289.8 507C261.6 530.9 225.8 544.2 188.5 544.2C102.1 544.2 32 474.2 32 387.7C32 346.2 48.5 306.4 77.8 277.1L148.9 206C178.2 176.7 218 160.2 259.5 160.2C346.1 160.2 416 230.8 416 317.1C416 318.4 416 319.7 416 321C415.6 338.7 400.9 352.6 383.2 352.2C365.5 351.8 351.6 337.1 352 319.4C352 318.6 352 317.9 352 317.1C352 283.4 334 253.8 307.2 237.5z"/></svg>
                <div class="flex-1 min-w-0 m-0">
                  <div class="text-xs text-text-dim uppercase flex justify-between items-center">
                    <span class="min-w-0 truncate">{{ t('common.field.source_url', '来源地址') }}</span>
                    <svg class="shrink-0 size-4" viewBox="0 0 48 48" fill="none" xmlns="http://www.w3.org/2000/svg"><path d="M16 32L33 15" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/><path d="M15 15H33V33" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/></svg>
                  </div>
                  <div class="text-sm text-accent-cool truncate direction-rtl ">{{ displaySourceType }}</div>
                </div>

              </div>
              <!-- 路径显示 -->
              <div v-tooltip="selectedMod.path" class="flex gap-1 justify-between items-center bg-bg-overlay/5 rounded-lg p-1.5 border border-border-base/5 "
                :class="[!selectedMod.path ? 'text-text-dim pointer-events-none' : 'cursor-pointer hover:bg-bg-overlay/10']"
                @contextmenu.prevent.stop="copyDetailValue(t('common.field.path', '路径'), selectedMod.path)"
                @click="openPath(selectedMod.path)">
                <svg class="size-6" viewBox="0 0 48 48" fill="none" xmlns="http://www.w3.org/2000/svg"><path d="M5 8C5 6.89543 5.89543 6 7 6H19L24 12H41C42.1046 12 43 12.8954 43 14V40C43 41.1046 42.1046 42 41 42H7C5.89543 42 5 41.1046 5 40V8Z" fill="none" stroke="currentColor" stroke-width="3" stroke-linejoin="round"/><path d="M21 23L16 28L21 33" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/><path d="M16 28H32V22" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/></svg>
                <div class="flex-1 min-w-0 m-0">
                  <div class="text-xs text-text-dim uppercase flex justify-between items-center">
                    <span class="min-w-0 truncate flex gap-2 items-center">{{ t('common.field.file_path', '文件路径') }}<Copy v-if="selectedMod.is_coexistence" class="size-3 cursor-help text-accent-primary hover:text-text-main" v-tooltip="t('tooltip.mod_details.coexist', '该Mod为共存状态，在创意工坊目录同样存在')" /></span>
                    <svg class="shrink-0 size-4" viewBox="0 0 48 48" fill="none" xmlns="http://www.w3.org/2000/svg"><path d="M16 32L33 15" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/><path d="M15 15H33V33" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/></svg>
                  </div>
                  <div class="text-sm text-accent-cool truncate direction-rtl m-0">{{ selectedMod.path }}</div>
                </div>

              </div>
              <!-- 已禁用路径 shadow_paths -->
              <div v-if="selectedMod.shadow_paths?.length" class="col-span-2 flex items-center gap-1 bg-bg-overlay/5 rounded-lg p-1.5 border border-border-base/5">
                <svg class=" text-text-dim size-6" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 16h.01"/><path d="M12 8v4"/><path d="M15.312 2a2 2 0 0 1 1.414.586l4.688 4.688A2 2 0 0 1 22 8.688v6.624a2 2 0 0 1-.586 1.414l-4.688 4.688a2 2 0 0 1-1.414.586H8.688a2 2 0 0 1-1.414-.586l-4.688-4.688A2 2 0 0 1 2 15.312V8.688a2 2 0 0 1 .586-1.414l4.688-4.688A2 2 0 0 1 8.688 2z"/></svg>
                <div class="flex-1 min-w-0 m-0 space-y-1">
                  <div class="text-xs text-text-dim uppercase">{{ t('ui.mod_details.shadow_paths', '已禁用的包名重复Mod') }}</div>
                  <div class="flex flex-col gap-1 text-accent-danger text-sm">
                    <span v-for="path in selectedMod.shadow_paths" :key="path" v-tooltip="path" @click="openPath(path)"
                      class="px-1 truncate rounded bg-accent-danger/20 border border-accent-danger/20 cursor-pointer">
                      {{ path }}
                    </span>
                  </div>
                </div>
              </div>
            </div>
          </div>

          <!-- 文件统计 -->
          <div v-if="selectedMod.file_stats && block.id === 'files_info'" class="p-1 space-y-2">
            <h3 class="flex items-center gap-1 text-xs font-bold text-text-dim uppercase tracking-wider border-b border-border-base/5 pb-1">
              {{ appStore.DETAILS_LAYOUT_MAPS[block.id].label }}
              <span v-tooltip="t('tooltip.mod_details.file_stats_scope', '注意：本统计仅涵盖通用文件，及 Mod 所支持的游戏最高版本对应的文件（不涉及其他游戏版本的文件）。')" class="text-text-disabled hover:text-text-main">⚠︎</span>
              <!-- 文件大小 -->
              <span class="text-[0.65rem] text-text-dim font-normal flex-1 flex items-center justify-end px-1">
                {{ t('ui.mod_details.file_size', '大小: {size}', { size: formatFileSize(selectedMod.file_size) }) }}
              </span>
            </h3>
            <div class="grid grid-cols-4 gap-1.5 text-center text-text-dim">
              <StatItem v-tooltip="t('tooltip.mod_details.file_stats.defs', '定义XML文件数量')" label="Defs" :value="selectedMod.file_stats.game_xml || 0" >
                <svg width="24" height="24" viewBox="0 0 48 48" fill="none" xmlns="http://www.w3.org/2000/svg"><path d="M10 44H38C39.1046 44 40 43.1046 40 42V14H30V4H10C8.89543 4 8 4.89543 8 6V42C8 43.1046 8.89543 44 10 44Z" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/><path d="M30 4L40 14" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/><path d="M27 24L32 29L27 34" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/><path d="M21 24L16 29L21 34" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/></svg>
              </StatItem>
              <StatItem v-tooltip="t('tooltip.mod_details.file_stats.patches', '补丁XML文件数量')" label="Patches" :value="selectedMod.file_stats.patch_xml || 0" >
                <svg width="24" height="24" viewBox="0 0 48 48" fill="none" xmlns="http://www.w3.org/2000/svg"><path d="M10 44H38C39.1046 44 40 43.1046 40 42V14H30V4H10C8.89543 4 8 4.89543 8 6V42C8 43.1046 8.89543 44 10 44Z" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/><path d="M30 4L40 14" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/><circle cx="24" cy="27" r="5" fill="none" stroke="currentColor" stroke-width="3"/><path d="M24 19V22" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/><path d="M24 32V35" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/><path d="M29.8281 21L27.7068 23.1213" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/><path d="M19.8281 31L17.7068 33.1213" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/><path d="M18 21L20.1213 23.1213" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/><path d="M28 31L30.1213 33.1213" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/><path d="M16 27H17.5H19" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/><path d="M29 27H30.5H32" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/></svg>
              </StatItem>
              <StatItem v-tooltip="t('tooltip.mod_details.file_stats.textures', '图像纹理文件数量')" label="Textures" :value="selectedMod.file_stats.image || 0" >
                <svg width="24" height="24" viewBox="0 0 48 48" fill="none" xmlns="http://www.w3.org/2000/svg"><path d="M10 44H38C39.1046 44 40 43.1046 40 42V14H30V4H10C8.89543 4 8 4.89543 8 6V42C8 43.1046 8.89543 44 10 44Z" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/><path d="M30 4L40 14" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/><circle cx="18" cy="17" r="4" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/><path d="M15 28V37H33V21L23.4894 31.5L15 28Z" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/></svg>
              </StatItem>
              <StatItem v-tooltip="t('tooltip.mod_details.file_stats.audio', '音频文件数量')" label="Audio" :value="selectedMod.file_stats.audio || 0" >
                <svg width="24" height="24" viewBox="0 0 48 48" fill="none" xmlns="http://www.w3.org/2000/svg"><path d="M10 44H38C39.1046 44 40 43.1046 40 42V14H30V4H10C8.89543 4 8 4.89543 8 6V42C8 43.1046 8.89543 44 10 44Z" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/><path d="M30 4L40 14" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/><path d="M31 20L25 22.9688V33.5" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/><circle cx="21" cy="33" r="4" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/></svg>
              </StatItem>
              <StatItem v-tooltip="t('tooltip.mod_details.file_stats.dlls', '程序集DLL文件数量')" label="DLLs" :value="selectedMod.file_stats.code_dll || 0" highlight >
                <svg width="24" height="24" viewBox="0 0 48 48" fill="none" xmlns="http://www.w3.org/2000/svg"><path d="M10 44H38C39.1046 44 40 43.1046 40 42V14H30V4H10C8.89543 4 8 4.89543 8 6V42C8 43.1046 8.89543 44 10 44Z" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/><path d="M30 4L40 14" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/><path d="M17 25H24L31 25" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/><path d="M17 31H24L31 31" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/><path d="M21 21V35" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/><path d="M27 21V35" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/></svg>
              </StatItem>
              <StatItem v-tooltip="t('tooltip.mod_details.file_stats.langs', '语言XML文件数量')" label="Langs" :value="selectedMod.file_stats.lang_xml || 0" >
                <svg width="24" height="24" viewBox="0 0 48 48" fill="none" xmlns="http://www.w3.org/2000/svg"><path d="M10 44H38C39.1046 44 40 43.1046 40 42V14H30V4H10C8.89543 4 8 4.89543 8 6V42C8 43.1046 8.89543 44 10 44Z" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/><path d="M30 4L40 14" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/><path d="M24 22V36" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/><path d="M18 22H24L30 22" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/></svg>
              </StatItem>
              <div v-tooltip="tooltipModType" class="p-1 col-span-2 bg-bg-overlay/5 rounded-lg border text-text-dim border-border-base/5 flex items-center justify-center">
                <!-- 模组类型 -->
                <component :is="MOD_TYPE_ICON_MAP[modType] || MOD_TYPE_ICON_MAP.Unknown" class="size-6 opacity-75" />
                <span v-if="modType" class="flex-1 truncate">{{ getModTypeLabel(modType) }}</span>
              </div>
            </div>
          </div>

          <!-- 时间戳列表 及 其他信息 -->
          <div v-if="!!selectedMod.path && block.id === 'time_info'" class="p-1 space-y-2">
            <h3 class="text-xs font-bold text-text-dim uppercase tracking-wider border-b border-border-base/5 pb-1">
              {{ appStore.DETAILS_LAYOUT_MAPS[block.id].label }}
            </h3>
            <div class="grid grid-flow-col grid-cols-4 grid-rows-2 gap-1.5">
              <div v-tooltip="selectedModIconUrl ? t('ui.mod_details.icon', '图标') : t('tooltip.mod_details.icon_missing', '未能找到该Mod图标')" class="col-span-1 row-span-1 flex items-center justify-center bg-bg-overlay/5 rounded-lg border border-border-base/5">
                <img v-if="selectedModIconUrl" :src="selectedModIconUrl" class="size-8 inline-block">
                <svg v-else class="text-text-dim size-8" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><path d="M9.09 9a3 3 0 0 1 5.83 1c0 2-3 3-3 3"/><path d="M12 17h.01"/></svg>
              </div>
              <!-- 是否破坏存档 -->
              <div v-tooltip="tooltipSaveBreaking" class="col-span-1 row-span-1 p-1.5 flex items-center justify-around text-sm text-text-dim bg-bg-overlay/5 rounded-lg border border-border-base/5">
                <svg class="size-6" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" ><path d="M13 13H8a1 1 0 0 0-1 1v7"/><path d="M14 8h1"/><path d="M17 21v-4"/><path d="m2 2 20 20"/><path d="M20.41 20.41A2 2 0 0 1 19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 .59-1.41"/><path d="M29.5 11.5s5 5 4 5"/><path d="M9 3h6.2a2 2 0 0 1 1.4.6l3.8 3.8a2 2 0 0 1 .6 1.4V15"/></svg>
                <svg v-show="selectedMod.save_breaking===true" class=" text-accent-danger size-5" xmlns="http://www.w3.org/2000/svg"viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" ><path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z"/><path d="m14.5 9.5-5 5"/><path d="m9.5 9.5 5 5"/></svg>
                <svg v-show="selectedMod.save_breaking===null" class=" text-text-main size-5" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" ><path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z"/><path d="M9.1 9a3 3 0 0 1 5.82 1c0 2-3 3-3 3"/><path d="M12 17h.01"/></svg>
                <svg v-show="selectedMod.save_breaking===false" class=" text-accent-success size-5" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" ><path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z"/><path d="m9 12 2 2 4-4"/></svg>
              </div>
              <div class="row-span-2 col-span-3 p-2 pr-3 space-y-1 flex flex-col justify-center text-xs text-text-dim bg-bg-overlay/5 rounded-lg border border-border-base/5">
                <div class="flex justify-between items-center">
                  <span class="flex-1 font-bold truncate min-w-0">{{ t('ui.mod_details.time.file_create', '文件创建时间：') }}</span>
                  {{ formatDetailDate(selectedMod.file_create_time) }}
                </div>
                <div class="flex justify-between items-center">
                  <span class="flex-1 font-bold truncate min-w-0">{{ t('ui.mod_details.time.file_modify', '文件修改时间：') }}</span>
                  {{ formatDetailDate(selectedMod.file_modify_time) }}
                </div>
                <div class="flex justify-between items-center">
                  <span class="flex-1 font-bold truncate min-w-0">{{ t('ui.mod_details.time.last_active', '最后启用时间：') }}</span>
                  {{ formatDetailDate(selectedMod.last_active_time) }}
                </div>
                <!-- <div class="flex justify-between items-center">
                  <span class="flex-1 font-bold truncate min-w-0">最后移动时间：</span>
                  {{ selectedMod.last_moved_time ? new Date(selectedMod.last_moved_time).toLocaleString('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit' }) : '无' }}
                </div> -->
                <!-- <div class="flex justify-between items-center">
                  <span class="flex-1 font-bold truncate min-w-0">{{ t('ui.mod_details.time.workshop_update', '工坊更新时间：') }}</span>
                  {{ formatDetailDate(selectedMod.mod_update_time) }}
                </div> -->
              </div>
            </div>

          </div>

          <!-- 依赖与冲突 -->
          <div v-if="hasDependencies && block.id === 'relations_info'" class="p-1 space-y-3">
            <h3 class="text-xs font-bold text-text-dim uppercase tracking-wider border-b border-border-base/5 pb-1">
              {{ appStore.DETAILS_LAYOUT_MAPS[block.id].label }}
            </h3>

            <!-- 依赖 -->
            <div v-if="selectedMod.dependencies_mods?.length" class="space-y-1">
              <div class="mb-1 text-[0.7rem] font-bold uppercase tracking-wider text-accent-highlight">{{ t('ui.mod_details.relation.dependencies', '依赖于') }}</div>
              <!-- 依赖项列表 -->
              <!-- 显示前5个或全部（展开状态） -->
              <div v-for="(dep, index) in showAllDependencies ? selectedMod.dependencies_mods : selectedMod.dependencies_mods.slice(0, 5)" :key="dep.package_id"
                class="flex items-center justify-between gap-2 p-1.5 rounded-sm bg-bg-deep/95 border-l-2 transition-colors text-xs border-accent-highlight hover:bg-accent-highlight/10">
                <div class="flex min-w-0 flex-1 items-center gap-1.5">
                  <span v-preview="relationPreview(dep)" class="min-w-0 flex-1 text-text-soft truncate">{{ displayNameByRelation(dep) }}</span>
                  <span v-if="relationVersionInactive(dep)" v-tooltip="relationVersionTooltip(dep)"
                    class="shrink-0 px-1 py-0.5 rounded bg-bg-overlay/10 text-text-dim text-[0.65rem] border border-border-base/18" >
                    {{ t('ui.mod_details.relation.inactive', '未生效') }}
                  </span>
                </div>
                <!-- 操作按钮 -->
                <div class="flex items-center gap-2">
                  <span v-if="!!modStore.takeModById(dep.package_id)?.path" @click="targetItem(dep.package_id)" v-tooltip="t('tooltip.mod_details.locate_mod', '定位Mod位置')" class="hover:text-accent-highlight">
                    <Crosshair class="size-4" />
                  </span>
                  <span v-if="dep.workshop_url" @click="openUrl(dep.workshop_url)" @click.middle.stop="openSteamUrl(dep.workshop_url)" v-tooltip="t('tooltip.mod_details.open_workshop', '打开工坊页面')" class="hover:text-accent-highlight">
                    <SquareArrowOutUpRight class="size-4" />
                  </span>
                </div>

              </div>
              <!-- 展开/收起按钮（只有当数量超过5个时显示） -->
              <button v-if="selectedMod.dependencies_mods.length > 5" @click="showAllDependencies = !showAllDependencies"
                class="w-full py-1.5 mt-1 flex items-center justify-center gap-1 rounded bg-bg-overlay/5 hover:bg-bg-overlay/10 text-xs text-text-dim hover:text-accent-highlight transition-all group" >
                {{ showAllDependencies ? t('common.action.collapse', '收起') : t('ui.mod_details.view_all_compact', '查看全部({count})', { count: selectedMod.dependencies_mods.length }) }}
                <svg :class="{'rotate-180': showAllDependencies}" class="w-3 h-3 transition-transform duration-300" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 9l-7 7-7-7" />
                </svg>
              </button>
            </div>

            <!-- 不兼容 -->
            <div v-if="selectedMod.incompatible_mods?.length" class="space-y-1">
              <div class="mb-1 text-[0.7rem] font-bold uppercase tracking-wider text-accent-danger">{{ t('ui.mod_details.relation.incompatible', '冲突于') }}</div>
              <!-- 不兼容项列表 -->
              <div v-for="inc in showAllIncompatible ? selectedMod.incompatible_mods : selectedMod.incompatible_mods.slice(0, 5)" :key="inc.package_id"
                  class="flex items-center justify-between gap-2 p-1.5 rounded-sm bg-bg-deep/95 border-l-2 transition-colors text-xs border-accent-danger hover:bg-accent-danger/10">
                <div class="flex min-w-0 flex-1 items-center gap-1.5">
                  <span v-preview="relationPreview(inc)" class="min-w-0 flex-1 text-text-soft truncate">{{ displayNameByRelation(inc) }}</span>
                  <span v-if="relationVersionInactive(inc)" v-tooltip="relationVersionTooltip(inc)"
                    class="shrink-0 px-1 py-0.5 rounded bg-bg-overlay/10 text-text-dim text-[0.65rem] border border-border-base/18" >
                    {{ t('ui.mod_details.relation.inactive', '未生效') }}
                  </span>
                </div>
                <!-- 操作按钮 -->
                <div class="flex items-center gap-2">
                  <span v-if="!!modStore.takeModById(inc.package_id)?.path" @click="targetItem(inc.package_id)" v-tooltip="t('tooltip.mod_details.locate_mod', '定位Mod位置')" class="hover:text-accent-danger">
                    <Crosshair class="size-4" />
                  </span>
                </div>
              </div>
              <!-- 展开/收起按钮（只有当数量超过5个时显示） -->
              <button v-if="selectedMod.incompatible_mods.length > 5" @click="showAllIncompatible = !showAllIncompatible"
                class="w-full py-1.5 mt-1 flex items-center justify-center gap-1 rounded bg-bg-overlay/5 hover:bg-bg-overlay/10 text-xs text-text-dim hover:text-accent-danger transition-all group" >
                {{ showAllIncompatible ? t('common.action.collapse', '收起') : t('ui.mod_details.expand_all_count', '展开全部 ({count})', { count: selectedMod.incompatible_mods.length }) }}
                <svg :class="{'rotate-180': showAllIncompatible}" class="w-3 h-3 transition-transform duration-300" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 9l-7 7-7-7" />
                </svg>
              </button>
            </div>

            <!-- 前置加载 -->
            <div v-if="selectedMod.load_after_mods?.length" class="space-y-1">
              <div class="mb-1 text-[0.7rem] font-bold uppercase tracking-wider text-accent-warn">{{ t('ui.mod_details.relation.load_after', '前置加载') }}</div>
              <!-- 前置加载项列表 -->
              <div v-for="aft in showAllLoadAfter ? selectedMod.load_after_mods : selectedMod.load_after_mods.slice(0, 5)" :key="aft"
                class="flex items-center justify-between gap-2 p-1.5 rounded-sm bg-bg-deep/95 border-l-2 transition-colors text-xs border-accent-warn hover:bg-accent-warn/10">
                <div class="flex min-w-0 flex-1 items-center gap-1.5">
                  <span v-preview="relationPreview(aft)" class="min-w-0 flex-1 text-text-soft truncate">{{ displayNameByRelation(aft) }}</span>
                  <span v-if="relationVersionInactive(aft)" v-tooltip="relationVersionTooltip(aft)"
                    class="shrink-0 px-1 py-0.5 rounded bg-bg-overlay/10 text-text-dim text-[0.65rem] border border-border-base/18" >
                    {{ t('ui.mod_details.relation.inactive', '未生效') }}
                  </span>
                </div>
                <!-- 操作按钮 -->
                <div class="flex items-center gap-2">
                  <span v-if="!!modStore.takeModById(aft.package_id)?.path" @click="targetItem(aft.package_id)" v-tooltip="t('tooltip.mod_details.locate_mod', '定位Mod位置')" class="hover:text-accent-warn">
                    <Crosshair class="size-4" />
                  </span>
                </div>
              </div>
              <!-- 展开/收起按钮（只有当数量超过5个时显示） -->
              <button v-if="selectedMod.load_after_mods.length > 5" @click="showAllLoadAfter = !showAllLoadAfter"
                class="w-full py-1.5 mt-1 flex items-center justify-center gap-1 rounded bg-bg-overlay/5 hover:bg-bg-overlay/10 text-xs text-text-dim hover:text-accent-warn transition-all group" >
                {{ showAllLoadAfter ? t('common.action.collapse', '收起') : t('ui.mod_details.expand_all_count', '展开全部 ({count})', { count: selectedMod.load_after_mods.length }) }}
                <svg :class="{'rotate-180': showAllLoadAfter}" class="w-3 h-3 transition-transform duration-300" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 9l-7 7-7-7" />
                </svg>
              </button>
            </div>

            <!-- 后置加载 -->
            <div v-if="selectedMod.load_before_mods?.length" class="space-y-1">
              <div class="mb-1 text-[0.7rem] font-bold uppercase tracking-wider text-accent-primary">{{ t('ui.mod_details.relation.load_before', '后置加载') }}</div>
              <!-- 后置加载项列表 -->
              <div v-for="bef in showAllLoadBefore ? selectedMod.load_before_mods : selectedMod.load_before_mods.slice(0, 5)" :key="bef"
                class="flex items-center justify-between gap-2 p-1.5 rounded-sm bg-bg-deep/95 border-l-2 transition-colors text-xs border-accent-primary hover:bg-accent-primary/10">
                <div class="flex min-w-0 flex-1 items-center gap-1.5">
                  <span v-preview="relationPreview(bef)" class="min-w-0 flex-1 text-text-soft truncate">{{ displayNameByRelation(bef) }}</span>
                  <span v-if="relationVersionInactive(bef)" v-tooltip="relationVersionTooltip(bef)"
                    class="shrink-0 px-1 py-0.5 rounded bg-bg-overlay/10 text-text-dim text-[0.65rem] border border-border-base/18" >
                    {{ t('ui.mod_details.relation.inactive', '未生效') }}
                  </span>
                </div>
                <!-- 操作按钮 -->
                <div class="flex items-center gap-2">
                  <span v-if="!!modStore.takeModById(bef.package_id)?.path" @click="targetItem(bef.package_id)" v-tooltip="t('tooltip.mod_details.locate_mod', '定位Mod位置')" class="hover:text-accent-primary">
                    <Crosshair class="size-4" />
                  </span>
                </div>
              </div>
              <!-- 展开/收起按钮（只有当数量超过5个时显示） -->
              <button v-if="selectedMod.load_before_mods.length > 5" @click="showAllLoadBefore = !showAllLoadBefore"
                class="w-full py-1.5 mt-1 flex items-center justify-center gap-1 rounded bg-bg-overlay/5 hover:bg-bg-overlay/10 text-xs text-text-dim hover:text-accent-primary transition-all group" >
                {{ showAllLoadBefore ? t('common.action.collapse', '收起') : t('ui.mod_details.expand_all_count', '展开全部 ({count})', { count: selectedMod.load_before_mods.length }) }}
                <svg :class="{'rotate-180': showAllLoadBefore}" class="w-3 h-3 transition-transform duration-300" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 9l-7 7-7-7" />
                </svg>
              </button>
            </div>

          </div>

          <!-- 用户自定义属性 (标签 & 颜色 & 备注) -->
          <div v-if="!!selectedMod.path && block.id === 'user_info'" class="rounded-xl p-3 border border-border-base/10 backdrop-blur-sm space-y-3" :style="{'backgroundColor': hexToRgba(selectedMod.sign_color, 0.1)}">
            <h3 class="text-sm font-bold text-text-dim uppercase tracking-wider border-b border-border-base/5 pb-1">
              {{ appStore.DETAILS_LAYOUT_MAPS[block.id].label }}
            </h3>
            <!-- 标签管理 -->
            <div>
              <label v-tooltip="t('tooltip.mod_details.tags', '在此管理Mod标记的自定义标签')" class="text-xs uppercase text-text-dim font-bold tracking-wider mb-1 block">{{ t('ui.mod_details.tags', '标签*') }}</label>
              <div class="flex flex-wrap gap-1 mb-2">
                <!-- 现有标签列表 -->
                <TransitionGroup name="list">
                  <span v-for="tag in sortedUserTags" :key="tag"
                    v-tooltip="t('tooltip.mod_details.tags', '在此管理Mod标记的自定义标签')"
                    @click.stop="toggleMainListExactFilter('tags', tag, t('ui.mod_details.tags', '标签'))"
                    @contextmenu.prevent.stop="copyDetailValue(t('ui.mod_details.tags', '标签'), tag)"
                    class="px-1 py-0.5 rounded truncate text-shadow-lg/20 bg-accent-primary/20 text-accent-primary text-xs border border-accent-primary/20 flex items-center gap-1 group animate-in cursor-pointer">
                    {{ tag }}
                    <button @click.stop="removeTag(tag)" v-tooltip="t('tooltip.mod_details.remove_tag', '移除标签')" class="w-3 h-3 flex items-center justify-center rounded-full hover:bg-accent-danger hover:text-text-main transition-colors opacity-50 group-hover:opacity-100">
                      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" class="w-2 h-2"><path d="M18 6L6 18M6 6l12 12"/></svg>
                    </button>
                  </span>
                </TransitionGroup>

                <!-- 添加标签输入框 (带自定义下拉建议) -->
                <div class="relative flex-1 flex" :ref="el => tagInputRef = el">
                  <input type="text" v-model="tagInput" @focus="openTagSuggest" @input="openTagSuggest" placeholder="+"
                    @keydown.enter.prevent="confirmAddTag" @keydown.up.prevent="navTag(-1)" @keydown.down.prevent="navTag(1)"
                    @keydown.tab="applySelectedTag"
                    @keydown.esc="closeTagSuggest" v-tooltip="t('tooltip.mod_details.add_tag', '添加新标签')"
                    class="input-glass w-5 rounded px-1 py-0.5 text-center text-xs text-text-main placeholder:text-text-disabled focus:flex-1 focus:w-24 focus:outline-none"
                  />
                  <FixedPopover :is-open="showTagSuggest" :trigger-ref="tagInputRef" :z-index="100020" @request-close="closeTagSuggest">
                      <!-- 标签建议下拉框 -->
                      <div @mousedown.prevent class="popover-surface inline-flex max-h-60 min-w-32 max-w-[min(50vw,24rem)] flex-col gap-0.5 overflow-y-auto rounded-xl p-1 custom-scrollbar">
                        <button v-for="(t, idx) in filteredKnownTags" :key="t" :ref="el => setTagOptionRef(el, idx)" type="button" @click="addTag(t)"
                          class="w-full min-h-7 shrink-0 flex items-center px-2 py-1 rounded-lg text-xs text-left text-text-soft hover:bg-bg-overlay/10 hover:text-text-main transition-all duration-150 truncate"
                          :class="{'bg-bg-overlay/10 ring-1 ring-border-base/18 text-accent-primary': idx === tagNavIndex}">
                          {{ t }}
                        </button>
                        <div v-if="filteredKnownTags.length === 0" class="py-3 px-4 text-center text-xs text-text-dim italic">
                          {{ t('ui.mod_details.no_available_tags', '暂无可用标签') }}
                        </div>
                      </div>
                  </FixedPopover>
                </div>

              </div>
            </div>

            <!-- 分组 -->
            <div>
              <label v-tooltip="t('tooltip.mod_details.groups', '在此管理Mod的所属分组')" class="text-xs uppercase text-text-dim font-bold tracking-wider mb-1 block">{{ t('ui.mod_details.groups', '分组*') }}</label>
              <div class="flex flex-wrap gap-1 mb-2">
                <!-- 现有分组列表 -->
                <TransitionGroup name="list">
                  <span v-for="group in userGroups" :key="group.group_id"
                    v-tooltip="t('tooltip.mod_details.groups', '在此管理Mod的所属分组')"
                    @click.stop="focusGroupPanel(group)"
                    class="px-1 py-0.5 rounded truncate text-xs text-shadow-lg/20 border border-border-base/5 flex items-center gap-1 group hover:border-border-base/18 transition-colors cursor-pointer"
                    :style="{'backgroundColor': hexToRgba(group.color, 0.15), 'color': group.color}">
                    {{ group.name }}
                    <button @click.stop="removeModInGroup(group.group_id, selectedMod.package_id)" v-tooltip="t('tooltip.mod_details.remove_from_group', '从分组移出')"
                      class="w-3 h-3 flex items-center justify-center rounded-full hover:bg-accent-danger hover:text-text-main transition-colors opacity-50 group-hover:opacity-100">
                      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" class="w-2 h-2"><path d="M18 6L6 18M6 6l12 12"/></svg>
                    </button>
                  </span>
                </TransitionGroup>


                <!-- 添加分组按钮 (Dropdown) -->
                <div class="relative" :ref="el => groupDropRef = el" v-tooltip="t('tooltip.mod_details.add_group', '添加新分组')">
                  <button @click="toggleGroupDrop" class="flex items-center gap-1 rounded border border-border-base/10 bg-bg-overlay/5 px-1 py-1 text-xs text-text-dim transition-all hover:border-border-base/18 hover:bg-bg-overlay/10 hover:text-text-main">
                    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" class="w-3 h-3"><path d="M12 5v14M5 12h14"/></svg>
                  </button>
                  <FixedPopover :is-open="showGroupDrop" :trigger-ref="groupDropRef" @request-close="showGroupDrop = false">

                    <!-- 分组选择下拉框 -->
                    <div class="popover-surface z-50 flex max-h-48 w-40 flex-col rounded-sm p-1">
                      <!-- 搜索过滤 -->
                      <input v-model="groupSearch" :ref="el => groupSearchRef = el" :placeholder="t('ui.mod_details.group_search_placeholder', '搜索分组...')"
                        class="input-glass mb-1 px-2 py-1 text-xs text-text-main focus:outline-none" />
                      <div class="overflow-y-auto">
                        <div v-if="availableGroups.length === 0" class="px-2 py-1 text-xs text-text-disabled text-center">{{ t('ui.mod_details.no_available_groups', '无可用分组') }}</div>
                        <button v-for="g in availableGroups" :key="g.group_id" @click="addGroup(g.group_id)"
                          class="text-left min-h-5 w-full px-2 py-1 text-xs rounded hover:bg-bg-overlay/10 transition-colors truncate flex items-center gap-2">
                          <span class="w-2 h-2 rounded-full shrink-0" :style="{backgroundColor: g.color}"></span>
                          {{ g.name }}
                        </button>
                      </div>
                    </div>
                  </FixedPopover>
                </div>
              </div>
            </div>

            <!-- 颜色选择 (简单版) -->
            <div class="flex items-center">
              <label v-tooltip="t('tooltip.mod_details.sign_color', '可自定义颜色标识')" class="flex-none text-xs uppercase text-text-dim font-bold tracking-wider">{{ t('ui.mod_details.sign_color', '颜色标记*') }}</label>
              <div class="flex-1 flex ml-2 min-w-20 gap-1.5 items-center justify-end">
                <button v-for="c in presetColors" :key="c" @click="updateColor(c)"
                  :class="['w-4 h-4 min-w-1 rounded-full border border-border-base/10 transition-transform hover:scale-125',
                          selectedMod.sign_color === c ? 'ring-2 ring-bg-contrast scale-110' : '']"
                  :style="{backgroundColor: c}" v-tooltip="t('tooltip.mod_details.set_sign_color', '点击将{color}颜色设为标记颜色', { color: getModSignColorLabel(c) })">
                </button>
                <div class="flex items-center" v-tooltip="t('tooltip.mod_details.custom_color', '自定义其它颜色')">
                  <ColorPicker v-model:pureColor="customSignColor" @pureColorChange="handleCustomColorChange" shape="circle" format="hex" picker-type="fk" disable-alpha round-history />
                </div>
                <button @click="updateColor(null)" v-tooltip="t('tooltip.mod_details.clear_sign_color', '清除颜色标记')"
                  class="text-text-subtle hover:text-accent-danger/80">
                  <CircleX class="size-4.5" />
                </button>
              </div>
            </div>

            <!-- 别名 -->
            <div class="mb-2 flex flex-row items-center justify-around">
              <input v-model="userAliasName" @blur="saveUserData" :placeholder="t('ui.mod_details.alias_placeholder', '在此添加自定义别名')"
                class="input-glass w-full flex-1 p-2 text-sm text-text-main focus:outline-none"/>
              <!-- 翻译按钮 -->
              <button @click="generateModAlias" v-tooltip="t('tooltip.mod_details.generate_alias', '通过AI生成Mod别名及备注，需要配置AI')" :disabled="isUsingAI"
                class="min-w-8 h-6 px-1.5 ml-1 flex items-center justify-center text-sm rounded-sm bg-bg-highlight hover:bg-accent-primary hover:text-text-main transition-colors active:bg-accent-cool">
                <span v-if="!isUsingAI">{{ t('ui.mod_details.ai_generate', 'AI生成') }}</span>
                <svg v-else class="animate-spin size-5" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12a9 9 0 1 1-6.219-8.56"/></svg>
              </button>
            </div>

            <!-- 备注 -->
            <div>
              <textarea v-model="userNotes" @blur="saveUserData" :placeholder="t('ui.mod_details.notes_placeholder', '在此添加自定义备注')" :class="[expandTextarea?'min-h-100':'']"
                class="input-glass min-h-20 w-full resize-none p-2 text-sm text-text-soft
                focus:outline-none custom-scrollbar">
              </textarea>
              <button @click="expandTextarea=!expandTextarea" v-tooltip="t('tooltip.mod_details.expand_collapse', '展开/收起')" class="w-full -mb-2 flex justify-center items-center cursor-pointer rounded-md hover:bg-bg-overlay/10 transition-colors">
                <ChevronUp v-if="expandTextarea" class="size-5"/>
                <ChevronDown v-else class="size-5"/>
              </button>
            </div>

          </div>

          <!-- 描述 (HTML) -->
          <div v-if="block.id === 'description'" class="p-1 space-y-2">
            <h3 class="text-xs font-bold text-text-dim uppercase tracking-wider border-b border-border-base/5 pb-1">{{ t('ui.mod_details.description', '描述') }}</h3>
            <div v-viewer.rebuild="imageViewerOptions" class="prose prose-invert prose-sm max-w-none text-text-soft leading-relaxed wrap-break-word" v-html="formattedDescription"></div>
          </div>

        </template>
      </template>

      <!-- 底部占位提示 -->
      <div class="text-xs text-text-dim opacity-50">
        {{ t('ui.mod_details.info_incomplete_hint', '* 由于格式和规范性方面的限制，部分模组信息可能无法完全获取。') }}
      </div>

    </div>
  </div>

  <!-- 无选中Mod时 -->
  <div v-else class="flex flex-col h-full text-text-dim">


    <LampEffect>
      <template #top>
        <div class="flex flex-col items-center justify-end p-3 h-30">
          <div class="text-4xl opacity-80 mb-2">❖</div>
          <div class="text-xs uppercase tracking-widest">{{ t('ui.mod_details.empty_select_mod', 'Select a Mod') }}</div>
        </div>
      </template>
      <template #bottom>
        <div class="relative">

          <div v-if="appStore.settings.ui.show_icons_cloud" class="z-999">
            <ImageCloud :images="imageUrls" :size="300" :imageSize="50"/>
          </div>
          <BrandSignature decorated tone-class="text-text-disabled" />

        </div>
      </template>
    </LampEffect>

  </div>

</template>

<script setup >
import { computed, defineAsyncComponent, ref, watch, nextTick, onBeforeUpdate } from 'vue'
import { refDebounced, onClickOutside, useDebounceFn } from '@vueuse/core' // 引入防抖函数
import { MOD_SIGN_COLORS, MOD_TYPE_ICON_MAP, getModSignColorLabel, getModTypeLabel, getSourceTypeLabel } from '../../shared/lib/constants'
import { displayVersionContains, extractCurrentShortVersion, isAllVersion, normalizeVersionList, selectEffectiveVersion } from '../../shared/lib/versionCompat.js'
import { useModStore } from './stores/modStore'
import { useSearchStore } from './stores/searchStore'
import { useAppStore } from '../../app/stores/appStore'
import { useAiStore } from '../ai/aiStore'
import { useGroupStore } from './stores/groupStore'
import { parseUnityRichText } from '../../shared/lib/text'
import { DEFAULT_ACCENT_HEX, hexToRgba, hexToRgb, normalizeHexColor } from '../../shared/lib/color'
import { formatFileSize } from '../../shared/lib/format'
import ImageCloud from '../../shared/decorations/ImageCloud.vue';
import LampEffect from '../../shared/decorations/LampEffect.vue';
import BrandSignature from '../../shared/branding/BrandSignature.vue'
import StatItem from '../../shared/components/StatItem.vue'
import { ChevronDown, ChevronUp, CircleX, Copy, Crosshair, SquareArrowOutUpRight } from 'lucide-vue-next'
import FixedPopover from '../../shared/components/popover/FixedPopover.vue'
import { useProfileStore } from '../profiles/profileStore'
import { imageViewerOptions } from '../../shared/lib/domEffects'
import { sortByDisplayName, sortTextByName } from '../../shared/lib/common'
import { useToast } from 'vue-toastification'
import { t, getCurrentLocale } from '../../shared/i18n.js'

const appStore = useAppStore()
const aiStore = useAiStore()
const modStore = useModStore()
const searchStore = useSearchStore()
const groupStore = useGroupStore()
const profileStore = useProfileStore()
const toast = useToast()
const ColorPicker = defineAsyncComponent(async () => {
  await import('vue3-colorpicker/style.css')
  const module = await import('vue3-colorpicker')
  return module.ColorPicker
})

const resolveModIconUrl = (mod) => {
  if (!mod) return ''
  if (mod.icon_path) return appStore.getLocalUrl(mod.icon_path)
  return ''
}

// 随机选30个本地图标，图标云只展示真正的 Mod 图标。
const imageUrls = computed(() => Array.from(modStore.allModsMap.values())
  .map(resolveModIconUrl)
  .filter(Boolean)
  .sort(() => 0.5 - Math.random())
  .slice(0, 30))
const userTags = ref([])
const userAliasName = ref('')
const userNotes = ref('')
const newTagInput = ref('')
const customSignColor = ref(DEFAULT_ACCENT_HEX)
const presetColors = MOD_SIGN_COLORS
const isUsingAI = ref(false)

// === 标签管理逻辑 ===
const tagInput = ref('')
const showTagSuggest = ref(false)
const tagInputRef = ref(null)
const tagNavIndex = ref(-1) // -1 表示当前只是展示建议，还没有显式选中某一项
const tagOptionRefs = ref([])
// === 分组管理逻辑 ===
const showGroupDrop = ref(false)
const groupDropRef = ref(null)
const groupSearch = ref('')
const groupSearchRef = ref(null)

const showAllDependencies = ref(false);
const showAllIncompatible = ref(false);
const showAllLoadBefore = ref(false);
const showAllLoadAfter = ref(false);
const expandTextarea = ref(false)

// 1. 获取原始数据
const rawSelectedMod = computed(() => modStore.lastSelectedMod)

// 2. 创建一个防抖的引用
// 详情延迟需要响应设置变化；为 0 时直接显示当前项，避免残留的防抖等待。
const detailDelay = computed(() => Math.max(0, Number(appStore.settings.ui?.detail_delay) || 0))
const debouncedSelectedMod = refDebounced(rawSelectedMod, detailDelay)
const selectedMod = computed(() => detailDelay.value <= 0 ? rawSelectedMod.value : debouncedSelectedMod.value)
const selectedModIconUrl = computed(() => resolveModIconUrl(selectedMod.value))
const modType = computed(() => modStore.displayModType(selectedMod.value))
const detailDateFormatterOptions = { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit' }
const formatDetailDate = (value) => value
  ? new Date(value).toLocaleString(getCurrentLocale(), detailDateFormatterOptions)
  : t('common.status.none', '无')

const copyDetailValue = async (label, value) => {
  const text = Array.isArray(value)
    ? value.map(item => String(item ?? '').trim()).filter(Boolean).join(', ')
    : String(value ?? '').trim()
  if (!text || !navigator?.clipboard?.writeText) return
  try {
    await navigator.clipboard.writeText(text)
    toast.success(t('toast.common.copied_label', '{label}已复制', { label }), { timeout: 600 })
  } catch {
    toast.error(t('toast.common.copy_label_failed', '{label}复制失败', { label }), { timeout: 1500 })
  }
}

const toggleMainListExactFilter = (field, value, label) => {
  const text = String(value ?? '').trim()
  searchStore.applyMainListExactFilter({ field, value: text, label: text })
  if (searchStore.mainListExactFilter) {
    toast.success(t('toast.mod_details.filter_applied', '已按{label}筛选：{text}', { label, text }), { timeout: 1200 })
  } else {
    toast.info(t('toast.mod_details.filter_cleared', '已清除列表筛选'), { timeout: 1200 })
  }
}

// 获取布局配置 (如果没有配置则使用默认兜底)
const layoutConfig = computed(() => {
  return appStore.settings.ui.mod_details_layout || appStore.DEFAULT_DETAILS_LAYOUT
})

// 监听选中变化，同步本地编辑状态
watch(selectedMod, (newVal) => {
  if (newVal) {
    userTags.value = [...(newVal.tags || [])]
    userAliasName.value = newVal.alias_name || ''
    userNotes.value = newVal.notes || ''
    // 颜色选择器必须始终持有合法十六进制颜色，空标记时退回到中性色。
    customSignColor.value = normalizeHexColor(newVal.sign_color, DEFAULT_ACCENT_HEX)
    newTagInput.value = ''
  }
}, { immediate: true })

const sortedUserTags = computed(() => sortTextByName(userTags.value))

// 计算可用分组 (排除已加入的)
const availableGroups = computed(() => {
  const search = groupSearch.value.toLowerCase().trim()
  const currentGroupIds = new Set(userGroups.value.map(g => g.group_id))

  return sortByDisplayName(
    groupStore.groupList
      .filter(g => !currentGroupIds.has(g.group_id)) // 排除已加入
      .filter(g => g.name.toLowerCase().includes(search)), // 搜索过滤
    group => group?.name
  )
})
// 计算过滤后的建议标签 (排除已存在的)
const filteredKnownTags = computed(() => {
  const input = tagInput.value.toLowerCase().trim()
  return sortTextByName(
    modStore.allModTags
      .filter(t => !userTags.value.includes(t)) // 排除已添加
      .filter(t => t.toLowerCase().includes(input)) // 模糊匹配
  )
})
// 辅助计算：格式化描述（换行转为 <br>）
const formattedDescription = computed(() => {
  if (!selectedMod.value?.description) return t('ui.mod_details.description_empty', '该Mod未提供描述。')
  // console.log(parseUnityRichText(selectedMod.value.description, false))
  // 第二个参数 false 表示不移除图片，如果想移除则传 true
  return parseUnityRichText( selectedMod.value.description, false, (url) => appStore.getRemoteUrl(url))
})
// 辅助计算：是否有依赖项或冲突项
const hasDependencies = computed(() => {
  return (selectedMod.value?.dependencies_mods?.length > 0) || (selectedMod.value?.incompatible_mods?.length > 0) || (selectedMod.value?.load_before_mods?.length > 0) || (selectedMod.value?.load_after_mods?.length > 0)
})
// 根据 mod 名字长度动态调整字体大小
const computedFontSize = computed(() => {
  if (!selectedMod.value) return '1.25vw';
  const text = selectedMod.value.name;
  if (!text) return '1.25vw';
  const length = text.length;

  // 根据文字长度动态计算字体大小
  if (length > 100) return '0.5vw';
  if (length > 90) return '0.65vw';
  if (length > 80) return '0.7vw';
  if (length > 70) return '0.8vw';
  if (length > 60) return '0.9vw';
  if (length > 50) return '1.0vw';
  if (length > 40) return '1.15vw';
  if (length > 20) return '1.25vw';
  if (length <= 20) return '1.3vw';
  return '1.2vw';
})
const computedFontSize0 = computed(() => {
  const text = displayMod.value?.name;

  // 默认大小 (比如容器宽度的 10%)
  if (!text) return 'clamp(2px, 5cqi, 16px)';

  const len = text.length;
  let cqiRate = 5; // 默认基准：短名字占宽度的 10%
  if (len > 80) cqiRate = 2;       // 超长：只占 4%
  else if (len > 60) cqiRate = 3;
  else if (len > 40) cqiRate = 4;
  else if (len > 20) cqiRate = 5;  // 中等：占 8%
  else cqiRate = 6;               // 短：占 10%
  return `clamp(2px, ${cqiRate}cqi, 16px)`;
})

const displaySourceType = computed(() => {
  return getSourceTypeLabel(selectedMod.value?.source)
})


// 显示版本信息（最多显示5个版本）
const displayVersions = computed(() => {
  // 获取版本数组，如果不存在则返回空数组
  const versions = selectedMod.value?.supported_versions || [];
  // 如果版本数量小于等于5，直接返回所有版本
  if (versions.length < 6) {
    return versions;
  }
  // 如果版本数量大于5，进行合并处理
  // 1. 取第一个版本
  // 2. 取倒数第三个版本，与第一个版本合并
  // 3. 保留最后两个版本
  const firstVersion = versions[0];
  const thirdLastVersion = versions[versions.length - 3];
  const lastTwoVersions = versions.slice(-2);

  return [`${firstVersion} - ${thirdLastVersion}`, ...lastTwoVersions];
})
const tooltipSaveBreaking = computed((index) => {
  if (selectedMod.value.save_breaking === true) return t('tooltip.mod_details.save_breaking.danger', '危险：注意！中途启用或停用该Mod会破坏存档！')
  if (selectedMod.value.save_breaking === false) return t('tooltip.mod_details.save_breaking.safe', '安全：该Mod不会破坏存档，可放心加入或移除。')
  return t('tooltip.mod_details.save_breaking.unknown', '未知：暂时无法知道该Mod是否会破坏存档。')
})
const tooltipModType = computed(() => {
  return t('tooltip.mod_details.mod_type', '模组类型：{type}\n__(粗略判断)__', { type: getModTypeLabel(modType.value) })
})

const relationFallbackName = (relation) => relation?.alias_name || relation?.display_name || relation?.name
const displayNameByRelation = (relation) => {
  return modStore.displayModName(relation?.package_id, relationFallbackName(relation) || undefined)
}
const relationPreview = (relation) => {
  const fallbackName = relationFallbackName(relation)
  return modStore.takeModById(relation?.package_id, fallbackName || undefined)
}

const getCurrentGameShortVersion = () => (
  extractCurrentShortVersion(profileStore.activeContext?.game_version || '')
)

const normalizeRelationVersions = (relation) => (
  Array.isArray(relation?.version_requirement)
    ? relation.version_requirement.map(version => String(version || '').trim()).filter(Boolean)
    : []
)

const relationVersionInactive = (relation) => {
  const versions = normalizeRelationVersions(relation)
  if (versions.length === 0 || versions.some(isAllVersion)) return false
  const rawCurrentVersion = String(profileStore.activeContext?.game_version || '').trim()
  // 保持旧行为：当前版本为空或无法识别时不把关系标成未生效。
  if (!rawCurrentVersion || !getCurrentGameShortVersion()) return false
  return selectEffectiveVersion(rawCurrentVersion, versions) === null
}

const relationVersionTooltip = (relation) => {
  const versions = normalizeRelationVersions(relation)
  if (versions.length === 0 || versions.some(isAllVersion)) return t('tooltip.mod_details.relation.active', '该关系当前生效')
  const rawCurrentVersion = String(profileStore.activeContext?.game_version || '').trim()
  const currentVersion = getCurrentGameShortVersion()
  const versionText = versions.join(', ')
  if (!currentVersion) return t('tooltip.mod_details.relation.only_versions', '仅在 {versions} 生效', { versions: versionText })
  if (selectEffectiveVersion(rawCurrentVersion, versions) !== null) {
    return t('tooltip.mod_details.relation.active', '该关系当前生效')
  }
  return t('tooltip.mod_details.relation.inactive_current', '当前版本 {currentVersion} 不生效\n仅在 {versions} 生效', { currentVersion, versions: versionText })
}

// 检查版本是否兼容：与后端同口径；合并后的版本区间按端点判断，避免只认首尾字符串。
const versionIsCompatible = (displayVersion) => {
  const rawCurrentVersion = String(profileStore.activeContext?.game_version || '').trim()
  // 保持旧行为：当前游戏版本为空时不把任何支持标签标成可用。
  if (!rawCurrentVersion) return false
  const declaredVersions = normalizeVersionList(selectedMod.value?.supported_versions || [])
  const effectiveVersion = selectEffectiveVersion(rawCurrentVersion, declaredVersions)
  if (effectiveVersion === null) return false
  if (effectiveVersion === 'all' || declaredVersions.some(isAllVersion)) return true
  return displayVersionContains(displayVersion, effectiveVersion)
}
const userGroups = computed(() => sortByDisplayName(
  groupStore.takeGroupsByModId(selectedMod.value?.package_id),
  group => group?.name
))
const toggleGroupDrop = async () => {
  showGroupDrop.value = !showGroupDrop.value
  if (showGroupDrop.value) {
    groupSearch.value = ''
    await nextTick()
    groupSearchRef.value?.focus() // 自动聚焦搜索框
  }
}

const addGroup = (groupId) => {
  if (selectedMod.value) {
    groupStore.groupAddMods(groupId, [selectedMod.value.package_id])
  }
  showGroupDrop.value = false
}

// 从分组中移除模组
const removeModInGroup =(groupId, modId) => {
  groupStore.groupRemoveMods(groupId, [modId]);
}
const focusGroupPanel = (group = {}) => {
  const groupId = String(group?.group_id || group?.id || '').trim()
  if (!groupId) return
  appStore.activeSidebarTab = 'group'
  groupStore.focusGroup(groupId)
}
const openTagSuggest = () => {
  showTagSuggest.value = true
  tagNavIndex.value = -1
}
const closeTagSuggest = () => {
  showTagSuggest.value = false
  tagNavIndex.value = -1
}
// 添加标签
const addTag = (tag) => {
  const nextTag = String(tag ?? '').trim()
  if (nextTag && !userTags.value.includes(nextTag)) {
    userTags.value.push(nextTag)
    saveUserData()
  }
  tagInput.value = ''
  closeTagSuggest()
}
// 移除标签
const removeTag = (tag) => {
  userTags.value = userTags.value.filter(t => t !== tag)
  saveUserData()
}
// 确认添加 (回车键)
const confirmAddTag = () => {
  if (tagInput.value.trim()) addTag(tagInput.value.trim())
}
const applySelectedTag = (event) => {
  if (!showTagSuggest.value || tagNavIndex.value < 0 || filteredKnownTags.value.length <= tagNavIndex.value) return
  event?.preventDefault()
  addTag(filteredKnownTags.value[tagNavIndex.value])
}
// 键盘导航
const navTag = (step) => {
  if (!showTagSuggest.value) showTagSuggest.value = true
  const len = filteredKnownTags.value.length
  if (len === 0) return
  if (tagNavIndex.value < 0) {
    tagNavIndex.value = step > 0 ? 0 : len - 1
    scrollToTagOption(tagNavIndex.value)
    return
  }
  tagNavIndex.value = (tagNavIndex.value + step + len) % len
  scrollToTagOption(tagNavIndex.value)
}
const scrollToTagOption = (index) => {
  nextTick(() => tagOptionRefs.value[index]?.scrollIntoView?.({ block: 'nearest' }))
}
const setTagOptionRef = (el, index) => {
  if (el) tagOptionRefs.value[index] = el
}
onBeforeUpdate(() => {
  tagOptionRefs.value = []
})
const persistSignColor = useDebounceFn((packageId, color) => {
  // 自定义取色拖动时会连续触发事件，这里做轻量防抖，避免频繁写后端。
  modStore.updateModUserData(packageId, { sign_color: color })
}, 120)

// 更新颜色
const updateColor = (color) => {
  if (!selectedMod.value) return
  if (typeof color === 'string' && color) {
    const normalizedColor = normalizeHexColor(color, DEFAULT_ACCENT_HEX)
    customSignColor.value = normalizedColor
    modStore.updateModUserData(selectedMod.value.package_id, { sign_color: normalizedColor })
    return
  }
  modStore.updateModUserData(selectedMod.value.package_id, { sign_color: null })
}

const handleCustomColorChange = (color) => {
  if (!selectedMod.value) return
  const normalizedColor = normalizeHexColor(color, DEFAULT_ACCENT_HEX)
  customSignColor.value = normalizedColor
  persistSignColor(selectedMod.value.package_id, normalizedColor)
}
// 保存用户数据（标签和备注）
const saveUserData = () => {
  if (selectedMod.value) {
    modStore.updateModUserData(selectedMod.value.package_id, {
      tags: userTags.value,
      alias_name: userAliasName.value,
      notes: userNotes.value
    })
  }
}
// 打开Mod路径
const openPath = (path) => {
  // console.log('openPath',path)
  if(typeof path === 'string' && path) appStore.openPath(path)
  else appStore.openPath(selectedMod.value.path)
}
// 打开Url
const openUrl = (url) => {
  appStore.openUrl(url)
}
// 打开SteamUrl
const openSteamUrl = (url) => {
  appStore.openSteamWorkshopUrl(url)
}

// 定位Mod位置
const targetItem = (mod_id) => {
  modStore.currentTargetId = mod_id
}

// 生成Mod别名备注
const generateModAlias = async () => {
  const modStore = useModStore()
  if (!selectedMod.value) return
  const requestedPackageId = String(selectedMod.value.package_id || '').trim().toLowerCase()
  if (!requestedPackageId) return
  isUsingAI.value = true
  try {
    const result = await aiStore.requestSingleModAliasGenerationResult({
      packageId: requestedPackageId,
      name: selectedMod.value.name,
      description: selectedMod.value.description,
      ownerType: 'mod_details',
    })
    if (!result) return

    await modStore.updateModUserData(result.package_id, {
      alias_name: String(result.alias_name || ''),
      notes: String(result.notes || ''),
    })

    const currentPackageId = String(rawSelectedMod.value?.package_id || '').trim().toLowerCase()
    // 仅当详情页仍停留在同一个模组时，才同步刷新本地输入框，避免用户切走后误覆盖当前编辑态。
    if (currentPackageId && currentPackageId === requestedPackageId && currentPackageId === String(result.package_id || '').trim().toLowerCase()) {
      userAliasName.value = result.alias_name || ''
      userNotes.value = result.notes || ''
    }
  } finally {
    isUsingAI.value = false
  }
}

</script>



<style scoped>

/*
  核心动画逻辑：
  Vue Transition 默认是 "先移除旧的，再添加新的"。
  要实现 "交叉淡入淡出 (Cross-fade)"，两张图片必须有一瞬间是重叠的。
  所以图片必须是 absolute positioning (绝对定位)，
  这样新图片进入时会覆盖在旧图片上方，旧图片透明度变 0，新图片透明度变 1。
*/

.fade-enter-active,
.fade-leave-active {
  transition: opacity 0.4s ease-in-out;
}

.fade-enter-from,
.fade-leave-to {
  opacity: 0;
}

/*
  为了确保图片在动画过程中能够重叠，
  img 标签在 template 里已经加了 absolute inset-0
*/
.loader {
  --size: 250px;
  --duration: 5s;
  --logo-color: grey;
  --background: linear-gradient(
    0deg,
    rgba(var(--rgb-bg-surface),0.2) 0%,
    rgba(var(--rgb-bg-highlight),0.2) 100%
  );
  height: var(--size);
  aspect-ratio: 1;
  position: relative;
}

.loader .box {
  position: absolute;
  background: rgba(var(--rgb-accent-cool),0.15);
  background: var(--background);
  border-radius: 50%;
  border-top: 1px solid var(--color-border-strong);
  box-shadow: var(--shadow-color) 0px 10px 10px -0px;
  backdrop-filter: blur(5px);
  animation: ripple var(--duration) infinite ease-in-out;
}

.loader .box:nth-child(1) {
  inset: 40%;
  z-index: 99;
}

.loader .box:nth-child(2) {
  inset: 30%;
  z-index: 98;
  border-color: var(--color-border-strong);
  animation-delay: 0.5s;
}

.loader .box:nth-child(3) {
  inset: 20%;
  z-index: 97;
  border-color: var(--color-border-strong);
  animation-delay: 1s;
}

.loader .box:nth-child(4) {
  inset: 10%;
  z-index: 96;
  border-color: var(--color-border-subtle);
  animation-delay: 1.5s;
}

.loader .box:nth-child(5) {
  inset: 0%;
  z-index: 95;
  border-color: var(--color-border-subtle);
  animation-delay: 2s;
}

.loader .logo {
  position: absolute;
  inset: 0;
  display: grid;
  place-content: center;
  padding: 30%;
}

.loader .logo svg {
  fill: var(--logo-color);
  width: 100%;
  animation: color-change var(--duration) infinite ease-in-out;
}

@keyframes ripple {
  0% {
    transform: scale(1);
    box-shadow: var(--shadow-color) 0px 10px 10px -0px;
  }
  50% {
    transform: scale(1.3);
    box-shadow: var(--shadow-color) 0px 20px 20px -0px;
  }
  100% {
    transform: scale(1);
    box-shadow: var(--shadow-color) 0px 10px 10px -0px;
  }
}

@keyframes color-change {
  0% {
    fill: var(--logo-color);
  }
  50% {
    fill: white;
  }
  100% {
    fill: var(--logo-color);
  }
}

/* 列表项动画 */
.list-enter-active,
.list-leave-active {
  transition: all 0.3s ease;
}
.list-enter-from,
.list-leave-to {
  opacity: 0;
  transform: scale(0.9);
  width: 0;
  margin: 0;
  padding: 0;
}


/* 取色器样式优化 */
:deep(.vc-color-wrap.round) {
  width: 1rem !important;
  height: 1rem !important;
  border: 2px solid var(--color-text-main) !important;
  margin: 0 !important;
  padding: 0 !important;
  transition: all 0.15s ease;
}

:deep(.vc-color-wrap.round:hover) {
  transform: scale(1.3);
  z-index: 10;
}

:deep(.vc-color-wrap.transparent) {
  background-image: none !important;
}
</style>
