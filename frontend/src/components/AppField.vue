<script setup>
import { computed, ref, useId } from 'vue'

const props = defineProps({
  modelValue: { type: [String, Number], default: '' },
  label: { type: String, default: '' },
  type: { type: String, default: 'text' },
  placeholder: { type: String, default: '' },
  hint: { type: String, default: '' },
  error: { type: String, default: '' },
  autocomplete: { type: String, default: 'off' },
  maxlength: { type: Number, default: undefined },
  disabled: { type: Boolean, default: false }
})
const emit = defineEmits(['update:modelValue', 'enter'])

const uid = useId()
const focused = ref(false)
const inputEl = ref(null)

const value = computed({
  get: () => props.modelValue,
  set: (next) => emit('update:modelValue', next)
})

defineExpose({ focus: () => inputEl.value?.focus() })
</script>

<template>
  <label class="field" :class="{ 'is-focused': focused, 'has-error': error }">
    <span v-if="label" class="field__label">{{ label }}</span>
    <span class="field__box">
      <input
        ref="inputEl"
        v-model="value"
        :id="uid"
        :type="type"
        :placeholder="placeholder"
        :autocomplete="autocomplete"
        :maxlength="maxlength"
        :disabled="disabled"
        @focus="focused = true"
        @blur="focused = false"
        @keyup.enter="emit('enter')"
      />
      <slot name="suffix" />
    </span>
    <span v-if="error" class="field__msg field__msg--error">{{ error }}</span>
    <span v-else-if="hint" class="field__msg">{{ hint }}</span>
  </label>
</template>

<style scoped>
.field {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.field__label {
  font-size: 10px;
  font-weight: 600;
  letter-spacing: var(--track-mid);
  color: var(--ink-3);
}
/* 输入框只用一条底线，像在纸上填空 */
.field__box {
  display: flex;
  align-items: center;
  gap: 8px;
  height: 38px;
  padding: 0;
  background: transparent;
  border: none;
  border-bottom: 1px solid var(--line-strong);
  border-radius: 0;
  transition: border-color var(--dur-2) var(--ease);
}
.field.is-focused .field__box {
  border-bottom-color: var(--brand);
}
.field.has-error .field__box {
  border-bottom-color: var(--danger);
}
input {
  flex: 1;
  min-width: 0;
  height: 100%;
  border: none;
  outline: none;
  background: transparent;
  font-family: var(--serif);
  font-size: 15px;
  color: var(--ink-1);
}
input::placeholder {
  font-family: var(--font);
  font-size: 12.5px;
  letter-spacing: 0.02em;
  color: var(--ink-3);
}
input:disabled {
  color: var(--ink-3);
}
.field__msg {
  font-size: 11px;
  letter-spacing: 0.02em;
  color: var(--ink-3);
}
.field__msg--error {
  color: var(--danger);
}
</style>
