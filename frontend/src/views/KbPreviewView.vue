<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, seg } from '@/api/client'
import AppShell from '@/layouts/AppShell.vue'
import AppButton from '@/components/AppButton.vue'
import AppModal from '@/components/AppModal.vue'
import EmptyState from '@/components/EmptyState.vue'
import { useToastStore } from '@/stores/toast'

const toast = useToastStore()
const route = useRoute()
const router = useRouter()

const PAGE_SIZE = 8

const doc = ref(null)
const kbName = ref('')
const chunks = ref([])
const total = ref(0)
const page = ref(1)
const loading = ref(true)
const editing = ref(null)
const editText = ref('')
const saving = ref(false)
const confirmDelete = ref(null)

const totalPages = computed(() => Math.max(1, Math.ceil(total.value / PAGE_SIZE)))

async function loadDoc() {
  const { kbId, docId } = route.params
  try {
    doc.value = await api.get(`/documents/${seg(docId)}`)
    const kbs = await api.get('/kb')
    kbName.value = kbs.find((item) => item.kb_id === kbId)?.name || ''
  } catch (error) {
    toast.err(error.message)
  }
}

async function loadChunks() {
  loading.value = true
  try {
    const data = await api.get(
      `/documents/${seg(route.params.docId)}/chunks?page=${page.value}&size=${PAGE_SIZE}`
    )
    chunks.value = data.items
    total.value = data.total
  } catch (error) {
    toast.err(error.message)
  } finally {
    loading.value = false
  }
}

function goPage(next) {
  if (next < 1 || next > totalPages.value) return
  page.value = next
  loadChunks()
}

function startEdit(chunk) {
  editing.value = chunk
  editText.value = chunk.text
}

async function saveEdit() {
  if (!editing.value) return
  const text = editText.value.trim()
  if (!text) {
    toast.err('分块内容不能为空')
    return
  }
  saving.value = true
  try {
    const updated = await api.patch(`/chunks/${seg(editing.value.chunk_id)}`, { text })
    const index = chunks.value.findIndex((item) => item.chunk_id === updated.chunk_id)
    if (index >= 0) chunks.value[index] = updated
    editing.value = null
    toast.ok('已保存并重建向量')
  } catch (error) {
    toast.err(error.message)
  } finally {
    saving.value = false
  }
}

async function removeChunk() {
  const target = confirmDelete.value
  if (!target) return
  try {
    await api.del(`/chunks/${seg(target.chunk_id)}`)
    confirmDelete.value = null
    total.value = Math.max(0, total.value - 1)
    if (chunks.value.length === 1 && page.value > 1) page.value -= 1
    await loadChunks()
    toast.ok('分块已删除')
  } catch (error) {
    toast.err(error.message)
  }
}

watch(() => route.params.docId, async () => {
  page.value = 1
  await loadDoc()
  await loadChunks()
})

onMounted(async () => {
  await loadDoc()
  await loadChunks()
})
</script>

<template>
  <AppShell>
    <div class="page">
      <header class="page__head">
        <div class="row gap-2" style="align-items: flex-start">
          <button class="back" @click="router.push({ name: 'kb', params: { kbId: route.params.kbId } })">
            ←
          </button>
          <div>
            <h1 class="truncate">{{ doc?.filename || '文档预览' }}</h1>
            <p>
              {{ kbName || '知识库' }} ·
              {{ doc ? `${doc.child_count} 个分块 · ${doc.retrieval_mode === 'dense' ? '稠密检索' : '混合检索'}` : '' }}
            </p>
          </div>
        </div>
        <div class="row gap-2">
          <span v-if="doc" class="badge badge--brand tnum">
            切块 {{ doc.chunk_size }} / 重叠 {{ doc.chunk_overlap }}
          </span>
          <AppButton
            size="sm"
            variant="ghost"
            @click="
              router.push({
                name: 'doc-structure',
                params: { kbId: route.params.kbId, docId: route.params.docId }
              })
            "
          >
            查看结构
          </AppButton>
        </div>
      </header>

      <div class="card panel">
        <div class="panel__head">
          <span>分块列表</span>
          <span class="muted tnum">共 {{ total }} 块</span>
        </div>

        <div v-if="loading" class="stack gap-2" style="padding: 14px">
          <div v-for="i in 4" :key="i" class="skeleton" style="height: 92px" />
        </div>

        <EmptyState
          v-else-if="!chunks.length"
          title="没有可展示的分块"
          description="这个文档的分块可能已全部删除，或尚未解析完成"
          icon="◇"
        />

        <TransitionGroup v-else name="list" tag="div" class="chunks">
          <article v-for="chunk in chunks" :key="chunk.chunk_id" class="chunk">
            <header class="chunk__head">
              <div class="row gap-1" style="flex-wrap: wrap">
                <span class="badge badge--brand tnum">#{{ chunk.ordinal + 1 }}</span>
                <span class="badge tnum">第 {{ chunk.page_no }} 页</span>
                <span class="badge tnum">{{ chunk.token_count }} tokens</span>
                <span class="badge tnum">字符 {{ chunk.char_start }}–{{ chunk.char_end }}</span>
                <span v-if="chunk.edited" class="badge badge--warn">已手工编辑</span>
              </div>
              <div class="chunk__ops">
                <AppButton size="sm" variant="ghost" @click="startEdit(chunk)">编辑</AppButton>
                <AppButton size="sm" variant="ghost" @click="confirmDelete = chunk">删除</AppButton>
              </div>
            </header>
            <p class="chunk__text">{{ chunk.text }}</p>
            <footer class="chunk__foot">
              <code class="cid">{{ chunk.chunk_id }}</code>
            </footer>
          </article>
        </TransitionGroup>

        <div v-if="totalPages > 1" class="pager">
          <AppButton size="sm" variant="subtle" :disabled="page === 1" @click="goPage(page - 1)">
            上一页
          </AppButton>
          <span class="tnum muted">{{ page }} / {{ totalPages }}</span>
          <AppButton
            size="sm"
            variant="subtle"
            :disabled="page === totalPages"
            @click="goPage(page + 1)"
          >
            下一页
          </AppButton>
        </div>
      </div>
    </div>

    <AppModal :open="Boolean(editing)" title="编辑分块" width="620px" @close="editing = null">
      <p class="tip">保存后会立即重新向量化并覆盖向量库中的该块，检索结果随之更新。</p>
      <textarea v-model="editText" class="editor" rows="12" />
      <template #footer>
        <AppButton variant="ghost" @click="editing = null">取消</AppButton>
        <AppButton :loading="saving" @click="saveEdit">保存</AppButton>
      </template>
    </AppModal>

    <AppModal
      :open="Boolean(confirmDelete)"
      title="删除分块"
      @close="confirmDelete = null"
    >
      <p class="tip">
        删除后该块会立即从向量库移除，并且重新上传同一文件时不会被写回。此操作不可恢复。
      </p>
      <template #footer>
        <AppButton variant="ghost" @click="confirmDelete = null">取消</AppButton>
        <AppButton variant="danger" @click="removeChunk">确认删除</AppButton>
      </template>
    </AppModal>
  </AppShell>
</template>

<style scoped>
.page {
  height: 100%;
  overflow-y: auto;
  padding: 32px 34px 46px;
}
.page__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  padding-bottom: 15px;
  border-bottom: 1px solid var(--line);
  max-width: 1000px;
  margin: 0 auto 20px;
}
.page__head h1 {
  font-size: 21px;
  font-weight: 600;
  letter-spacing: var(--track-mid);
  max-width: 620px;
}
.page__head p {
  margin-top: 4px;
  font-size: 12.5px;
  color: var(--ink-3);
}
.back {
  width: 32px;
  height: 32px;
  flex: none;
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: var(--bg-elevated);
  color: var(--ink-2);
  cursor: pointer;
  transition: all var(--dur-2) var(--ease);
}
.back:hover {
  border-color: var(--brand);
  color: var(--brand);
}

.panel {
  max-width: 1000px;
  margin: 0 auto;
  padding: 8px 18px 18px;
}
.panel__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 12px 0;
  font-size: 12px;
  font-weight: 600;
  letter-spacing: 0.04em;
  color: var(--ink-3);
  border-bottom: 1px solid var(--line);
  margin-bottom: 14px;
}

.chunks {
  display: flex;
  flex-direction: column;
  gap: 0;
  border-top: 1px solid var(--line);
}
.chunk {
  padding: 14px 10px;
  border: 0;
  border-bottom: 1px solid var(--line);
  border-radius: 0;
  background: transparent;
  transition: background var(--dur-2) var(--ease);
}
.chunk:hover {
  background: rgba(251, 248, 241, 0.72);
}
.chunk__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
}
.chunk__ops {
  display: flex;
  gap: 2px;
  flex: none;
}
.chunk__text {
  font-family: var(--serif);
  font-size: 13.5px;
  line-height: 1.95;
  color: var(--ink-2);
  white-space: pre-wrap;
  word-break: break-word;
  max-height: 220px;
  overflow-y: auto;
}
.chunk__foot {
  margin-top: 10px;
  padding-top: 8px;
  border-top: 1px dashed var(--line);
}
.cid {
  font-family: var(--mono);
  font-size: 10.5px;
  color: var(--ink-3);
}

.pager {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 14px;
  padding-top: 18px;
  font-size: 12.5px;
}

.tip {
  font-size: 12.5px;
  line-height: 1.75;
  color: var(--ink-3);
}
.editor {
  width: 100%;
  padding: 12px 14px;
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--bg-elevated);
  font-size: 13.5px;
  line-height: 1.8;
  resize: vertical;
  outline: none;
  transition: border-color var(--dur-2) var(--ease), box-shadow var(--dur-2) var(--ease);
}
.editor:focus {
  border-color: var(--brand);
  box-shadow: 0 0 0 4px rgba(var(--brand-rgb), 0.13);
}
</style>
