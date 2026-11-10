import { defineStore } from 'pinia'
import { api, getToken, setToken } from '@/api/client'

// 角色 -> 能力（与后端 core/permissions.py 保持一致）
const CAPABILITIES = {
  admin: ['chat', 'kb.read', 'kb.write', 'metrics', 'user.admin'],
  editor: ['chat', 'kb.read', 'kb.write'],
  user: ['chat', 'kb.read']
}

export const useAuthStore = defineStore('auth', {
  state: () => ({
    token: getToken(),
    user: null,
    loading: false
  }),
  getters: {
    loggedIn: (state) => Boolean(state.token),
    displayName: (state) => state.user?.nickname || state.user?.username || '',
    roles: (state) => state.user?.roles || [],
    isAdmin: (state) => (state.user?.roles || []).includes('admin'),
    isEditor: (state) => {
      const r = state.user?.roles || []
      return r.includes('admin') || r.includes('editor')
    },
    capabilities() {
      const caps = new Set()
      for (const r of this.roles) {
        for (const c of CAPABILITIES[r] || []) caps.add(c)
      }
      return caps
    }
  },
  actions: {
    can(capability) {
      return this.capabilities.has(capability)
    },
    async login(form) {
      const data = await api.post('/auth/login', form)
      setToken(data.access_token)
      this.token = data.access_token
      await this.fetchMe()
    },
    async register(form) {
      await api.post('/auth/register', form)
    },
    async fetchMe() {
      if (!this.token) return null
      try {
        this.user = await api.get('/auth/me')
        return this.user
      } catch (error) {
        if (error.status === 401) this.logout()
        return null
      }
    },
    logout() {
      setToken('')
      this.token = ''
      this.user = null
    }
  }
})
