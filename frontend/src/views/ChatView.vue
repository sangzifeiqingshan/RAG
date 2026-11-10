<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { useRoute } from 'vue-router'
import { api, seg, streamChat } from '@/api/client'
import AppShell from '@/layouts/AppShell.vue'
import AppButton from '@/components/AppButton.vue'
import AppModal from '@/components/AppModal.vue'
import AppField from '@/components/AppField.vue'
import EmptyState from '@/components/EmptyState.vue'
import MessageBubble from '@/components/MessageBubble.vue'
import { useToastStore } from '@/stores/toast'

const toast = useToastStore()
const route = useRoute()

const MODELS = [
  { value: 'qwen-max', label: 'qwen-max', hint: '效果最好' },
  { value: 'qwen-plus', label: 'qwen-plus', hint: '均衡' },
  { value: 'qwen-turbo', label: 'qwen-turbo', hint: '最快' }
]

const kbs = ref([])
const selectedKbIds = ref([])
const sessions = ref([])
const currentId = ref('')
const messages = ref([])
const query = ref('')
const sending = ref(false)
const loadingSessions = ref(true)
const showParams = ref(false)
const renaming = ref(null)
const renameText = ref('')
const activeCitation = ref(null)
const scrollEl = ref(null)
const inputEl = ref(null)

// 推荐问题：冷启动随机、聊过之后按上下文推荐，由后端决定来源
const suggestions = ref([])
const suggestLoading = ref(false)
let suggestSeq = 0

const params = reactive({
  model: 'qwen-max',
  temperature: 0.2,
  top_p: 0.8,
  max_tokens: 2048,
  history_turns: 5
})

// 知识库未命中时的兜底策略：refuse=严格拒答；general=让大模型自由回答
const fallback = ref('refuse')

let abortStream = null

const currentSession = computed(() =>
  sessions.value.find((item) => item.session_id === currentId.value)
)
const canSend = computed(
  () => !sending.value && query.value.trim() && selectedKbIds.value.length > 0
)
const isEmpty = computed(() => messages.value.length === 0)

function citationMap(message) {
  const map = {}
  for (const item of message.citations || []) map[item.index] = item
  return map
}

async function scrollToBottom() {
  await nextTick()
  if (scrollEl.value) scrollEl.value.scrollTop = scrollEl.value.scrollHeight
}

async function loadKbs() {
  try {
    kbs.value = await api.get('/kb')
    const wanted = route.query.kb
    if (typeof wanted === 'string' && kbs.value.some((item) => item.kb_id === wanted)) {
      selectedKbIds.value = [wanted]
    } else if (kbs.value.length === 1) {
      selectedKbIds.value = [kbs.value[0].kb_id]
    }
  } catch (error) {
    toast.err(error.message)
  }
}

async function loadSuggestions() {
  const seq = ++suggestSeq
  suggestLoading.value = true
  try {
    const qs = new URLSearchParams({ limit: '4' })
    if (currentId.value) qs.set('session_id', currentId.value)
    const data = await api.get(`/chat/suggestions?${qs.toString()}`)
    if (seq !== suggestSeq) return
    suggestions.value = data.items || []
  } catch {
    // 推荐问题不是关键路径，失败就保持上一次的内容
  } finally {
    if (seq === suggestSeq) suggestLoading.value = false
  }
}

function useSuggestion(text) {
  if (sending.value) return
  if (!selectedKbIds.value.length) {
    toast.err('请先在顶部选择知识库')
    return
  }
  query.value = text
  send()
}

async function loadSessions() {
  loadingSessions.value = true
  try {
    sessions.value = await api.get('/sessions')
    // 支持从「我的点赞」带 ?session=xxx 直接跳转到指定会话
    const wanted = typeof route.query.session === 'string' ? route.query.session : ''
    const target = wanted ? sessions.value.find((item) => item.session_id === wanted) : null
    if (target) {
      await openSession(target)
    } else if (sessions.value.length && !currentId.value) {
      await openSession(sessions.value[0])
    }
  } catch (error) {
    toast.err(error.message)
  } finally {
    loadingSessions.value = false
  }
}

function applySession(session) {
  params.model = session.model
  params.temperature = session.temperature
  params.top_p = session.top_p
  params.max_tokens = session.max_tokens
  params.history_turns = session.history_turns
  if (session.kb_ids?.length) {
    selectedKbIds.value = session.kb_ids.filter((id) =>
      kbs.value.some((kb) => kb.kb_id === id)
    )
  }
}

async function openSession(session) {
  currentId.value = session.session_id
  applySession(session)
  try {
    const rows = await api.get(`/sessions/${seg(session.session_id)}/messages`)
    messages.value = rows.map((row) => ({
      id: row.id,
      role: row.role,
      content: row.content,
      citations: row.citations,
      coverage: row.coverage,
      unsourced: row.unsourced,
      elapsedMs: row.elapsed_ms,
      feedback: row.feedback,
      streaming: false
    }))
    await scrollToBottom()
    loadSuggestions()
  } catch (error) {
    toast.err(error.message)
  }
}

async function createSession(title = '新对话') {
  const session = await api.post('/sessions', {
    title,
    kb_ids: selectedKbIds.value,
    ...params
  })
  sessions.value.unshift(session)
  currentId.value = session.session_id
  messages.value = []
  return session
}

async function newSession() {
  try {
    await createSession()
    await scrollToBottom()
    loadSuggestions()
    inputEl.value?.focus()
  } catch (error) {
    toast.err(error.message)
  }
}

function startRename(session) {
  renaming.value = session
  renameText.value = session.title
}

async function confirmRename() {
  if (!renaming.value) return
  const title = renameText.value.trim()
  if (!title) return
  try {
    const updated = await api.patch(`/sessions/${seg(renaming.value.session_id)}`, { title })
    const index = sessions.value.findIndex((item) => item.session_id === updated.session_id)
    if (index >= 0) sessions.value[index] = updated
    renaming.value = null
  } catch (error) {
    toast.err(error.message)
  }
}

async function removeSession(session) {
  try {
    await api.del(`/sessions/${seg(session.session_id)}`)
    sessions.value = sessions.value.filter((item) => item.session_id !== session.session_id)
    if (currentId.value === session.session_id) {
      currentId.value = ''
      messages.value = []
      if (sessions.value.length) await openSession(sessions.value[0])
    }
    toast.ok('会话已删除')
  } catch (error) {
    toast.err(error.message)
  }
}

async function persistParams() {
  if (!currentId.value) return
  try {
    const updated = await api.patch(`/sessions/${seg(currentId.value)}`, {
      ...params,
      kb_ids: selectedKbIds.value
    })
    const index = sessions.value.findIndex((item) => item.session_id === updated.session_id)
    if (index >= 0) sessions.value[index] = updated
  } catch {
    // 参数持久化失败不影响本轮提问
  }
}

function toggleKb(kbId) {
  const index = selectedKbIds.value.indexOf(kbId)
  if (index >= 0) selectedKbIds.value.splice(index, 1)
  else selectedKbIds.value.push(kbId)
  if (currentId.value) persistParams()
}

async function send() {
  if (!canSend.value) return
  const text = query.value.trim()

  if (!currentId.value) {
    try {
      await createSession(text.slice(0, 20))
    } catch (error) {
      toast.err(error.message)
      return
    }
  }

  const history = messages.value
    .filter((item) => !item.streaming)
    .map((item) => ({ role: item.role, content: item.content }))

  messages.value.push({ role: 'user', content: text, streaming: false, citations: [] })
  const placeholder = reactive({
    id: null,
    role: 'assistant',
    content: '',
    citations: [],
    coverage: 0,
    unsourced: false,
    elapsedMs: 0,
    feedback: 0,
    streaming: true,
    // 首字之前的阶段提示，让 1.5–2.5s 的等待有解释
    phase: '正在检索知识库…'
  })
  messages.value.push(placeholder)
  query.value = ''
  sending.value = true
  await scrollToBottom()

  const target = messages.value[messages.value.length - 1]

  abortStream = streamChat(
    {
      query: text,
      kb_ids: selectedKbIds.value,
      history,
      history_turns: params.history_turns,
      temperature: params.temperature,
      top_p: params.top_p,
      max_tokens: params.max_tokens,
      model: params.model,
      fallback: fallback.value,
      session_id: currentId.value
    },
    {
      onMeta: (meta) => {
        target.retrievalMs = meta.retrieval_ms
        const count = meta.context_count || 0
        target.phase = count ? `已检索 ${count} 段证据，正在生成…` : '正在生成…'
      },
      onToken: (delta) => {
        target.content += delta
        target.phase = ''
        scrollToBottom()
      },
      onCitation: (items) => {
        target.citations = items
      },
      onDone: (done) => {
        target.streaming = false
        target.id = done.message_id ?? null
        target.coverage = done.coverage ?? 0
        target.unsourced = Boolean(done.unsourced)
        target.elapsedMs = done.elapsed_ms ?? 0
        sending.value = false
        scrollToBottom()
        loadSessionsQuiet()
        // 本轮问答结束后按上下文刷新推荐追问
        loadSuggestions()
      },
      onError: (error) => {
        target.streaming = false
        target.content = target.content || `出错了：${error.message}`
        sending.value = false
        toast.err(error.message)
      }
    }
  )
}

async function loadSessionsQuiet() {
  try {
    const rows = await api.get('/sessions')
    const index = rows.findIndex((item) => item.session_id === currentId.value)
    sessions.value = rows
    if (index >= 0) sessions.value[index] = rows[index]
  } catch {
    // 静默失败：标题与计数不是关键路径
  }
}

function stop() {
  abortStream?.()
  abortStream = null
  sending.value = false
  const last = messages.value[messages.value.length - 1]
  if (last?.streaming) last.streaming = false
}

async function feedback(message, value) {
  if (!message.id) return
  try {
    const updated = await api.post(`/messages/${message.id}/feedback`, { value })
    message.feedback = updated.feedback
    toast.ok(
      value === 1
        ? '已点赞，可在左侧「我的点赞」回看'
        : value === -1
          ? '已记录：需改进'
          : '已取消评价'
    )
  } catch (error) {
    toast.err(error.message)
  }
}

function onKeydown(event) {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
    event.preventDefault()
    send()
  }
}

onMounted(async () => {
  await loadKbs()
  await loadSessions()
  if (!suggestions.value.length) await loadSuggestions()
})

onBeforeUnmount(() => abortStream?.())
</script>

<template>
  <AppShell>
    <div class="chat">
      <aside class="sessions">
        <div class="sessions__head">
          <span class="sessions__title">对 话 记 录</span>
          <button class="icon-btn" title="新建会话" @click="newSession">＋</button>
        </div>

        <div class="sessions__list">
          <div v-if="loadingSessions" class="stack gap-2" style="padding: 8px">
            <div v-for="i in 4" :key="i" class="skeleton" style="height: 34px" />
          </div>
          <EmptyState
            v-else-if="!sessions.length"
            title="还没有对话"
            description="点击右上角加号开始第一次提问"
            icon="✎"
          />
          <template v-else>
            <div
              v-for="(item, index) in sessions"
              :key="item.session_id"
              class="sess"
              :class="{ 'is-active': item.session_id === currentId }"
              @click="openSession(item)"
            >
              <span class="sess__no tnum">{{ String(index + 1).padStart(2, '0') }}</span>
              <div class="sess__main">
                <span class="sess__title truncate">{{ item.title }}</span>
                <span class="sess__meta tnum">{{ item.message_count }} 则</span>
              </div>
              <div class="sess__ops" @click.stop>
                <button class="mini" title="重命名" @click="startRename(item)">✎</button>
                <button class="mini mini--danger" title="删除" @click="removeSession(item)">
                  ✕
                </button>
              </div>
            </div>
          </template>
        </div>
      </aside>

      <section class="main">
        <header class="bar">
          <div class="kb-picker">
            <span class="kb-picker__label">知识库</span>
            <button
              v-for="kb in kbs"
              :key="kb.kb_id"
              class="chip"
              :class="{ 'is-on': selectedKbIds.includes(kb.kb_id) }"
              @click="toggleKb(kb.kb_id)"
            >
              {{ kb.name }}
              <em class="tnum">{{ kb.chunk_count }}</em>
            </button>
            <RouterLink v-if="!kbs.length" :to="{ name: 'kb' }" class="chip chip--link">
              去创建知识库
            </RouterLink>
          </div>

          <div class="bar__right">
            <button
              class="mode-toggle"
              :class="{ 'is-general': fallback === 'general' }"
              :title="fallback === 'refuse' ? '严格模式：知识库外问题会拒答' : '通用模式：知识库外问题由大模型自由回答'"
              @click="fallback = fallback === 'refuse' ? 'general' : 'refuse'"
            >
              <span class="mode-toggle__dot" />
              {{ fallback === 'refuse' ? '严格' : '通用' }}
            </button>
            <select v-model="params.model" class="select" @change="persistParams">
              <option v-for="item in MODELS" :key="item.value" :value="item.value">
                {{ item.label }} · {{ item.hint }}
              </option>
            </select>
            <button class="icon-btn" :class="{ 'is-on': showParams }" title="推理参数" @click="showParams = !showParams">
              ⚙
            </button>
          </div>

          <Transition name="fade">
            <div v-if="showParams" class="params card">
              <label class="param">
                <span>温度 <em class="tnum">{{ params.temperature.toFixed(2) }}</em></span>
                <input v-model.number="params.temperature" type="range" min="0" max="2" step="0.05" />
              </label>
              <label class="param">
                <span>topP <em class="tnum">{{ params.top_p.toFixed(2) }}</em></span>
                <input v-model.number="params.top_p" type="range" min="0" max="1" step="0.05" />
              </label>
              <label class="param">
                <span>最长输出 <em class="tnum">{{ params.max_tokens }}</em></span>
                <input v-model.number="params.max_tokens" type="range" min="256" max="8192" step="256" />
              </label>
              <label class="param">
                <span>历史轮数 <em class="tnum">{{ params.history_turns }}</em></span>
                <input v-model.number="params.history_turns" type="range" min="0" max="20" step="1" />
              </label>
              <AppButton size="sm" variant="subtle" block @click="persistParams">保存到会话</AppButton>
            </div>
          </Transition>
        </header>

        <div ref="scrollEl" class="stream">
          <EmptyState
            v-if="isEmpty"
            title="问点什么吧"
            :description="
              selectedKbIds.length
                ? '回答会基于所选知识库检索到的证据，并标注来源编号'
                : '先在顶部选择至少一个知识库'
            "
            icon="◍"
          >
            <div class="suggests">
              <p class="suggests__label">
                {{ suggestLoading ? '正在挑选问题…' : '试试这样问' }}
              </p>
              <div class="suggests__grid">
                <template v-if="suggestLoading && !suggestions.length">
                  <span v-for="i in 4" :key="i" class="skeleton" style="height: 38px" />
                </template>
                <button
                  v-for="item in suggestions"
                  :key="item"
                  class="suggest"
                  :disabled="sending"
                  @click="useSuggestion(item)"
                >
                  <span class="suggest__glyph">✦</span>
                  <span class="suggest__text">{{ item }}</span>
                </button>
              </div>
            </div>
          </EmptyState>
          <div v-else class="turns">
            <MessageBubble
              v-for="(message, index) in messages"
              :key="message.id || `m-${index}`"
              :message="message"
              :citation-map="citationMap(message)"
              @cite="activeCitation = $event"
              @feedback="feedback(message, $event)"
            />
          </div>
        </div>

        <footer class="composer">
          <div v-if="!isEmpty && suggestions.length && !sending" class="suggests suggests--inline">
            <span class="suggests__label">你可能还想问</span>
            <div class="suggests__row">
              <button
                v-for="item in suggestions"
                :key="item"
                class="suggest suggest--sm"
                @click="useSuggestion(item)"
              >
                {{ item }}
              </button>
            </div>
          </div>
          <div class="composer__box" :class="{ 'is-disabled': !selectedKbIds.length }">
            <textarea
              ref="inputEl"
              v-model="query"
              rows="1"
              :placeholder="
                selectedKbIds.length ? '输入问题，Enter 发送，Shift+Enter 换行' : '请先选择知识库'
              "
              :disabled="!selectedKbIds.length"
              @keydown="onKeydown"
            />
            <AppButton v-if="sending" size="sm" variant="subtle" @click="stop">停止</AppButton>
            <AppButton v-else size="sm" :disabled="!canSend" @click="send">发送</AppButton>
          </div>
          <p class="composer__hint">
            回答仅依据知识库内容生成，证据不足时会明确拒答，不会编造。
          </p>
        </footer>
      </section>
    </div>

    <AppModal :open="Boolean(renaming)" title="重命名会话" @close="renaming = null">
      <AppField v-model="renameText" label="会话名称" placeholder="输入新的名称" @enter="confirmRename" />
      <template #footer>
        <AppButton variant="ghost" @click="renaming = null">取消</AppButton>
        <AppButton @click="confirmRename">保存</AppButton>
      </template>
    </AppModal>

    <AppModal
      :open="Boolean(activeCitation)"
      title="来源详情"
      width="560px"
      @close="activeCitation = null"
    >
      <div v-if="activeCitation" class="cite-detail">
        <div class="row gap-2" style="flex-wrap: wrap">
          <span class="badge badge--brand">文档 {{ activeCitation.doc_id }}</span>
          <span class="badge">第 {{ activeCitation.page_no }} 页</span>
          <span class="badge">相关度 {{ activeCitation.score }}</span>
        </div>
        <p class="quote">{{ activeCitation.quote }}</p>
      </div>
    </AppModal>
  </AppShell>
</template>

<style scoped>
/* 三层纸：侧栏最深、会话列居中、正文最亮——像一张纸叠在桌面上 */
.chat {
  display: grid;
  grid-template-columns: 236px minmax(0, 1fr);
  height: 100%;
  min-height: 0;
}

/* ---------- 会话列：书的目录 ---------- */
.sessions {
  display: flex;
  flex-direction: column;
  min-height: 0;
  border-right: 1px solid var(--line-strong);
  background: transparent;
}
.sessions__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 20px 16px 12px 18px;
  border-bottom: 1px solid var(--line);
}
.sessions__title {
  font-size: 10px;
  font-weight: 600;
  letter-spacing: var(--track-wide);
  color: var(--ink-3);
}
.sessions__list {
  flex: 1;
  overflow-y: auto;
  padding-bottom: 14px;
}
.sess {
  display: flex;
  align-items: baseline;
  gap: 10px;
  padding: 12px 16px 12px 18px;
  border-bottom: 1px solid var(--line);
  border-left: 2px solid transparent;
  cursor: pointer;
  transition: background var(--dur-2) var(--ease), border-color var(--dur-2) var(--ease);
}
.sess:hover {
  background: rgba(251, 248, 241, 0.55);
}
.sess.is-active {
  background: var(--bg-elevated);
  border-left-color: var(--brand);
}
.sess__no {
  flex: none;
  font-family: var(--serif);
  font-size: 10px;
  letter-spacing: 0.06em;
  color: var(--ink-3);
}
.sess.is-active .sess__no {
  color: var(--brand);
}
.sess__main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  line-height: 1.5;
}
.sess__title {
  font-size: 12.5px;
  color: var(--ink-2);
}
.sess.is-active .sess__title {
  color: var(--ink-1);
  font-weight: 600;
}
.sess__meta {
  margin-top: 2px;
  font-size: 10px;
  letter-spacing: var(--track-mid);
  color: var(--ink-3);
}
.sess__ops {
  display: none;
  gap: 2px;
  align-self: center;
}
.sess:hover .sess__ops {
  display: flex;
}
.mini {
  width: 18px;
  height: 18px;
  border: 1px solid transparent;
  background: transparent;
  color: var(--ink-3);
  font-size: 9.5px;
  cursor: pointer;
}
.mini:hover {
  border-color: var(--line-strong);
  color: var(--ink-1);
}
.mini--danger:hover {
  color: var(--danger);
  border-color: var(--danger);
}

/* ---------- 主区 ---------- */
.main {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  background: var(--bg-elevated);
}
.bar {
  position: relative;
  display: flex;
  align-items: center;
  gap: 16px;
  padding: 13px 28px;
  border-bottom: 1px solid var(--line-strong);
}
.kb-picker {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  min-width: 0;
}
.kb-picker__label {
  font-size: 9.5px;
  font-weight: 600;
  letter-spacing: var(--track-wide);
  color: var(--ink-3);
  margin-right: 4px;
}
.chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 26px;
  padding: 0 10px;
  border: 1px solid var(--line);
  background: transparent;
  color: var(--ink-2);
  font-size: 12px;
  letter-spacing: 0.02em;
  cursor: pointer;
  transition: border-color var(--dur-2) var(--ease), background var(--dur-2) var(--ease),
    color var(--dur-2) var(--ease);
}
.chip:hover {
  border-color: var(--line-strong);
}
.chip.is-on {
  background: var(--brand-soft);
  border-color: rgba(var(--brand-rgb), 0.4);
  color: var(--brand-ink);
  font-weight: 600;
}
.chip em {
  font-style: normal;
  font-size: 10px;
  opacity: 0.55;
}
.chip--link {
  border-style: dashed;
  color: var(--brand);
}

.bar__right {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-left: auto;
}
.mode-toggle {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  height: 26px;
  padding: 0 10px;
  border: 1px solid var(--line);
  background: transparent;
  color: var(--ink-2);
  font-size: 11.5px;
  letter-spacing: var(--track-mid);
  cursor: pointer;
  transition: border-color var(--dur-2) var(--ease), color var(--dur-2) var(--ease);
}
.mode-toggle__dot {
  width: 6px;
  height: 6px;
  background: var(--ink-3);
  transition: background var(--dur-2) var(--ease);
}
.mode-toggle:hover {
  border-color: var(--line-strong);
}
.mode-toggle.is-general {
  border-color: rgba(63, 107, 69, 0.45);
  color: var(--ok);
  background: var(--ok-soft);
}
.mode-toggle.is-general .mode-toggle__dot {
  background: var(--ok);
}
.select {
  height: 26px;
  padding: 0 8px;
  border: 1px solid var(--line);
  background: transparent;
  font-size: 11.5px;
  color: var(--ink-2);
  cursor: pointer;
}
.select:hover {
  border-color: var(--line-strong);
}
.icon-btn {
  display: grid;
  place-items: center;
  width: 26px;
  height: 26px;
  border: 1px solid var(--line);
  background: transparent;
  color: var(--ink-2);
  font-size: 12px;
  cursor: pointer;
  transition: border-color var(--dur-2) var(--ease), color var(--dur-2) var(--ease);
}
.icon-btn:hover,
.icon-btn.is-on {
  border-color: var(--brand);
  color: var(--brand);
}

.params {
  position: absolute;
  top: calc(100% + 6px);
  right: 28px;
  z-index: 20;
  width: 276px;
  padding: 16px;
  display: flex;
  flex-direction: column;
  gap: 14px;
  background: var(--bg-elevated);
  border: 1px solid var(--line-strong);
  box-shadow: var(--shadow-3);
}
.param {
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 11.5px;
  letter-spacing: 0.02em;
  color: var(--ink-2);
}
.param span {
  display: flex;
  justify-content: space-between;
}
.param em {
  font-style: normal;
  font-family: var(--mono);
  font-size: 11px;
  color: var(--brand);
  font-weight: 600;
}
.param input[type='range'] {
  width: 100%;
  height: 2px;
  accent-color: var(--brand);
}

.stream {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 26px 34px 8px;
}
.turns {
  max-width: 900px;
  margin: 0 auto;
  display: flex;
  flex-direction: column;
}

/* ---------- 推荐问题 ---------- */
.stream :deep(.empty__action) {
  width: 100%;
  max-width: 620px;
}
.suggests {
  width: 100%;
}
.suggests__label {
  margin-bottom: 10px;
  font-size: 9.5px;
  font-weight: 600;
  letter-spacing: var(--track-wide);
  color: var(--ink-3);
}
.suggests__grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}
.suggest {
  display: flex;
  align-items: baseline;
  gap: 9px;
  padding: 10px 12px;
  border: 1px solid var(--line);
  background: transparent;
  color: var(--ink-2);
  font-family: var(--serif);
  font-size: 13.5px;
  line-height: 1.55;
  text-align: left;
  cursor: pointer;
  transition: border-color var(--dur-2) var(--ease), background var(--dur-2) var(--ease),
    color var(--dur-2) var(--ease), transform var(--dur-1) var(--ease);
}
.suggest:hover:not(:disabled) {
  border-color: rgba(var(--brand-rgb), 0.45);
  background: var(--brand-soft);
  color: var(--brand-ink);
  transform: translateY(-1px);
}
.suggest:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
.suggest__glyph {
  flex: none;
  font-family: var(--font);
  color: var(--brand);
  font-size: 9px;
}
.suggest__text {
  min-width: 0;
}

.suggests--inline {
  display: flex;
  align-items: center;
  gap: 12px;
  max-width: 900px;
  margin: 0 auto 10px;
  overflow: hidden;
}
.suggests--inline .suggests__label {
  flex: none;
  margin: 0;
}
.suggests__row {
  display: flex;
  gap: 6px;
  overflow-x: auto;
  scrollbar-width: none;
}
.suggests__row::-webkit-scrollbar {
  display: none;
}
.suggest--sm {
  flex: none;
  padding: 4px 9px;
  font-family: var(--font);
  font-size: 11.5px;
  white-space: nowrap;
  color: var(--ink-3);
}

@media (max-width: 720px) {
  .suggests__grid {
    grid-template-columns: 1fr;
  }
}

/* ---------- 输入区：一条底线，不是一只盒子 ---------- */
.composer {
  padding: 12px 34px 16px;
  border-top: 1px solid var(--line-strong);
}
.composer__box {
  display: flex;
  align-items: flex-end;
  gap: 14px;
  max-width: 900px;
  margin: 0 auto;
  padding: 8px 0 10px;
  border-bottom: 1px solid var(--line-strong);
  transition: border-color var(--dur-2) var(--ease);
}
.composer__box:focus-within {
  border-bottom-color: var(--brand);
}
.composer__box.is-disabled {
  opacity: 0.6;
}
textarea {
  flex: 1;
  min-height: 26px;
  max-height: 140px;
  padding: 2px 0;
  border: none;
  outline: none;
  resize: none;
  background: transparent;
  font-family: var(--serif);
  font-size: 15px;
  line-height: 1.7;
  color: var(--ink-1);
}
textarea::placeholder {
  color: var(--ink-3);
}
.composer__hint {
  max-width: 900px;
  margin: 9px auto 0;
  font-size: 10px;
  letter-spacing: var(--track-mid);
  color: var(--ink-3);
  text-align: center;
}

/* ---------- 来源弹窗 ---------- */
.cite-detail {
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.quote {
  padding: 4px 0 4px 16px;
  border-left: 2px solid var(--line-strong);
  font-family: var(--serif);
  font-size: 14px;
  line-height: 1.9;
  color: var(--ink-2);
  white-space: pre-wrap;
  max-height: 320px;
  overflow-y: auto;
}

@media (max-width: 1000px) {
  .chat {
    grid-template-columns: 1fr;
  }
  .sessions {
    display: none;
  }
  .stream,
  .composer {
    padding-left: 18px;
    padding-right: 18px;
  }
}
</style>
