// 结构预览页组件测试：mock API，覆盖加载/错误/空数据/分页/章节树/表格/图片/OCR/版本切换。

import { describe, expect, it, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia } from 'pinia'
import DocStructureView from './DocStructureView.vue'
import { getStructure } from '@/api/structure'

vi.mock('@/api/structure', () => ({
  getStructure: vi.fn(),
  rollbackVersion: vi.fn()
}))

vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { kbId: 'kb1', docId: 'd1' } }),
  useRouter: () => ({ push: vi.fn() })
}))

function fullData() {
  const blocks = [
    { block_id: 'd:p1:h1', block_type: 'title', text: '差旅制度', text_preview: '差旅制度', page_no: 1, reading_order: 1, section_path: [], status: 'ok' },
    { block_id: 'd:p1:t1', block_type: 'table', text: '职级 | 标准', text_preview: '职级 | 标准', page_no: 1, reading_order: 2, section_path: ['差旅制度'], status: 'ok' },
    { block_id: 'd:p1:i1', block_type: 'image', text: '', text_preview: '', page_no: 1, reading_order: 3, section_path: ['差旅制度'], status: 'ok' }
  ]
  return {
    doc_id: 'd1',
    filename: 'policy.pdf',
    file_type: 'pdf',
    page_count: 2,
    parser: 'pdf_layout@2.0.0',
    version: 2,
    active_version: 2,
    warnings: ['有 1 张图片未生成描述'],
    counts: { blocks: 3, tables: 1, images: 1 },
    blocks,
    tables: [
      {
        table_id: 'd:p1:t1',
        caption: '住宿标准',
        page_no: 1,
        headers: [['职级', '标准']],
        rows: [['员工', '300元']],
        row_count: 1,
        col_count: 2,
        structure_confidence: 0.9,
        retrieval_text: '表格主题：住宿标准'
      }
    ],
    images: [
      {
        image_id: 'd:p1:i1',
        image_path: 'data/images/aa/x.png',
        image_hash: 'hash1',
        vision_description: '三步审批流程图',
        vision_model: 'qwen3-vl-plus',
        ocr_text: '申请 审批 退款',
        ocr_confidence: 0.9,
        is_decorative: false,
        status: 'ok'
      }
    ],
    sections: []
  }
}

function emptyData() {
  const data = fullData()
  return { ...data, counts: { blocks: 0, tables: 0, images: 0 }, blocks: [], tables: [], images: [] }
}

async function mountView() {
  const wrapper = mount(DocStructureView, {
    global: {
      plugins: [createPinia()],
      stubs: { AppShell: { template: '<div><slot /></div>' } }
    }
  })
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  vi.clearAllMocks()
})

describe('DocStructureView', () => {
  it('渲染版本摘要、计数与结构块（章节树）', async () => {
    getStructure.mockResolvedValue(fullData())
    const wrapper = await mountView()

    const text = wrapper.text()
    expect(text).toContain('policy.pdf')
    expect(text).toContain('版本 2（active 2）')
    expect(text).toContain('块 3')
    expect(text).toContain('章节：')
    expect(text).toContain('差旅制度')
    // 章节树按钮来自 flatSections
    const treeNodes = wrapper.findAll('.tree__node')
    expect(treeNodes.length).toBeGreaterThan(0)
    wrapper.unmount()
  })

  it('失败原因（warnings）展示', async () => {
    getStructure.mockResolvedValue(fullData())
    const wrapper = await mountView()
    expect(wrapper.find('.warnings').text()).toContain('有 1 张图片未生成描述')
    wrapper.unmount()
  })

  it('大文档分页：61 块 → 2 页，可翻页', async () => {
    const data = fullData()
    const many = Array.from({ length: 61 }, (_, i) => ({
      block_id: `b${i}`,
      block_type: 'paragraph',
      text: `第 ${i} 段`,
      text_preview: `第 ${i} 段`,
      page_no: 1,
      reading_order: i + 10,
      section_path: ['差旅制度'],
      status: 'ok'
    }))
    data.blocks = [...data.blocks, ...many]
    data.counts.blocks = data.blocks.length
    getStructure.mockResolvedValue(data)

    const wrapper = await mountView()
    expect(wrapper.text()).toContain('共 64 块')

    const next = wrapper.findAll('button').find((button) => button.text().includes('下一页'))
    expect(next).toBeTruthy()
    await next.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('第 2 / 2 页')
    wrapper.unmount()
  })

  it('点击表格块切换到表格 tab 并渲染行列', async () => {
    getStructure.mockResolvedValue(fullData())
    const wrapper = await mountView()

    const tableBlock = wrapper.findAll('.blocks .block').at(1)
    expect(tableBlock.text()).toContain('表格')
    await tableBlock.trigger('click')
    await flushPromises()

    expect(wrapper.find('.grid').exists()).toBe(true)
    expect(wrapper.find('.grid').text()).toContain('员工')
    expect(wrapper.find('.grid').text()).toContain('300元')
    expect(wrapper.text()).toContain('结构置信度')
    wrapper.unmount()
  })

  it('图片 tab 展示视觉描述与 OCR', async () => {
    getStructure.mockResolvedValue(fullData())
    const wrapper = await mountView()

    await wrapper.findAll('.tab').find((t) => t.text() === '图片').trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('三步审批流程图')
    expect(wrapper.text()).toContain('申请 审批 退款')
    wrapper.unmount()
  })

  it('版本切换：按版本刷新携带 version 参数', async () => {
    getStructure.mockResolvedValue(fullData())
    const wrapper = await mountView()

    const input = wrapper.find('input.version')
    await input.setValue('1')
    const refresh = wrapper.findAll('button').find((button) => button.text().includes('按版本刷新'))
    await refresh.trigger('click')
    await flushPromises()

    expect(getStructure).toHaveBeenLastCalledWith('d1', 1)
    wrapper.unmount()
  })

  it('空数据展示空状态', async () => {
    getStructure.mockResolvedValue(emptyData())
    const wrapper = await mountView()
    await wrapper.findAll('.tab').find((t) => t.text() === '表格').trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('还没有解析结构')
    wrapper.unmount()
  })

  it('接口失败展示错误且不白屏', async () => {
    getStructure.mockRejectedValue(new Error('接口不可用'))
    const wrapper = await mountView()
    await flushPromises()

    expect(wrapper.text()).toContain('没有拿到结构数据')
    wrapper.unmount()
  })

  it('加载中状态', async () => {
    let resolve
    getStructure.mockReturnValue(new Promise((r) => (resolve = r)))
    const wrapper = mount(DocStructureView, {
      global: { plugins: [createPinia()], stubs: { AppShell: { template: '<div><slot /></div>' } } }
    })
    await flushPromises()
    expect(wrapper.text()).toContain('加载中')
    resolve(fullData())
    await flushPromises()
    expect(wrapper.text()).toContain('policy.pdf')
    wrapper.unmount()
  })
})


describe('DocStructureView 回滚入口', () => {
  it('版本与 active_version 相同时禁用回滚按钮', async () => {
    const { getStructure } = await import('@/api/structure')
    getStructure.mockResolvedValue(fullData())  // active_version = 2
    const wrapper = await mountView()
    const input = wrapper.find('input.version')
    await input.setValue('2')
    await flushPromises()

    const rollbackBtn = wrapper.findAll('button').find((b) => b.text().includes('回滚到此版本'))
    expect(rollbackBtn.attributes('disabled')).toBeDefined()
    wrapper.unmount()
  })

  it('不同版本时启用回滚并调用 API 后重新加载', async () => {
    const { rollbackVersion } = await import('@/api/structure')
    const { getStructure } = await import('@/api/structure')
    getStructure.mockResolvedValue(fullData())  // active_version = 2
    rollbackVersion.mockResolvedValue({ doc_id: 'd1', active_version: 1, changed: true })

    const wrapper = await mountView()
    const input = wrapper.find('input.version')
    await input.setValue('1')
    await flushPromises()

    const rollbackBtn = wrapper.findAll('button').find((b) => b.text().includes('回滚到此版本'))
    expect(rollbackBtn.attributes('disabled')).toBeUndefined()
    await rollbackBtn.trigger('click')
    await flushPromises()
    expect(rollbackVersion).toHaveBeenCalledWith('d1', 1)
    expect(getStructure).toHaveBeenLastCalledWith('d1', 1)
    wrapper.unmount()
  })
})
