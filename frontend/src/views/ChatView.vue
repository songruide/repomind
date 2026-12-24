<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'

const route = useRoute()
const router = useRouter()
const repoId = computed(() => String(route.params.id ?? ''))
</script>

<template>
  <section class="panel">
    <div class="row" style="justify-content: space-between">
      <h1>仓库问答 · #{{ repoId }}</h1>
      <button class="btn" @click="router.push({ name: 'overview', params: { id: repoId } })">
        查看架构概览
      </button>
    </div>
    <p class="muted" style="margin-top: 8px">
      这里将展示：流式回答 + 右侧证据面板（点击跳转并高亮行）+ Agent 执行轨迹。
    </p>
    <div class="placeholder" style="margin-top: 16px">
      M2 接入 Agent 循环与引用校验，M3 完成界面。当前为 M0 骨架。
    </div>
  </section>
</template>
