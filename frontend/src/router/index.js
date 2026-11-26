import { createRouter, createWebHistory } from 'vue-router'
import { getToken } from '@/api/client'
import { useAuthStore } from '@/stores/auth'

const routes = [
  { path: '/', redirect: '/chat' },
  {
    path: '/login',
    name: 'login',
    component: () => import('@/views/LoginView.vue'),
    meta: { guest: true, title: '登录' }
  },
  {
    path: '/register',
    name: 'register',
    component: () => import('@/views/RegisterView.vue'),
    meta: { guest: true, title: '注册' }
  },
  {
    path: '/chat',
    name: 'chat',
    component: () => import('@/views/ChatView.vue'),
    meta: { auth: true, title: '对话' }
  },
  {
    path: '/parse',
    name: 'parse',
    component: () => import('@/views/ParseView.vue'),
    meta: { auth: true, capability: 'kb.write', title: '知识库解析' }
  },
  {
    path: '/kb',
    name: 'kb',
    component: () => import('@/views/KbManageView.vue'),
    meta: { auth: true, title: '知识库管理' }
  },
  {
    path: '/kb/:kbId',
    name: 'kb-detail',
    component: () => import('@/views/KbManageView.vue'),
    meta: { auth: true, title: '知识库管理' }
  },
  {
    path: '/kb/:kbId/documents/:docId',
    name: 'doc-preview',
    component: () => import('@/views/KbPreviewView.vue'),
    meta: { auth: true, title: '知识库预览' }
  },
  {
    path: '/kb/:kbId/documents/:docId/structure',
    name: 'doc-structure',
    component: () => import('@/views/DocStructureView.vue'),
    meta: { auth: true, title: '文档结构' }
  },
  {
    path: '/likes',
    name: 'likes',
    component: () => import('@/views/LikesView.vue'),
    meta: { auth: true, title: '我的点赞' }
  },
  {
    path: '/metrics',
    name: 'metrics',
    component: () => import('@/views/MetricsView.vue'),
    meta: { auth: true, capability: 'metrics', title: '运行指标' }
  },
  {
    path: '/users',
    name: 'users',
    component: () => import('@/views/UserAdminView.vue'),
    meta: { auth: true, capability: 'user.admin', title: '用户管理' }
  },
  {
    path: '/forbidden',
    name: 'forbidden',
    component: () => import('@/views/ForbiddenView.vue'),
    meta: { auth: true, title: '无权访问' }
  },
  { path: '/:pathMatch(.*)*', redirect: '/chat' }
]

const router = createRouter({
  history: createWebHistory(),
  routes,
  scrollBehavior: () => ({ top: 0 })
})

router.beforeEach(async (to) => {
  const auth = useAuthStore()
  const authed = Boolean(getToken())

  if (to.meta.guest && authed) return { name: 'chat' }

  if (to.meta.auth && !authed) {
    return { name: 'login', query: { redirect: to.fullPath } }
  }

  if (to.meta.auth && authed) {
    // 权限门禁：进入受保护页面第一步先确保已拉取用户信息与角色
    if (!auth.user) {
      try {
        await auth.fetchMe()
      } catch {
        // fetchMe 内部 401 已触发 logout
      }
    }
    // 二次校验：若仍无用户信息（登录态失效），回登录页
    if (!auth.user) {
      return { name: 'login', query: { redirect: to.fullPath } }
    }
    // 能力校验：页面声明了 capability 且当前用户不具备，跳无权限页
    if (to.meta.capability && !auth.can(to.meta.capability)) {
      return { name: 'forbidden' }
    }
  }

  document.title = to.meta.title ? `${to.meta.title} · 知识库问答` : '知识库问答'
  return true
})

export default router
