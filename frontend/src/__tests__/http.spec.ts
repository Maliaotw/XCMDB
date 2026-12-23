import { AxiosError, AxiosHeaders } from 'axios'
import { describe, expect, it } from 'vitest'

import { problemMessage } from '@/api/http'

function axiosError(status: number, data: unknown) {
  const headers = new AxiosHeaders()
  return new AxiosError('x', 'ERR', { headers }, null, { status, data, statusText: '', headers, config: { headers } })
}

describe('problemMessage', () => {
  it('prefers the first field error', () => {
    const err = axiosError(400, {
      type: 't',
      title: '請求內容有誤',
      status: 400,
      detail: '欄位驗證失敗',
      errors: { u_start: ['U1–U2 已被「pay-srv」使用'] },
    })
    expect(problemMessage(err)).toBe('U1–U2 已被「pay-srv」使用')
  })

  it('falls back to detail, then to the fallback text', () => {
    const forbidden = axiosError(403, { type: 't', title: '沒有權限', status: 403, detail: '你不能把資源指派到「prod」' })
    expect(problemMessage(forbidden)).toBe('你不能把資源指派到「prod」')
    expect(problemMessage(new Error('boom'), '失敗')).toBe('失敗')
  })
})
