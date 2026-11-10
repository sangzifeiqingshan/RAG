<script setup>
defineProps({
  variant: { type: String, default: 'primary' },
  size: { type: String, default: 'md' },
  loading: { type: Boolean, default: false },
  disabled: { type: Boolean, default: false },
  block: { type: Boolean, default: false },
  type: { type: String, default: 'button' }
})
</script>

<template>
  <button
    :type="type"
    class="btn"
    :class="[`btn--${variant}`, `btn--${size}`, { 'btn--block': block, 'is-loading': loading }]"
    :disabled="disabled || loading"
  >
    <span v-if="loading" class="spinner" aria-hidden="true" />
    <slot />
  </button>
</template>

<style scoped>
/* 按钮像印刷品的落款：方角、细边、字距略开 */
.btn {
  position: relative;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  border: 1px solid transparent;
  border-radius: 0;
  font-weight: 500;
  letter-spacing: 0.06em;
  cursor: pointer;
  white-space: nowrap;
  transition: background var(--dur-2) var(--ease), border-color var(--dur-2) var(--ease),
    color var(--dur-2) var(--ease), transform var(--dur-1) var(--ease);
}
.btn:active:not(:disabled) {
  transform: translateY(1px);
}
.btn:disabled {
  cursor: not-allowed;
  opacity: 0.45;
}
.btn:focus-visible {
  outline: 1px solid var(--brand);
  outline-offset: 2px;
}

.btn--sm {
  height: 28px;
  padding: 0 11px;
  font-size: 12px;
}
.btn--md {
  height: 36px;
  padding: 0 18px;
  font-size: 13px;
}
.btn--lg {
  height: 44px;
  padding: 0 24px;
  font-size: 14px;
}
.btn--block {
  width: 100%;
}

.btn--primary {
  color: var(--ink-invert);
  background: var(--brand);
  border-color: var(--brand);
}
.btn--primary:hover:not(:disabled) {
  background: var(--brand-ink);
  border-color: var(--brand-ink);
}

.btn--subtle {
  background: transparent;
  border-color: var(--line-strong);
  color: var(--ink-1);
}
.btn--subtle:hover:not(:disabled) {
  border-color: var(--ink-2);
  background: var(--bg-sunken);
}

.btn--ghost {
  background: transparent;
  color: var(--ink-2);
}
.btn--ghost:hover:not(:disabled) {
  color: var(--ink-1);
  border-color: var(--line-strong);
}

.btn--danger {
  background: transparent;
  color: var(--danger);
  border-color: rgba(156, 59, 48, 0.4);
}
.btn--danger:hover:not(:disabled) {
  background: var(--danger-soft);
  border-color: var(--danger);
}

.spinner {
  width: 12px;
  height: 12px;
  border-radius: 0;
  border: 1.5px solid currentColor;
  border-top-color: transparent;
  animation: spin 0.7s linear infinite;
}
@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}
</style>
