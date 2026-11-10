// 统一请求层：令牌注入、错误归一化、SSE 流式解析。
// 所有后端错误都转成带中文 message 的 ApiError，页面只需展示 message。

const BASE = '/api/v1'
const TOKEN_KEY = 'rag.token'

export class ApiError extends Error {
  constructor(message, status) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

export function getToken() {
  return localStorage.getItem(TOKEN_KEY) || ''
}

export function setToken(token) {
  if (token) localStorage.setItem(TOKEN_KEY, token)
  else localStorage.removeItem(TOKEN_KEY)
}

function authHeaders(extra = {}) {
  const token = getToken()
  return token ? { Authorization: `Bearer ${token}`, ...extra } : { ...extra }
}

async function parseError(response) {
  let detail = ''
  try {
    const body = await response.json()
    if (typeof body.detail === 'string') detail = body.detail
    else if (Array.isArray(body.detail)) detail = body.detail.map((d) => d.msg).join('；')
  } catch {
    detail = ''
  }
  if (response.status === 401) return new ApiError(detail || '登录已过期，请重新登录', 401)
  if (response.status === 403) return new ApiError(detail || '没有操作权限', 403)
  if (response.status === 404) return new ApiError(detail || '资源不存在', 404)
  return new ApiError(detail || `请求失败（${response.status}）`, response.status)
}

async function request(path, { method = 'GET', body, form } = {}) {
  const init = { method, headers: authHeaders() }
  if (form) {
    init.body = form
  } else if (body !== undefined) {
    init.headers['Content-Type'] = 'application/json'
    init.body = JSON.stringify(body)
  }

  const response = await fetch(`${BASE}${path}`, init)
  if (!response.ok) throw await parseError(response)
  if (response.status === 204) return null
  const text = await response.text()
  return text ? JSON.parse(text) : null
}

export const api = {
  get: (path) => request(path),
  post: (path, body) => request(path, { method: 'POST', body }),
  patch: (path, body) => request(path, { method: 'PATCH', body }),
  del: (path) => request(path, { method: 'DELETE' }),
  upload: (path, form) => request(path, { method: 'POST', form })
}

// 分块 ID 形如 note_xxx#p1c1，井号必须转义，否则会被当成 URL 片段截断
export const seg = (value) => encodeURIComponent(value)

/**
 * 流式问答。按事件回调，返回一个中止函数。
 * handlers: { onMeta, onToken, onCitation, onDone, onError }
 */
export function streamChat(payload, handlers = {}) {
  const controller = new AbortController()

  const run = async () => {
    let response
    try {
      response = await fetch(`${BASE}/chat/stream`, {
        method: 'POST',
        headers: authHeaders({ 'Content-Type': 'application/json' }),
        body: JSON.stringify(payload),
        signal: controller.signal
      })
    } catch (error) {
      if (error.name !== 'AbortError') handlers.onError?.(new ApiError('网络异常，请检查后端服务', 0))
      return
    }

    if (!response.ok) {
      handlers.onError?.(await parseError(response))
      return
    }

    const reader = response.body.getReader()
    const decoder = new TextDecoder('utf-8')
    let buffer = ''
    let event = ''

    try {
      for (;;) {
        const { done, value } = await reader.read()
        if (done) break
        buffer += decoder.decode(value, { stream: true })

        let boundary = buffer.indexOf('\n\n')
        while (boundary !== -1) {
          const raw = buffer.slice(0, boundary)
          buffer = buffer.slice(boundary + 2)

          for (const line of raw.split('\n')) {
            if (line.startsWith('event: ')) {
              event = line.slice(7).trim()
              continue
            }
            if (!line.startsWith('data: ')) continue
            let data
            try {
              data = JSON.parse(line.slice(6))
            } catch {
              continue
            }
            if (event === 'meta') handlers.onMeta?.(data)
            else if (event === 'token') handlers.onToken?.(data.delta || '')
            else if (event === 'citation') handlers.onCitation?.(data.items || [])
            else if (event === 'done') handlers.onDone?.(data)
            else if (event === 'error') handlers.onError?.(new ApiError(data.message || '生成失败', 500))
          }
          boundary = buffer.indexOf('\n\n')
        }
      }
    } catch (error) {
      if (error.name !== 'AbortError') handlers.onError?.(new ApiError('连接中断', 0))
    }
  }

  run()
  return () => controller.abort()
}
