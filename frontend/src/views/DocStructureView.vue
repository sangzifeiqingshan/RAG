<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppShell from '@/layouts/AppShell.vue'
import EmptyState from '@/components/EmptyState.vue'
import { getStructure, rollbackVersion } from '@/api/structure'
import { failureSummary, groupSections, paginate, pickCurrent, typeLabel, versionSummary } from '@/utils/structure'
import { useToastStore } from '@/stores/toast'

const route = useRoute()
const router = useRouter()
const toast = useToastStore()

const TABS = [
  { key: 'blocks', label: '结构' },
  { key: 'tables', label: '表格' },
  { key: 'images', label: '图片' }
]

const data = ref(null)
const loading = ref(true)
const tab = ref('blocks')
const versionInput = ref('')
const selectedTable = ref('')
const selectedImage = ref('')
const blockPage = ref(1)
const sectionFilter = ref(null)

const counts = computed(() => data.value?.counts || { blocks: 0, tables: 0, images: 0 })
const isEmpty = computed(
  () => !loading.value && !counts.value.blocks && !counts.value.tables && !counts.value.images
)

const currentTable = computed(() => pickCurrent(data.value?.tables || [], selectedTable.value, 'table_id'))

const currentImage = computed(() => pickCurrent(data.value?.images || [], selectedImage.value, 'image_id'))

const failure = computed(() => failureSummary(data.value || {}))

const subline = computed(() => {
  if (!data.value) return '解析产物：块 / 表格 / 图片'
  const parts = [versionSummary(data.value), `解析器 ${data.doc_type || data.file_type || '—'}`]
  return parts.join(' ｜ ')
})

const sections = computed(() => groupSections(data.value?.blocks || []))
const flatSections = computed(() => sections.value.filter((section) => section.title))

const filteredBlocks = computed(() => {
  const blocks = data.value?.blocks || []
  if (!sectionFilter.value) return blocks
  return blocks.filter(
    (block) => (block.section_path || []).join(' › ').includes(sectionFilter.value)
  )
})

const blockView = computed(() => paginate(filteredBlocks.value, blockPage.value, 50))

const canRollback = computed(() => {
  if (!data.value) return false
  const version = Number(versionInput.value)
  return version >= 1 && version !== data.value.active_version
})

async function doRollback() {
  const { docId } = route.params
  const version = Number(versionInput.value)
  if (!version) return
  try {
    await rollbackVersion(docId, version)
    toast.push(`已回滚到版本 ${version}`)
  } catch (error) {
    toast.err(error.message)
    return
  }
  await load()
}

function pickSection(pathText) {
  sectionFilter.value = sectionFilter.value === pathText ? null : pathText
  blockPage.value = 1
}

async function load() {
  blockPage.value = 1
  sectionFilter.value = null
  loading.value = true
  const { docId } = route.params
  const version = Number(versionInput.value) || undefined
  try {
    data.value = await getStructure(docId, version)
    if (!data.value.tables?.some((item) => item.table_id === selectedTable.value)) {
      selectedTable.value = data.value.tables?.[0]?.table_id || ''
    }
    if (!data.value.images?.some((item) => item.image_id === selectedImage.value)) {
      selectedImage.value = data.value.images?.[0]?.image_id || ''
    }
  } catch (error) {
    toast.err(error.message)
    data.value = null
  } finally {
    loading.value = false
  }
}

function openBlock(block) {
  if (block.block_type === 'table') {
    selectedTable.value = block.block_id
    tab.value = 'tables'
  } else if (block.block_type === 'image' || block.block_type === 'figure') {
    selectedImage.value = block.block_id
    tab.value = 'images'
  }
}

function back() {
  const { kbId, docId } = route.params
  router.push({ name: 'doc-preview', params: { kbId, docId } })
}

onMounted(load)
</script>

<template>
  <AppShell>
    <section class="head">
      <div>
        <h1 class="title">文档结构</h1>
        <p class="sub">
          <template v-if="data">
            {{ data.filename }} ｜ {{ subline }}
          </template>
          <template v-else>解析产物：块 / 表格 / 图片</template>
        </p>
        <p v-if="failure.warnings.length" class="warnings">
          ⚠ {{ failure.warnings.join('；') }}
        </p>
      </div>
      <div class="head__actions">
        <input
          v-model="versionInput"
          class="version"
          type="number"
          min="1"
          placeholder="版本"
          title="留空读取 active_version"
        />
        <button class="ghost" type="button" @click="load">按版本刷新</button>
        <button
          class="ghost"
          type="button"
          :disabled="!canRollback"
          title="把 active_version 切回输入框指定的历史版本"
          @click="doRollback"
        >
          回滚到此版本
        </button>
        <button class="ghost" type="button" @click="back">返回分块</button>
      </div>
    </section>

    <div v-if="loading" class="hint">加载中…</div>

    <template v-else-if="data">
      <div class="counts">
        <span>块 {{ counts.blocks }}</span>
        <span>表格 {{ counts.tables }}</span>
        <span>图片 {{ counts.images }}</span>
      </div>

      <nav class="tabs">
        <button
          v-for="item in TABS"
          :key="item.key"
          type="button"
          class="tab"
          :class="{ 'is-active': tab === item.key }"
          @click="tab = item.key"
        >
          {{ item.label }}
        </button>
      </nav>

      <div v-if="isEmpty" class="panel">
        <EmptyState
          title="还没有解析结构"
          description="该文档可能用的是旧版解析，或结构表尚未写入。"
        />
      </div>

      <div v-else-if="tab === 'blocks'" class="panel">
        <div v-if="flatSections.length" class="tree">
          <span class="tree__label">章节：</span>
          <button
            v-for="section in flatSections"
            :key="section.path.join(' › ')"
            type="button"
            class="tree__node"
            :class="{ 'is-active': sectionFilter === section.path.join(' › ') }"
            @click="pickSection(section.path.join(' › '))"
          >
            {{ section.title }}
          </button>
          <button
            v-if="sectionFilter"
            type="button"
            class="tree__node tree__clear"
            @click="pickSection(sectionFilter)"
          >
            ✕ 清除筛选
          </button>
        </div>
        <div v-if="blockView.totalPages > 1" class="pager">
          <button
            type="button"
            class="ghost"
            :disabled="blockView.page <= 1"
            @click="blockPage = blockView.page - 1"
          >
            ‹ 上一页
          </button>
          <span class="pager__info">第 {{ blockView.page }} / {{ blockView.totalPages }} 页 · 共 {{ blockView.total }} 块</span>
          <button
            type="button"
            class="ghost"
            :disabled="blockView.page >= blockView.totalPages"
            @click="blockPage = blockView.page + 1"
          >
            下一页 ›
          </button>
        </div>
        <ul class="blocks">
          <li
            v-for="block in blockView.items"
            :key="block.block_id"
            class="block"
            :class="{ 'is-clickable': ['table', 'image', 'figure'].includes(block.block_type) }"
            @click="openBlock(block)"
          >
            <div class="block__meta">
              <span class="badge">{{ typeLabel(block.block_type) }}</span>
              <span class="block__page">第 {{ block.page_no ?? '—' }} 页</span>
              <span v-if="block.section_path?.length" class="block__section">
                {{ block.section_path.join(' › ') }}
              </span>
              <span v-if="block.status !== 'ok'" class="block__status">{{ block.status }}</span>
            </div>
            <p class="block__text">{{ block.text_preview || '（无文本）' }}</p>
          </li>
        </ul>
      </div>

      <div v-else-if="tab === 'tables'" class="panel split">
        <aside class="list">
          <button
            v-for="item in data.tables"
            :key="item.table_id"
            type="button"
            class="list__item"
            :class="{ 'is-active': currentTable && currentTable.table_id === item.table_id }"
            @click="selectedTable = item.table_id"
          >
            <span class="list__title">{{ item.caption || item.table_id }}</span>
            <span class="list__meta">第 {{ item.page_no ?? '—' }} 页 · {{ item.rows.length }} 行</span>
          </button>
        </aside>
        <div v-if="currentTable" class="detail">
          <table class="grid">
            <thead>
              <tr>
                <th v-for="(cell, index) in currentTable.headers[0] || []" :key="index">{{ cell }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(row, rowIndex) in currentTable.rows" :key="rowIndex">
                <td v-for="(cell, cellIndex) in row" :key="cellIndex">{{ cell }}</td>
              </tr>
            </tbody>
          </table>
          <p class="detail__label">
            结构置信度
            {{ currentTable.structure_confidence ?? '—' }}
          </p>
        </div>
        <EmptyState v-else title="没有表格" description="该文档未解析出表格结构。" />
      </div>

      <div v-else class="panel split">
        <aside class="list">
          <button
            v-for="item in data.images"
            :key="item.image_id"
            type="button"
            class="list__item"
            :class="{ 'is-active': currentImage && currentImage.image_id === item.image_id }"
            @click="selectedImage = item.image_id"
          >
            <span class="list__title">{{ item.image_id }}</span>
            <span class="list__meta">第 {{ item.page_no ?? '—' }} 页 · {{ item.status }}</span>
          </button>
        </aside>
        <div v-if="currentImage" class="detail">
          <p class="detail__label">视觉描述</p>
          <p class="detail__text">{{ currentImage.vision_description || '（未生成）' }}</p>
          <p class="detail__label">OCR</p>
          <p class="detail__text">{{ currentImage.ocr_text || '（无）' }}</p>
          <p class="detail__label">元数据</p>
          <p class="detail__text mono">
            {{ currentImage.image_path || '—' }}<br />
            {{ currentImage.image_hash || '—' }}
            <template v-if="currentImage.vision_model"> · {{ currentImage.vision_model }}</template>
          </p>
        </div>
        <EmptyState v-else title="没有图片" description="该文档未解析出图片。" />
      </div>
    </template>

    <div v-else class="panel">
      <EmptyState title="没有拿到结构数据" description="检查接口是否可用，或换一个版本试试。" />
    </div>
  </AppShell>
</template>

<style scoped>
.head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 18px;
}
.title {
  margin: 0;
  font-size: 22px;
  letter-spacing: var(--track-mid);
}
.sub {
  margin: 6px 0 0;
  font-size: 12px;
  color: var(--ink-3);
}
.head__actions {
  display: flex;
  gap: 8px;
  align-items: center;
}
.version {
  width: 72px;
  height: 30px;
  padding: 0 8px;
  border: 1px solid var(--line-strong);
  background: var(--bg-elevated);
  color: var(--ink-1);
  font-size: 12px;
}
.ghost {
  height: 30px;
  padding: 0 12px;
  border: 1px solid var(--line-strong);
  background: transparent;
  color: var(--ink-2);
  cursor: pointer;
  font-size: 12px;
}
.ghost:hover {
  border-color: var(--brand);
  color: var(--brand);
}
.counts {
  display: flex;
  gap: 18px;
  font-size: 12px;
  color: var(--ink-3);
  margin-bottom: 12px;
}
.tabs {
  display: flex;
  gap: 4px;
  border-bottom: 1px solid var(--line);
  margin-bottom: 14px;
}
.tab {
  padding: 8px 14px;
  border: none;
  background: transparent;
  color: var(--ink-3);
  cursor: pointer;
  font-size: 13px;
}
.tab.is-active {
  color: var(--brand);
  box-shadow: inset 0 -2px 0 var(--brand);
}
.panel {
  border: 1px solid var(--line);
  background: var(--bg-elevated);
  padding: 14px;
}
.split {
  display: grid;
  grid-template-columns: 220px minmax(0, 1fr);
  gap: 14px;
  align-items: start;
}
.blocks {
  list-style: none;
  margin: 0;
  padding: 0;
}
.block {
  padding: 10px 6px;
  border-bottom: 1px dashed var(--line);
}
.block:last-child {
  border-bottom: none;
}
.block.is-clickable {
  cursor: pointer;
}
.block.is-clickable:hover {
  background: var(--bg-sunk, rgba(0, 0, 0, 0.02));
}
.block__meta {
  display: flex;
  gap: 8px;
  align-items: center;
  font-size: 11px;
  color: var(--ink-3);
}
.badge {
  padding: 1px 6px;
  border: 1px solid var(--line-strong);
  color: var(--ink-2);
}
.block__section {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.block__status {
  color: var(--danger, #b4472f);
}
.block__text {
  margin: 6px 0 0;
  font-size: 13px;
  line-height: 1.6;
  color: var(--ink-1);
  white-space: pre-wrap;
}
.list {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.list__item {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 8px 10px;
  border: 1px solid var(--line);
  background: transparent;
  text-align: left;
  cursor: pointer;
}
.list__item.is-active {
  border-color: var(--brand);
}
.list__title {
  font-size: 12px;
  color: var(--ink-1);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.list__meta {
  font-size: 11px;
  color: var(--ink-3);
}
.grid {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
}
.grid th,
.grid td {
  border: 1px solid var(--line);
  padding: 6px 8px;
  text-align: left;
}
.grid th {
  background: var(--bg-sunk, rgba(0, 0, 0, 0.03));
  font-weight: 600;
}
.detail__label {
  margin: 12px 0 4px;
  font-size: 11px;
  color: var(--ink-3);
  letter-spacing: var(--track-mid);
}
.detail__text {
  margin: 0;
  font-size: 13px;
  line-height: 1.6;
  color: var(--ink-1);
  white-space: pre-wrap;
}
.mono {
  font-family: var(--font-mono, ui-monospace, monospace);
  font-size: 11px;
  word-break: break-all;
}
.hint {
  font-size: 12px;
  color: var(--ink-3);
}
.warnings {
  margin: 6px 0 0;
  font-size: 11px;
  color: var(--danger, #b4472f);
  line-height: 1.5;
}
.tree {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: center;
  margin-bottom: 12px;
}
.tree__label {
  font-size: 11px;
  color: var(--ink-3);
}
.tree__node {
  padding: 3px 10px;
  border: 1px solid var(--line-strong);
  background: transparent;
  color: var(--ink-2);
  font-size: 12px;
  cursor: pointer;
}
.tree__node.is-active {
  border-color: var(--brand);
  color: var(--brand);
}
.tree__clear {
  border-style: dashed;
}
.pager {
  display: flex;
  gap: 12px;
  align-items: center;
  margin-bottom: 10px;
}
.pager__info {
  font-size: 11px;
  color: var(--ink-3);
}
</style>
