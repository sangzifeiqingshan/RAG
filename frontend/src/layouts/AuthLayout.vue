<script setup>
defineProps({
  title: { type: String, default: '' },
  subtitle: { type: String, default: '' }
})
</script>

<template>
  <div class="auth">
    <aside class="auth__brand">
      <div class="mark">
        <span class="mark__seal">星</span>
        <span class="mark__text">星澜 · 知识库问答</span>
      </div>

      <h1>
        让企业的每一份文档<br />
        <em>都能被准确问出来</em>
      </h1>

      <hr class="hair" />

      <p class="lede">
        三路混合召回、交叉编码器精排、逐句引用溯源。答案有出处，拒绝也有理由。
      </p>

      <ul class="points">
        <li><span>01</span>稠密 + 稀疏 + BM25 三路召回，RRF 融合</li>
        <li><span>02</span>父子分块，小粒度检索、大上下文作答</li>
        <li><span>03</span>每条结论标注来源，可点击回跳原文</li>
      </ul>

      <p class="imprint">STARLAN KNOWLEDGE ARCHIVE · 2026</p>
    </aside>

    <main class="auth__panel">
      <div class="auth__card">
        <header class="auth__head">
          <p class="auth__eyebrow">账 号 登 录</p>
          <h2>{{ title }}</h2>
          <p v-if="subtitle">{{ subtitle }}</p>
        </header>
        <slot />
      </div>
      <p class="auth__foot">企业内容知识问答系统 · RAG 实战</p>
    </main>
  </div>
</template>

<style scoped>
/* 左页是扉页，右页是表单：一条发丝线分开，底纹是极淡的横格 */
.auth {
  position: relative;
  display: grid;
  grid-template-columns: minmax(0, 1.02fr) minmax(0, 0.98fr);
  min-height: 100vh;
  overflow: hidden;
  background-color: var(--bg);
  background-image: repeating-linear-gradient(
    to bottom,
    transparent 0 39px,
    rgba(120, 104, 78, 0.055) 39px 40px
  );
}

.auth__brand {
  position: relative;
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 20px;
  padding: 64px clamp(34px, 6vw, 96px);
  border-right: 1px solid var(--line-strong);
}
.mark {
  display: inline-flex;
  align-items: center;
  gap: 11px;
}
.mark__seal {
  display: grid;
  place-items: center;
  width: 30px;
  height: 30px;
  background: var(--brand);
  color: var(--ink-invert);
  font-family: var(--serif);
  font-size: 15px;
  line-height: 1;
}
.mark__text {
  font-size: 12px;
  font-weight: 600;
  letter-spacing: 0.2em;
  color: var(--ink-2);
}

.auth__brand h1 {
  font-family: var(--serif);
  font-size: clamp(27px, 3.2vw, 40px);
  line-height: 1.4;
  font-weight: 600;
  letter-spacing: 0.01em;
  color: var(--ink-1);
}
.auth__brand h1 em {
  font-style: normal;
  color: var(--brand);
}

.hair {
  width: 64px;
  height: 1px;
  margin: 2px 0;
  border: 0;
  background: var(--brand);
}

.lede {
  max-width: 420px;
  font-family: var(--serif);
  font-size: 15px;
  line-height: 1.95;
  color: var(--ink-2);
}

.points {
  display: flex;
  flex-direction: column;
  margin: 8px 0 0;
  padding: 0;
  list-style: none;
  border-top: 1px solid var(--line);
  max-width: 460px;
}
.points li {
  display: flex;
  align-items: baseline;
  gap: 14px;
  padding: 10px 0;
  border-bottom: 1px solid var(--line);
  font-size: 12.5px;
  color: var(--ink-2);
}
.points span {
  flex: none;
  font-family: var(--serif);
  font-size: 10px;
  letter-spacing: 0.08em;
  color: var(--brand);
}

.imprint {
  position: absolute;
  left: clamp(34px, 6vw, 96px);
  bottom: 34px;
  font-size: 9px;
  letter-spacing: 0.24em;
  color: var(--ink-3);
}

.auth__panel {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 20px;
  padding: 40px 24px;
}
/* 一张纸，不是一张浮起来的卡 */
.auth__card {
  width: 100%;
  max-width: 384px;
  padding: 34px 32px 30px;
  background: var(--bg-elevated);
  border: 1px solid var(--line-strong);
  border-radius: 0;
  box-shadow: none;
  animation: pop-in var(--dur-3) var(--ease-out);
}
.auth__head {
  margin-bottom: 24px;
  padding-bottom: 16px;
  border-bottom: 1px solid var(--line);
}
.auth__eyebrow {
  font-size: 9px;
  font-weight: 600;
  letter-spacing: var(--track-wide);
  color: var(--ink-3);
  margin-bottom: 10px;
}
.auth__head h2 {
  font-family: var(--serif);
  font-size: 22px;
  font-weight: 600;
  letter-spacing: 0.04em;
}
.auth__head p {
  margin-top: 7px;
  font-size: 12px;
  color: var(--ink-3);
  letter-spacing: 0.02em;
}
.auth__foot {
  font-size: 9.5px;
  letter-spacing: 0.18em;
  color: var(--ink-3);
}

@media (max-width: 900px) {
  .auth {
    grid-template-columns: 1fr;
    background-image: none;
  }
  .auth__brand {
    padding: 40px 26px 6px;
    gap: 14px;
    border-right: none;
    border-bottom: 1px solid var(--line-strong);
  }
  .auth__brand h1 {
    font-size: 25px;
  }
  .points,
  .lede,
  .hair,
  .imprint {
    display: none;
  }
  .auth__panel {
    padding: 24px 20px 48px;
  }
}
</style>
