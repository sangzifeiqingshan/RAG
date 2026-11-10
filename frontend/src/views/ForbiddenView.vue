<script setup>
import { useRouter } from 'vue-router'

const router = useRouter()
</script>

<template>
  <div class="forbidden">
    <div class="forbidden__card">
      <p class="forbidden__code tnum">403</p>
      <h1 class="forbidden__title">没有访问权限</h1>
      <p class="forbidden__desc">当前账号的角色无权访问该页面，如需开通请联系管理员。</p>
      <button class="forbidden__btn" @click="router.push({ name: 'chat' })">返回对话</button>
    </div>
  </div>
</template>

<style scoped>
.forbidden {
  display: grid;
  place-items: center;
  height: 100%;
  padding: 24px;
}
.forbidden__card {
  text-align: center;
  max-width: 380px;
  padding: 40px 44px 36px;
  background: var(--bg-elevated);
  border: 1px solid var(--line);
}
.forbidden__code {
  font-family: var(--serif);
  font-size: 56px;
  line-height: 1;
  letter-spacing: var(--track-wide);
  color: var(--line-strong);
  margin: 0 0 18px;
}
.forbidden__title {
  font-size: 21px;
  font-weight: 600;
  letter-spacing: var(--track-mid);
  margin: 0 0 10px;
  color: var(--ink-1);
}
.forbidden__desc {
  font-family: var(--serif);
  font-size: 14px;
  color: var(--ink-2);
  line-height: 1.9;
  margin: 0 0 24px;
}
.forbidden__btn {
  height: 34px;
  padding: 0 22px;
  border: 1px solid var(--brand);
  border-radius: 0;
  background: var(--brand);
  color: var(--ink-invert);
  font-size: 12.5px;
  letter-spacing: var(--track-mid);
  cursor: pointer;
  transition: background var(--dur-2) var(--ease);
}
.forbidden__btn:hover {
  background: var(--brand-ink);
  border-color: var(--brand-ink);
}
</style>
