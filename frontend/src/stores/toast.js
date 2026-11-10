import { defineStore } from 'pinia'

let seq = 0

export const useToastStore = defineStore('toast', {
  state: () => ({ items: [] }),
  actions: {
    push(message, type = 'info', ttl = 3200) {
      const id = ++seq
      this.items.push({ id, message, type })
      window.setTimeout(() => this.dismiss(id), ttl)
      return id
    },
    ok(message) {
      return this.push(message, 'ok')
    },
    err(message) {
      return this.push(message, 'danger', 4200)
    },
    info(message) {
      return this.push(message, 'info')
    },
    dismiss(id) {
      this.items = this.items.filter((item) => item.id !== id)
    }
  }
})
