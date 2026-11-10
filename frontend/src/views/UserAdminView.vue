<script setup>
import { onMounted, ref } from 'vue'
import { api } from '@/api/client'
import { useToastStore } from '@/stores/toast'
import { useAuthStore } from '@/stores/auth'

const auth = useAuthStore()
const toast = useToastStore()

const users = ref([])
const loading = ref(false)

const ROLE_META = {
  admin: { label: '管理员', cls: 'role-admin' },
  editor: { label: '编辑', cls: 'role-editor' },
  user: { label: '普通用户', cls: 'role-user' }
}
const ALL_ROLES = ['admin', 'editor', 'user']

async function load() {
  loading.value = true
  try {
    users.value = await api.get('/users')
  } catch (e) {
    toast.err(e.message)
  } finally {
    loading.value = false
  }
}

function toggleRole(user, code) {
  const has = user.roles.includes(code)
  user.roles = has ? user.roles.filter((r) => r !== code) : [...user.roles, code]
}

async function saveRoles(user) {
  if (!user.roles.length) {
    toast.err('至少保留一个角色')
    return
  }
  try {
    const updated = await api.patch(`/users/${user.id}/roles`, { roles: user.roles })
    Object.assign(user, updated)
    toast.ok(`已更新 ${user.username} 的角色`)
  } catch (e) {
    toast.err(e.message)
    load()
  }
}

async function toggleActive(user) {
  try {
    const updated = await api.patch(`/users/${user.id}/status`, { is_active: !user.is_active })
    Object.assign(user, updated)
    toast.ok(`${user.username} 已${user.is_active ? '启用' : '停用'}`)
  } catch (e) {
    toast.err(e.message)
  }
}

onMounted(load)
</script>

<template>
  <div class="users">
    <header class="users__head">
      <h1 class="users__title">用户管理</h1>
      <p class="users__sub">分配角色、启用或停用账号。仅管理员可操作。</p>
    </header>

    <div v-if="loading" class="users__empty">加载中…</div>
    <div v-else-if="!users.length" class="users__empty">暂无用户</div>
    <table v-else class="table">
      <thead>
        <tr>
          <th>用户</th>
          <th>角色</th>
          <th>状态</th>
          <th>操作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="u in users" :key="u.id">
          <td>
            <div class="cell-user">
              <span class="avatar">{{ (u.nickname || u.username).slice(0, 1).toUpperCase() }}</span>
              <div class="cell-user__meta">
                <span class="name">{{ u.nickname || u.username }}</span>
                <span class="uname">{{ u.username }}</span>
              </div>
            </div>
          </td>
          <td>
            <div class="roles">
              <button
                v-for="code in ALL_ROLES"
                :key="code"
                class="role-chip"
                :class="[ROLE_META[code].cls, { 'is-on': u.roles.includes(code) }]"
                @click="toggleRole(u, code)"
              >
                {{ ROLE_META[code].label }}
              </button>
            </div>
          </td>
          <td>
            <span class="status" :class="u.is_active ? 'is-on' : 'is-off'">
              {{ u.is_active ? '正常' : '已停用' }}
            </span>
          </td>
          <td>
            <div class="ops">
              <button
                class="op-btn"
                :disabled="u.id === auth.user?.id"
                :title="u.id === auth.user?.id ? '不能操作自己' : ''"
                @click="saveRoles(u)"
              >
                保存角色
              </button>
              <button
                class="op-btn"
                :class="{ danger: u.is_active }"
                :disabled="u.id === auth.user?.id"
                @click="toggleActive(u)"
              >
                {{ u.is_active ? '停用' : '启用' }}
              </button>
            </div>
          </td>
        </tr>
      </tbody>
    </table>
  </div>
</template>

<style scoped>
.users {
  padding: 28px 32px;
  overflow-y: auto;
  height: 100%;
}
.users__head {
  margin-bottom: 22px;
  padding-bottom: 15px;
  border-bottom: 1px solid var(--line);
}
.users__title {
  font-size: 22px;
  font-weight: 600;
  letter-spacing: var(--track-mid);
  margin: 0 0 6px;
  color: var(--ink-1);
}
.users__sub {
  font-size: 13px;
  color: var(--ink-3);
  margin: 0;
}
.users__empty {
  padding: 40px 0;
  text-align: center;
  color: var(--ink-3);
  font-size: 13px;
}
.table {
  width: 100%;
  border-collapse: collapse;
  background: var(--bg-elevated);
  border-radius: var(--r-md);
  overflow: hidden;
}
.table th {
  text-align: left;
  font-size: 11px;
  font-weight: 600;
  letter-spacing: var(--track-wide);
  text-transform: uppercase;
  color: var(--ink-3);
  padding: 12px 16px;
  border-bottom: 1px solid var(--line-strong);
}
.table td {
  padding: 14px 16px;
  border-bottom: 1px solid var(--line);
  font-size: 13px;
  color: var(--ink-1);
}
.table tr:last-child td {
  border-bottom: none;
}
.cell-user {
  display: flex;
  align-items: center;
  gap: 10px;
}
.avatar {
  display: grid;
  place-items: center;
  width: 30px;
  height: 30px;
  border-radius: 0;
  background: var(--brand-soft);
  color: var(--brand-ink);
  font-size: 12px;
  font-weight: 700;
}
.cell-user__meta {
  display: flex;
  flex-direction: column;
  line-height: 1.3;
}
.name {
  font-weight: 550;
}
.uname {
  font-size: 11.5px;
  color: var(--ink-3);
}
.roles {
  display: flex;
  gap: 6px;
}
.role-chip {
  padding: 4px 10px;
  border-radius: 0;
  border: 1px solid var(--line);
  background: transparent;
  font-size: 12px;
  letter-spacing: var(--track-mid);
  color: var(--ink-3);
  cursor: pointer;
  transition: color var(--dur-2) var(--ease), border-color var(--dur-2) var(--ease),
    background var(--dur-2) var(--ease);
}
.role-chip:hover {
  border-color: var(--line-strong);
  color: var(--ink-2);
}
.role-chip.is-on {
  border-color: transparent;
}
.role-admin.is-on {
  background: var(--danger-soft);
  border-color: rgba(156, 59, 48, 0.32);
  color: var(--danger);
}
.role-editor.is-on {
  background: var(--brand-soft);
  border-color: rgba(var(--brand-rgb), 0.3);
  color: var(--brand-ink);
}
.role-user.is-on {
  background: var(--bg-sunken);
  border-color: var(--line-strong);
  color: var(--ink-2);
}
.status {
  padding: 3px 9px;
  border-radius: 0;
  font-size: 11.5px;
  letter-spacing: var(--track-mid);
}
.status.is-on { background: var(--ok-soft); color: var(--ok); }
.status.is-off { background: var(--danger-soft); color: var(--danger); }
.ops {
  display: flex;
  gap: 8px;
}
.op-btn {
  height: 28px;
  padding: 0 12px;
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: transparent;
  color: var(--ink-2);
  font-size: 12px;
  cursor: pointer;
}
.op-btn:hover { color: var(--brand); border-color: var(--brand); }
.op-btn.danger:hover { color: var(--danger); border-color: var(--danger); }
.op-btn:disabled { opacity: 0.4; cursor: not-allowed; }
</style>
