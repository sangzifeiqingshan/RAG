// 结构预览的纯逻辑：不依赖 Vue 组件，方便单测。

const TYPE_LABELS = {
  title: '标题',
  paragraph: '正文',
  table: '表格',
  table_caption: '表题',
  image: '图片',
  figure: '图示',
  header: '页眉',
  footer: '页脚',
  list: '列表',
  formula: '公式',
  unknown: '未知'
}

export function typeLabel(type) {
  return TYPE_LABELS[type] || type || '未知'
}

/**
 * 把平铺的块按章节路径分组，保持阅读顺序。
 * 标题块开启一个新章节；标题之前的块归入"文档开头"（title 为空）。
 * 无分页信息的块排在有页码的块后面（docx/扫描件常见）。
 */
export function groupSections(blocks = []) {
  const sections = [{ title: '', path: [], blocks: [] }]
  let current = sections[0]

  const sorted = [...blocks].sort((a, b) => {
    const pa = a.page_no ?? Number.MAX_SAFE_INTEGER
    const pb = b.page_no ?? Number.MAX_SAFE_INTEGER
    if (pa !== pb) return pa - pb
    return (a.reading_order ?? 0) - (b.reading_order ?? 0)
  })

  for (const block of sorted) {
    if (block.block_type === 'title') {
      current = {
        title: (block.text || '').trim(),
        path: [...(block.section_path || []), (block.text || '').trim()],
        blocks: [block]
      }
      sections.push(current)
      continue
    }
    current.blocks.push(block)
  }

  return sections.filter((section) => section.title || section.blocks.length > 0)
}

/** 客户端分页：返回当前页切片与总页数（至少 1）。 */
export function paginate(items = [], page = 1, size = 50) {
  const total = items.length
  const totalPages = Math.max(1, Math.ceil(total / size))
  const safePage = Math.min(Math.max(page, 1), totalPages)
  const start = (safePage - 1) * size
  return { items: items.slice(start, start + size), page: safePage, totalPages, total }
}

/** 从列表中挑选当前选中项；选中失效时回落到第一项。 */
export function pickCurrent(list = [], selectedId = '', idKey = 'id') {
  if (!list.length) return null
  const found = list.find((item) => item[idKey] === selectedId)
  return found || list[0]
}

/** 版本摘要文案。 */
export function versionSummary(data) {
  if (!data) return ''
  const version = data.version ?? '—'
  const active = data.active_version ?? '—'
  return `版本 ${version}（active ${active}）`
}

/** 解析异常/降级提示：聚合 warnings 与状态异常的块。 */
export function failureSummary(data = {}) {
  const failedBlocks = (data.blocks || []).filter(
    (block) => block.status && block.status !== 'ok'
  )
  return { warnings: data.warnings || [], failedBlocks }
}
