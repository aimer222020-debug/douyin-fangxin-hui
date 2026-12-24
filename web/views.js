export const esc = (value) =>
  String(value ?? '').replace(
    /[&<>"']/g,
    (s) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[s],
  );
export const channels = { bark: 'Bark', ntfy: 'ntfy', serverchan: 'Server酱', pushplus: 'PushPlus' };
export const directions = { out: '去程', back: '返程' };
export const format = (s) => (s ? esc(s.replace('T', ' ')) : '—');
const time = (s) => format(s).slice(5, 16);
const yuan = (n) => (n == null ? '待核价' : '¥' + (n / 100).toLocaleString('zh-CN'));
const duration = (n) => `${Math.floor(n / 60)} 小时 ${n % 60} 分`;
const paths = {
  book: 'M12 6C8 3 6 3 2 4v15c4-1 6-1 10 2 4-3 6-3 10-2V4c-4-1-6-1-10 2v15',
  user: 'M4 21v-2a6 6 0 0 1 6-6h4a6 6 0 0 1 6 6v2M12 3a4 4 0 1 1 0 8 4 4 0 1 1 0-8',
  lock: 'M6 10h12a2 2 0 0 1 2 2v7a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2v-7a2 2 0 0 1 2-2ZM8 10V7a4 4 0 0 1 8 0v3m-4 4v3',
  eye: 'M2 12Q12 -4 22 12 12 28 2 12ZM12 9a3 3 0 1 1 0 6 3 3 0 1 1 0-6',
  arrow: 'M4 12h16m-7-7 7 7-7 7',
  plus: 'M12 4v16M4 12h16',
  close: 'M5 5l14 14m0-14L5 19',
  list: 'M4 6h2m4 0h10M4 12h2m4 0h10M4 18h2m4 0h10',
  bell: 'M5 16v-6a7 7 0 0 1 14 0v6l2 2H3l2-2Zm5 5h4',
  activity: 'M2 12h5l4-9 4 18 3-9h4',
  swap: 'M3 8h17l-4-4M21 16H4l4 4',
  shield: 'M12 2 3 6v6q0 7 9 10 9-3 9-10V6ZM8 12l3 3 5-6',
  search: 'M10 3a7 7 0 1 0 .1 0M15 15l6 6',
  train: 'M6 3h12q2 0 2 2v10q0 2-2 2H6q-2 0-2-2V5q0-2 2-2ZM4 10h16M8 17l-3 4m11-4 3 4M8 14h.2M16 14h.2',
};
export function icon(name) {
  return `<svg width="18" height="18" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.8" fill="none" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${paths[name]}"/></svg>`;
}
export function button(action, label, style = 'plain', id = '') {
  return `<button type="button" class="${style}" data-do="${action}" data-id="${esc(id)}">${label}</button>`;
}
export function choices(entries, value) {
  return Object.entries(entries)
    .map(
      ([v, label]) => `<option value="${esc(v)}" ${v === value ? 'selected' : ''}>${esc(label)}</option>`,
    )
    .join('');
}
const toggle = (name, label, checked, value = 'on') =>
  `<label class="check"><input type="checkbox" name="${name}" value="${esc(value)}" ${checked ? 'checked' : ''}>${esc(label)}</label>`;
const seatOptions = (seats) => Object.fromEntries(seats.map((s) => [s, s]));
export function gate(session) {
  const init = session.setup;
  return `<section class="gate"><div class="landscape"><div class="intro"><div class="eyebrow">TRAIN JOURNEY &nbsp; / &nbsp; 01</div><h1>往返比价，<br>不错过每次开售。</h1><p>从出发到归来，关注低价车次与余票变化。</p></div></div>
  <div class="entry"><form id="login"><h2>${init ? '设置共享密码' : '登录管理台'}</h2><p>${session.demo ? '离线演示 · 虚拟票价，不发送真实通知' : init ? '首次使用，请在本机初始化管理员账号。' : '使用共享账号管理你的行程与提醒。'}</p>
  ${
    init && !session.local
      ? '<p class="notice">请在运行服务的电脑上设置密码后再登录。</p>'
      : `
  <label>管理员账号<div class="field">${icon('user')}<input name="account" value="admin" autocomplete="username" ${init ? 'readonly' : ''} required></div></label>
  <label>${init ? '共享密码' : '密码'}<div class="field">${icon('lock')}<input type="password" name="password" maxlength="128" minlength="12" placeholder="${init ? '至少 12 个字符' : '请输入共享密码'}" autocomplete="${init ? 'new' : 'current'}-password" required><button data-do="eye" type="button" class="eye" aria-label="显示或隐藏密码">${icon('eye')}</button></div></label>
  ${init ? '<label>再次输入密码<input type="password" name="again" autocomplete="new-password" placeholder="确认共享密码" required></label>' : ''}
  <button class="primary wide">${init ? '完成设置并进入' : '登录'} ${icon('arrow')}</button>`
  }
  <div class="safe">${icon('shield')} 无需提供 12306 账号或密码</div></form></div></section>`;
}
export function frame(active, count, enabled, demo) {
  return `<div class="heading"><div><h1>行程管理</h1><p>${count} 个任务　·　${enabled} 个监控中　·　北京时间</p></div>${button('new', icon('plus') + ' 新建任务', 'primary')}</div>
    ${demo ? '<div class="notice">离线演示模式 · 车次与票价均为模拟数据，不发送真实通知。</div>' : ''}
    <nav>${[
      ['tasks', 'list', '我的任务'],
      ['status', 'bell', '接入状态检查'],
      ['logs', 'activity', '运行日志'],
    ]
      .map(([v, i, t]) => button('view', icon(i) + t, active === v ? 'active' : '', v))
      .join('')}</nav><section id="content"></section>`;
}
export function taskCard(t, status = false) {
  const c = t.criteria,
    selected = Object.keys(t.selected).length > 0;
  const action = (a, text, s) => button(a, text, s, t.id);
  return `<article class="card task"><div class="row"><div class="route">${esc(c.origin)} ${icon('swap')} ${esc(c.dest)}</div><span class="tag ${t.enabled ? 'green' : ''}">${t.enabled ? '● 监控中' : selected ? '已暂停' : '待选方案'}</span></div>
  <p>${esc(t.owner)}　·　${channels[t.channel]}　${esc(t.key_mask) || '未填写密钥'}</p>
  ${
    status
      ? `<div class="dates"><div>最近测试　${format(t.test?.at)}</div><div class="${t.test?.ok ? 'success' : 'error'}">${esc(t.test?.result || '尚未测试')}</div></div>`
      : `<div class="dates">${Object.entries(directions)
          .map(
            ([
              k,
              label,
            ]) => `<div><b>${label}</b> ${c[k].day}　${c[k].start} – ${c[k].end} ${c[k].offset ? `±${c[k].offset} 天` : ''}
    ${t.selected[k]?.map((s) => `<div class="selected">${segment(s)}</div>`).join('') || ''}</div>`,
          )
          .join('')}</div>
    <p class="fine">${t.cheaper ? '跟踪更低价 · ' : ''}${t.hubs.length ? '经 ' + t.hubs.map(esc).join(' / ') + ' 同站中转' : '仅直达'}${t.last_check ? ' · 最近查询 ' + time(t.last_check) : ''}${t.pending_count ? ` · ${t.pending_count} 条待推送` : ''}</p>
    ${t.last_error ? `<p class="error">${esc(t.last_error)}</p>` : ''}`
  }
  <div class="actions">${status ? action('test', '测试推送', 'primary') : action('search', icon('search') + ' 查询比价', 'primary') + (selected ? action('switch', t.enabled ? '暂停' : '启动') : '') + action('manual', '登记起售')}
  ${action('edit', '编辑')}${status ? '' : action('delete', '删除', 'danger')}</div></article>`;
}
export function taskForm(t, session) {
  const plus = (n) => new Date(Date.parse(session.today) + 86400000 * n).toISOString().slice(0, 10);
  const c = t?.criteria || {
    origin: '',
    dest: '',
    out: { day: plus(7), start: '07:00', end: '11:00', offset: 0 },
    back: { day: plus(10), start: '15:00', end: '19:00', offset: 0 },
    seats: [],
    trains: [],
    types: [],
    flex: 60,
    min_transfer: 35,
    hubs: [],
    latest: '23:59',
    waitlist: true,
  };
  return `<form id="task" data-id="${t?.id || ''}"><label>使用人<input name="owner" value="${esc(t?.owner)}" placeholder="你的昵称，方便朋友区分任务" required maxlength="24"></label>
  <div class="grid two"><label>出发站<input name="origin" placeholder="如 北京南" required value="${esc(c.origin)}"></label><label>到达站<input name="dest" placeholder="如 上海虹桥" required value="${esc(c.dest)}"></label></div>
  ${Object.entries(directions)
    .map(
      ([k, v]) =>
        `<div class="grid window"><label>${v}日期<input type="date" name="${k}_day" required value="${c[k].day}"></label><label>最早出发<input type="time" name="${k}_start" required value="${c[k].start}"></label><label>最晚出发<input type="time" name="${k}_end" required value="${c[k].end}"></label></div>`,
    )
    .join('')}
  <details><summary>更多筛选 · 日期偏移、时间扩展、席别与换乘</summary>
    <div class="grid two">${Object.entries(directions)
      .map(
        ([k, v]) =>
          `<label>${v}日期范围<select name="${k}_offset">${choices({ 0: '仅当天', 1: '± 1 天', 2: '± 2 天', 3: '± 3 天' }, String(c[k].offset))}</select></label>`,
      )
      .join('')}
    <label>时间窗前后扩展（分钟）<input name="flex" required type="number" min="0" max="240" value="${c.flex}"></label><label>最晚到达时刻<input name="latest" type="time" required value="${c.latest}"></label></div>
    <label>仅看指定车次（空格或逗号分隔）<input name="trains" value="${esc(c.trains.join(' '))}" placeholder="如 G103 D38，不填则不限"></label>
    <fieldset><legend>席别 · 不选则不限</legend>${session.seats.map((s) => toggle('seats', s, c.seats.includes(s), s)).join('')}</fieldset>
    <fieldset><legend>车型 · 不选则不限</legend>${[
      ['G', '高铁 G'],
      ['D', '动车 D/C'],
      ['K', '普通车'],
    ]
      .map(([k, v]) => toggle('types', v, c.types.includes(k), k))
      .join('')}</fieldset>
    ${toggle('transfers', '允许一次同站换乘', c.transfers)}<div class="grid two"><label>中转站（最多两个）<input name="hubs" value="${esc(c.hubs.join(' '))}" placeholder="留空按线路推荐"></label><label>最短衔接（分钟）<input name="min_transfer" type="number" required min="10" max="240" value="${c.min_transfer}"></label></div>
    ${toggle('waitlist', '接受候补', c.waitlist)}${toggle('same_station', '往返使用相同车站', c.same_station)}${toggle('same_period', '往返同一时段（每 6 小时一段）', c.same_period)}
  </details>
  <h3>手机通知</h3><div class="grid channel"><label>通知渠道<select name="channel">${choices(channels, t?.channel)}</select></label><label>推送密钥 / 订阅地址<input type="password" autocomplete="off" name="push_key" placeholder="${t?.key_mask ? '已保存 ' + esc(t.key_mask) + ' · 留空保留' : '可稍后填写，正式监控前必填'}"></label></div>
  ${t?.key_mask ? toggle('clear_key', '清除已保存的密钥', false) : ''}${toggle('cheaper', '发现更低方案时提醒我', t?.cheaper ?? true)}
  <p class="fine">共享管理员可编辑全部任务，密钥仅显示末四位。${t ? '更改行程条件需重新选择方案，更改密钥或渠道会暂停监控。' : ''}</p>
  <div class="actions end"><button name="save" class="plain">仅保存</button><button name="search" class="primary">保存并比价 ${icon('arrow')}</button></div></form>`;
}
export function taskData(f) {
  const form = new FormData(f),
    get = (k) => form.get(k),
    has = (k) => form.has(k);
  const list = (k) =>
    get(k)
      .trim()
      .split(/[\s,，]+/)
      .filter(Boolean);
  const win = (k) => ({
    day: get(k + '_day'),
    start: get(k + '_start'),
    end: get(k + '_end'),
    offset: +get(k + '_offset'),
  });
  return {
    owner: get('owner'),
    channel: get('channel'),
    push_key: get('push_key'),
    clear_key: has('clear_key'),
    cheaper: has('cheaper'),
    criteria: {
      origin: get('origin'),
      dest: get('dest'),
      out: win('out'),
      back: win('back'),
      flex: +get('flex'),
      latest: get('latest'),
      seats: form.getAll('seats'),
      trains: list('trains').map((s) => s.toUpperCase()),
      types: form.getAll('types'),
      transfers: has('transfers'),
      hubs: list('hubs'),
      min_transfer: +get('min_transfer'),
      waitlist: has('waitlist'),
      same_station: has('same_station'),
      same_period: has('same_period'),
    },
  };
}
export function segment(s) {
  const state = {
    available: '有票 · 已开售',
    sold: '售罄 · 已开售',
    presale: '未开售',
    unknown: '售票状态待核实',
  }[s.status];
  return `<div class="segment"><div><strong>${esc(s.train)}</strong>　${esc(s.seat)}　${yuan(s.price)} <span class="tag ${s.status === 'available' ? 'green' : ''}">${state}</span></div>
    <div>${time(s.depart)} ${esc(s.origin)} → ${time(s.arrive)} ${esc(s.dest)}</div>
    <div class="fine">${s.waitlist === null ? '候补资格未知' : s.waitlist ? '支持候补' : '暂不可候补'}${s.sale_at ? ' · 起售 ' + time(s.sale_at) : s.status === 'presale' ? ' · 起售时间未公布' : ''}</div></div>`;
}
export function option(item, selectable = true) {
  return `<article class="card option"><div class="row"><b>${item.legs.back && item.legs.out ? '往返组合' : item.legs.out ? '仅去程' : '仅返程'}　<span class="tag blue">${item.label}</span></b><strong class="fare">${yuan(item.price)}</strong></div>
  ${Object.entries(item.legs)
    .map(
      ([k, l]) =>
        `<section class="leg"><b>${directions[k]}　${duration(l.duration)} · ${l.layover ? '同站换乘，停留 ' + l.layover + ' 分' : '直达'} · ${yuan(l.price)}</b>${l.segments.map(segment).join('')}</section>`,
    )
    .join('')}
  <p class="fine">总乘行 ${duration(item.duration)} · ${item.transfers} 次换乘<br>${esc(item.reason)}</p>${selectable ? button('choose', '选择方案', 'plain wide', item.id) : ''}</article>`;
}
export function manualForm(t, session) {
  return `<form id="manual" data-id="${t.id}"><p>按官方公布的信息登记直达车次。所选方向将替换该任务原有目标，未选择的方向不再监控。所有时间均为北京时间。</p>
  ${Object.entries(directions)
    .map(
      ([
        k,
        v,
      ]) => `<section>${toggle(k, '登记' + v, k === 'out')}<fieldset class="grid two" id="fields-${k}" ${k === 'back' ? 'disabled hidden' : ''}>
  <label>车次<input required name="${k}_train" placeholder="G103"></label><label>席别<select name="${k}_seat">${choices(seatOptions(session.seats), '二等座')}</select></label>
  <label>出发时间<input type="datetime-local" required name="${k}_depart" value="${t.criteria[k].day}T${t.criteria[k].start}"></label><label>到达时间<input type="datetime-local" required name="${k}_arrive"></label>
  <label>起售时间<input type="datetime-local" required name="${k}_sale_at"></label><label>票价（元，可留空）<input type="number" min="0.01" max="10000" step="0.01" name="${k}_price"></label></fieldset></section>`,
    )
    .join('')}
  <button class="primary wide">登记并启动监控</button></form>`;
}
export function manualData(form) {
  const f = new FormData(form),
    data = {};
  for (const name of Object.keys(directions))
    if (f.has(name)) {
      const val = (k) => f.get(name + '_' + k);
      data[name] = {
        train: val('train').toUpperCase(),
        seat: val('seat'),
        depart: val('depart'),
        arrive: val('arrive'),
        sale_at: val('sale_at'),
        price: val('price') ? Math.round(+val('price') * 100) : null,
      };
    }
  return data;
}
