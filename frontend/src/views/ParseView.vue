<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '@/api/client'
import AppShell from '@/layouts/AppShell.vue'
import AppButton from '@/components/AppButton.vue'
import AppField from '@/components/AppField.vue'
import AppModal from '@/components/AppModal.vue'
import EmptyState from '@/components/EmptyState.vue'
import { useToastStore } from '@/stores/toast'

const toast = useToastStore()
const router = useRouter()

const ACCEPT = '.pdf,.pptx,.docx,.md,.txt,.png,.jpg,.jpeg'

const kbs = ref([])
const kbId = ref('')
const file = ref(null)
const dragging = ref(false)
const uploading = ref(false)
const result = ref(null)
const documents = ref([])
const showCreate = ref(false)
const newKb = reactive({ name: '', description: '' })
const creating = ref(false)
const fileInput = ref(null)
const batchInput = ref(null)
const folderInput = ref(null)
const batchUploading = ref(false)
const batchResults = ref([])
const batchProgress = reactive({ done: 0, total: 0, current: '' })

const SUPPORTED = ACCEPT.split(',')

const params = reactive({
  chunk_size: 300,
  chunk_overlap: 60,
  retrieval_mode: 'hybrid'
})

const currentKb = computed(() => kbs.value.find((item) => item.kb_id === kbId.value))
const canUpload = computed(() => Boolean(file.value && kbId.value && !uploading.value))
const overlapInvalid = computed(() => params.chunk_overlap >= params.chunk_size)
const batchPct = computed(() =>
  batchProgress.total ? Math.round((batchProgress.done / batchProgress.total) * 100) : 0
)

function humanSize(bytes) {
  if (!bytes) return '0 B'
  const units = ['B', 'KB', 'MB']
  let value = bytes
  let index = 0
  while (value >= 1024 && index < units.length - 1) {
    value /= 1024
    index += 1
  }
  return `${value.toFixed(value < 10 && index > 0 ? 1 : 0)} ${units[index]}`
}

function pickFile(event) {
  const picked = event.target.files?.[0]
  if (picked) acceptFile(picked)
}

function acceptFile(picked) {
  const ext = picked.name.slice(picked.name.lastIndexOf('.')).toLowerCase()
  if (!ACCEPT.split(',').includes(ext)) {
    toast.err(`不支持的文件类型 ${ext}`)
    return
  }
  file.value = picked
  result.value = null
}

function onDrop(event) {
  dragging.value = false
  const dropped = event.dataTransfer?.files?.[0]
  if (dropped) acceptFile(dropped)
}

async function loadKbs() {
  try {
    kbs.value = await api.get('/kb')
    if (!kbId.value && kbs.value.length) kbId.value = kbs.value[0].kb_id
    await loadDocuments()
  } catch (error) {
    toast.err(error.message)
  }
}

async function loadDocuments() {
  if (!kbId.value) {
    documents.value = []
    return
  }
  try {
    documents.value = await api.get(`/kb/${kbId.value}/documents`)
  } catch (error) {
    toast.err(error.message)
  }
}

async function selectKb(id) {
  kbId.value = id
  await loadDocuments()
}

async function createKb() {
  if (!newKb.name.trim()) {
    toast.err('请输入知识库名称')
    return
  }
  creating.value = true
  try {
    const created = await api.post('/kb', {
      name: newKb.name.trim(),
      description: newKb.description.trim()
    })
    kbs.value.unshift(created)
    kbId.value = created.kb_id
    showCreate.value = false
    newKb.name = ''
    newKb.description = ''
    documents.value = []
    toast.ok('知识库已创建')
  } catch (error) {
    toast.err(error.message)
  } finally {
    creating.value = false
  }
}

function isSupported(name) {
  const dot = name.lastIndexOf('.')
  return dot >= 0 && SUPPORTED.includes(name.slice(dot).toLowerCase())
}

function pickMultiple(event) {
  const picked = Array.from(event.target.files || [])
  event.target.value = ''
  runBatch(picked)
}

function pickFolder(event) {
  const picked = Array.from(event.target.files || [])
  event.target.value = ''
  runBatch(picked)
}

const JOB_CHUNK = 100
const JOB_TERMINAL = ['done', 'partial', 'failed']
const POLL_MS = 1200

function toResult(item) {
  return {
    filename: item.filename,
    ok: item.status === 'ok',
    child_count: item.child_count,
    error: item.error,
    warnings: item.warnings
  }
}

// 轮询单个任务，把已完成文件实时追加到列表；base 是此前几批已完成的条数
async function waitJob(jobId, base) {
  for (;;) {
    const job = await api.get(`/kb/${kbId.value}/documents/jobs/${jobId}`)
    batchProgress.done = base + job.done
    batchProgress.current = job.current_filename || ''
    const settled = (job.items || []).filter((item) => item.status !== 'pending')
    batchResults.value = [...batchResults.value.slice(0, base), ...settled.map(toResult)]
    if (JOB_TERMINAL.includes(job.status)) return job
    await new Promise((resolve) => setTimeout(resolve, POLL_MS))
  }
}

async function runBatch(picked) {
  if (!kbId.value) {
    toast.err('请先选择知识库')
    return
  }
  if (overlapInvalid.value) {
    toast.err('重叠大小必须小于切块大小')
    return
  }
  const supported = picked.filter((item) => isSupported(item.name))
  const skipped = picked.length - supported.length
  if (!supported.length) {
    toast.err('选中的文件里没有可解析的格式')
    return
  }
  if (supported.length > 2000) {
    toast.err('单次最多 2000 个文件，请分批上传')
    return
  }

  batchUploading.value = true
  batchResults.value = []
  batchProgress.done = 0
  batchProgress.total = supported.length
  batchProgress.current = ''

  let base = 0
  try {
    for (let start = 0; start < supported.length; start += JOB_CHUNK) {
      const group = supported.slice(start, start + JOB_CHUNK)
      const form = new FormData()
      for (const item of group) {
        // 保留子目录信息：把相对路径压平成唯一文件名，
        // 避免不同子目录下的同名文件落到同一个 doc_id 而互相覆盖。
        const relative = item.webkitRelativePath || item.name
        form.append('files', item, relative.replace(/[\\/]+/g, '__'))
      }
      form.append('chunk_size', String(params.chunk_size))
      form.append('chunk_overlap', String(params.chunk_overlap))
      form.append('retrieval_mode', params.retrieval_mode)

      // 上传只负责把文件交给后台任务，返回后立刻开始轮询进度
      const job = await api.upload(`/kb/${kbId.value}/documents/jobs`, form)
      const settled = await waitJob(job.job_id, base)
      base += settled.total
    }

    const failed = batchResults.value.filter((item) => !item.ok).length
    const okCount = batchResults.value.length - failed
    if (failed) toast.err(`入库完成：成功 ${okCount} 个，失败 ${failed} 个`)
    else toast.ok(`已入库 ${okCount} 个文件`)
    if (skipped) toast.ok(`已跳过 ${skipped} 个不支持的文件`)
    await loadDocuments()
    await loadKbs()
  } catch (error) {
    toast.err(error.message)
  } finally {
    batchUploading.value = false
    batchProgress.current = ''
  }
}

async function upload() {  if (!canUpload.value) return
  if (overlapInvalid.value) {
    toast.err('重叠大小必须小于切块大小')
    return
  }
  uploading.value = true
  result.value = null

  const form = new FormData()
  form.append('file', file.value)
  form.append('chunk_size', String(params.chunk_size))
  form.append('chunk_overlap', String(params.chunk_overlap))
  form.append('retrieval_mode', params.retrieval_mode)

  try {
    const data = await api.upload(`/kb/${kbId.value}/documents`, form)
    result.value = data
    toast.ok(`已入库：写入 ${data.written} 个分块`)
    file.value = null
    if (fileInput.value) fileInput.value.value = ''
    await loadDocuments()
    await loadKbs()
  } catch (error) {
    toast.err(error.message)
  } finally {
    uploading.value = false
  }
}

onMounted(loadKbs)
</script>

<template>
  <AppShell>
    <div class="page">
      <header class="page__head">
        <div>
          <h1>知识库解析</h1>
          <p>上传离线文档，配置切块参数，解析后写入向量库</p>
        </div>
        <AppButton variant="subtle" size="sm" @click="showCreate = true">＋ 新建知识库</AppButton>
      </header>

      <div class="grid">
        <section class="col">
          <div class="card block">
            <h2 class="block__title">1 · 选择知识库</h2>
            <div v-if="kbs.length" class="kb-list">
              <button
                v-for="kb in kbs"
                :key="kb.kb_id"
                class="kb-item"
                :class="{ 'is-on': kb.kb_id === kbId }"
                @click="selectKb(kb.kb_id)"
              >
                <span class="kb-item__name truncate">{{ kb.name }}</span>
                <span class="kb-item__meta tnum">{{ kb.doc_count }} 文档 · {{ kb.chunk_count }} 块</span>
              </button>
            </div>
            <EmptyState
              v-else
              title="还没有知识库"
              description="先创建一个知识库，再上传文档"
              icon="▤"
            >
              <AppButton size="sm" @click="showCreate = true">创建知识库</AppButton>
            </EmptyState>
          </div>

          <div class="card block">
            <h2 class="block__title">2 · 上传文档</h2>
            <div
              class="drop"
              :class="{ 'is-drag': dragging, 'is-filled': file }"
              @click="fileInput?.click()"
              @dragover.prevent="dragging = true"
              @dragleave.prevent="dragging = false"
              @drop.prevent="onDrop"
            >
              <input ref="fileInput" type="file" :accept="ACCEPT" hidden @change="pickFile" />
              <template v-if="file">
                <span class="drop__glyph">✓</span>
                <p class="drop__name truncate">{{ file.name }}</p>
                <p class="drop__hint">{{ humanSize(file.size) }} · 点击可更换</p>
              </template>
              <template v-else>
                <span class="drop__glyph">⇪</span>
                <p class="drop__name">拖拽文件到此处，或点击选择</p>
                <p class="drop__hint">支持 PDF、PPTX、DOCX、Markdown、TXT、图片</p>
              </template>
            </div>

            <div class="batch">
              <input ref="batchInput" type="file" multiple :accept="ACCEPT" hidden @change="pickMultiple" />
              <input
                ref="folderInput"
                type="file"
                webkitdirectory
                directory
                multiple
                hidden
                @change="pickFolder"
              />
              <AppButton variant="subtle" size="sm" :disabled="batchUploading" @click="batchInput?.click()">
                多选文件
              </AppButton>
              <AppButton variant="subtle" size="sm" :disabled="batchUploading" @click="folderInput?.click()">
                上传整个文件夹
              </AppButton>
              <span class="batch__hint">整目录批量解析，后台排队执行，可离开页面</span>
            </div>

            <div class="params">
              <label class="param">
                <span>
                  切块大小
                  <em class="tnum">{{ params.chunk_size }} tokens</em>
                </span>
                <input v-model.number="params.chunk_size" type="range" min="80" max="1200" step="20" />
                <small>分块越小检索越精准，越大上下文越完整</small>
              </label>
              <label class="param">
                <span>
                  重叠大小
                  <em class="tnum">{{ params.chunk_overlap }} tokens</em>
                </span>
                <input
                  v-model.number="params.chunk_overlap"
                  type="range"
                  min="0"
                  max="600"
                  step="10"
                />
                <small :class="{ 'is-error': overlapInvalid }">
                  {{ overlapInvalid ? '重叠必须小于切块大小' : '相邻分块的重叠长度，避免语义被切断' }}
                </small>
              </label>
              <div class="param">
                <span>检索模式</span>
                <div class="segmented">
                  <button
                    :class="{ 'is-on': params.retrieval_mode === 'dense' }"
                    @click="params.retrieval_mode = 'dense'"
                  >
                    稠密向量
                  </button>
                  <button
                    :class="{ 'is-on': params.retrieval_mode === 'hybrid' }"
                    @click="params.retrieval_mode = 'hybrid'"
                  >
                    混合检索
                  </button>
                </div>
                <small>
                  {{
                    params.retrieval_mode === 'hybrid'
                      ? '稠密 + 稀疏 + BM25 三路召回，召回率更高'
                      : '仅稠密向量召回，速度快、资源占用低'
                  }}
                </small>
              </div>
            </div>

            <AppButton
              size="lg"
              block
              :loading="uploading"
              :disabled="!canUpload || overlapInvalid"
              @click="upload"
            >
              {{ uploading ? '解析入库中…' : '开始解析入库' }}
            </AppButton>
          </div>
        </section>

        <section class="col">
          <div v-if="result" class="card block result">
            <h2 class="block__title">入库结果</h2>
            <div class="result__grid">
              <div class="stat">
                <span class="stat__num tnum">{{ result.written }}</span>
                <span class="stat__label">新写入分块</span>
              </div>
              <div class="stat">
                <span class="stat__num tnum">{{ result.deleted }}</span>
                <span class="stat__label">清理旧分块</span>
              </div>
              <div class="stat">
                <span class="stat__num tnum">{{ result.document.child_count }}</span>
                <span class="stat__label">当前分块数</span>
              </div>
              <div class="stat">
                <span class="stat__num tnum">{{ result.document.page_count }}</span>
                <span class="stat__label">页数</span>
              </div>
            </div>
            <p class="result__file truncate">{{ result.document.filename }}</p>
            <ul v-if="result.warnings.length" class="warns">
              <li v-for="(item, index) in result.warnings" :key="index">{{ item }}</li>
            </ul>
            <AppButton
              size="sm"
              variant="subtle"
              @click="
                router.push({
                  name: 'doc-preview',
                  params: { kbId: result.document.kb_id, docId: result.document.doc_id }
                })
              "
            >
              查看分块
            </AppButton>
          </div>

          <div v-if="batchUploading || batchResults.length" class="card block">
            <div class="block__head">
              <h2 class="block__title">批量入库</h2>
              <span class="muted tnum">{{ batchProgress.done }}/{{ batchProgress.total }}</span>
            </div>
            <div v-if="batchUploading" class="progress">
              <div class="progress__bar" :style="{ width: batchPct + '%' }"></div>
            </div>
            <p v-if="batchUploading" class="batch__current truncate">
              {{ batchProgress.current ? `正在解析：${batchProgress.current}` : '已提交，等待后台开始…' }}
            </p>
            <ul class="batch-list">
              <li v-for="(item, index) in batchResults" :key="index" class="batch-item">
                <span class="batch-item__name truncate">{{ item.filename }}</span>
                <span v-if="item.ok" class="badge badge--ok">{{ item.child_count }} 块</span>
                <span v-else class="batch-item__err truncate">{{ item.error }}</span>
              </li>
            </ul>
          </div>

          <div class="card block">
            <div class="block__head">
              <h2 class="block__title">
                3 · {{ currentKb ? currentKb.name : '知识库' }}的文档
              </h2>
              <span class="muted tnum">{{ documents.length }} 个</span>
            </div>

            <div v-if="!documents.length" class="muted small">还没有文档，上传后会在这里列出。</div>
            <TransitionGroup v-else name="list" tag="div" class="docs">
              <div v-for="doc in documents" :key="doc.doc_id" class="doc">
                <span class="doc__type">{{ doc.doc_type || '—' }}</span>
                <div class="doc__main">
                  <span class="doc__name truncate">{{ doc.filename }}</span>
                  <span class="doc__meta tnum">
                    {{ doc.child_count }} 块 · {{ humanSize(doc.file_size) }} ·
                    {{ doc.retrieval_mode === 'dense' ? '稠密' : '混合' }}
                  </span>
                </div>
                <span class="badge" :class="doc.status === 'parsed' ? 'badge--ok' : 'badge--warn'">
                  {{ doc.status === 'parsed' ? '已入库' : doc.status }}
                </span>
                <AppButton
                  size="sm"
                  variant="ghost"
                  @click="
                    router.push({
                      name: 'doc-preview',
                      params: { kbId: doc.kb_id, docId: doc.doc_id }
                    })
                  "
                >
                  预览
                </AppButton>
              </div>
            </TransitionGroup>
          </div>
        </section>
      </div>
    </div>

    <AppModal :open="showCreate" title="新建知识库" @close="showCreate = false">
      <AppField v-model="newKb.name" label="知识库名称" placeholder="例如：产品手册" :maxlength="32" />
      <AppField
        v-model="newKb.description"
        label="描述（可选）"
        placeholder="这个知识库放什么内容"
        :maxlength="200"
      />
      <template #footer>
        <AppButton variant="ghost" @click="showCreate = false">取消</AppButton>
        <AppButton :loading="creating" @click="createKb">创建</AppButton>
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
  max-width: 1180px;
  margin: 0 auto 20px;
}
.page__head h1 {
  font-size: 22px;
  font-weight: 600;
  letter-spacing: var(--track-mid);
}
.page__head p {
  margin-top: 4px;
  font-size: 13px;
  color: var(--ink-3);
}

.grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  gap: 18px;
  max-width: 1180px;
  margin: 0 auto;
  align-items: start;
}
.col {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.block {
  padding: 20px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.block__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.block__title {
  font-size: 13px;
  font-weight: 600;
  color: var(--ink-2);
  letter-spacing: 0.02em;
}
.small {
  font-size: 12.5px;
}

.kb-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.kb-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 11px 13px;
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--bg-elevated);
  cursor: pointer;
  text-align: left;
  transition: all var(--dur-2) var(--ease);
}
.kb-item:hover {
  border-color: var(--line-strong);
}
.kb-item.is-on {
  border-color: var(--brand);
  background: var(--brand-soft);
}
.kb-item__name {
  font-size: 13.5px;
  font-weight: 550;
}
.kb-item__meta {
  font-size: 11.5px;
  color: var(--ink-3);
  flex: none;
}

.drop {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
  padding: 30px 20px;
  border: 1px dashed var(--line-strong);
  border-radius: 0;
  background: rgba(233, 226, 211, 0.42);
  cursor: pointer;
  text-align: center;
  transition: border-color var(--dur-2) var(--ease), background var(--dur-2) var(--ease);
}
.drop:hover,
.drop.is-drag {
  border-color: var(--brand);
  background: var(--brand-soft);
}
.drop.is-filled {
  border-style: solid;
  border-color: rgba(63, 107, 69, 0.42);
  background: var(--ok-soft);
}
.drop__glyph {
  display: grid;
  place-items: center;
  width: 40px;
  height: 40px;
  border: 1px solid var(--line-strong);
  border-radius: 0;
  background: var(--bg-elevated);
  color: var(--brand);
  font-size: 18px;
}
.drop.is-filled .drop__glyph {
  color: var(--ok);
}
.drop__name {
  font-size: 13.5px;
  font-weight: 550;
  max-width: 100%;
}
.drop__hint {
  font-size: 12px;
  color: var(--ink-3);
}

.params {
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.param {
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 12.5px;
  color: var(--ink-2);
}
.param > span {
  display: flex;
  justify-content: space-between;
  font-weight: 550;
}
.param em {
  font-style: normal;
  color: var(--brand);
}
.param small {
  font-size: 11.5px;
  color: var(--ink-3);
}
.param small.is-error {
  color: var(--danger);
}
.param input[type='range'] {
  accent-color: var(--brand);
}

.segmented {
  display: flex;
  gap: 4px;
  padding: 3px;
  border-radius: var(--r-md);
  background: var(--bg-sunken);
}
.segmented button {
  flex: 1;
  height: 30px;
  border: none;
  border-radius: var(--r-sm);
  background: transparent;
  color: var(--ink-2);
  font-size: 12.5px;
  cursor: pointer;
  transition: all var(--dur-2) var(--ease);
}
.segmented button.is-on {
  background: var(--bg-elevated);
  color: var(--brand-ink);
  font-weight: 600;
  box-shadow: var(--shadow-1);
}

.result__grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
}
.stat {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 12px;
  border-radius: var(--r-md);
  background: var(--bg-sunken);
}
.stat__num {
  font-size: 20px;
  font-weight: 650;
  color: var(--brand-ink);
}
.stat__label {
  font-size: 11.5px;
  color: var(--ink-3);
}
.result__file {
  font-size: 12.5px;
  color: var(--ink-2);
}
.warns {
  margin: 0;
  padding-left: 18px;
  font-size: 12px;
  color: var(--warn);
}

.batch {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.batch__hint {
  font-size: 11.5px;
  color: var(--ink-3);
}

.batch__current {
  margin-top: 8px;
  font-size: 12px;
  color: var(--ink-3);
}

.progress {
  height: 6px;
  border-radius: 0;
  background: var(--bg-sunken);
  overflow: hidden;
}
.progress__bar {
  height: 100%;
  background: var(--brand);
  transition: width var(--dur-2) var(--ease);
}

.batch-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 5px;
  max-height: 260px;
  overflow-y: auto;
}
.batch-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 7px 9px;
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: var(--bg-elevated);
}
.batch-item__name {
  font-size: 12.5px;
  min-width: 0;
}
.batch-item__err {
  font-size: 11.5px;
  color: var(--danger);
  max-width: 55%;
}

.docs {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.doc {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 9px 10px;
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--bg-elevated);
}
.doc__type {
  display: grid;
  place-items: center;
  width: 34px;
  height: 26px;
  flex: none;
  border-radius: 0;
  background: var(--brand-soft);
  color: var(--brand-ink);
  font-size: 10px;
  font-weight: 700;
  text-transform: uppercase;
}
.doc__main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  line-height: 1.4;
}
.doc__name {
  font-size: 13px;
  font-weight: 500;
}
.doc__meta {
  font-size: 11px;
  color: var(--ink-3);
}

@media (max-width: 1040px) {
  .grid {
    grid-template-columns: 1fr;
  }
  .result__grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
