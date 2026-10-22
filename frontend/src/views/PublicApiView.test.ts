import { flushPromises, mount } from '@vue/test-utils'
import ElementPlus, { ElMessageBox } from 'element-plus'
import { reactive } from 'vue'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

const { mocks } = vi.hoisted(() => ({ mocks: {
  apiGroups: vi.fn(), apiClients: vi.fn(), rotateApiClient: vi.fn(), channels: vi.fn(),
  reviewQueue: vi.fn(), reviewAction: vi.fn(), publicApiSettings: vi.fn(), savePublicApiSettings: vi.fn(),
} }))
vi.mock('vue-router', () => ({ useRoute: () => route }))
vi.mock('../api/client', () => ({ api: mocks, errorMessage: (error: Error) => error.message }))

const route = reactive({ params: { section: 'clients' } })
import PublicApiView from './PublicApiView.vue'

beforeEach(() => {
  route.params.section = 'clients'
  mocks.apiGroups.mockReset().mockResolvedValue([{ id: 1, name: 'Resources', slug: 'resources', item_count: 3, enabled: true }])
  mocks.apiClients.mockReset().mockResolvedValue([{ id: 'client-1', name: 'Website', group_ids: [1], allowed_origins: ['https://example.com'], enabled: true }])
  mocks.rotateApiClient.mockReset().mockResolvedValue({ api_key: 'one-time-secret' })
  mocks.channels.mockReset().mockResolvedValue({ items: [{ telegram_chat_id: '-1001', title: 'Source' }] })
  mocks.reviewQueue.mockReset().mockResolvedValue({ items: [
    { message_id: '1', text: 'First', message_date: '2026-01-01T00:00:00Z', media_type: null, media_ready: false, status: 'pending', item_id: null },
    { message_id: '2', text: 'Second', message_date: '2026-01-02T00:00:00Z', media_type: null, media_ready: false, status: 'pending', item_id: null },
  ], total: 2, page: 1, page_size: 30 })
  mocks.reviewAction.mockReset().mockResolvedValue({ approved_count: 1 })
  mocks.publicApiSettings.mockReset().mockResolvedValue({ enabled: false, token_ttl_minutes: 10, rate_limit_per_minute: 60, log_retention_days: 30 })
  mocks.savePublicApiSettings.mockReset().mockImplementation(async body => body)
})
afterEach(() => { document.body.innerHTML = ''; vi.restoreAllMocks() })

it('shows a rotated secret once and clears it when dismissed', async () => {
  vi.spyOn(ElMessageBox, 'confirm').mockResolvedValue('confirm' as never)
  const wrapper = mount(PublicApiView, { attachTo: document.body, global: { plugins: [ElementPlus] } })
  await flushPromises()
  const rotate = wrapper.findAll('button').find(button => button.text().includes('轮换密钥'))
  expect(rotate).toBeDefined()
  await rotate!.trigger('click')
  await flushPromises()
  expect(document.body.textContent).toContain('one-time-secret')
  const dismiss = [...document.body.querySelectorAll('button')].find(button => button.textContent?.includes('已保存密钥'))
  expect(dismiss).toBeDefined()
  dismiss!.click()
  await flushPromises()
  expect(document.body.textContent).not.toContain('one-time-secret')
  wrapper.unmount()
})

it('shows the count returned for each publication group', async () => {
  route.params.section = 'groups'
  const wrapper = mount(PublicApiView, { attachTo: document.body, global: { plugins: [ElementPlus] } })
  await flushPromises()
  expect(wrapper.text()).toContain('Resources')
  expect(wrapper.text()).toContain('3')
  wrapper.unmount()
})

it('publishes only selected review messages to the chosen group', async () => {
  route.params.section = 'review'
  const wrapper = mount(PublicApiView, { attachTo: document.body, global: { plugins: [ElementPlus] } })
  await flushPromises()
  const groupSelect = wrapper.findAll('.toolbar .el-select').find(select => select.text().includes('发布到分组'))
  expect(groupSelect).toBeDefined()
  await groupSelect!.trigger('click')
  await flushPromises()
  const option = [...document.body.querySelectorAll('.el-select-dropdown__item')].find(item => item.textContent?.includes('Resources'))
  expect(option).toBeDefined()
  ;(option as HTMLElement).click()
  const firstCheckbox = wrapper.find('.el-table__body-wrapper .el-checkbox')
  expect(firstCheckbox.exists()).toBe(true)
  await firstCheckbox.trigger('click')
  await flushPromises()
  const batch = wrapper.findAll('button').find(button => button.text().includes('批量发布 (1)'))
  expect(batch).toBeDefined()
  await batch!.trigger('click')
  await flushPromises()
  const confirm = [...document.body.querySelectorAll('button')].find(button => button.textContent?.includes('确认发布'))
  expect(confirm).toBeDefined()
  confirm!.click()
  await flushPromises()
  expect(mocks.reviewAction).toHaveBeenCalledWith('approve', { channel_id: '-1001', message_ids: ['1'], group_ids: [1] })
  wrapper.unmount()
})

it('saves the enabled state of the public API', async () => {
  route.params.section = 'settings'
  const wrapper = mount(PublicApiView, { attachTo: document.body, global: { plugins: [ElementPlus] } })
  await flushPromises()
  await wrapper.find('.el-switch').trigger('click')
  await wrapper.findAll('button').find(button => button.text().includes('保存设置'))!.trigger('click')
  await flushPromises()
  expect(mocks.savePublicApiSettings).toHaveBeenCalledWith({ enabled: true, token_ttl_minutes: 10, rate_limit_per_minute: 60, log_retention_days: 30 })
  wrapper.unmount()
})
