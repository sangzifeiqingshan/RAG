<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '@/api/client'
import AppShell from '@/layouts/AppShell.vue'
import AppButton from '@/components/AppButton.vue'
import EmptyState from '@/components/EmptyState.vue'
import { useToastStore } from '@/stores/toast'

const toast = useToastStore()
const router = useRouter()

const PAGE_SIZE = 20

const items = ref([])
const total = ref(0)
const keyword = ref('')
const loading = ref(true)
const loadingMore = ref(false)
const expanded = ref(new Set())

const hasMore = computed(() => items.value.length < total.value)

async function load(reset = true) {
  if (reset) {
    loading.value = true
  } else {
    loadingMore.value = true
  }
  try {
    const rows = await api.get(
      `/likes?keyword=${encodeURIComponent(keyword.value.trim())}` +
        `&limit=${PAGE_SIZE}&offset=${reset ? 0 : items.value.length}`
    )
    items.value = reset ? rows.items : [...items.value, ...rows.items]
    total.value = rows.total
  } catch (error) {
    toast.err(error.message)
  } finally {
    loading.value = false
    loadingMore.value = false
  }
}

function toggle(id) {
  const next = new Set(expanded.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  expanded.value = next
}

async function remove(item) {
  try {
    await api.del(`/likes/${item.id}`)
    items.value = items.value.filter((row) => row.id !== item.id)
    total.value = Math.max(0, total.value - 1)
    toast.ok('已取消点赞')
  } catch (error) {
    toast.err(error.message)
  }
}

function openSession(item) {
  if (!item.session_id) {
    toast.err('原会话已删除，无法跳转')
    return
  }
  router.push({ name: 'chat', query: { session: item.session_id } })
}

let timer = null
function onSearch() {
  clearTimeout(timer)
  timer = setTimeout(() => load(true), 260)
}

onMounted(() => load(true))
</script>

<template>
  <AppShell>
    <div class="page">
      <header class="page__head">
        <div>
          <h1>我的点赞</h1>
          <p>点过赞的回答都会归档在这里，方便随时回看、复习或取消</p>
        </div>
        <div class="search">
          <span class="search__icon">⌕</span>
          <input
            v-model="keyword"
            type="search"
            placeholder="搜索问题或回答内容"
            @input="onSearch"
          />
        </div>
      </header>

      <div class="summary">
        <span class="badge badge--ok">▲ 共 {{ total }} 条点赞</span>
        <span v-if="keyword.trim()" class="muted">关键字「{{ keyword.trim() }}」</span>
      </div>

      <div v-if="loading" class="stack gap-2">
        <div v-for="i in 3" :key="i" class="skeleton" style="height: 132px" />
      </div>

      <EmptyState
        v-else-if="!items.length"
        :title="keyword.trim() ? '没有匹配的点赞' : '还没有点赞记录'"
        :description="
          keyword.trim()
            ? '换个关键字试试，或者清空搜索条件'
            : '在对话页对回答点一下「▲」，这条问答就会出现在这里'
        "
        icon="♥"
      >
        <AppButton v-if="!keyword.trim()" size="sm" @click="router.push({ name: 'chat' })">
          去对话
        </AppButton>
      </EmptyState>

      <TransitionGroup v-else name="list" tag="div" class="list">
        <article v-for="item in items" :key="item.id" class="card like">
          <div class="like__q">
            <span class="like__mark">问</span>
            <p>{{ item.question || '（未记录到对应提问）' }}</p>
          </div>

          <p class="like__a" :class="{ 'is-open': expanded.has(item.id) }">{{ item.answer }}</p>
          <button
            v-if="item.answer && item.answer.length > 160"
            class="link"
            @click="toggle(item.id)"
          >
            {{ expanded.has(item.id) ? '收起' : '展开全文' }}
          </button>

          <div class="like__foot">
            <span class="badge badge--ok">▲ 已点赞</span>
            <span v-if="item.session_title" class="muted truncate">
              来自「{{ item.session_title }}」
            </span>
            <span class="muted tnum">{{ item.created_at }}</span>
            <div class="grow" />
            <button class="act" @click="openSession(item)">回到对话</button>
            <button class="act act--danger" @click="remove(item)">取消点赞</button>
          </div>
        </article>
      </TransitionGroup>

      <div v-if="hasMore && !loading" class="more">
        <AppButton variant="subtle" size="sm" :loading="loadingMore" @click="load(false)">
          加载更多
        </AppButton>
      </div>
    </div>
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
  max-width: 940px;
  margin: 0 auto 18px;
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

.search {
  position: relative;
  flex: none;
  width: 244px;
}
.search__icon {
  position: absolute;
  left: 11px;
  top: 50%;
  transform: translateY(-50%);
  color: var(--ink-3);
  font-size: 13px;
  pointer-events: none;
}
.search input {
  width: 100%;
  height: 34px;
  padding: 0 12px 0 30px;
  border: 1px solid var(--line);
  border-radius: 0;
  background: var(--bg-elevated);
  font-size: 13px;
  outline: none;
  transition: border-color var(--dur-2) var(--ease), box-shadow var(--dur-2) var(--ease);
}
.search input:focus {
  border-color: var(--brand);
  box-shadow: 0 0 0 3px rgba(var(--brand-rgb), 0.12);
}

.summary {
  display: flex;
  align-items: center;
  gap: 10px;
  max-width: 940px;
  margin: 0 auto 12px;
  font-size: 12.5px;
}

.list {
  display: flex;
  flex-direction: column;
  gap: 12px;
  max-width: 940px;
  margin: 0 auto;
}
.like {
  padding: 16px 18px 12px;
  transition: border-color var(--dur-2) var(--ease), box-shadow var(--dur-2) var(--ease);
}
.like:hover {
  border-color: var(--line-strong);
  box-shadow: var(--shadow-2);
}
.like__q {
  display: flex;
  gap: 9px;
  align-items: flex-start;
}
.like__mark {
  display: grid;
  place-items: center;
  width: 20px;
  height: 20px;
  flex: none;
  margin-top: 2px;
  border-radius: 0;
  background: var(--brand-soft);
  color: var(--brand-ink);
  font-size: 11px;
  font-weight: 700;
}
.like__q p {
  font-size: 14.5px;
  font-weight: 600;
  line-height: 1.6;
  color: var(--ink-1);
}
.like__a {
  margin: 8px 0 0 29px;
  font-family: var(--serif);
  font-size: 13.5px;
  line-height: 1.92;
  color: var(--ink-2);
  white-space: pre-wrap;
  word-break: break-word;
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 4;
  overflow: hidden;
}
.like__a.is-open {
  -webkit-line-clamp: unset;
  display: block;
}
.link {
  margin: 6px 0 0 29px;
  padding: 0;
  border: none;
  background: none;
  color: var(--brand);
  font-size: 12.5px;
  cursor: pointer;
}
.link:hover {
  text-decoration: underline;
}

.like__foot {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-top: 12px;
  padding-top: 10px;
  border-top: 1px dashed var(--line);
  font-size: 12px;
  color: var(--ink-3);
  min-width: 0;
}
.like__foot .truncate {
  max-width: 200px;
}
.act {
  height: 26px;
  padding: 0 10px;
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: transparent;
  color: var(--ink-2);
  font-size: 12px;
  cursor: pointer;
  transition: all var(--dur-1) var(--ease);
}
.act:hover {
  border-color: var(--brand);
  color: var(--brand);
}
.act--danger:hover {
  border-color: #f3d0d0;
  color: var(--danger);
}

.more {
  display: flex;
  justify-content: center;
  max-width: 940px;
  margin: 16px auto 0;
}

@media (max-width: 760px) {
  .page {
    padding: 18px 16px 32px;
  }
  .page__head {
    flex-direction: column;
  }
  .search {
    width: 100%;
  }
  .like__foot {
    flex-wrap: wrap;
  }
}
</style>
