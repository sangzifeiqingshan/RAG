<script setup>
import { computed } from 'vue'

const props = defineProps({
  message: { type: Object, required: true },
  citationMap: { type: Object, default: () => ({}) }
})
const emit = defineEmits(['cite', 'feedback'])

// 把 [[n]] 从正文里拆出来渲染成可点击的引用角标，避免用 v-html 引入注入面
const segments = computed(() => {
  const raw = props.message.content || ''
  const parts = []
  const pattern = /\[\[(\d{1,2})\]\]/g
  let cursor = 0
  let match
  while ((match = pattern.exec(raw)) !== null) {
    if (match.index > cursor) parts.push({ type: 'text', value: raw.slice(cursor, match.index) })
    parts.push({ type: 'cite', index: Number(match[1]) })
    cursor = match.index + match[0].length
  }
  if (cursor < raw.length) parts.push({ type: 'text', value: raw.slice(cursor) })
  return parts
})

const isUser = computed(() => props.message.role === 'user')
const canFeedback = computed(() => !isUser.value && !props.message.streaming && props.message.id)

// 页边注：这条回答实际引用到的来源，按编号排
const sources = computed(() => {
  const list = props.message.citations || []
  return [...list].sort((a, b) => a.index - b.index)
})
</script>

<template>
  <div class="turn" :class="isUser ? 'turn--user' : 'turn--bot'">
    <div class="body">
      <p v-if="!isUser" class="mark">回 答</p>

      <div class="text" :class="{ 'is-user': isUser }">
        <!-- 首字之前（检索 + prefill，实测 1.5–2.5s）只显示一个光标，用户不知道在等什么。
             这里给出阶段提示：正在检索 → 已检索 N 段，正在生成。 -->
        <span v-if="message.streaming && !message.content" class="phase">
          <span class="phase__dots"><i /><i /><i /></span>
          <span>{{ message.phase || '正在检索知识库…' }}</span>
        </span>
        <template v-for="(part, index) in segments" :key="index">
          <button
            v-if="part.type === 'cite'"
            class="cite"
            :class="{ 'is-invalid': !citationMap[part.index] }"
            :title="citationMap[part.index] ? `查看来源 ${part.index}` : `来源 ${part.index} 不存在`"
            @click="citationMap[part.index] && emit('cite', citationMap[part.index])"
          >
            {{ part.index }}
          </button>
          <span v-else>{{ part.value }}</span>
        </template>
        <span v-if="message.streaming" class="caret" />
      </div>

      <div v-if="!isUser && !message.streaming" class="meta">
        <span v-if="message.unsourced" class="badge badge--warn">未完全溯源</span>
        <span v-else-if="message.coverage" class="badge badge--brand">
          引用覆盖 {{ Math.round(message.coverage * 100) }}%
        </span>
        <span v-if="message.elapsedMs" class="meta__time tnum">
          {{ (message.elapsedMs / 1000).toFixed(1) }}s
        </span>

        <div v-if="canFeedback" class="feedback">
          <button
            class="thumb"
            :class="{ 'is-on': message.feedback === 1 }"
            title="回答有帮助"
            @click="emit('feedback', message.feedback === 1 ? 0 : 1)"
          >
            ▲
          </button>
          <button
            class="thumb thumb--down"
            :class="{ 'is-on': message.feedback === -1 }"
            title="回答有问题"
            @click="emit('feedback', message.feedback === -1 ? 0 : -1)"
          >
            ▼
          </button>
        </div>
      </div>
    </div>

    <!-- 页边注：引用来源像脚注一样挂在右侧 -->
    <aside v-if="!isUser && sources.length && !message.streaming" class="margin">
      <p class="margin__label">引 用 来 源</p>
      <button
        v-for="item in sources"
        :key="item.index"
        class="src"
        :title="item.quote"
        @click="emit('cite', item)"
      >
        <span class="src__no">［{{ item.index }}］</span>
        <span class="src__doc">文档 {{ item.doc_id }}</span>
        <span class="src__meta tnum">第 {{ item.page_no }} 页 · {{ item.score }}</span>
        <span class="src__quote">{{ item.quote }}</span>
      </button>
    </aside>
  </div>
</template>

<style scoped>
.turn {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 208px;
  gap: 0 34px;
  padding: 6px 0 22px;
  border-bottom: 1px solid var(--line);
}
.turn:last-child {
  border-bottom: none;
}
/* 用户提问：整行右对齐，只占内容列 */
.turn--user {
  grid-template-columns: minmax(0, 1fr);
}

.body {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
}
.turn--user .body {
  align-items: flex-end;
}

/* 「回 答」小标记，替代头像 */
.mark {
  font-size: 10px;
  font-weight: 600;
  letter-spacing: var(--track-wide);
  color: var(--brand);
}

.text {
  font-family: var(--serif);
  font-size: 15.5px;
  line-height: 1.98;
  color: var(--ink-1);
  white-space: pre-wrap;
  word-break: break-word;
}
/* 提问用引文感：右对齐 + 短横线 */
.text.is-user {
  max-width: 560px;
  text-align: right;
  font-size: 15px;
  line-height: 1.85;
  color: var(--ink-2);
  padding-top: 2px;
}
.text.is-user::after {
  content: '';
  display: block;
  width: 40px;
  height: 1px;
  margin: 9px 0 0 auto;
  background: var(--brand);
}

/* 引用角标：脚注编号，不是按钮 */
.cite {
  display: inline;
  min-width: 0;
  height: auto;
  margin: 0 1px;
  padding: 0 2px;
  border: none;
  border-bottom: 1px solid rgba(var(--brand-rgb), 0.4);
  background: transparent;
  color: var(--brand);
  font-family: var(--font);
  font-size: 10.5px;
  font-weight: 700;
  line-height: 1;
  vertical-align: super;
  cursor: pointer;
  transition: color var(--dur-1) var(--ease), border-color var(--dur-1) var(--ease);
}
.cite:hover {
  color: var(--brand-ink);
  border-bottom-color: var(--brand);
}
.cite.is-invalid {
  color: var(--danger);
  border-bottom-color: rgba(156, 59, 48, 0.4);
  cursor: default;
}

.caret {
  display: inline-block;
  width: 6px;
  height: 15px;
  margin-left: 2px;
  vertical-align: -2px;
  background: var(--brand);
  animation: blink 1s steps(2, start) infinite;
}

.phase {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-family: var(--font);
  font-size: 12.5px;
  letter-spacing: var(--track-mid);
  color: var(--ink-3);
}
.phase__dots {
  display: inline-flex;
  gap: 3px;
}
.phase__dots i {
  width: 4px;
  height: 4px;
  background: var(--brand);
  opacity: 0.35;
  animation: pulse-dot 1.1s ease-in-out infinite;
}
.phase__dots i:nth-child(2) {
  animation-delay: 0.15s;
}
.phase__dots i:nth-child(3) {
  animation-delay: 0.3s;
}
@keyframes pulse-dot {
  0%,
  100% {
    opacity: 0.25;
    transform: translateY(0);
  }
  50% {
    opacity: 1;
    transform: translateY(-2px);
  }
}

/* 元信息：字距拉开，像印刷脚注 */
.meta {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-top: 2px;
  font-size: 11px;
  color: var(--ink-3);
}
.meta__time {
  letter-spacing: var(--track-mid);
}
.feedback {
  display: flex;
  gap: 4px;
  margin-left: auto;
}
.thumb {
  width: 20px;
  height: 20px;
  border: 1px solid transparent;
  background: transparent;
  color: var(--ink-3);
  font-size: 9px;
  cursor: pointer;
  transition: color var(--dur-1) var(--ease), border-color var(--dur-1) var(--ease);
}
.thumb:hover {
  color: var(--ink-1);
  border-color: var(--line-strong);
}
.thumb.is-on {
  color: var(--ok);
  border-color: rgba(63, 107, 69, 0.4);
}
.thumb--down.is-on {
  color: var(--danger);
  border-color: rgba(156, 59, 48, 0.4);
}

/* ---------- 页边注 ---------- */
.margin {
  border-left: 1px solid var(--line);
  padding: 2px 0 0 14px;
  align-self: start;
}
.margin__label {
  font-size: 9px;
  font-weight: 600;
  letter-spacing: var(--track-wide);
  color: var(--ink-3);
  margin-bottom: 10px;
}
.src {
  display: block;
  width: 100%;
  text-align: left;
  padding: 0 0 9px;
  margin-bottom: 9px;
  border: none;
  border-bottom: 1px solid var(--line);
  background: transparent;
  cursor: pointer;
  font-family: var(--font);
}
.src:last-child {
  border-bottom: none;
}
.src:hover .src__doc {
  color: var(--brand);
}
.src__no {
  display: block;
  font-family: var(--serif);
  font-size: 10px;
  color: var(--brand);
  letter-spacing: 0.04em;
}
.src__doc {
  display: block;
  margin-top: 2px;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--ink-2);
  transition: color var(--dur-1) var(--ease);
}
.src__meta {
  display: block;
  margin-top: 2px;
  font-size: 10px;
  letter-spacing: 0.02em;
  color: var(--ink-3);
}
.src__quote {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  margin-top: 4px;
  font-family: var(--serif);
  font-size: 11px;
  line-height: 1.7;
  color: var(--ink-3);
}

@media (max-width: 1180px) {
  .turn {
    grid-template-columns: minmax(0, 1fr);
  }
  .margin {
    display: none;
  }
}
</style>
