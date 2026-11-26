// 文档结构预览接口（v2）：结构树 / 表格 / 图片。
// 后端默认返回 active_version 的数据；传 version 可做新旧解析对照。

import { api, seg } from '@/api/client'

function withVersion(path, version) {
  return version ? `${path}?version=${encodeURIComponent(version)}` : path
}

export function getStructure(docId, version) {
  return api.get(withVersion(`/documents/${seg(docId)}/structure`, version))
}

export function getTable(docId, tableId, version) {
  return api.get(withVersion(`/documents/${seg(docId)}/tables/${seg(tableId)}`, version))
}

export function rollbackVersion(docId, version) {
  return api.post(
    `/documents/${seg(docId)}/rollback?version=${encodeURIComponent(version)}`,
    {}
  )
}

export function getImage(docId, imageId, version) {
  return api.get(withVersion(`/documents/${seg(docId)}/images/${seg(imageId)}`, version))
}
