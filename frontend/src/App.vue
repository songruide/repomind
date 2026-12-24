<script setup lang="ts">
import { RouterLink, RouterView } from 'vue-router'
</script>

<template>
  <div class="shell">
    <header class="topbar">
      <RouterLink to="/repos" class="brand">
        <span class="brand-mark">RM</span>
        <span class="brand-text">
          <strong>RepoMind</strong>
          <small>代码仓库理解 Agent</small>
        </span>
      </RouterLink>
      <nav class="nav">
        <RouterLink to="/repos" active-class="active">仓库</RouterLink>
        <RouterLink to="/eval" active-class="active">评测</RouterLink>
      </nav>
    </header>
    <main class="page">
      <RouterView />
    </main>
  </div>
</template>
