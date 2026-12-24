import { createRouter, createWebHistory } from 'vue-router'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', redirect: '/repos' },
    { path: '/repos', name: 'repos', component: () => import('../views/ReposView.vue') },
    { path: '/repos/:id/chat', name: 'chat', component: () => import('../views/ChatView.vue') },
    {
      path: '/repos/:id/overview',
      name: 'overview',
      component: () => import('../views/OverviewView.vue'),
    },
    { path: '/eval', name: 'eval', component: () => import('../views/EvalView.vue') },
  ],
})

export default router
