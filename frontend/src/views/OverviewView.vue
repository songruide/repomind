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
      <h1>架构概览 · #{{ repoId }}</h1>
      <button class="btn" @click="router.push({ name: 'chat', params: { id: repoId } })">
        回到问答
      </button>
    </div>
    <p class="muted" style="margin-top: 8px">
      这里将展示：按目录聚合的模块依赖图、入口清单（路由 / CLI / main）、被引用最多的热点符号。
    </p>
    <div class="placeholder" style="margin-top: 16px">
      M1 产出 import 边后开始渲染，M3 完成界面。当前为 M0 骨架。
    </div>
  </section>
</template>
