<script setup>
import { useToastStore } from '@/stores/toast'

const toast = useToastStore()
</script>

<template>
  <Teleport to="body">
    <div class="host">
      <TransitionGroup name="toast">
        <div
          v-for="item in toast.items"
          :key="item.id"
          class="toast"
          :class="`toast--${item.type}`"
          @click="toast.dismiss(item.id)"
        >
          <span class="dot" />
          <span>{{ item.message }}</span>
        </div>
      </TransitionGroup>
    </div>
  </Teleport>
</template>

<style scoped>
.host {
  position: fixed;
  top: 22px;
  left: 50%;
  transform: translateX(-50%);
  z-index: 120;
  display: flex;
  flex-direction: column;
  gap: 8px;
  pointer-events: none;
}
.toast {
  display: flex;
  align-items: center;
  gap: 10px;
  max-width: 460px;
  padding: 10px 18px 10px 14px;
  border-radius: 0;
  background: var(--bg-elevated);
  border: 1px solid var(--line-strong);
  border-left: 2px solid var(--brand);
  box-shadow: var(--shadow-3);
  font-size: 13px;
  letter-spacing: var(--track-tight);
  color: var(--ink-1);
  pointer-events: auto;
  cursor: pointer;
}
.dot {
  width: 5px;
  height: 5px;
  border-radius: 0;
  background: var(--brand);
  flex: none;
  transform: rotate(45deg);
}
.toast--ok {
  border-left-color: var(--ok);
}
.toast--ok .dot {
  background: var(--ok);
}
.toast--danger {
  border-left-color: var(--danger);
}
.toast--danger .dot {
  background: var(--danger);
}

.toast-enter-active,
.toast-leave-active {
  transition: opacity var(--dur-2) var(--ease), transform var(--dur-2) var(--ease-out);
}
.toast-enter-from {
  opacity: 0;
  transform: translateY(-8px);
}
.toast-leave-to {
  opacity: 0;
  transform: translateY(-4px);
}
</style>
