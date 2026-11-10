<script setup>
import { computed, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuthStore } from '@/stores/auth'

const auth = useAuthStore()
const route = useRoute()
const router = useRouter()

// 导航像一本书的目录：编号 + 条目，而不是图标 + 文字
const nav = [
  { name: 'chat', label: '对话', capability: 'chat' },
  { name: 'kb', label: '知识库', capability: 'kb.read' },
  { name: 'parse', label: '解析入库', capability: 'kb.write' },
  { name: 'likes', label: '我的点赞', capability: 'chat' },
  { name: 'metrics', label: '运行指标', capability: 'metrics' },
  { name: 'users', label: '用户管理', capability: 'user.admin' }
]

// 按角色能力过滤可见菜单项
const visibleNav = computed(() =>
  nav
    .filter((item) => auth.can(item.capability))
    .map((item, index) => ({ ...item, no: String(index + 1).padStart(2, '0') }))
)

const active = computed(() => {
  if (route.name === 'doc-preview') return 'kb'
  if (route.name === 'kb-detail') return 'kb'
  return route.name
})

onMounted(() => {
  if (!auth.user) auth.fetchMe()
})

const initials = computed(() => {
  const name = auth.displayName || '访客'
  return name.slice(0, 1).toUpperCase()
})

const roleLabel = computed(() => {
  const roles = auth.roles
  if (roles.includes('admin')) return '管理员'
  if (roles.includes('editor')) return '编辑'
  return '成员'
})

function logout() {
  auth.logout()
  router.push({ name: 'login' })
}
</script>

<template>
  <div class="shell">
    <aside class="rail">
      <div class="rail__mark">
        <span class="rail__seal">星</span>
        <span class="rail__titles">
          <b>星澜</b>
          <i>KNOWLEDGE ARCHIVE</i>
        </span>
      </div>

      <nav class="rail__nav">
        <RouterLink
          v-for="item in visibleNav"
          :key="item.name"
          :to="{ name: item.name }"
          class="navitem"
          :class="{ 'is-active': active === item.name }"
        >
          <span class="navitem__no">{{ item.no }}</span>
          <span class="navitem__label">{{ item.label }}</span>
        </RouterLink>
      </nav>

      <div class="rail__foot">
        <div class="user">
          <span class="user__avatar">{{ initials }}</span>
          <div class="user__meta">
            <span class="user__name truncate">{{ auth.displayName || '未登录' }}</span>
            <span class="user__role">{{ roleLabel }}</span>
          </div>
        </div>
        <button class="logout" @click="logout">退出</button>
      </div>
    </aside>

    <main class="canvas">
      <slot />
    </main>
  </div>
</template>

<style scoped>
.shell {
  display: grid;
  grid-template-columns: 208px minmax(0, 1fr);
  height: 100vh;
  background: transparent;
}

/* ---------- 侧栏：书脊 ---------- */
.rail {
  display: flex;
  flex-direction: column;
  gap: 30px;
  padding: 26px 0 18px;
  background: var(--bg-sunken);
  border-right: 1px solid var(--line-strong);
}
.rail__mark {
  display: flex;
  align-items: center;
  gap: 11px;
  padding: 0 20px;
}
.rail__seal {
  display: grid;
  place-items: center;
  width: 30px;
  height: 30px;
  flex: none;
  background: var(--brand);
  color: var(--ink-invert);
  font-family: var(--serif);
  font-size: 15px;
  line-height: 1;
}
.rail__titles {
  display: flex;
  flex-direction: column;
  min-width: 0;
  line-height: 1.3;
}
.rail__titles b {
  font-family: var(--serif);
  font-size: 16px;
  font-weight: 600;
  letter-spacing: 0.22em;
}
.rail__titles i {
  font-style: normal;
  font-size: 8.5px;
  letter-spacing: 0.2em;
  color: var(--ink-3);
  margin-top: 3px;
}

.rail__nav {
  display: flex;
  flex-direction: column;
  border-top: 1px solid var(--line);
}
.navitem {
  display: flex;
  align-items: baseline;
  gap: 13px;
  padding: 11px 20px;
  border-bottom: 1px solid var(--line);
  border-left: 2px solid transparent;
  color: var(--ink-2);
  font-size: 13.5px;
  transition: color var(--dur-2) var(--ease), background var(--dur-2) var(--ease);
}
.navitem__no {
  font-family: var(--serif);
  font-size: 10px;
  letter-spacing: 0.08em;
  color: var(--ink-3);
  transition: color var(--dur-2) var(--ease);
}
.navitem:hover {
  background: rgba(251, 248, 241, 0.6);
  color: var(--ink-1);
}
.navitem.is-active {
  background: var(--bg-elevated);
  border-left-color: var(--brand);
  color: var(--ink-1);
  font-weight: 600;
}
.navitem.is-active .navitem__no {
  color: var(--brand);
}

.rail__foot {
  margin-top: auto;
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 14px 20px 0;
  border-top: 1px solid var(--line);
}
.user {
  display: flex;
  align-items: center;
  gap: 10px;
}
.user__avatar {
  display: grid;
  place-items: center;
  width: 28px;
  height: 28px;
  flex: none;
  border: 1px solid var(--line-strong);
  background: var(--bg-elevated);
  color: var(--brand-ink);
  font-family: var(--serif);
  font-size: 13px;
}
.user__meta {
  display: flex;
  flex-direction: column;
  min-width: 0;
  line-height: 1.35;
}
.user__name {
  font-size: 12.5px;
  font-weight: 600;
}
.user__role {
  font-size: 10px;
  letter-spacing: var(--track-mid);
  color: var(--ink-3);
}
.logout {
  height: 28px;
  border: 1px solid var(--line-strong);
  background: transparent;
  color: var(--ink-3);
  font-size: 11.5px;
  letter-spacing: var(--track-mid);
  cursor: pointer;
  transition: color var(--dur-2) var(--ease), border-color var(--dur-2) var(--ease);
}
.logout:hover {
  color: var(--danger);
  border-color: var(--danger);
}

.canvas {
  min-width: 0;
  overflow: hidden;
  display: flex;
  flex-direction: column;
}

@media (max-width: 860px) {
  .shell {
    grid-template-columns: 1fr;
    grid-template-rows: auto minmax(0, 1fr);
  }
  .rail {
    flex-direction: row;
    align-items: center;
    gap: 14px;
    padding: 10px 14px;
    border-right: none;
    border-bottom: 1px solid var(--line-strong);
  }
  .rail__titles,
  .user__meta {
    display: none;
  }
  .rail__nav {
    flex-direction: row;
    border-top: none;
    overflow-x: auto;
  }
  .navitem {
    border-bottom: none;
    border-left: none;
    padding: 6px 10px;
    white-space: nowrap;
  }
  .navitem.is-active {
    border-left: none;
    box-shadow: inset 0 -2px 0 var(--brand);
  }
  .rail__foot {
    margin: 0 0 0 auto;
    flex-direction: row;
    align-items: center;
    padding: 0;
    border: none;
  }
}
</style>
