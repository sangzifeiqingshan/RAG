<script setup>
defineProps({
  title: { type: String, default: '这里还空着' },
  description: { type: String, default: '' },
  icon: { type: String, default: '◇' }
})
</script>

<template>
  <div class="empty">
    <div class="empty__icon">{{ icon }}</div>
    <p class="empty__title">{{ title }}</p>
    <p v-if="description" class="empty__desc">{{ description }}</p>
    <div v-if="$slots.default" class="empty__action">
      <slot />
    </div>
  </div>
</template>

<style scoped>
.empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  padding: 56px 24px;
  text-align: center;
}
/* 一个方框 + 一个衬线字符，像书页上的装饰符号 */
.empty__icon {
  display: grid;
  place-items: center;
  width: 44px;
  height: 44px;
  margin-bottom: 6px;
  border: 1px solid var(--line-strong);
  background: transparent;
  color: var(--brand);
  font-family: var(--serif);
  font-size: 19px;
}
.empty__title {
  font-family: var(--serif);
  font-size: 17px;
  font-weight: 600;
  letter-spacing: 0.06em;
  color: var(--ink-1);
}
.empty__desc {
  max-width: 380px;
  font-size: 12.5px;
  color: var(--ink-3);
  line-height: 1.75;
}
.empty__action {
  margin-top: 10px;
}
</style>
