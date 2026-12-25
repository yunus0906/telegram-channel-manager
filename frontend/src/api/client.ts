import axios, { type AxiosRequestConfig } from 'axios'
import type { ApiAccessLog, ApiClient, ApiError, ApiGroup, ApiItem, AppSettings, AuthMe, AvailableChannel, Channel, Dashboard, Message, Page, ProxyStatus, PublicApiSettings, ReviewMessage, SettingsResponse, Task, TelegramAccount, TelegramStatus } from '../types/api'

const client = axios.create({ baseURL: import.meta.env.VITE_API_BASE || '/api/v1', withCredentials: true, timeout: 30000 })
let csrfToken = ''
export function setCsrfToken(value: string): void { csrfToken = value }
client.interceptors.request.use((config) => {
  if (csrfToken && config.method && !['get', 'head', 'options'].includes(config.method.toLowerCase())) {
    config.headers.set('X-CSRF-Token', csrfToken)
  }
  return config
})

export function errorMessage(error: unknown): string {
  if (axios.isAxiosError<ApiError>(error)) {
    const payload = error.response?.data?.error
    if (payload) return payload.detail ? `${payload.message}（${payload.detail}）` : payload.message
    return error.message
  }
  return error instanceof Error ? error.message : '操作失败'
}

async function get<T>(url: string, config?: AxiosRequestConfig): Promise<T> { return (await client.get<T>(url, config)).data }
async function post<T>(url: string, body?: unknown): Promise<T> { return (await client.post<T>(url, body)).data }
async function put<T>(url: string, body: unknown): Promise<T> { return (await client.put<T>(url, body)).data }
async function del<T>(url: string): Promise<T> { return (await client.delete<T>(url)).data }
const channelPath = (id: string) => `/channels/${encodeURIComponent(id)}`

export const api = {
  authMe: () => get<AuthMe>('/auth/me'),
  authLogin: (password: string) => post<AuthMe>('/auth/login', { password }),
  authLogout: () => post<{ ok: boolean }>('/auth/logout'),
  dashboard: () => get<Dashboard>('/dashboard'),
  telegramStatus: () => get<TelegramStatus>('/telegram/status'),
  telegramAccounts: () => get<TelegramAccount[]>('/telegram/accounts'),
  telegramActivate: (account: string) => post<TelegramStatus>('/telegram/accounts/activate', { account }),
  telegramRemoveAccount: (account: string) => post<{ ok: boolean }>('/telegram/accounts/remove', { account }),
  telegramLogin: (phone: string) => post<TelegramStatus>('/telegram/login', { phone }),
  telegramVerify: (code?: string, password?: string) => post<TelegramStatus>('/telegram/login/verify', { code, password }),
  telegramDisconnect: () => post<TelegramStatus>('/telegram/disconnect'),
  telegramReconnect: () => post<TelegramStatus>('/telegram/reconnect'),
  availableChannels: () => get<AvailableChannel[]>('/channels/available'),
  channels: (params?: Record<string, string | number>) => get<Page<Channel>>('/channels', { params }),
  addChannels: (telegram_chat_ids: string[]) => post<Channel[]>('/channels', { telegram_chat_ids }),
  channel: (id: string) => get<Channel>(channelPath(id)),
  removeChannel: (id: string) => del<{ ok: boolean }>(channelPath(id)),
  purgeChannel: (id: string) => post<{ ok: boolean }>(`${channelPath(id)}/purge`, { confirm_telegram_chat_id: id }),
  syncChannel: (id: string) => post<Task>(`${channelPath(id)}/sync`),
  reconcileChannel: (id: string) => post<Task>(`${channelPath(id)}/reconcile`),
  listenChannel: (id: string) => post<Channel>(`${channelPath(id)}/listen`),
  stopListenChannel: (id: string) => del<Channel>(`${channelPath(id)}/listen`),
  messages: (id: string, params: Record<string, string | number>, signal?: AbortSignal) => get<Page<Message>>(`${channelPath(id)}/messages`, { params, signal }),
  message: (id: string, messageId: string) => get<Message>(`${channelPath(id)}/messages/${encodeURIComponent(messageId)}`),
  mediaUrl: (id: string, messageId: string) => `${client.defaults.baseURL}${channelPath(id)}/messages/${encodeURIComponent(messageId)}/media`,
  downloadMedia: (id: string, messageId: string) => post<Task>(`${channelPath(id)}/messages/${encodeURIComponent(messageId)}/media/download`),
  tasks: (params?: Record<string, string | number>) => get<Page<Task>>('/tasks', { params }),
  task: (id: string) => get<Task>(`/tasks/${encodeURIComponent(id)}`),
  taskAction: (id: string, action: 'pause' | 'cancel' | 'resume' | 'retry') => post<Task>(`/tasks/${encodeURIComponent(id)}/${action}`),
  exports: (params?: Record<string, string | number>) => get<Page<Task>>('/exports', { params }),
  createExport: (body: { telegram_chat_id: string | null; format: 'json' | 'jsonl' | 'zip'; include_media: boolean; media_only: boolean; date_from: string | null; date_to: string | null }) => post<Task>('/exports', body),
  exportUrl: (id: string) => `${client.defaults.baseURL}/exports/${encodeURIComponent(id)}/download`,
  settings: () => get<SettingsResponse>('/settings'),
  saveSettings: (values: AppSettings) => put<SettingsResponse>('/settings', values),
  proxyStatus: () => get<ProxyStatus>('/settings/proxy-status'),
  apiGroups: () => get<ApiGroup[]>('/api/groups'),
  createApiGroup: (body: { name: string; slug: string; description: string }) => post<ApiGroup>('/api/groups', body),
  updateApiGroup: (id: number, body: { name: string; description: string; enabled: boolean }) => put<ApiGroup>(`/api/groups/${id}`, body),
  reviewQueue: (params: Record<string, string | number>) => get<Page<ReviewMessage>>('/api/review', { params }),
  reviewAction: (action: 'approve' | 'reject' | 'restore', body: { channel_id: string; message_ids: string[]; group_ids?: number[]; title?: string; summary?: string; tags?: string[] }) => post<{ approved_count?: number; updated_count?: number }>(`/api/review/${action}`, body),
  apiItems: (params?: Record<string, string | number>) => get<Page<ApiItem>>('/api/items', { params }),
  createApiItem: (body: ApiItemInput) => post<ApiItem>('/api/items', body),
  updateApiItem: (id: string, body: ApiItemInput) => put<ApiItem>(`/api/items/${encodeURIComponent(id)}`, body),
  removeApiItemGroup: (id: string, groupId: number) => del<{ ok: boolean }>(`/api/items/${encodeURIComponent(id)}/groups/${groupId}`),
  publicApiSettings: () => get<PublicApiSettings>('/api/settings'),
  savePublicApiSettings: (body: PublicApiSettings) => put<PublicApiSettings>('/api/settings', body),
  apiClients: () => get<ApiClient[]>('/api/clients'),
  createApiClient: (body: ApiClientInput) => post<ApiClient>('/api/clients', body),
  updateApiClient: (id: string, body: ApiClientInput & { enabled: boolean }) => put<ApiClient>(`/api/clients/${encodeURIComponent(id)}`, body),
  rotateApiClient: (id: string) => post<ApiClient>(`/api/clients/${encodeURIComponent(id)}/rotate`),
  apiLogs: (params?: Record<string, string | number>) => get<Page<ApiAccessLog>>('/api/logs', { params }),
}

export interface ApiItemInput { title: string; summary: string; text: string; tags: string[]; links: string[]; content_time: string; group_ids: number[] }
export interface ApiClientInput { name: string; group_ids: number[]; allowed_origins: string[] }

