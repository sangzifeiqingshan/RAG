<script setup>
import { onBeforeUnmount, watch } from 'vue'

const props = defineProps({
  open: { type: Boolean, default: false },
  title: { type: String, default: '' },
  width: { type: String, default: '440px' }
})
const emit = defineEmits(['close'])

const onKey = (event) => {
  if (event.key === 'Escape') emit('close')
}

watch(
  () => props.open,
  (open) => {
    if (open) window.addEventListener('keydown', onKey)
    else window.removeEventListener('keydown', onKey)
    document.body.style.overflow = open ? 'hidden' : ''
  }
)

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKey)
  document.body.style.overflow = ''
})
</script>

<template>
  <Teleport to="body">
    <Transition name="modal">
      <div v-if="open" class="mask" @click.self="emit('close')">
        <div class="panel" :style="{ maxWidth: width }" role="dialog" aria-modal="true">
          <header class="panel__head">
            <h3>{{ title }}</h3>
            <button class="close" aria-label="关闭" @click="emit('close')">✕</button>
          </header>
          <div class="panel__body">
            <slot />
          </div>
          <footer v-if="$slots.footer" class="panel__foot">
            <slot name="footer" />
          </footer>
        </div>
      </div>
    </Transition>
  </Teleport>
</template>

<style scoped>
.mask {
  position: fixed;
  inset: 0;
  z-index: 90;
  display: grid;
  place-items: center;
  padding: 20px;
  background: rgba(52, 42, 24, 0.26);
}
.panel {
  width: 100%;
  background: var(--bg-elevated);
  border: 1px solid var(--line-strong);
  border-radius: var(--r-md);
  box-shadow: var(--shadow-3);
  overflow: hidden;
}
.panel__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 16px;
  padding: 20px 24px 14px;
  border-bottom: 1px solid var(--line);
}
.panel__head h3 {
  font-family: var(--serif);
  font-size: 17px;
  font-weight: 600;
  letter-spacing: var(--track-mid);
  color: var(--ink-1);
}
.close {
  width: 26px;
  height: 26px;
  flex: none;
  border: none;
  border-radius: 0;
  background: transparent;
  color: var(--ink-3);
  font-size: 12px;
  cursor: pointer;
  transition: color var(--dur-1) var(--ease);
}
.close:hover {
  color: var(--brand);
}
.panel__body {
  padding: 18px 24px 22px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.panel__foot {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  padding: 14px 24px;
  background: var(--bg-sunken);
  border-top: 1px solid var(--line);
}

.modal-enter-active,
.modal-leave-active {
  transition: opacity var(--dur-2) var(--ease);
}
.modal-enter-active .panel,
.modal-leave-active .panel {
  transition: transform var(--dur-2) var(--ease-out), opacity var(--dur-2) var(--ease);
}
.modal-enter-from,
.modal-leave-to {
  opacity: 0;
}
.modal-enter-from .panel,
.modal-leave-to .panel {
  transform: translateY(8px);
  opacity: 0;
}
</style>
