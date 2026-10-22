<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api, errorMessage, type ApiClientInput, type ApiItemInput } from '../api/client'
import type { ApiAccessLog, ApiClient, ApiGroup, ApiItem, Channel, Page, PublicApiSettings, ReviewMessage } from '../types/api'

const route = useRoute()
const section = computed(() => String(route.params.section || 'groups'))
const names: Record<string, string> = { groups: '分组', review: '审核', items: '接口数据', settings: '接口设置', clients: '访问凭证', logs: '调用日志', docs: '接口文档' }
const busy = ref(false)
const groups = ref<ApiGroup[]>([])
const channels = ref<Channel[]>([])
const selectedChannel = ref('')
const review = ref<Page<ReviewMessage>>({ items: [], total: 0, page: 1, page_size: 30 })
const selectedReview = ref<ReviewMessage[]>([])
const reviewStatus = ref('pending')
const reviewType = ref('')
const reviewDates = ref<[string, string] | null>(null)
const reviewGroups = ref<number[]>([])
const approvalOpen = ref(false)
const approvalMessage = ref<ReviewMessage | null>(null)
const approval = ref({ title: '', summary: '', tags: '' })
const items = ref<Page<ApiItem>>({ items: [], total: 0, page: 1, page_size: 30 })
const itemGroup = ref<number | null>(null)
const itemType = ref('')
const itemQuery = ref('')
const itemOpen = ref(false)
const editingItem = ref<ApiItem | null>(null)
const itemForm = ref({ title: '', summary: '', text: '', tags: '', links: '', content_time: '', group_ids: [] as number[] })
const groupOpen = ref(false)
const editingGroup = ref<ApiGroup | null>(null)
const groupForm = ref({ name: '', slug: '', description: '', enabled: true })
const settings = ref<PublicApiSettings>({ enabled: false, token_ttl_minutes: 10, rate_limit_per_minute: 60, log_retention_days: 30 })
const clients = ref<ApiClient[]>([])
const clientOpen = ref(false)
const editingClient = ref<ApiClient | null>(null)
const clientForm = ref({ name: '', group_ids: [] as number[], origins: '', enabled: true })
const issuedKey = ref('')
const keyOpen = ref(false)
const logs = ref<Page<ApiAccessLog>>({ items: [], total: 0, page: 1, page_size: 30 })

function dateParams(range: [string, string] | null): Record<string, string> {
  if (!range) return {}
  return { date_from: new Date(`${range[0]}T00:00:00`).toISOString(), date_to: new Date(`${range[1]}T23:59:59`).toISOString() }
}
function splitList(value: string): string[] { return value.split(/[,\n]/).map(part => part.trim()).filter(Boolean) }
function localInput(value: string): string {
  const date = new Date(value)
  const offset = date.getTimezoneOffset() * 60000
  return new Date(date.getTime() - offset).toISOString().slice(0, 16)
}
async function run(task: () => Promise<void>): Promise<void> {
  busy.value = true
  try { await task() } catch (error) { ElMessage.error(errorMessage(error)) }
  finally { busy.value = false }
}
async function loadGroups(): Promise<void> { groups.value = await api.apiGroups() }
async function loadChannels(): Promise<void> {
  channels.value = (await api.channels({ page: 1, page_size: 100 })).items
  if (!selectedChannel.value && channels.value.length) selectedChannel.value = channels.value[0]!.telegram_chat_id
}
async function loadReview(page = review.value.page): Promise<void> {
  if (!selectedChannel.value) { review.value = { items: [], total: 0, page: 1, page_size: 30 }; return }
  review.value = await api.reviewQueue({ channel_id: selectedChannel.value, page, page_size: 30,
    status: reviewStatus.value, ...(reviewType.value ? { type: reviewType.value } : {}), ...dateParams(reviewDates.value) })
  selectedReview.value = []
}
async function loadItems(page = items.value.page): Promise<void> {
  items.value = await api.apiItems({ page, page_size: 30, ...(itemGroup.value ? { group_id: itemGroup.value } : {}),
    ...(itemType.value ? { type: itemType.value } : {}), ...(itemQuery.value ? { q: itemQuery.value } : {}) })
}
async function loadLogs(page = logs.value.page): Promise<void> { logs.value = await api.apiLogs({ page, page_size: 30 }) }
async function downloadReviewMedia(message: ReviewMessage): Promise<void> {
  await run(async () => { await api.downloadMedia(selectedChannel.value, message.message_id); ElMessage.success('下载任务已创建') })
}
async function loadSection(): Promise<void> {
  await run(async () => {
    if (['groups', 'review', 'items', 'clients'].includes(section.value)) await loadGroups()
    if (section.value === 'review') { await loadChannels(); await loadReview(1) }
    if (section.value === 'items') await loadItems(1)
    if (section.value === 'settings') settings.value = await api.publicApiSettings()
    if (section.value === 'clients') clients.value = await api.apiClients()
    if (section.value === 'logs') logs.value = await api.apiLogs({ page: 1, page_size: 30 })
  })
}
watch(section, () => { void loadSection() })
onMounted(() => { void loadSection() })

function editGroup(group?: ApiGroup): void {
  editingGroup.value = group || null
  groupForm.value = group ? { name: group.name, slug: group.slug, description: group.description, enabled: group.enabled }
    : { name: '', slug: '', description: '', enabled: true }
  groupOpen.value = true
}
async function saveGroup(): Promise<void> {
  await run(async () => {
    if (editingGroup.value) await api.updateApiGroup(editingGroup.value.id, groupForm.value)
    else await api.createApiGroup(groupForm.value)
    groupOpen.value = false
    await loadGroups()
    ElMessage.success('分组已保存')
  })
}
function openApproval(message?: ReviewMessage): void {
  approvalMessage.value = message || null
  approval.value = { title: message?.text.split('\n').find(Boolean)?.trim().slice(0, 200) || '', summary: message?.text.slice(0, 240) || '', tags: '' }
  approvalOpen.value = true
}
async function approve(): Promise<void> {
  const messages = approvalMessage.value ? [approvalMessage.value] : selectedReview.value
  if (!messages.length || !reviewGroups.value.length) { ElMessage.warning('请选择消息和分组'); return }
  await run(async () => {
    await api.reviewAction('approve', { channel_id: selectedChannel.value,
      message_ids: messages.map(message => message.message_id), group_ids: reviewGroups.value,
      ...(approvalMessage.value ? { title: approval.value.title || undefined, summary: approval.value.summary, tags: splitList(approval.value.tags) } : {}) })
    approvalOpen.value = false
    await loadReview()
    await loadGroups()
    ElMessage.success('已发布')
  })
}
async function decide(action: 'reject' | 'restore', selected?: ReviewMessage): Promise<void> {
  const messages = selected ? [selected] : selectedReview.value
  if (!messages.length) { ElMessage.warning('请选择消息'); return }
  await run(async () => {
    await api.reviewAction(action, { channel_id: selectedChannel.value, message_ids: messages.map(message => message.message_id) })
    await loadReview()
    await loadGroups()
    ElMessage.success(action === 'reject' ? '已驳回并下架' : '已恢复待审核')
  })
}
function editItem(item?: ApiItem): void {
  editingItem.value = item || null
  itemForm.value = item ? { title: item.title, summary: item.summary, text: item.text, tags: item.tags.join(', '),
    links: item.links.join('\n'), content_time: localInput(item.content_time), group_ids: [...item.group_ids] }
    : { title: '', summary: '', text: '', tags: '', links: '', content_time: localInput(new Date().toISOString()),
      group_ids: itemGroup.value ? [itemGroup.value] : [] }
  itemOpen.value = true
}
async function saveItem(): Promise<void> {
  if (!itemForm.value.group_ids.length) { ElMessage.warning('请选择分组'); return }
  const body: ApiItemInput = { title: itemForm.value.title, summary: itemForm.value.summary, text: itemForm.value.text,
    tags: splitList(itemForm.value.tags), links: splitList(itemForm.value.links),
    content_time: new Date(itemForm.value.content_time).toISOString(), group_ids: itemForm.value.group_ids }
  await run(async () => {
    if (editingItem.value) await api.updateApiItem(editingItem.value.id, body)
    else await api.createApiItem(body)
    itemOpen.value = false
    await loadItems()
    await loadGroups()
    ElMessage.success('接口数据已保存')
  })
}
async function removeItem(item: ApiItem): Promise<void> {
  const groupId = itemGroup.value
  if (!groupId) return
  try { await ElMessageBox.confirm('将内容从当前分组移除？最后一个分组被移除时，发布记录也会删除。', '移除内容', { type: 'warning' }) }
  catch { return }
  await run(async () => { await api.removeApiItemGroup(item.id, groupId); await loadItems(); await loadGroups() })
}
async function saveSettings(): Promise<void> {
  await run(async () => { settings.value = await api.savePublicApiSettings(settings.value); ElMessage.success('接口设置已保存') })
}
function editClient(client?: ApiClient): void {
  editingClient.value = client || null
  clientForm.value = client ? { name: client.name, group_ids: [...client.group_ids], origins: client.allowed_origins.join('\n'), enabled: client.enabled }
    : { name: '', group_ids: [], origins: '', enabled: true }
  clientOpen.value = true
}
async function saveClient(): Promise<void> {
  const body: ApiClientInput = { name: clientForm.value.name, group_ids: clientForm.value.group_ids,
    allowed_origins: splitList(clientForm.value.origins) }
  await run(async () => {
    const result = editingClient.value ? await api.updateApiClient(editingClient.value.id, { ...body, enabled: clientForm.value.enabled })
      : await api.createApiClient(body)
    clientOpen.value = false
    clients.value = await api.apiClients()
    if (result.api_key) { issuedKey.value = result.api_key; keyOpen.value = true }
    else ElMessage.success('凭证已保存，现有浏览器令牌已撤销')
  })
}
async function rotateClient(client: ApiClient): Promise<void> {
  try { await ElMessageBox.confirm(`轮换“${client.name}”的密钥？旧密钥和令牌会立即失效。`, '轮换密钥', { type: 'warning' }) }
  catch { return }
  await run(async () => { const result = await api.rotateApiClient(client.id); issuedKey.value = result.api_key || ''; keyOpen.value = true })
}
function closeKey(): void { keyOpen.value = false; issuedKey.value = '' }
async function copyKey(): Promise<void> {
  try { await navigator.clipboard.writeText(issuedKey.value); ElMessage.success('已复制') }
  catch { ElMessage.error('复制失败') }
}
const groupName = (id: number): string => groups.value.find(group => group.id === id)?.name || String(id)
const currentGroup = computed(() => groups.value.find(group => group.id === itemGroup.value))
</script>

<template>
  <div class="page api-page">
    <div class="page-heading">
<div><h1>API接口 · {{ names[section] || section }}</h1></div>
      <el-button v-if="section !== 'docs'" :loading="busy" @click="loadSection">
刷新
</el-button>
    </div>
    <nav class="api-section-nav" aria-label="API接口子菜单">
      <RouterLink v-for="(name, key) in names" :key="key" :to="`/api/${key}`" :class="{ active: section === key }">
        {{ name }}
      </RouterLink>
    </nav>

    <template v-if="section === 'groups'">
      <div class="toolbar">
<el-button type="primary" @click="editGroup()">
新建分组
</el-button>
</div>
      <section class="panel">
<el-table :data="groups" empty-text="暂无分组">
        <el-table-column prop="name" label="名称" min-width="150" /><el-table-column prop="slug" label="接口标识" min-width="170" />
        <el-table-column prop="item_count" label="数据量" width="100" /><el-table-column prop="description" label="备注" min-width="180" />
        <el-table-column label="状态" width="90">
<template #default="{ row }">
<el-tag :type="row.enabled ? 'success' : 'info'">
{{ row.enabled ? '启用' : '停用' }}
</el-tag>
</template>
</el-table-column>
        <el-table-column label="操作" width="100">
<template #default="{ row }">
<el-button link type="primary" @click="editGroup(row)">
编辑
</el-button>
</template>
</el-table-column>
      </el-table>
</section>
    </template>

    <template v-else-if="section === 'review'">
      <div class="toolbar api-filters">
        <el-select v-model="selectedChannel" placeholder="选择频道" filterable @change="loadReview(1)">
<el-option v-for="channel in channels" :key="channel.telegram_chat_id" :label="channel.title" :value="channel.telegram_chat_id" />
</el-select>
        <el-select v-model="reviewStatus" @change="loadReview(1)">
<el-option label="待审核" value="pending" /><el-option label="需复审" value="changed" /><el-option label="已发布" value="approved" /><el-option label="已驳回" value="rejected" /><el-option label="全部" value="all" />
</el-select>
        <el-select v-model="reviewType" clearable placeholder="全部类型" @change="loadReview(1)">
<el-option label="文本" value="text" /><el-option label="图片" value="image" /><el-option label="视频" value="video" /><el-option label="文档" value="document" />
</el-select>
        <el-date-picker v-model="reviewDates" type="daterange" value-format="YYYY-MM-DD" range-separator="至" start-placeholder="开始日期" end-placeholder="结束日期" @change="loadReview(1)" />
      </div>
      <div class="toolbar">
<el-select v-model="reviewGroups" multiple collapse-tags placeholder="发布到分组">
<el-option v-for="group in groups.filter(group => group.enabled)" :key="group.id" :label="group.name" :value="group.id" />
</el-select>
        <el-button type="primary" :disabled="!selectedReview.length" @click="openApproval()">
批量发布 ({{ selectedReview.length }})
</el-button>
        <el-button :disabled="!selectedReview.length" @click="decide('reject')">
批量驳回
</el-button>
        <el-button :disabled="!selectedReview.length" @click="decide('restore')">
恢复待审核
</el-button>
      </div>
      <section class="panel">
<el-table :data="review.items" row-key="message_id" @selection-change="(rows: ReviewMessage[]) => selectedReview = rows">
        <el-table-column type="selection" width="48" /><el-table-column label="消息" min-width="300">
<template #default="{ row }">
<div class="api-message-title">
{{ row.text?.split('\n').find(Boolean) || '（无文字内容）' }}
</div><div class="mono">
#{{ row.message_id }} · {{ new Date(row.message_date).toLocaleString() }}
</div>
</template>
</el-table-column>
        <el-table-column label="类型" width="100">
<template #default="{ row }">
{{ row.media_type || '文本' }}
</template>
</el-table-column>
        <el-table-column label="审核" width="100">
<template #default="{ row }">
<el-tag :type="row.status === 'changed' ? 'warning' : row.status === 'approved' ? 'success' : 'info'">
{{ { pending: '待审核', approved: '已发布', rejected: '已驳回', changed: '需复审' }[row.status as ReviewMessage['status']] }}
</el-tag>
</template>
</el-table-column>
        <el-table-column label="附件" width="130">
<template #default="{ row }">
<template v-if="row.media_type">
<a v-if="row.media_ready" :href="api.mediaUrl(selectedChannel, row.message_id)" target="_blank" rel="noopener">预览文件</a><el-button v-else link type="primary" @click="downloadReviewMedia(row)">
下载附件
</el-button>
</template><span v-else>—</span>
</template>
</el-table-column>
        <el-table-column label="操作" width="180">
<template #default="{ row }">
<el-button link type="primary" :disabled="!!row.media_type && !row.media_ready" @click="openApproval(row)">
{{ row.status === 'changed' ? '复审' : '审核发布' }}
</el-button><el-button link @click="decide('reject', row)">
驳回
</el-button>
</template>
</el-table-column>
      </el-table><div class="pagination">
<el-pagination :current-page="review.page" :page-size="30" :total="review.total" layout="total, prev, pager, next" @current-change="loadReview" />
</div>
</section>
    </template>

    <template v-else-if="section === 'items'">
      <div class="toolbar api-filters">
<el-select v-model="itemGroup" clearable placeholder="全部分组" @change="loadItems(1)">
<el-option v-for="group in groups" :key="group.id" :label="`${group.name} (${group.item_count})`" :value="group.id" />
</el-select>
        <el-select v-model="itemType" clearable placeholder="全部类型" @change="loadItems(1)">
<el-option label="文本" value="text" /><el-option label="图片" value="image" /><el-option label="视频" value="video" /><el-option label="文档" value="document" />
</el-select>
        <el-input v-model="itemQuery" placeholder="搜索标题" clearable @keyup.enter="loadItems(1)" @clear="loadItems(1)" />
        <el-button @click="loadItems(1)">
筛选
</el-button><el-button type="primary" @click="editItem()">
手动新增
</el-button>
      </div>
      <section class="panel">
<el-table :data="items.items" empty-text="暂无发布内容">
        <el-table-column prop="title" label="标题" min-width="220" /><el-table-column label="分组" min-width="180">
<template #default="{ row }">
{{ row.group_ids.map(groupName).join('、') }}
</template>
</el-table-column>
        <el-table-column prop="type" label="类型" width="90" /><el-table-column label="内容时间" min-width="170">
<template #default="{ row }">
{{ new Date(row.content_time).toLocaleString() }}
</template>
</el-table-column>
        <el-table-column label="操作" width="150">
<template #default="{ row }">
<el-button link type="primary" @click="editItem(row)">
编辑
</el-button><el-button link type="danger" :disabled="!itemGroup" @click="removeItem(row)">
从{{ currentGroup?.name || '当前分组' }}移除
</el-button>
</template>
</el-table-column>
      </el-table><div class="pagination">
<el-pagination :current-page="items.page" :page-size="30" :total="items.total" layout="total, prev, pager, next" @current-change="loadItems" />
</div>
</section>
    </template>

    <template v-else-if="section === 'settings'">
<section class="panel api-form-panel">
<el-form label-position="top">
      <el-form-item label="对外接口">
<el-switch v-model="settings.enabled" active-text="启用" inactive-text="关闭" />
</el-form-item>
      <el-form-item label="浏览器令牌有效期（分钟）">
<el-input-number v-model="settings.token_ttl_minutes" :min="1" :max="60" />
</el-form-item>
      <el-form-item label="每客户端每分钟请求上限">
<el-input-number v-model="settings.rate_limit_per_minute" :min="1" :max="10000" />
</el-form-item>
      <el-form-item label="调用日志保留天数">
<el-input-number v-model="settings.log_retention_days" :min="1" :max="365" />
</el-form-item>
      <el-button type="primary" :loading="busy" @click="saveSettings">
保存设置
</el-button>
    </el-form>
</section>
</template>

    <template v-else-if="section === 'clients'">
<div class="toolbar">
<el-button type="primary" @click="editClient()">
创建凭证
</el-button>
</div>
      <section class="panel">
<el-table :data="clients" empty-text="暂无访问凭证">
        <el-table-column prop="name" label="客户端" min-width="150" /><el-table-column label="授权分组" min-width="170">
<template #default="{ row }">
{{ row.group_ids.map(groupName).join('、') }}
</template>
</el-table-column>
        <el-table-column label="网页来源" min-width="210">
<template #default="{ row }">
{{ row.allowed_origins.join('、') }}
</template>
</el-table-column>
        <el-table-column label="状态" width="90">
<template #default="{ row }">
<el-tag :type="row.enabled ? 'success' : 'info'">
{{ row.enabled ? '启用' : '停用' }}
</el-tag>
</template>
</el-table-column>
        <el-table-column label="操作" width="150">
<template #default="{ row }">
<el-button link type="primary" @click="editClient(row)">
编辑
</el-button><el-button link @click="rotateClient(row)">
轮换密钥
</el-button>
</template>
</el-table-column>
      </el-table>
</section>
</template>

    <template v-else-if="section === 'logs'">
<section class="panel">
<el-table :data="logs.items" empty-text="暂无调用记录">
      <el-table-column label="时间" min-width="170">
<template #default="{ row }">
{{ new Date(row.created_at).toLocaleString() }}
</template>
</el-table-column>
      <el-table-column prop="client_name" label="客户端" min-width="160" /><el-table-column prop="group_slug" label="分组" min-width="130" /><el-table-column prop="status_code" label="状态码" width="100" /><el-table-column prop="duration_ms" label="耗时 (ms)" width="110" />
    </el-table><div class="pagination">
<el-pagination :current-page="logs.page" :page-size="30" :total="logs.total" layout="total, prev, pager, next" @current-change="loadLogs" />
</div>
</section>
</template>

    <template v-else-if="section === 'docs'">
<section class="api-docs">
      <h2>服务端换取浏览器令牌</h2><p>长期密钥只保存在外部网站服务端。由服务端调用：</p>
      <pre>POST /api/v1/public/tokens
X-API-Key: &lt;长期密钥&gt;
Content-Type: application/json

{"group_slugs":["resources"],"origin":"https://example.com"}</pre>
      <h2>查询分组内容</h2><p>浏览器把短期令牌放在内存中，用 Authorization 头请求：</p>
      <pre>GET /api/v1/public/resources?date_from=2026-01-01T00:00:00Z&amp;date_to=2026-02-01T00:00:00Z&amp;type=image&amp;page=1&amp;page_size=30
Authorization: Bearer &lt;短期令牌&gt;</pre>
      <p>类型支持 text、image、video、document；时间须包含时区。结果按内容发布时间倒序，单页最多 100 条。</p>
      <h2>下载已审核附件</h2><p>有附件的记录包含 media.download_path。用管理系统的 API 根地址解析相对路径，再使用同一短期令牌 fetch，并将响应转为 Blob 显示或下载。图片标签和普通下载链接无法携带 Authorization 头。</p>
      <pre>const mediaUrl = new URL(item.media.download_path, API_BASE)
const response = await fetch(mediaUrl, {
  headers: { Authorization: `Bearer ${token}` }
})
const blob = await response.blob()</pre>
      <p>密钥轮换、客户端停用或分组停用会立即阻止后续访问。外部站点须通过 HTTPS 代理访问后端。</p>
    </section>
</template>

    <el-dialog v-model="groupOpen" :title="editingGroup ? '编辑分组' : '新建分组'" width="min(500px, 94vw)">
<el-form label-position="top">
      <el-form-item label="名称">
<el-input v-model="groupForm.name" maxlength="120" />
</el-form-item>
      <el-form-item label="接口标识">
<el-input v-model="groupForm.slug" :disabled="!!editingGroup" placeholder="resources" maxlength="64" />
</el-form-item>
      <el-form-item label="备注">
<el-input v-model="groupForm.description" type="textarea" />
</el-form-item>
      <el-form-item v-if="editingGroup" label="状态">
<el-switch v-model="groupForm.enabled" active-text="启用" inactive-text="停用" />
</el-form-item>
    </el-form><template #footer>
<el-button @click="groupOpen = false">
取消
</el-button><el-button type="primary" :loading="busy" @click="saveGroup">
保存
</el-button>
</template>
</el-dialog>

    <el-dialog v-model="approvalOpen" :title="approvalMessage ? '审核发布' : '批量发布'" width="min(620px, 94vw)">
<div v-if="approvalMessage" class="api-preview">
<p>{{ approvalMessage.text || '（无文字内容）' }}</p><a v-if="approvalMessage.media_ready" :href="api.mediaUrl(selectedChannel, approvalMessage.message_id)" target="_blank" rel="noopener">预览附件</a>
</div>
      <el-form v-if="approvalMessage" label-position="top">
<el-form-item label="标题">
<el-input v-model="approval.title" maxlength="200" />
</el-form-item><el-form-item label="摘要">
<el-input v-model="approval.summary" type="textarea" :rows="3" maxlength="1000" />
</el-form-item><el-form-item label="标签（逗号分隔）">
<el-input v-model="approval.tags" />
</el-form-item>
</el-form>
      <p>发布到：{{ reviewGroups.map(groupName).join('、') || '未选择分组' }}</p>
      <template #footer>
<el-button @click="approvalOpen = false">
取消
</el-button><el-button type="primary" :loading="busy" @click="approve">
确认发布
</el-button>
</template>
</el-dialog>

    <el-dialog v-model="itemOpen" :title="editingItem ? '编辑接口数据' : '手动新增'" width="min(650px, 94vw)">
<el-form label-position="top">
      <el-form-item label="标题">
<el-input v-model="itemForm.title" maxlength="200" />
</el-form-item><el-form-item label="摘要">
<el-input v-model="itemForm.summary" type="textarea" :rows="2" />
</el-form-item>
      <el-form-item label="正文">
<el-input v-model="itemForm.text" type="textarea" :rows="6" />
</el-form-item><el-form-item label="标签（逗号分隔）">
<el-input v-model="itemForm.tags" />
</el-form-item>
      <el-form-item label="HTTPS 链接（每行一条）">
<el-input v-model="itemForm.links" type="textarea" :rows="2" />
</el-form-item>
      <el-form-item label="内容发布时间">
<el-date-picker v-model="itemForm.content_time" type="datetime" value-format="YYYY-MM-DDTHH:mm" />
</el-form-item>
      <el-form-item label="分组">
<el-select v-model="itemForm.group_ids" multiple>
<el-option v-for="group in groups" :key="group.id" :label="group.name" :value="group.id" />
</el-select>
</el-form-item>
    </el-form><template #footer>
<el-button @click="itemOpen = false">
取消
</el-button><el-button type="primary" :loading="busy" @click="saveItem">
保存
</el-button>
</template>
</el-dialog>

    <el-dialog v-model="clientOpen" :title="editingClient ? '编辑凭证' : '创建凭证'" width="min(550px, 94vw)">
<el-form label-position="top">
      <el-form-item label="客户端名称">
<el-input v-model="clientForm.name" maxlength="120" />
</el-form-item>
      <el-form-item label="授权分组">
<el-select v-model="clientForm.group_ids" multiple>
<el-option v-for="group in groups.filter(group => group.enabled)" :key="group.id" :label="group.name" :value="group.id" />
</el-select>
</el-form-item>
      <el-form-item label="允许的网页来源（每行一个 HTTPS Origin）">
<el-input v-model="clientForm.origins" type="textarea" :rows="3" placeholder="https://example.com" />
</el-form-item>
      <el-form-item v-if="editingClient" label="状态">
<el-switch v-model="clientForm.enabled" active-text="启用" inactive-text="停用" />
</el-form-item>
    </el-form><template #footer>
<el-button @click="clientOpen = false">
取消
</el-button><el-button type="primary" :loading="busy" @click="saveClient">
保存
</el-button>
</template>
</el-dialog>

    <el-dialog :model-value="keyOpen" title="新密钥" width="min(580px, 94vw)" :close-on-click-modal="false" @close="closeKey">
<p>此密钥只显示一次，请放入外部网站服务端的安全配置。</p><div class="api-key-row">
<code>{{ issuedKey }}</code><el-button @click="copyKey">
复制
</el-button>
</div><template #footer>
<el-button type="primary" @click="closeKey">
已保存密钥
</el-button>
</template>
</el-dialog>
  </div>
</template>
