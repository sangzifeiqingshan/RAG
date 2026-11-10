<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { api } from '@/api/client'
import AppButton from '@/components/AppButton.vue'
import EmptyState from '@/components/EmptyState.vue'
import AppShell from '@/layouts/AppShell.vue'
import { useToastStore } from '@/stores/toast'

const toast = useToastStore()

const SOURCE_META = {
  rag: { label: '知识库检索', color: 'var(--brand)' },
  faq: { label: '问答对', color: 'var(--ok)' },
  cache: { label: '语义缓存', color: 'var(--brand-2)' },
  general: { label: '通用兜底', color: 'var(--warn)' },
  chitchat: { label: '闲聊', color: 'var(--ink-3)' },
  refuse: { label: '拒答', color: 'var(--danger)' }
}

const RANGES = [
  { days: 7, label: '近 7 天' },
  { days: 14, label: '近 14 天' },
  { days: 30, label: '近 30 天' }
]

const days = ref(7)
const data = ref(null)
const kbRows = ref([])
const loading = ref(true)

const isEmpty = computed(() => !loading.value && (data.value?.total || 0) === 0)

function pct(value) {
  return `${((value || 0) * 100).toFixed(1)}%`
}

function ms(value) {
  if (!value) return '—'
  return value >= 1000 ? `${(value / 1000).toFixed(2)}s` : `${value}ms`
}

const sources = computed(() =>
  (data.value?.by_source || []).map((item) => ({
    ...item,
    ...(SOURCE_META[item.source] || { label: item.source, color: 'var(--ink-3)' })
  }))
)

const latencyRows = computed(() => {
  const end = data.value?.latency || { avg: 0, p50: 0, p95: 0 }
  const ret = data.value?.retrieval_latency || { avg: 0, p50: 0, p95: 0 }
  const first = data.value?.first_token_latency || { avg: 0, p50: 0, p95: 0 }
  const max = Math.max(end.p95, ret.p95, first.p95, 1)
  return [
    { name: '端到端', ...end, pct: (end.p95 / max) * 100 },
    { name: '首字', ...first, pct: (first.p95 / max) * 100 },
    { name: '检索段', ...ret, pct: (ret.p95 / max) * 100 }
  ]
})

// 每日柱状图：总量柱 + 底部拒答叠色，坐标在 viewBox 内手算
const chart = computed(() => {
  const rows = data.value?.daily || []
  const W = 720
  const H = 210
  const padT = 14
  const padB = 26
  const step = rows.length ? W / rows.length : W
  const barW = Math.max(8, Math.min(34, step * 0.46))
  const max = Math.max(1, ...rows.map((row) => row.total))
  const inner = H - padT - padB
  const bars = rows.map((row, index) => {
    const height = (inner * row.total) / max
    const refusedH = row.total ? (height * row.refused) / row.total : 0
    return {
      ...row,
      x: step * index + (step - barW) / 2,
      y: H - padB - height,
      w: barW,
      h: height,
      refusedY: H - padB - refusedH,
      refusedH,
      label: row.date.slice(5),
      showLabel: index === 0 || index === rows.length - 1 || index === Math.floor(rows.length / 2)
    }
  })
  return { W, H, padB, padT, max, bars, step }
})

async function load() {
  loading.value = true
  try {
    const [summary, byKb] = await Promise.all([
      api.get(`/metrics/summary?days=${days.value}`),
      api.get(`/metrics/kbs?days=${days.value}`)
    ])
    data.value = summary
    kbRows.value = byKb
  } catch (error) {
    toast.err(error.message)
  } finally {
    loading.value = false
  }
}

watch(days, load)
onMounted(load)
</script>

<template>
  <AppShell>
    <div class="page">
      <header class="page__head">
        <div>
          <h1>运行指标</h1>
          <p>每次问答落一条事件，这里看通道构成、拒答率与耗时分布</p>
        </div>
        <div class="head__actions">
          <div class="tabs">
            <button
              v-for="item in RANGES"
              :key="item.days"
              type="button"
              class="tab"
              :class="{ 'is-on': days === item.days }"
              @click="days = item.days"
            >
              {{ item.label }}
            </button>
          </div>
          <AppButton variant="ghost" size="sm" :loading="loading" @click="load">刷新</AppButton>
        </div>
      </header>

      <div v-if="loading && !data" class="skeleton">
        <div v-for="n in 4" :key="n" class="skeleton__card" />
      </div>

      <EmptyState
        v-else-if="isEmpty"
        title="还没有数据"
        description="去对话页问几个问题，指标会自动出现在这里"
        icon="◔"
      />

      <template v-else-if="data">
        <section class="kpis">
          <article class="kpi card">
            <p class="kpi__label">问答总量</p>
            <p class="kpi__value">{{ data.total }}</p>
            <p class="kpi__hint">近 {{ data.days }} 天累计</p>
          </article>
          <article class="kpi card">
            <p class="kpi__label">快通道占比</p>
            <p class="kpi__value">{{ pct(data.fast_ratio) }}</p>
            <p class="kpi__hint">缓存与问答对命中 {{ data.fast_hits }} 次</p>
          </article>
          <article class="kpi card">
            <p class="kpi__label">拒答率</p>
            <p class="kpi__value" :class="{ 'is-warn': data.refusal_rate > 0.15 }">
              {{ pct(data.refusal_rate) }}
            </p>
            <p class="kpi__hint">拒答 {{ data.refused }} 次 · 未溯源 {{ data.unsourced }} 次</p>
          </article>
          <article class="kpi card">
            <p class="kpi__label">P95 时延</p>
            <p class="kpi__value">{{ ms(data.latency.p95) }}</p>
            <p class="kpi__hint">首字 P95 {{ ms(data.first_token_latency.p95) }}</p>
          </article>
        </section>

        <section class="card block">
          <div class="block__head">
            <h2>通道分布</h2>
            <span class="muted">平均引用覆盖率 {{ pct(data.avg_coverage) }}</span>
          </div>
          <div class="stack">
            <span
              v-for="item in sources"
              :key="item.source"
              class="stack__seg"
              :style="{ width: `${item.ratio * 100}%`, background: item.color }"
              :title="`${item.label} ${item.count} 次`"
            />
          </div>
          <ul class="legend">
            <li v-for="item in sources" :key="item.source">
              <i :style="{ background: item.color }" />
              <span>{{ item.label }}</span>
              <strong>{{ item.count }}</strong>
              <em>{{ pct(item.ratio) }}</em>
            </li>
          </ul>
        </section>

        <div class="cols">
          <section class="card block">
            <div class="block__head">
              <h2>每日问答量</h2>
              <span class="muted">柱内深色为拒答</span>
            </div>
            <svg class="chart" :viewBox="`0 0 ${chart.W} ${chart.H}`" role="img" aria-label="每日问答量柱状图">
              <line
                v-for="tick in [0, 0.5, 1]"
                :key="tick"
                :x1="0"
                :x2="chart.W"
                :y1="chart.H - chart.padB - (chart.H - chart.padT - chart.padB) * tick"
                :y2="chart.H - chart.padB - (chart.H - chart.padT - chart.padB) * tick"
                stroke="var(--line)"
                stroke-width="1"
              />
              <g v-for="bar in chart.bars" :key="bar.date">
                <rect
                  :x="bar.x"
                  :y="bar.y"
                  :width="bar.w"
                  :height="Math.max(bar.h, bar.total ? 2 : 0)"
                  rx="0"
                  fill="var(--brand)"
                  opacity="0.28"
                />
                <rect
                  v-if="bar.refusedH > 0"
                  :x="bar.x"
                  :y="bar.refusedY"
                  :width="bar.w"
                  :height="bar.refusedH"
                  rx="0"
                  fill="var(--danger)"
                  opacity="0.75"
                />
                <text
                  v-if="bar.showLabel"
                  :x="bar.x + bar.w / 2"
                  :y="chart.H - 8"
                  font-size="11"
                  fill="var(--ink-3)"
                  text-anchor="middle"
                >
                  {{ bar.label }}
                </text>
                <text
                  v-if="bar.total"
                  :x="bar.x + bar.w / 2"
                  :y="bar.y - 5"
                  font-size="10.5"
                  fill="var(--ink-3)"
                  text-anchor="middle"
                >
                  {{ bar.total }}
                </text>
              </g>
              <text :x="0" :y="chart.padT - 2" font-size="11" fill="var(--ink-3)">{{ chart.max }}</text>
            </svg>
          </section>

          <section class="card block">
            <div class="block__head">
              <h2>时延分布</h2>
              <span class="muted">条长按 P95 归一</span>
            </div>
            <div class="lat">
              <div v-for="row in latencyRows" :key="row.name" class="lat__row">
                <span class="lat__name">{{ row.name }}</span>
                <div class="lat__track">
                  <div class="lat__fill" :style="{ width: `${row.pct}%` }" />
                </div>
                <span class="lat__val">P50 {{ ms(row.p50) }} · P95 {{ ms(row.p95) }}</span>
              </div>
            </div>
            <dl class="facts">
              <div>
                <dt>端到端均值</dt>
                <dd>{{ ms(data.latency.avg) }}</dd>
              </div>
              <div>
                <dt>首字均值</dt>
                <dd>{{ ms(data.first_token_latency.avg) }}</dd>
              </div>
              <div>
                <dt>检索均值</dt>
                <dd>{{ ms(data.retrieval_latency.avg) }}</dd>
              </div>
              <div>
                <dt>出字耗时</dt>
                <dd>{{ ms(Math.max(data.latency.avg - data.first_token_latency.avg, 0)) }}</dd>
              </div>
            </dl>
          </section>
        </div>

        <section class="card block">
          <div class="block__head">
            <h2>按知识库</h2>
            <span class="muted">一次问答挂多个库时各计一次</span>
          </div>
          <table v-if="kbRows.length" class="kbtable">
            <thead>
              <tr>
                <th>知识库</th>
                <th class="num">问答量</th>
                <th class="num">问答对命中</th>
                <th class="num">拒答</th>
                <th class="num">覆盖率</th>
                <th class="num">P95</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="row in kbRows" :key="row.kb_id">
                <td class="kbtable__name">{{ row.kb_name }}</td>
                <td class="num">{{ row.total }}</td>
                <td class="num">
                  {{ row.faq_hits }}<em>{{ pct(row.faq_ratio) }}</em>
                </td>
                <td class="num" :class="{ 'is-warn': row.refusal_rate > 0.15 }">
                  {{ row.refused }}<em>{{ pct(row.refusal_rate) }}</em>
                </td>
                <td class="num">{{ pct(row.avg_coverage) }}</td>
                <td class="num">{{ ms(row.latency.p95) }}</td>
              </tr>
            </tbody>
          </table>
          <p v-else class="muted">还没有可归属到知识库的问答</p>
        </section>

        <div class="cols cols--even">
          <section class="card block">
            <div class="block__head">
              <h2>高频问题</h2>
              <span class="muted">含所有通道</span>
            </div>
            <ol v-if="data.top_questions.length" class="tops">
              <li v-for="(item, index) in data.top_questions" :key="item.question">
                <span class="tops__rank">{{ index + 1 }}</span>
                <span class="tops__text">{{ item.question }}</span>
                <span class="tops__bar">
                  <i :style="{ width: `${(item.count / data.top_questions[0].count) * 100}%` }" />
                </span>
                <span class="tops__count">{{ item.count }}</span>
              </li>
            </ol>
            <p v-else class="muted">暂无提问记录</p>
          </section>

          <section class="card block">
            <div class="block__head">
              <h2>建议补成问答对</h2>
              <span class="muted">走了大模型，说明没命中</span>
            </div>
            <ol v-if="data.faq_candidates.length" class="tops">
              <li v-for="(item, index) in data.faq_candidates" :key="item.question">
                <span class="tops__rank">{{ index + 1 }}</span>
                <span class="tops__text">{{ item.question }}</span>
                <span class="tops__bar">
                  <i
                    class="is-alt"
                    :style="{ width: `${(item.count / data.faq_candidates[0].count) * 100}%` }"
                  />
                </span>
                <span class="tops__count">{{ item.count }}</span>
              </li>
            </ol>
            <p v-else class="muted">没有待补充的问题</p>
          </section>
        </div>
      </template>
    </div>
  </AppShell>
</template>

<style scoped>
.page {
  height: 100%;
  overflow-y: auto;
  padding: 32px 34px 46px;
}
.page__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  padding-bottom: 15px;
  border-bottom: 1px solid var(--line);
  max-width: 1180px;
  margin: 0 auto 20px;
}
.page__head h1 {
  font-size: 22px;
  font-weight: 600;
  letter-spacing: var(--track-mid);
}
.page__head p {
  margin-top: 4px;
  font-size: 13px;
  color: var(--ink-3);
}
.head__actions {
  display: flex;
  align-items: center;
  gap: 10px;
}
.tabs {
  display: inline-flex;
  gap: 0;
  border: 1px solid var(--line-strong);
  border-radius: 0;
  overflow: hidden;
}
.tab {
  height: 28px;
  padding: 0 14px;
  border: 0;
  border-left: 1px solid var(--line);
  border-radius: 0;
  background: transparent;
  font-size: 12px;
  letter-spacing: var(--track-mid);
  color: var(--ink-3);
  cursor: pointer;
  transition: background var(--dur-2) var(--ease), color var(--dur-2) var(--ease);
}
.tab:first-child {
  border-left: 0;
}
.tab:hover {
  background: rgba(251, 248, 241, 0.8);
  color: var(--ink-1);
}
.tab.is-on {
  background: var(--brand);
  color: var(--ink-invert);
}

.kpis {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 14px;
  max-width: 1180px;
  margin: 0 auto 16px;
}
.kpi {
  padding: 16px 18px;
}
.kpi__label {
  font-size: 12px;
  letter-spacing: var(--track-mid);
  color: var(--ink-3);
}
.kpi__value {
  margin-top: 8px;
  font-size: 26px;
  font-weight: 600;
  letter-spacing: 0;
  font-variant-numeric: tabular-nums;
}
.kpi__value.is-warn {
  color: var(--danger);
}
.kpi__hint {
  margin-top: 6px;
  font-size: 12px;
  color: var(--ink-3);
}

.block {
  max-width: 1180px;
  margin: 0 auto 16px;
  padding: 18px 20px 20px;
}
.block__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 14px;
}
.block__head h2 {
  font-size: 14.5px;
  font-weight: 600;
}
.muted {
  font-size: 12px;
  color: var(--ink-3);
}

.stack {
  display: flex;
  height: 10px;
  border-radius: 0;
  overflow: hidden;
  background: var(--bg-sunken);
}
.stack__seg {
  height: 100%;
}
.legend {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 18px;
  margin-top: 14px;
}
.legend li {
  display: flex;
  align-items: center;
  gap: 7px;
  font-size: 12.5px;
  color: var(--ink-2);
}
.legend i {
  width: 9px;
  height: 9px;
  border-radius: 0;
}
.legend strong {
  font-weight: 600;
  color: var(--ink-1);
  font-variant-numeric: tabular-nums;
}
.legend em {
  font-style: normal;
  color: var(--ink-3);
  font-variant-numeric: tabular-nums;
}

.cols {
  display: grid;
  grid-template-columns: minmax(0, 1.6fr) minmax(0, 1fr);
  gap: 16px;
  max-width: 1180px;
  margin: 0 auto;
}
.cols .block {
  max-width: none;
  margin: 0 0 16px;
}
.cols--even {
  grid-template-columns: repeat(2, minmax(0, 1fr));
}
.chart {
  width: 100%;
  height: auto;
  display: block;
}

.lat {
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.lat__row {
  display: grid;
  grid-template-columns: 52px minmax(0, 1fr) auto;
  align-items: center;
  gap: 10px;
}
.lat__name {
  font-size: 12.5px;
  color: var(--ink-2);
}
.lat__track {
  height: 8px;
  border-radius: var(--r-pill);
  background: var(--bg-sunken);
  overflow: hidden;
}
.lat__fill {
  height: 100%;
  border-radius: var(--r-pill);
  background: var(--brand);
}
.lat__val {
  font-size: 12px;
  color: var(--ink-3);
  font-variant-numeric: tabular-nums;
}
.facts {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 10px;
  margin-top: 20px;
  padding-top: 16px;
  border-top: 1px solid var(--line);
}
.facts dt {
  font-size: 12px;
  color: var(--ink-3);
}
.facts dd {
  margin-top: 4px;
  font-size: 16px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

.tops {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.tops li {
  display: grid;
  grid-template-columns: 22px minmax(0, 1fr) 120px 40px;
  align-items: center;
  gap: 10px;
}
.tops__rank {
  font-size: 12px;
  color: var(--ink-3);
  font-variant-numeric: tabular-nums;
}
.tops__text {
  font-size: 13px;
  color: var(--ink-1);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.tops__bar {
  height: 6px;
  border-radius: var(--r-pill);
  background: var(--bg-sunken);
  overflow: hidden;
}
.tops__bar i {
  display: block;
  height: 100%;
  background: var(--brand);
  opacity: 0.55;
}
.tops__bar i.is-alt {
  background: var(--warn);
  opacity: 0.6;
}
.tops__count {
  font-size: 12.5px;
  color: var(--ink-2);
  text-align: right;
  font-variant-numeric: tabular-nums;
}

.kbtable {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}
.kbtable th,
.kbtable td {
  padding: 9px 10px;
  border-bottom: 1px solid var(--line);
  text-align: left;
}
.kbtable th {
  font-size: 12px;
  font-weight: 500;
  color: var(--ink-3);
  white-space: nowrap;
}
.kbtable tbody tr:last-child td {
  border-bottom: 0;
}
.kbtable tbody tr:hover {
  background: var(--bg-sunken);
}
.kbtable .num {
  text-align: right;
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}
.kbtable__name {
  max-width: 340px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-weight: 500;
  color: var(--ink-1);
}
.kbtable em {
  margin-left: 6px;
  font-style: normal;
  font-size: 11.5px;
  color: var(--ink-3);
}
.kbtable .is-warn {
  color: var(--danger);
}
.kbtable .is-warn em {
  color: var(--danger);
  opacity: 0.75;
}

.skeleton {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 14px;
  max-width: 1180px;
  margin: 0 auto;
}
.skeleton__card {
  height: 106px;
  border-radius: var(--r-lg);
  background: var(--bg-sunken);
  animation: pulse 1.2s ease-in-out infinite;
}
@keyframes pulse {
  0%,
  100% {
    opacity: 1;
  }
  50% {
    opacity: 0.55;
  }
}

@media (max-width: 960px) {
  .kpis {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .cols {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
