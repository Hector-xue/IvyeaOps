import { isIPv4 } from 'node:net'
import { networkInterfaces } from 'node:os'
import { createHash, randomBytes, timingSafeEqual } from 'node:crypto'

export const random = () => randomBytes(32).toString('base64url')
export const hash = value => createHash('sha256').update(value).digest('base64')
export function matches(value, digest) {
  return typeof value === 'string' && value.length === 43 && typeof digest === 'string' &&
    digest.length === 44 && timingSafeEqual(Buffer.from(hash(value)), Buffer.from(digest))
}
export function requireValue(ok, message, status=400) {
  if (!ok) throw Object.assign(new Error(message),{status})
}
export function siteUrl(value) {
  const text = String(value || '').trim()
  requireValue(text && !/[\\?#\s]/.test(text), '请输入工作台根地址，不含查询参数')
  let url
  try { url = new URL(text.includes('://') ? text : 'https://' + text) }
  catch { throw new Error('工作台地址格式有误') }
  const local = ['localhost','127.0.0.1','[::1]'].includes(url.hostname)
  requireValue(!url.username && !url.password && url.pathname==='/' &&
    (url.protocol==='https:' || local && url.protocol==='http:') &&
    url.port !== '0' && !['0.0.0.0','[::]'].includes(url.hostname),
    '异地工作台需使用可信 HTTPS 根地址，本机支持 http://127.0.0.1:8001')
  return url.origin
}
export function privateIP(address) {
  if (!isIPv4(address)) return false
  const [a,b] = address.split('.').map(Number)
  return a===10 || a===192 && b===168 || a===172 && b>=16 && b<=31 ||
    a===100 && b>=64 && b<=127
}
export function addresses() {
  const addrs = Object.values(networkInterfaces()).flat()
    .filter(x => x && !x.internal && privateIP(x.address)).map(x => x.address)
  return [...new Set(addrs)].sort((a,b) => Number(b.startsWith('100.'))-Number(a.startsWith('100.')))
}
export function endpoint(address,port) {
  const value=String(address||'').trim().toLowerCase()
  requireValue(privateIP(value) || /^(?:[a-z0-9][a-z0-9-]{0,62}\.)+(?:ts\.net|local)$/.test(value),
    '请选择当前局域网或 Tailscale 地址')
  return 'https://'+value+':'+port
}
export function label(str,fallback) {
  return String(str || '').replace(/[\x00-\x1F\x7F\u202A-\u202E\u2066-\u2069]/g,'').trim().slice(0,48) || fallback
}
export const METHODS = ['overview','thread','task','decide','send','read','dispatch']
export const WRITE = ['decide','send','read','dispatch']
