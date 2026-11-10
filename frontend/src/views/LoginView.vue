<script setup>
import { reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AuthLayout from '@/layouts/AuthLayout.vue'
import AppButton from '@/components/AppButton.vue'
import AppField from '@/components/AppField.vue'
import CaptchaField from '@/components/CaptchaField.vue'
import { useAuthStore } from '@/stores/auth'
import { useToastStore } from '@/stores/toast'

const auth = useAuthStore()
const toast = useToastStore()
const router = useRouter()
const route = useRoute()

const form = reactive({ username: '', password: '', captcha_code: '' })
const captchaId = ref('')
const captchaRef = ref(null)
const errors = reactive({ username: '', password: '', captcha_code: '' })
const submitting = ref(false)

function validate() {
  errors.username = form.username.trim() ? '' : '请输入账号名称'
  errors.password = form.password ? '' : '请输入密码'
  errors.captcha_code = form.captcha_code.trim() ? '' : '请输入图形验证码'
  return !errors.username && !errors.password && !errors.captcha_code
}

async function submit() {
  if (submitting.value || !validate()) return
  submitting.value = true
  try {
    await auth.login({
      username: form.username.trim(),
      password: form.password,
      captcha_id: captchaId.value,
      captcha_code: form.captcha_code.trim()
    })
    toast.ok('登录成功')
    router.replace(route.query.redirect || { name: 'chat' })
  } catch (error) {
    toast.err(error.message)
    // 验证码一次性消费，失败后必须换一张
    captchaRef.value?.refresh()
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <AuthLayout title="欢迎回来" subtitle="使用账号名称与密码登录">
    <form class="form" @submit.prevent="submit">
      <AppField
        v-model="form.username"
        label="账号名称"
        placeholder="请输入账号名称"
        autocomplete="username"
        :error="errors.username"
        @enter="submit"
      />
      <AppField
        v-model="form.password"
        label="密码"
        type="password"
        placeholder="请输入密码"
        autocomplete="current-password"
        :error="errors.password"
        @enter="submit"
      />
      <CaptchaField
        ref="captchaRef"
        v-model="form.captcha_code"
        v-model:captcha-id="captchaId"
        :error="errors.captcha_code"
      />

      <AppButton type="submit" size="lg" block :loading="submitting">登录</AppButton>

      <p class="switch">
        还没有账号？
        <RouterLink :to="{ name: 'register' }">立即注册</RouterLink>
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
.switch {
  margin-top: 4px;
  text-align: center;
  font-size: 13px;
  color: var(--ink-3);
}
</style>
