<script setup lang="ts">
import { onMounted, ref } from 'vue'

import { fetchHealth, type HealthResponse } from '../api/client'

const health = ref<HealthResponse | null>(null)
const error = ref('')
const loading = ref(true)
const source = ref('')

onMounted(async () => {
  try {
    health.value = await fetchHealth()
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e)
  } finally {
    loading.value = false
  }
})
</script>

<template>
  <section class="hero">
    <div>
      <h1>把仓库交给 RepoMind</h1>
      <p class="muted">
        输入一个本地路径或 Git 地址，建立符号级索引后，用自然语言问「这个功能是怎么跑通的」，
        每条结论都附可点击的 <code>文件:行号</code> 证据。
      </p>
    </div>
    <div class="panel add-repo">
      <label for="repo-source" class="label">仓库地址 / 本地路径</label>
      <div class="row">
        <input
          id="repo-source"
          v-model="source"
          class="input"
          placeholder="例如 D:\\projects\\my-app 或 https://github.com/user/repo"
          :disabled="true"
        />
        <button class="btn primary" :disabled="true">开始索引</button>
      </div>
      <p class="muted hint">M1 接入索引管线后开放；当前为 M0 骨架。</p>
    </div>
  </section>

  <section class="grid-2">
    <div class="panel">
      <div class="row" style="justify-content: space-between">
        <h2>后端状态</h2>
        <span v-if="loading" class="badge">检查中…</span>
        <span v-else-if="health" class="badge ok">已连接</span>
        <span v-else class="badge warn">未连接</span>
      </div>
      <div v-if="health" class="status-list">
        <div class="kv"><span>服务</span><span>{{ health.app }} v{{ health.version }}</span></div>
        <div class="kv"><span>数据库</span><span>{{ health.db }}</span></div>
        <div class="kv"><span>FTS5 全文索引</span><span>{{ health.fts5 ? '就绪' : '缺失' }}</span></div>
        <div class="kv"><span>已建表</span><span>{{ health.tables.length }} 张</span></div>
      </div>
      <p v-else class="muted">{{ error || '无法连接后端，请先启动 FastAPI 服务。' }}</p>
    </div>

    <div class="panel">
      <h2>路线图</h2>
      <ul class="roadmap">
        <li class="done"><strong>M0</strong> 脚手架与数据模型 <span class="badge ok">已完成</span></li>
        <li class="done"><strong>M1</strong> 符号级索引 + 混合检索 <span class="badge ok">已完成</span></li>
        <li class="done"><strong>M2</strong> Agent 问答 + 引用校验 <span class="badge ok">已完成</span></li>
        <li><strong>M3</strong> 前端四页（问答 / 证据面板 / 概览）</li>
        <li><strong>M4</strong> 评测集与消融对比</li>
      </ul>
    </div>
  </section>
</template>

<style scoped>
.hero {
  display: grid;
  gap: 16px;
  margin-bottom: 16px;
}

.hero p {
  margin-top: 6px;
  max-width: 720px;
}

.add-repo .label {
  display: block;
  font-size: 12px;
  color: var(--muted);
  margin-bottom: 6px;
}

.hint {
  margin-top: 8px;
  font-size: 12px;
}

.status-list {
  margin-top: 6px;
}

.roadmap {
  list-style: none;
  margin: 12px 0 0;
  padding: 0;
  display: grid;
  gap: 8px;
}

.roadmap li {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--muted);
}

.roadmap li strong {
  color: var(--ink);
  width: 26px;
}

.roadmap li.done {
  color: var(--ink);
}

code {
  background: var(--brand-soft);
  color: var(--brand);
  padding: 0 4px;
  border-radius: 4px;
  font-size: 12px;
}
</style>
