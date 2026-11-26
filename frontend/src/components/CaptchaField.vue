<script setup>
import { onMounted, ref } from 'vue'
import { api } from '@/api/client'
import AppField from '@/components/AppField.vue'

const props = defineProps({
  modelValue: { type: String, default: '' },
  captchaId: { type: String, default: '' },
  error: { type: String, default: '' }
})
const emit = defineEmits(['update:modelValue', 'update:captchaId'])

const image = ref('')
const loading = ref(false)
const failed = ref(false)

async function refresh() {
  loading.value = true
  failed.value = false
  try {
    const data = await api.get('/auth/captcha')
    image.value = data.image
    emit('update:captchaId', data.captcha_id)
    emit('update:modelValue', '')
  } catch {
    // 后端不可用（中间件没起 / 服务没就绪）时不要停在「加载中」，
    // 明确提示可点击重试，避免用户以为是页面卡住。
    image.value = ''
    failed.value = true
    emit('update:captchaId', '')
  } finally {
    loading.value = false
  }
}

onMounted(refresh)
defineExpose({ refresh })
</script>

<template>
  <div class="captcha">
    <AppField
      :model-value="props.modelValue"
      label="图形验证码"
      placeholder="输入右侧 4 位字符"
      :maxlength="8"
      :error="props.error"
      autocomplete="off"
      @update:model-value="emit('update:modelValue', $event)"
    />
    <button
      type="button"
      class="captcha__box"
      :class="{ 'is-loading': loading }"
      title="点击刷新验证码"
      @click="refresh"
    >
      <img v-if="image" :src="image" alt="图形验证码" />
      <span v-else class="captcha__hint" :class="{ 'is-failed': failed }">
        {{ failed ? '点击重试' : '加载中' }}
      </span>
    </button>
  </div>
</template>

<style scoped>
.captcha {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 124px;
  gap: 14px;
  align-items: end;
}
.captcha__box {
  height: 34px;
  padding: 0;
  border: 1px solid var(--line-strong);
  border-radius: 0;
  background: var(--bg-elevated);
  overflow: hidden;
  cursor: pointer;
  transition: border-color var(--dur-2) var(--ease);
}
.captcha__box:hover {
  border-color: var(--brand);
}
.captcha__box.is-loading {
  opacity: 0.55;
}
.captcha__box img {
  width: 100%;
  height: 100%;
  /* 后端出图 120×44，用 contain 保证字符不被裁掉 */
  object-fit: contain;
  display: block;
}
.captcha__hint {
  font-size: 11px;
  letter-spacing: var(--track-mid);
  color: var(--ink-3);
}
.captcha__hint.is-failed {
  color: var(--danger, #b4472f);
}
</style>
