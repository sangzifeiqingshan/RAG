<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, seg } from '@/api/client'
import AppShell from '@/layouts/AppShell.vue'
import AppButton from '@/components/AppButton.vue'
import AppField from '@/components/AppField.vue'
import AppModal from '@/components/AppModal.vue'
import EmptyState from '@/components/EmptyState.vue'
import { useToastStore } from '@/stores/toast'

const toast = useToastStore()
const route = useRoute()
const router = useRouter()

const kbs = ref([])
const activeId = ref('')
const documents = ref([])
const loadingDocs = ref(false)
const showCreate = ref(false)
const creating = ref(false)
const confirmTarget = ref(null)
const newKb = reactive({ name: '', description: '' })

// 问答对（FAQ）
const tab = ref('docs') // 'docs' | 'faqs'
const faqs = ref([])
const loadingFaqs = ref(false)
const showFaq = ref(false)
const savingFaq = ref(false)
const faqTarget = ref(null) // 编辑时为现有 FAQ，删除时同理
const faqForm = reactive({ question: '', answer: '' })

const activeKb = computed(() => kbs.value.find((item) => item.kb_id === activeId.value))
const totalChunks = computed(() =>
  documents.value.reduce((sum, doc) => sum + doc.child_count, 0)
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

async function loadKbs() {
  try {
    kbs.value = await api.get('/kb')
    const wanted = String(route.params.kbId || '')
    if (wanted && kbs.value.some((item) => item.kb_id === wanted)) activeId.value = wanted
    else if (kbs.value.length) activeId.value = kbs.value[0].kb_id
    await loadDocuments()
  } catch (error) {
    toast.err(error.message)
  }
}

async function loadDocuments() {
  if (!activeId.value) {
    documents.value = []
    return
  }
  loadingDocs.value = true
  try {
    documents.value = await api.get(`/kb/${activeId.value}/documents`)
  } catch (error) {
    toast.err(error.message)
  } finally {
    loadingDocs.value = false
  }
}

async function selectKb(kb) {
  activeId.value = kb.kb_id
  router.replace({ name: 'kb-detail', params: { kbId: kb.kb_id } })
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
    showCreate.value = false
    newKb.name = ''
    newKb.description = ''
    await selectKb(created)
    toast.ok('知识库已创建')
  } catch (error) {
    toast.err(error.message)
  } finally {
    creating.value = false
  }
}

async function removeKb() {
  const target = confirmTarget.value
  if (!target) return
  try {
    await api.del(`/kb/${seg(target.kb_id)}`)
    kbs.value = kbs.value.filter((item) => item.kb_id !== target.kb_id)
    confirmTarget.value = null
    if (activeId.value === target.kb_id) {
      activeId.value = kbs.value[0]?.kb_id || ''
      await loadDocuments()
    }
    toast.ok('知识库已删除')
  } catch (error) {
    toast.err(error.message)
  }
}

async function removeDoc(doc) {
  try {
    await api.del(`/documents/${seg(doc.doc_id)}`)
    documents.value = documents.value.filter((item) => item.doc_id !== doc.doc_id)
    const kb = kbs.value.find((item) => item.kb_id === activeId.value)
    if (kb) {
      kb.doc_count = Math.max(0, kb.doc_count - 1)
      kb.chunk_count = Math.max(0, kb.chunk_count - doc.child_count)
    }
    toast.ok('文档已删除')
  } catch (error) {
    toast.err(error.message)
  }
}

function openDoc(doc) {
  router.push({
    name: 'doc-preview',
    params: { kbId: doc.kb_id, docId: doc.doc_id }
  })
}

async function loadFaqs() {
  if (!activeId.value) {
    faqs.value = []
    return
  }
  loadingFaqs.value = true
  try {
    faqs.value = await api.get(`/kb/${seg(activeId.value)}/faqs`)
  } catch (error) {
    toast.err(error.message)
  } finally {
    loadingFaqs.value = false
  }
}

function switchTab(next) {
  tab.value = next
  if (next === 'faqs') loadFaqs()
  else loadDocuments()
}

function openFaqCreate() {
  faqTarget.value = null
  faqForm.question = ''
  faqForm.answer = ''
  showFaq.value = true
}

function openFaqEdit(faq) {
  faqTarget.value = faq
  faqForm.question = faq.question
  faqForm.answer = faq.answer
  showFaq.value = true
}

async function saveFaq() {
  if (!faqForm.question.trim() || !faqForm.answer.trim()) {
    toast.err('问题和答案都不能为空')
    return
  }
  savingFaq.value = true
  try {
    if (faqTarget.value) {
      await api.patch(`/faqs/${faqTarget.value.id}`, {
        question: faqForm.question.trim(),
        answer: faqForm.answer.trim()
      })
      toast.ok('问答对已更新')
    } else {
      await api.post(`/kb/${seg(activeId.value)}/faqs`, {
        question: faqForm.question.trim(),
        answer: faqForm.answer.trim()
      })
      toast.ok('问答对已添加')
    }
    showFaq.value = false
    await loadFaqs()
  } catch (error) {
    toast.err(error.message)
  } finally {
    savingFaq.value = false
  }
}

async function toggleFaq(faq) {
  try {
    await api.patch(`/faqs/${faq.id}`, { enabled: !faq.enabled })
    faq.enabled = !faq.enabled
    toast.ok(faq.enabled ? '问答对已启用' : '问答对已停用')
  } catch (error) {
    toast.err(error.message)
  }
}

async function removeFaq() {
  const target = faqTarget.value
  if (!target) return
  try {
    await api.del(`/faqs/${target.id}`)
    faqs.value = faqs.value.filter((item) => item.id !== target.id)
    faqTarget.value = null
    toast.ok('问答对已删除')
  } catch (error) {
    toast.err(error.message)
  }
}

watch(() => route.params.kbId, (value) => {
  if (value && value !== activeId.value) {
    activeId.value = String(value)
    loadDocuments()
  }
})

onMounted(loadKbs)
</script>

<template>
  <AppShell>
    <div class="page">
      <header class="page__head">
        <div>
          <h1>知识库管理</h1>
          <p>一个知识库可包含多个文档，点击文档可预览并管理其分块</p>
        </div>
        <div class="row gap-2">
          <AppButton variant="subtle" size="sm" @click="showCreate = true">＋ 新建知识库</AppButton>
          <AppButton
            size="sm"
            :disabled="!activeId"
            @click="router.push({ name: 'parse', query: { kb: activeId } })"
          >
            上传文档
          </AppButton>
        </div>
      </header>

      <div class="grid">
        <aside class="card side">
          <div class="side__head">
            <span>全部知识库</span>
            <span class="muted tnum">{{ kbs.length }}</span>
          </div>
          <div v-if="!kbs.length" class="muted small" style="padding: 8px 4px">
            还没有知识库。
          </div>
          <div v-else class="side__list">
            <button
              v-for="kb in kbs"
              :key="kb.kb_id"
              class="kb"
              :class="{ 'is-on': kb.kb_id === activeId }"
              @click="selectKb(kb)"
            >
              <div class="kb__main">
                <span class="kb__name truncate">{{ kb.name }}</span>
                <span class="kb__meta tnum">{{ kb.doc_count }} 文档 · {{ kb.chunk_count }} 块</span>
              </div>
              <span class="kb__del" title="删除知识库" @click.stop="confirmTarget = kb">✕</span>
            </button>
          </div>
        </aside>

        <section class="card main">
          <template v-if="activeKb">
            <div class="main__head">
              <div>
                <h2>{{ activeKb.name }}</h2>
                <p class="muted">
                  {{ activeKb.description || '未填写描述' }}
                </p>
              </div>
              <div class="metrics">
                <div class="metric">
                  <span class="metric__num tnum">{{ documents.length }}</span>
                  <span class="metric__label">文档</span>
                </div>
                <div class="metric">
                  <span class="metric__num tnum">{{ totalChunks }}</span>
                  <span class="metric__label">分块</span>
                </div>
                <div class="metric">
                  <span class="metric__num tnum">{{ faqs.length }}</span>
                  <span class="metric__label">问答对</span>
                </div>
              </div>
            </div>

            <div class="tabs">
              <button class="tab" :class="{ 'is-on': tab === 'docs' }" @click="switchTab('docs')">
                文档
              </button>
              <button class="tab" :class="{ 'is-on': tab === 'faqs' }" @click="switchTab('faqs')">
                问答对
                <span class="tab__hint">秒回通道</span>
              </button>
            </div>

            <!-- 文档列表 -->
            <template v-if="tab === 'docs'">
            <div v-if="loadingDocs" class="stack gap-2">
              <div v-for="i in 3" :key="i" class="skeleton" style="height: 56px" />
            </div>

            <EmptyState
              v-else-if="!documents.length"
              title="这个知识库还没有文档"
              description="上传 PDF、PPT、Markdown 或图片，解析后会在这里列出"
              icon="⇪"
            >
              <AppButton
                size="sm"
                @click="router.push({ name: 'parse', query: { kb: activeId } })"
              >
                去上传
              </AppButton>
            </EmptyState>

            <TransitionGroup v-else name="list" tag="div" class="docs">
              <div v-for="doc in documents" :key="doc.doc_id" class="doc">
                <span class="doc__type">{{ doc.doc_type || '—' }}</span>
                <div class="doc__main" @click="openDoc(doc)">
                  <span class="doc__name truncate">{{ doc.filename }}</span>
                  <span class="doc__meta tnum">
                    {{ doc.child_count }} 块 · {{ humanSize(doc.file_size) }} ·
                    切块 {{ doc.chunk_size }}/{{ doc.chunk_overlap }} ·
                    {{ doc.retrieval_mode === 'dense' ? '稠密' : '混合' }}
                  </span>
                </div>
                <span class="badge" :class="doc.status === 'parsed' ? 'badge--ok' : 'badge--warn'">
                  {{ doc.status === 'parsed' ? '已入库' : doc.status }}
                </span>
                <div class="doc__ops">
                  <AppButton size="sm" variant="ghost" @click="openDoc(doc)">预览</AppButton>
                  <AppButton size="sm" variant="ghost" @click="removeDoc(doc)">删除</AppButton>
                </div>
              </div>
            </TransitionGroup>
            </template>

            <!-- 问答对列表 -->
            <template v-else>
              <div class="faq-toolbar">
                <p class="muted small">
                  命中问答对后直接返回标准答案，不调用大模型，响应从秒级降到毫秒级
                </p>
                <AppButton size="sm" @click="openFaqCreate">＋ 添加问答对</AppButton>
              </div>

              <div v-if="loadingFaqs" class="stack gap-2">
                <div v-for="i in 3" :key="i" class="skeleton" style="height: 52px" />
              </div>

              <EmptyState
                v-else-if="!faqs.length"
                title="还没有问答对"
                description="把高频问题整理成标准问答，命中即秒回"
                icon="💬"
              >
                <AppButton size="sm" @click="openFaqCreate">添加第一条问答对</AppButton>
              </EmptyState>

              <TransitionGroup v-else name="list" tag="div" class="docs">
                <div v-for="faq in faqs" :key="faq.id" class="faq" :class="{ 'is-off': !faq.enabled }">
                  <div class="faq__main" @click="openFaqEdit(faq)">
                    <span class="faq__q truncate">{{ faq.question }}</span>
                    <span class="faq__a truncate">{{ faq.answer }}</span>
                  </div>
                  <span class="badge" :class="faq.enabled ? 'badge--ok' : 'badge--warn'">
                    {{ faq.enabled ? '启用' : '停用' }}
                  </span>
                  <div class="doc__ops">
                    <AppButton size="sm" variant="ghost" @click="toggleFaq(faq)">
                      {{ faq.enabled ? '停用' : '启用' }}
                    </AppButton>
                    <AppButton size="sm" variant="ghost" @click="faqTarget = faq">删除</AppButton>
                  </div>
                </div>
              </TransitionGroup>
            </template>
          </template>

          <EmptyState
            v-else
            title="选择或创建一个知识库"
            description="知识库是文档的集合，对话时可以选择一个或多个知识库作为检索范围"
            icon="▤"
          >
            <AppButton size="sm" @click="showCreate = true">创建知识库</AppButton>
          </EmptyState>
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

    <AppModal
      :open="Boolean(confirmTarget)"
      title="删除知识库"
      @close="confirmTarget = null"
    >
      <p class="confirm">
        确定删除「{{ confirmTarget?.name }}」吗？其中的
        <strong>{{ confirmTarget?.doc_count }}</strong> 个文档与
        <strong>{{ confirmTarget?.chunk_count }}</strong> 个分块会一并从向量库移除，且无法恢复。
      </p>
      <template #footer>
        <AppButton variant="ghost" @click="confirmTarget = null">取消</AppButton>
        <AppButton variant="danger" @click="removeKb">确认删除</AppButton>
      </template>
    </AppModal>

    <AppModal
      :open="showFaq"
      :title="faqTarget ? '编辑问答对' : '添加问答对'"
      width="560px"
      @close="showFaq = false"
    >
      <AppField
        v-model="faqForm.question"
        label="问题"
        placeholder="用户会问的原话，例如：数据库连接超时怎么排查"
        :maxlength="512"
      />
      <label class="field">
        <span class="field__label">答案</span>
        <textarea
          v-model="faqForm.answer"
          class="faq-textarea"
          rows="5"
          maxlength="8000"
          placeholder="命中后直接返回的标准答案"
        />
      </label>
      <p class="muted small">命中此问答对后，将直接返回这里填写的答案，不调用大模型。</p>
      <template #footer>
        <AppButton variant="ghost" @click="showFaq = false">取消</AppButton>
        <AppButton :loading="savingFaq" @click="saveFaq">
          {{ faqTarget ? '保存' : '添加' }}
        </AppButton>
      </template>
    </AppModal>

    <AppModal
      :open="Boolean(faqTarget && !showFaq)"
      title="删除问答对"
      @close="faqTarget = null"
    >
      <p class="confirm">
        确定删除问答对「<strong>{{ faqTarget?.question }}</strong>」吗？删除后对应问题将走常规检索回答。
      </p>
      <template #footer>
        <AppButton variant="ghost" @click="faqTarget = null">取消</AppButton>
        <AppButton variant="danger" @click="removeFaq">确认删除</AppButton>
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
  grid-template-columns: 268px minmax(0, 1fr);
  gap: 18px;
  max-width: 1180px;
  margin: 0 auto;
  align-items: start;
}

.side {
  padding: 14px;
  position: sticky;
  top: 26px;
}
.side__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 4px 10px;
  font-size: 12px;
  font-weight: 600;
  letter-spacing: 0.04em;
  color: var(--ink-3);
}
.side__list {
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.kb {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 10px 10px 10px 11px;
  border: none;
  border-left: 2px solid transparent;
  border-radius: 0;
  background: transparent;
  cursor: pointer;
  text-align: left;
  transition: background var(--dur-2) var(--ease), border-color var(--dur-2) var(--ease);
}
.kb:hover {
  background: rgba(251, 248, 241, 0.72);
}
.kb.is-on {
  background: var(--bg-elevated);
  border-left-color: var(--brand);
}
.kb__main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  line-height: 1.4;
}
.kb__name {
  font-size: 13px;
  font-weight: 500;
}
.kb.is-on .kb__name {
  color: var(--brand-ink);
  font-weight: 600;
}
.kb__meta {
  font-size: 11px;
  color: var(--ink-3);
}
.kb__del {
  display: none;
  width: 20px;
  height: 20px;
  place-items: center;
  border-radius: 0;
  color: var(--ink-3);
  font-size: 10px;
}
.kb:hover .kb__del {
  display: grid;
}
.kb__del:hover {
  background: var(--bg-elevated);
  color: var(--danger);
}

.main {
  padding: 20px;
  min-height: 320px;
}
.main__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 18px;
  padding-bottom: 16px;
  margin-bottom: 14px;
  border-bottom: 1px solid var(--line);
}
.main__head h2 {
  font-size: 17px;
  font-weight: 650;
}
.main__head p {
  margin-top: 3px;
  font-size: 12.5px;
}
.metrics {
  display: flex;
  gap: 18px;
}
.metric {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  line-height: 1.3;
}
.metric__num {
  font-size: 19px;
  font-weight: 650;
  color: var(--brand-ink);
}
.metric__label {
  font-size: 11px;
  color: var(--ink-3);
}

.docs {
  display: flex;
  flex-direction: column;
  gap: 0;
  border-top: 1px solid var(--line);
}
.tabs {
  display: flex;
  gap: 26px;
  padding-bottom: 0;
  margin-bottom: 4px;
  border-bottom: 1px solid var(--line);
}
.tab {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 0 0 11px;
  margin-bottom: -1px;
  border: none;
  border-bottom: 2px solid transparent;
  border-radius: 0;
  background: transparent;
  color: var(--ink-3);
  font-size: 13px;
  font-weight: 500;
  letter-spacing: var(--track-mid);
  cursor: pointer;
  transition: color var(--dur-2) var(--ease), border-color var(--dur-2) var(--ease);
}
.tab:hover {
  color: var(--ink-2);
}
.tab.is-on {
  color: var(--ink-1);
  font-weight: 600;
  border-bottom-color: var(--brand);
}
.tab__hint {
  font-size: 10px;
  font-weight: 500;
  letter-spacing: var(--track-mid);
  padding: 1px 5px;
  border: 1px solid rgba(var(--brand-rgb), 0.26);
  border-radius: 0;
  background: transparent;
  color: var(--brand-ink);
}
.faq-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 12px;
}
.faq {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 12px 8px;
  border: 0;
  border-bottom: 1px solid var(--line);
  border-radius: 0;
  background: transparent;
  transition: background var(--dur-2) var(--ease), opacity var(--dur-2) var(--ease);
}
.faq:hover {
  background: rgba(251, 248, 241, 0.72);
}
.faq.is-off {
  opacity: 0.55;
}
.faq__main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  line-height: 1.45;
  cursor: pointer;
}
.faq__q {
  font-size: 13.5px;
  font-weight: 550;
}
.faq__a {
  font-size: 12px;
  color: var(--ink-3);
}
.faq-textarea {
  width: 100%;
  min-height: 110px;
  padding: 11px 13px;
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--bg-elevated);
  font-size: 14px;
  font-family: inherit;
  line-height: 1.6;
  color: var(--ink-1);
  resize: vertical;
  outline: none;
  transition: border-color var(--dur-2) var(--ease), box-shadow var(--dur-2) var(--ease);
}
.faq-textarea:focus {
  border-color: var(--brand);
  box-shadow: 0 0 0 4px rgba(var(--brand-rgb), 0.13);
}
.faq-textarea::placeholder {
  color: var(--ink-3);
}
.field {
  display: flex;
  flex-direction: column;
  gap: 7px;
}
.field__label {
  font-size: 13px;
  font-weight: 550;
  color: var(--ink-2);
}
.doc {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 12px 8px;
  border: 0;
  border-bottom: 1px solid var(--line);
  border-radius: 0;
  background: transparent;
  transition: background var(--dur-2) var(--ease);
}
.doc:hover {
  background: rgba(251, 248, 241, 0.72);
}
.doc__type {
  display: grid;
  place-items: center;
  width: 38px;
  height: 28px;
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
  line-height: 1.45;
  cursor: pointer;
}
.doc__name {
  font-size: 13.5px;
  font-weight: 500;
}
.doc__meta {
  font-size: 11.5px;
  color: var(--ink-3);
}
.doc__ops {
  display: flex;
  gap: 2px;
}

.small {
  font-size: 12.5px;
}
.confirm {
  font-size: 13.5px;
  line-height: 1.8;
  color: var(--ink-2);
}
.confirm strong {
  color: var(--danger);
}

@media (max-width: 980px) {
  .grid {
    grid-template-columns: 1fr;
  }
  .side {
    position: static;
  }
}
</style>
