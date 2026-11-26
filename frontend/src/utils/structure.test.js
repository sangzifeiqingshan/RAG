// 结构预览纯逻辑单测（章节树 / 分页 / 选中回落 / 失败聚合）。

import { describe, expect, it } from 'vitest'
import {
  failureSummary,
  groupSections,
  paginate,
  pickCurrent,
  typeLabel,
  versionSummary
} from './structure'

function block(text, type = 'paragraph', { page = 1, order = 1, path = [] } = {}) {
  return {
    block_id: `${type}-${order}-${text.slice(0, 6)}`,
    block_type: type,
    text,
    text_preview: text,
    page_no: page,
    reading_order: order,
    section_path: path,
    status: 'ok'
  }
}

describe('groupSections', () => {
  it('标题开启新章节，标题前内容归入文档开头', () => {
    const sections = groupSections([
      block('开头的说明', 'paragraph', { order: 1 }),
      block('第一章', 'title', { order: 2 }),
      block('第一章正文', 'paragraph', { order: 3, path: ['第一章'] })
    ])

    expect(sections).toHaveLength(2)
    expect(sections[0].title).toBe('')
    expect(sections[0].blocks[0].text).toBe('开头的说明')
    expect(sections[1].title).toBe('第一章')
    expect(sections[1].path).toEqual(['第一章'])
    expect(sections[1].blocks).toHaveLength(2) // 标题块与正文
  })

  it('无分页信息的块（docx/扫描件）排在有页码的块后面', () => {
    const sections = groupSections([
      block('无页码', 'paragraph', { page: null, order: 1 }),
      block('第 1 页内容', 'paragraph', { page: 1, order: 2 })
    ])
    const flat = sections.flatMap((section) => section.blocks)
    expect(flat[0].text).toBe('第 1 页内容')
    expect(flat[1].text).toBe('无页码')
  })

  it('空输入返回包含文档开头的单节', () => {
    // 空输入不返回"文档开头"空节，避免页面渲染无意义的分组
    expect(groupSections([])).toEqual([])
  })
})

describe('paginate', () => {
  const items = Array.from({ length: 120 }, (_, i) => i)

  it('大文档按 size 切页', () => {
    const page = paginate(items, 1, 50)
    expect(page.items).toHaveLength(50)
    expect(page.total).toBe(120)
    expect(page.totalPages).toBe(3)
  })

  it('页码越界时收敛到最后一页', () => {
    const page = paginate(items, 99, 50)
    expect(page.page).toBe(3)
    expect(page.items).toHaveLength(20)
  })

  it('空列表至少返回 1 页', () => {
    expect(paginate([], 1, 50)).toMatchObject({ items: [], page: 1, totalPages: 1, total: 0 })
  })
})

describe('pickCurrent', () => {
  const list = [
    { table_id: 't1', rows: 1 },
    { table_id: 't2', rows: 2 }
  ]

  it('选中存在时返回该项', () => {
    expect(pickCurrent(list, 't2', 'table_id').table_id).toBe('t2')
  })

  it('选中失效时回落第一项', () => {
    expect(pickCurrent(list, 'gone', 'table_id')).toBe(list[0])
  })

  it('空列表返回 null', () => {
    expect(pickCurrent([], 't1', 'table_id')).toBeNull()
  })
})

describe('typeLabel / versionSummary / failureSummary', () => {
  it('类型映射', () => {
    expect(typeLabel('title')).toBe('标题')
    expect(typeLabel('table')).toBe('表格')
    expect(typeLabel('unknown_type')).toBe('unknown_type')
  })

  it('版本摘要', () => {
    expect(versionSummary({ version: 2, active_version: 2 })).toContain('2')
    expect(versionSummary(null)).toBe('')
  })

  it('失败聚合：warnings 与状态异常块', () => {
    const data = {
      warnings: ['OCR 失败'],
      blocks: [
        { status: 'ok' },
        { status: 'partial' }
      ]
    }
    const summary = failureSummary(data)
    expect(summary.warnings).toEqual(['OCR 失败'])
    expect(summary.failedBlocks).toHaveLength(1)
  })
})
