<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { storeToRefs } from 'pinia'
import { ElMessage } from 'element-plus'
import { DataAnalysis, Collection, ChatLineSquare, List, Download, Setting, Moon, Sunny, Connection } from '@element-plus/icons-vue'
import { api, errorMessage } from '../api/client'
import { useAuthStore } from '../stores/auth'
import { useLiveStore } from '../stores/live'
import type { ProxyStatus, TelegramStatus } from '../types/api'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const live = useLiveStore()
const { connected } = storeToRefs(live)
const telegram = ref<TelegramStatus | null>(null)
const proxy = ref<ProxyStatus | null>(null)
const proxyChecking = ref(false)
const isDark = ref(false)
const THEME_KEY = 'tcm-theme'
const PROXY_POLL_INTERVAL_MS = 30000
let proxyTimer: number | undefined

const menu = [
  { path: '/dashboard', title: '仪表盘', icon: DataAnalysis },
  { path: '/channels', title: '频道管理', icon: Collection },
  { path: '/messages', title: '消息内容', icon: ChatLineSquare },
  { path: '/tasks', title: '同步任务', icon: List },
  { path: '/exports', title: '导出与下载', icon: Download },
  { path: '/settings', title: '系统设置', icon: Setting },
]
const apiMenu = [
  { path: '/api/groups', title: '分组' }, { path: '/api/review', title: '审核' },
  { path: '/api/items', title: '接口数据' }, { path: '/api/settings', title: '接口设置' },
  { path: '/api/clients', title: '访问凭证' }, { path: '/api/logs', title: '调用日志' },
  { path: '/api/docs', title: '接口文档' },
]
const activeMenu = () => route.path.startsWith('/api/') ? route.path : route.path.includes('/messages') ? '/messages' : `/${route.path.split('/')[1]}`

function syncThemeState(): void {
  isDark.value = document.documentElement.classList.contains('dark')
}
function toggleTheme(): void {
  isDark.value = !isDark.value
  document.documentElement.classList.toggle('dark', isDark.value)
  try { localStorage.setItem(THEME_KEY, isDark.value ? 'dark' : 'light') } catch { /* 忽略 */ }
}

async function refreshStatus(): Promise<void> {
  try { telegram.value = await api.telegramStatus() } catch { telegram.value = null }
}
async function refreshProxy(): Promise<void> {
  if (proxyChecking.value) return
  proxyChecking.value = true
  try { proxy.value = await api.proxyStatus() } catch { proxy.value = null }
  finally { proxyChecking.value = false }
}
const proxyLabel = computed(() => {
  const target = proxy.value?.source === 'none' ? '直连' : '代理'
  if (!proxy.value) return proxyChecking.value ? `${target} 检测中` : `${target} 状态未知`
  return `${target} ${proxy.value.available ? '可用' : '不可用'}`
})
const proxyTagType = computed<'success' | 'danger' | 'info'>(() => {
  if (!proxy.value) return 'info'
  return proxy.value.available ? 'success' : 'danger'
})
const proxyTooltip = computed(() => {
  if (!proxy.value) return proxyChecking.value ? '正在检测 Google 连通性…' : '无法获取代理状态，请检查后端服务'
  const lines: string[] = []
  if (proxy.value.source === 'settings') lines.push(`代理：${proxy.value.proxy_url}（来源：系统设置）`)
  else if (proxy.value.source === 'env') lines.push(`代理：${proxy.value.proxy_url}（来源：.env）`)
  else lines.push('未配置代理，当前使用直连')
  if (proxy.value.available) lines.push(`Google 连通正常${proxy.value.latency_ms != null ? `，耗时 ${proxy.value.latency_ms} ms` : ''}`)
  else lines.push(`Google 不可达${proxy.value.error ? `：${proxy.value.error}` : ''}`)
  lines.push('点击立即重新检测')
  return lines.join('\n')
})
async function logout(): Promise<void> {
  try { await auth.logout(); live.disconnect(); await router.push('/login') }
  catch (error) { ElMessage.error(errorMessage(error)) }
}
const onRefresh = () => { void refreshStatus(); void refreshProxy() }
const onProxyUpdated = () => { void refreshProxy() }
const onEvent = (event: Event) => { if ((event as CustomEvent).detail?.type === 'telegram.connection') void refreshStatus() }
onMounted(() => {
  syncThemeState()
  void refreshStatus()
  void refreshProxy()
  proxyTimer = window.setInterval(() => { void refreshProxy() }, PROXY_POLL_INTERVAL_MS)
  live.connect()
  window.addEventListener('tcm:refresh', onRefresh)
  window.addEventListener('tcm:event', onEvent)
  window.addEventListener('tcm:proxy-updated', onProxyUpdated)
})
onUnmounted(() => {
  if (proxyTimer !== undefined) window.clearInterval(proxyTimer)
  live.disconnect()
  window.removeEventListener('tcm:refresh', onRefresh)
  window.removeEventListener('tcm:event', onEvent)
  window.removeEventListener('tcm:proxy-updated', onProxyUpdated)
})
</script>

<template>
  <div class="app-shell">
    <aside class="sidebar" aria-label="主导航">
      <div class="brand">
<span class="brand-mark">T</span><span class="brand-title">Channel Manager</span>
</div>
      <el-menu :default-active="activeMenu()" :default-openeds="['/api']" router>
        <el-menu-item v-for="item in menu" :key="item.path" :index="item.path" :aria-label="item.title" :title="item.title">
          <el-icon><component :is="item.icon" /></el-icon><span class="nav-text">{{ item.title }}</span>
        </el-menu-item>
        <el-sub-menu index="/api">
          <template #title>
            <el-icon><Connection /></el-icon><span class="nav-text">API接口</span>
          </template>
          <el-menu-item v-for="item in apiMenu" :key="item.path" :index="item.path" :aria-label="item.title">
            {{ item.title }}
          </el-menu-item>
        </el-sub-menu>
      </el-menu>
      <div class="sidebar-foot">
本地频道管理平台
</div>
    </aside>
    <div class="main-column">
      <header class="topbar">
        <div class="topbar-title">
安全管理已授权账号的频道内容
</div>
        <div class="topbar-status">
          <el-tooltip placement="bottom">
            <template #content>
              <div style="white-space: pre-line">
                {{ proxyTooltip }}
              </div>
            </template>
            <el-tag :type="proxyTagType" size="small" style="cursor: pointer" @click="refreshProxy">
              {{ proxyLabel }}
            </el-tag>
          </el-tooltip>
          <el-tag :type="telegram?.authorized ? 'success' : 'warning'" size="small">
Telegram {{ telegram?.authorized ? '已授权' : '未连接' }}
</el-tag>
          <el-tag :type="connected ? 'success' : 'info'" size="small">
实时 {{ connected ? '在线' : '离线' }}
</el-tag>
          <el-tooltip :content="isDark ? '切换到浅色' : '切换到深色'" placement="bottom">
            <el-button circle :icon="isDark ? Sunny : Moon" aria-label="切换主题" @click="toggleTheme" />
          </el-tooltip>
          <el-button link @click="logout">
退出管理
</el-button>
        </div>
      </header>
      <main><RouterView /></main>
    </div>
  </div>
</template>
