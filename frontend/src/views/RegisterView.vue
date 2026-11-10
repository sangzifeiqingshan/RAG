<script setup>
import { computed, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import AuthLayout from '@/layouts/AuthLayout.vue'
import AppButton from '@/components/AppButton.vue'
import AppField from '@/components/AppField.vue'
import CaptchaField from '@/components/CaptchaField.vue'
import { useAuthStore } from '@/stores/auth'
import { useToastStore } from '@/stores/toast'

const auth = useAuthStore()
const toast = useToastStore()
const router = useRouter()

const form = reactive({
  username: '',
  password: '',
  confirm_password: '',
  captcha_code: ''
})
const captchaId = ref('')
const captchaRef = ref(null)
const errors = reactive({
  username: '',
  password: '',
  confirm_password: '',
  captcha_code: ''
})
const submitting = ref(false)

const strength = computed(() => {
  const value = form.password
  if (!value) return { level: 0, label: '' }
  let score = 0
  if (value.length >= 8) score += 1
  if (/[a-z]/i.test(value) && /\d/.test(value)) score += 1
  if (/[^a-z0-9]/i.test(value)) score += 1
  const labels = ['偏弱', '一般', '较强', '很强']
  return { level: score, label: labels[Math.min(score, 3)] }
})

const mismatch = computed(
  () => form.confirm_password && form.password !== form.confirm_password
)

function validate() {
  errors.username = ''
  errors.password = ''
  errors.confirm_password = ''
  errors.captcha_code = ''

  const name = form.username.trim()
  if (!name) errors.username = '请输入账号名称'
  else if (name.length < 3 || name.length > 32) errors.username = '账号名称需 3–32 个字符'

  if (!form.password) errors.password = '请输入密码'
  else if (form.password.length < 8) errors.password = '密码至少 8 位'

  if (!form.confirm_password) errors.confirm_password = '请再次输入密码'
  else if (form.password !== form.confirm_password) errors.confirm_password = '两次输入的密码不一致'

  if (!form.captcha_code.trim()) errors.captcha_code = '请输入图形验证码'

  return !Object.values(errors).some(Boolean)
}

async function submit() {
  if (submitting.value || !validate()) return
  submitting.value = true
  try {
    await auth.register({
      username: form.username.trim(),
      password: form.password,
      confirm_password: form.confirm_password,
      captcha_id: captchaId.value,
      captcha_code: form.captcha_code.trim()
    })
    toast.ok('注册成功，请登录')
    router.replace({ name: 'login' })
  } catch (error) {
    toast.err(error.message)
    captchaRef.value?.refresh()
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <AuthLayout title="创建账号" subtitle="注册后即可创建知识库并开始提问">
    <form class="form" @submit.prevent="submit">
      <AppField
        v-model="form.username"
        label="账号名称"
        placeholder="3–32 个字符"
        autocomplete="username"
        :maxlength="32"
        :error="errors.username"
      />
      <div class="pwd">
        <AppField
          v-model="form.password"
          label="密码"
          type="password"
          placeholder="至少 8 位"
          autocomplete="new-password"
          :error="errors.password"
        />
        <div v-if="form.password" class="meter">
          <span
            v-for="index in 3"
            :key="index"
            class="meter__bar"
            :class="{ 'is-on': index <= strength.level }"
          />
          <span class="meter__label">{{ strength.label }}</span>
        </div>
      </div>
      <AppField
        v-model="form.confirm_password"
        label="确认密码"
        type="password"
        placeholder="再次输入密码"
        autocomplete="new-password"
        :error="errors.confirm_password || (mismatch ? '两次输入的密码不一致' : '')"
      />
      <CaptchaField
        ref="captchaRef"
        v-model="form.captcha_code"
        v-model:captcha-id="captchaId"
        :error="errors.captcha_code"
      />

      <AppButton type="submit" size="lg" block :loading="submitting">注册</AppButton>

      <p class="switch">
        已有账号？
        <RouterLink :to="{ name: 'login' }">返回登录</RouterLink>
      </p>
    </form>
  </AuthLayout>
</template>

<style scoped>
.form {
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.pwd {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.meter {
  display: flex;
  align-items: center;
  gap: 5px;
}
.meter__bar {
  height: 2px;
  flex: 1;
  border-radius: 0;
  background: var(--line);
  transition: background var(--dur-2) var(--ease);
}
.meter__bar.is-on {
  background: var(--brand);
}
.meter__label {
  font-size: 10.5px;
  letter-spacing: var(--track-mid);
  color: var(--ink-3);
  min-width: 30px;
  text-align: right;
}
.switch {
  margin-top: 6px;
  text-align: center;
  font-family: var(--serif);
  font-size: 13px;
  color: var(--ink-3);
}
</style>
