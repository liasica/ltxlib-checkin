'use strict'

const $ = (id) => document.getElementById(id)
const names = { success: '自动签到', already: '已签到', error: '失败' }
const pad = (n) => String(n).padStart(2, '0')
const local = (seconds) => new Date((seconds + 8 * 3600) * 1000).toISOString()
const day = (seconds) => local(seconds).slice(0, 10)
const clock = (seconds) => local(seconds).slice(11, 19)
const stamp = (seconds) => day(seconds).replaceAll('-', '/') + ' ' + clock(seconds).slice(0, 5)
const monthKey = (year, month) => new Date(Date.UTC(year, month - 1, 1)).toISOString().slice(0, 7)
const pageSize = 10
let payload,
  today,
  currentMonth,
  month,
  chosen = '',
  page = 0,
  busy = false,
  timeout
let daily = new Map()
let expanded = null

function toast(text) {
  $('toast').textContent = text
  $('toast').hidden = false
  clearTimeout(timeout)
  timeout = setTimeout(() => {
    $('toast').hidden = true
  }, 2400)
}

function showLogin(message = '') {
  $('loading').hidden = $('dashboard').hidden = true
  $('login').hidden = false
  $('login-error').textContent = message
  $('login-form').reset()
  $('renew-dialog').close()
  $('proxy-dialog').close()
  $('password-dialog').close()
  payload = null
  daily.clear()
  $('rows').replaceChildren()
  $('password').focus({ preventScroll: true })
}

function metric(id, number, unit = '') {
  $(id).textContent = number == null ? '—' : number.toLocaleString('zh-CN')
  if (unit && number != null) {
    const label = document.createElement('small')
    label.textContent = unit
    $(id).append(label)
  }
}

function overview() {
  const { records, now, next } = payload
  const [year, mm, dd] = today.split('-').map(Number)
  const last = records[0]
  const snapshot = records.find((row) => row.score != null)
  const record = daily.get(today)
  const done = record && record.result !== 'error'
  $('date').textContent =
    year + ' 年 ' + mm + ' 月 ' + dd + ' 日　星期' + '日一二三四五六'[new Date(today).getUTCDay()]
  $('status').textContent = done ? '今日已签到' : record ? '签到未确认' : '今日待签到'
  $('last').textContent = !record
    ? '等待今日首次检查'
    : (record.result === 'success' ? '自动签到于 ' : '最近检查于 ') + clock(record.created)
  $('sheet-day').textContent = dd
  $('sheet-check').toggleAttribute('hidden', !done)
  metric('score', snapshot?.score)
  metric('total', snapshot?.total, '天')
  metric(
    'month-count',
    [...daily].filter(([d, row]) => d.startsWith(currentMonth) && row.result !== 'error').length,
    '天',
  )
  $('timer').textContent = next ? '运行中' : next === 0 ? '已暂停' : '状态未知'
  $('timer').classList.toggle('off', !next)
  $('next').textContent = !next
    ? '暂无计划'
    : (day(next) === today ? '今天' : day(next) === day(now + 86400) ? '明天' : day(next)) +
      ' ' +
      clock(next).slice(0, 5)
  proxyLabel(payload.proxy)
  const renewal = payload.renewal
  const recent = records.find((row) => row.expiry)
  const expiry = renewal?.expiry && renewal.time > (recent?.created || 0) ? renewal.expiry : recent?.expiry
  const labels = {
    valid: '已启用',
    renewed: '续期成功',
    pending: '等待续期',
    interaction: '待验证',
    error: '检查失败',
  }
  const latest = renewal && !(recent && recent.created > renewal.time && recent.expiry > renewal.expiry)
  const failed = latest && ['error', 'interaction'].includes(renewal.result)
  $('renew-label').textContent = !renewal
    ? '未配置'
    : !renewal.next
      ? '未运行'
      : latest
        ? labels[renewal.result] || '状态未知'
        : '已更新'
  $('renew-label').classList.toggle('warn', Boolean(failed))
  $('renew-info').textContent = latest
    ? stamp(renewal.time) + ' 检查。' + renewal.message + '。'
    : renewal
      ? '网站会话已更新。'
      : '未获取到自动续期记录。'
  $('renew-next').textContent = renewal?.next
    ? '下次检查时间为 ' + stamp(renewal.next) + '（北京时间）。'
    : ''
  $('expiry').textContent = expiry ? stamp(expiry) : '查看更新方式'
  $('expiry').classList.toggle('warn', Boolean(expiry && expiry - now < 86400))
  $('validity').textContent = expiry
    ? '验证到期时间为 ' + stamp(expiry) + '（北京时间）。'
    : '网站验证过期时需更新登录会话。'
  const alert = failed
    ? renewal.message + '，请查看「自动续期」。'
    : last?.result === 'error'
      ? '最近一次检查失败，' + last.message
      : expiry && expiry <= now
        ? '网站验证已过期，请点击「验证有效期」查看更新方式。'
        : expiry && expiry - now < 86400
          ? '网站验证将在 24 小时内到期，请查看续期状态。'
          : ''
  $('notice').textContent = alert
  $('notice').hidden = !alert
  $('updated').textContent = '更新于 ' + clock(now)
}

function calendar() {
  const [year, mm] = month.split('-').map(Number)
  $('month').textContent = year + ' 年 ' + mm + ' 月'
  $('forward').disabled = month >= currentMonth
  const grid = $('days')
  grid.replaceChildren()
  const offset = (new Date(Date.UTC(year, mm - 1, 1)).getUTCDay() + 6) % 7
  const days = new Date(Date.UTC(year, mm, 0)).getUTCDate()
  for (let i = 0; i < offset; i++) grid.append(document.createElement('span'))
  for (let n = 1; n <= days; n++) {
    const date = month + '-' + pad(n)
    const state = daily.get(date)?.result
    const button = document.createElement('button')
    button.textContent = n
    button.className = 'day'
    if (state) button.classList.add(state, 'recorded')
    if (date > today) {
      button.disabled = true
      button.classList.add('future')
    }
    if (date === today) {
      button.classList.add('current')
      button.setAttribute('aria-current', 'date')
    }
    if (date === chosen) button.classList.add('selected')
    button.setAttribute('aria-pressed', String(date === chosen))
    button.setAttribute('aria-label', date + ' ' + (names[state] || '无记录'))
    button.onclick = () => {
      chosen = chosen === date ? '' : date
      page = 0
      calendar()
      historyTable()
    }
    grid.append(button)
  }
}

function historyTable() {
  const filter = $('filter').value
  const groups = new Map()
  for (const row of payload.records) {
    const date = day(row.created)
    if (!date.startsWith(chosen || month) || (filter !== 'all' && row.result !== filter)) continue
    if (!groups.has(date)) groups.set(date, [])
    groups.get(date).push(row)
  }
  const list = [...groups]
  const max = Math.max(1, Math.ceil(list.length / pageSize))
  page = Math.min(page, max - 1)
  $('count').textContent = list.length + ' 天'
  $('clear-date').hidden = !chosen
  $('clear-date').textContent = chosen ? chosen.slice(5).replace('-', '/') + ' ×' : ''
  $('clear-date').setAttribute('aria-label', '清除日期筛选')
  $('empty').hidden = list.length > 0
  $('pagination').hidden = max === 1
  $('earlier').disabled = page === 0
  $('later').disabled = page >= max - 1
  $('page-no').textContent = page + 1 + ' / ' + max
  const table = $('rows')
  table.replaceChildren()
  for (const [dateKey, attempts] of list.slice(page * pageSize, (page + 1) * pageSize)) {
    const record = filter === 'all' ? daily.get(dateKey) : attempts[0]
    const row = table.insertRow()
    const date = row.insertCell()
    date.textContent = day(record.created).replaceAll('-', '/')
    const at = document.createElement('time')
    at.textContent = clock(record.created)
    at.dateTime = new Date(record.created * 1000).toISOString()
    date.append(at)
    const badge = document.createElement('span')
    badge.className = 'badge ' + record.result
    badge.textContent = names[record.result]
    row.insertCell().append(badge)
    row.insertCell().textContent = record.delta == null ? '—' : (record.delta > 0 ? '+' : '') + record.delta
    row.insertCell().textContent = record.score ?? '—'
    const detail = row.insertCell()
    detail.textContent = record.message
    if (attempts.length < 2) continue
    const toggle = document.createElement('button')
    const open = expanded === dateKey
    toggle.className = 'expand'
    toggle.setAttribute('aria-expanded', String(open))
    toggle.textContent = open ? '收起' : attempts.length + ' 次检查'
    toggle.onclick = () => {
      expanded = open ? null : dateKey
      historyTable()
    }
    detail.append(toggle)
    if (!open) continue
    const extra = table.insertRow()
    extra.className = 'attempts'
    const cell = extra.insertCell()
    cell.colSpan = 5
    for (const attempt of attempts) {
      const line = document.createElement('div')
      const at = document.createElement('time')
      at.textContent = clock(attempt.created)
      line.append(at, attempt.message)
      cell.append(line)
    }
  }
}

async function refresh(manual = false) {
  if (busy) return
  busy = true
  $('reload').classList.add('busy')
  try {
    const response = await fetch('/api/history', { cache: 'no-store', signal: AbortSignal.timeout(12000) })
    if (response.status === 401) return showLogin()
    if (!response.ok) throw new Error()
    payload = await response.json()
    today = day(payload.now)
    const nextMonth = today.slice(0, 7)
    if (!month || month === currentMonth) month = nextMonth
    currentMonth = nextMonth
    daily = new Map()
    for (const row of payload.records) {
      const date = day(row.created)
      const prev = daily.get(date)
      if (!prev || (prev.result === 'error' && row.result !== 'error') || row.result === 'success')
        daily.set(date, row)
    }
    overview()
    calendar()
    historyTable()
    $('loading').hidden = $('login').hidden = true
    $('dashboard').hidden = false
    if (manual) toast('记录已刷新')
  } catch {
    if (payload && !$('dashboard').hidden) toast('刷新失败，请稍后重试')
    else showLogin('无法加载记录，请稍后重试')
  } finally {
    busy = false
    $('reload').classList.remove('busy')
  }
}

$('login-form').onsubmit = async (event) => {
  event.preventDefault()
  const submit = event.target.querySelector('button')
  submit.disabled = true
  $('login-error').textContent = ''
  try {
    const result = await fetch('/api/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ password: $('password').value }),
      signal: AbortSignal.timeout(12000),
    })
    if (!result.ok) {
      $('login-error').textContent =
        result.status === 401
          ? '访问密码不正确'
          : result.status === 429
            ? '尝试次数过多，请稍后重试'
            : '登录失败，请稍后重试'
      return
    }
    event.target.reset()
    await refresh()
  } catch {
    $('login-error').textContent = '连接失败，请稍后重试'
  } finally {
    submit.disabled = false
  }
}

$('change-password').onclick = () => {
  $('password-error').textContent = ''
  $('password-dialog').showModal()
  $('current').focus()
}
$('close-password').onclick = () => $('password-dialog').close()
$('password-dialog').onclose = () => $('change-form').reset()
$('change-form').onsubmit = async (event) => {
  event.preventDefault()
  const error = $('password-error')
  const current = $('current').value
  const next = $('new').value
  if (next !== $('confirm').value) {
    error.textContent = '两次输入的新密码不一致'
    $('confirm').focus()
    return
  }
  if (next === current) {
    error.textContent = '新密码不能与当前密码相同'
    return
  }
  if (busy) return
  const submit = event.target.querySelector('button[type=submit]')
  busy = submit.disabled = true
  error.textContent = ''
  try {
    const result = await fetch('/api/password', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ current, new: next }),
      signal: AbortSignal.timeout(15000),
    })
    if (result.status === 401) return showLogin('登录已失效，请重新登录')
    if (!result.ok) {
      const body = await result.json().catch(() => ({}))
      error.textContent =
        result.status === 429 ? '尝试次数过多，请稍后重试' : body.error || '保存失败，请稍后重试'
      return
    }
    $('password-dialog').close()
    toast('控制台密码已修改')
  } catch {
    error.textContent = '连接中断，请重新登录确认密码'
  } finally {
    busy = submit.disabled = false
  }
}

let proxyState, proxyPoll, proxyPending, proxyController

function proxyLabel(state) {
  const button = $('proxy-label')
  button.textContent = !state
    ? '服务不可用'
    : state.busy
      ? '更新中'
      : state.error
        ? '更新失败'
        : state.active
          ? 'VLESS 已启用'
          : '未配置'
  button.classList.toggle('warn', !state || Boolean(state.error) || !state.active)
}

function proxyMessage(text, warn = false) {
  $('proxy-message').textContent = text
  $('proxy-message').classList.toggle('warn', warn)
}

function proxyControls(locked) {
  $('node').disabled = $('proxy-refresh').disabled = locked || !proxyState?.active
  $('proxy-apply').disabled = $('node').disabled || $('node').selectedIndex === proxyState?.selected
  $('subscription').disabled = $('proxy-save').disabled = locked
}

function renderProxy(state) {
  proxyState = state
  proxyLabel(state)
  $('proxy-state').textContent = state.active
    ? 'VLESS 已启用 · ' + state.names.length + ' 个节点'
    : '尚未配置'
  $('proxy-updated').textContent = state.updated ? '上次刷新于 ' + stamp(state.updated) : ''
  $('proxy-checked').textContent = state.checked ? 'TLS 连接测试通过 · ' + stamp(state.checked) : ''
  $('node').replaceChildren(
    ...state.names.map((name, i) => new Option((i === state.selected ? '当前 · ' : '') + name, i)),
  )
  if (state.active) $('node').selectedIndex = state.selected
  else $('node').add(new Option('暂无节点'))
  $('subscription').placeholder = state.active ? '已保存，输入新的 HTTPS 链接可替换' : '输入 HTTPS 订阅链接'
  proxyControls(state.busy)
  if (state.busy) {
    proxyMessage('正在检查订阅和节点连通性…')
    proxyPoll = setTimeout(() => proxyRequest(), 1200)
  } else {
    if (state.error) proxyMessage(state.error + (state.active ? '。继续使用原配置。' : ''), true)
    else proxyMessage(proxyPending || '')
    proxyPending = ''
  }
}

async function proxyRequest(command) {
  clearTimeout(proxyPoll)
  proxyControls(true)
  const dialog = $('proxy-dialog')
  const controller = proxyController
  try {
    const response = await fetch('/api/proxy', {
      method: command ? 'POST' : 'GET',
      headers: { 'Content-Type': 'application/json' },
      body: command ? JSON.stringify(command) : undefined,
      signal: AbortSignal.any([controller.signal, AbortSignal.timeout(8000)]),
    })
    if (response.status === 401) return showLogin('登录已失效，请重新登录')
    const data = await response.json()
    if (!dialog.open || controller.signal.aborted) return
    if (!response.ok) {
      proxyMessage(data.error || '操作失败，请稍后重试', true)
      proxyControls(response.status === 503)
      return
    }
    if (command)
      proxyPending = { save: '订阅已保存', select: '已切换节点', refresh: '订阅已刷新' }[command.action]
    renderProxy(data)
  } catch {
    if (!controller.signal.aborted) proxyMessage('连接失败，请关闭后重新打开代理订阅', true)
  }
}

$('proxy').onclick = () => {
  proxyController = new AbortController()
  $('proxy-dialog').showModal()
  $('proxy-state').textContent = '正在读取订阅…'
  proxyRequest()
}
$('close-proxy').onclick = () => $('proxy-dialog').close()
$('proxy-dialog').onclose = () => {
  proxyController.abort()
  clearTimeout(proxyPoll)
  proxyState = null
  proxyPending = ''
  $('proxy-form').reset()
  $('node').replaceChildren()
  $('proxy-updated').textContent = $('proxy-checked').textContent = ''
  proxyMessage('')
}
$('node').onchange = () => proxyControls(false)
$('proxy-apply').onclick = () =>
  proxyRequest({ action: 'select', index: $('node').selectedIndex, updated: proxyState.updated })
$('proxy-refresh').onclick = () => proxyRequest({ action: 'refresh' })
$('proxy-form').onsubmit = (event) => {
  event.preventDefault()
  const url = $('subscription').value.trim()
  if (!url.toLowerCase().startsWith('https://')) return proxyMessage('请输入 HTTPS 订阅链接', true)
  $('subscription').value = ''
  proxyRequest({ action: 'save', url })
}

function selectMonth(offset) {
  const [year, mm] = month.split('-').map(Number)
  month = offset ? monthKey(year, mm + offset) : currentMonth
  chosen = ''
  page = 0
  calendar()
  historyTable()
}

$('prev').onclick = () => selectMonth(-1)
$('forward').onclick = () => selectMonth(1)
$('today').onclick = () => selectMonth(0)
$('filter').onchange = () => {
  page = 0
  historyTable()
}
$('clear-date').onclick = () => {
  chosen = ''
  page = 0
  calendar()
  historyTable()
}
$('earlier').onclick = () => {
  page--
  historyTable()
}
$('later').onclick = () => {
  page++
  historyTable()
}
$('reload').onclick = () => refresh(true)
$('renew').onclick = $('renew-status').onclick = () => {
  $('manual').open = ['interaction', 'error'].includes(payload?.renewal?.result)
  $('renew-dialog').showModal()
}
$('exit').onclick = async () => {
  if (busy) return
  busy = true
  try {
    const result = await fetch('/api/logout', { method: 'POST', signal: AbortSignal.timeout(12000) })
    if (!result.ok && result.status !== 401) throw new Error()
    showLogin()
  } catch {
    toast('退出失败，请重试')
  } finally {
    busy = false
  }
}
document.addEventListener('visibilitychange', () => {
  if (!document.hidden && payload) refresh()
})
setInterval(() => {
  if (!document.hidden && payload) refresh()
}, 60000)
refresh()
