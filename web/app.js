import {
  esc,
  format,
  icon,
  button,
  gate,
  frame,
  taskCard,
  taskForm,
  taskData,
  manualForm,
  manualData,
  option,
  directions,
} from './views.js';
import { guide } from './guide.js';

const $ = (selector) => document.querySelector(selector);
const root = $('#root'),
  dialog = $('#modal');
let session,
  tasks = [],
  view = 'tasks',
  searchId,
  results,
  category,
  timer,
  toastTimer,
  revision = 0;
const task = (id) => tasks.find((t) => t.id === id);
const path = (id) => '/tasks/' + id;
const post = (url, data = {}) => api(url, 'POST', data);
async function api(url, method = 'GET', data) {
  const r = await fetch('/api' + url, {
    method,
    headers: { 'X-Rail': '1', 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
  });
  if (r.status === 401 && session?.logged && url !== '/password') location.reload();
  const obj = await r.json();
  if (!r.ok) throw new Error(obj.detail || '操作失败');
  return obj;
}
function toast(text) {
  const target = dialog.open ? $('#dialog-body') : document.body;
  const box = $('#toast');
  target.append(box);
  box.textContent = text;
  box.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (box.hidden = true), 4500);
}
function close() {
  document.body.append($('#toast'));
  dialog.close();
  $('#dialog-body').replaceChildren();
}
function modal(title, content) {
  document.body.append($('#toast'));
  $('#toast').hidden = true;
  $('#dialog-body').innerHTML =
    `<div class="row modal-title"><h2>${title}</h2><button class="plain square" data-do="close" aria-label="关闭">${icon('close')}</button></div><div class="modal-content">${content}</div>`;
  if (!dialog.open) dialog.showModal();
  dialog.scrollTop = 0;
}
dialog.addEventListener('cancel', (e) => {
  e.preventDefault();
  close();
});
document.addEventListener(
  'load',
  (e) => {
    if (e.target.matches?.('.shot img')) {
      e.target.hidden = false;
      e.target.previousElementSibling.hidden = true;
    }
  },
  true,
);

async function dashboard(next = view) {
  const token = ++revision;
  clearTimeout(timer);
  view = next;
  const data = await api('/tasks');
  const logs = view === 'logs' ? await api('/logs') : null;
  if (token !== revision) return;
  tasks = data.tasks;
  root.innerHTML = frame(view, tasks.length, tasks.filter((t) => t.enabled).length, session.demo);
  if (logs) {
    $('#content').innerHTML =
      `<div class="card logs"><p>自动刷新 · 上次轮询 ${format(data.last_round)} · 下次轮询 ${format(data.next_round)}</p>` +
      logs
        .map(
          (l) =>
            `<div class="log ${l.level}"><time>${esc(l.at)}</time><strong>${esc(l.task)}</strong><span>${esc(l.message)}</span></div>`,
        )
        .join('') +
      '</div>';
  } else if (!tasks.length) {
    $('#content').innerHTML =
      `<div class="card empty"><div class="mini-landscape"></div><h2>还没有行程任务</h2><p>添加出发站、到达站和往返时间，开始比较票价。</p>${button('new', icon('plus') + ' 新建第一个任务', 'primary')}</div>`;
  } else {
    $('#content').innerHTML =
      `<div class="cards">${tasks.map((t) => taskCard(t, view === 'status')).join('')}</div>`;
  }
  timer = setTimeout(refresh, view === 'logs' ? 3500 : 15000);
}
async function refresh() {
  if (dialog.open || document.hidden) {
    timer = setTimeout(refresh, 3000);
    return;
  }
  try {
    await dashboard();
  } catch (e) {
    toast('本机服务暂时不可用，稍后重试');
    timer = setTimeout(refresh, 10000);
  }
}
async function search(id) {
  clearTimeout(timer);
  const token = ++revision;
  searchId = id;
  category = 'round';
  results = null;
  const t = task(id);
  view = 'tasks';
  const c = t.criteria;
  root.innerHTML = `${button('view', '← 返回任务', 'link back', 'tasks')}<div class="heading"><div><h1>${esc(c.origin)} ${icon('swap')} ${esc(c.dest)}</h1><p>${esc(t.owner)} · ${c.out.day} 去程 / ${c.back.day} 返程 · 时间窗前后 ${c.flex} 分钟</p></div>${button('edit', '编辑条件', 'plain', id)}</div>
  ${session.demo ? '<div class="notice">离线演示 · 以下车次与票价均为模拟数据</div>' : ''}
  <div id="results" class="empty">正在提交查询…</div>`;
  window.scrollTo(0, 0);
  await post(path(id) + '/search');
  async function check() {
    const job = await api(path(id) + '/search');
    if (token !== revision) return;
    if (job.running) {
      $('#results').innerHTML =
        `<h2>正在串行查询 ${job.done} / ${job.total}</h2><p>优先查询直达车次，再比较相邻日期和换乘。</p><progress value="${job.done}" max="${job.total || 1}"></progress>`;
      timer = setTimeout(() => check().catch((e) => toast(e.message)), 1200);
    } else {
      results = job;
      renderResults();
    }
  }
  await check();
}
function renderResults() {
  const el = $('#results');
  el.className = '';
  if (!results.results) {
    el.textContent = '任务已发生变化，请返回重新查询。';
    return;
  }
  const list = results.results[category] || [];
  el.innerHTML =
    results.errors.map((s) => `<p class="notice">${esc(s)}</p>`).join('') +
    `<nav>${Object.entries({ round: '往返组合', ...directions })
      .map(([k, v]) =>
        button('category', v + ' ' + (results.results[k]?.length || 0), k === category ? 'active' : '', k),
      )
      .join('')}</nav>
    <div class="row filters"><p class="fine">按已知票价优先 · 每类最多展示 36 个方案 · ${format(results.at)}</p><div class="actions">${button('manual', '登记起售', 'plain', searchId)}${button('search', '重新查询', 'plain', searchId)}</div></div>` +
    (list.length
      ? `<div class="cards">${list.map((i) => option(i)).join('')}</div>`
      : '<div class="card empty"><h2>暂无匹配方案</h2><p>可查看单程、调整时间或按官方信息登记起售。</p></div>');
}
function choose(id) {
  const item = results.results[category].find((o) => o.id === id);
  const fields = Object.entries(item.legs)
    .map(([k, l]) =>
      l.segments
        .map((s, i) =>
          s.status === 'presale' && !s.sale_at
            ? `<label>${directions[k]} ${esc(s.train)} 起售时刻（请核对官方公告）<input type="datetime-local" name="${k}:${i}" required></label>`
            : '',
        )
        .join(''),
    )
    .join('');
  modal(
    '确认监控方案',
    `<form id="select" data-id="${id}">${option(item, false)}${fields}<p>此操作会替换本任务的原有目标。有票时会立即提醒，不会自动下单。</p><button class="primary wide">确认并启动监控</button></form>`,
  );
}
async function click(el) {
  const { do: action, id } = el.dataset;
  switch (action) {
    case 'view':
      await dashboard(id);
      break;
    case 'new':
    case 'edit':
      modal(id ? '编辑任务' : '新建任务', taskForm(task(id), session));
      break;
    case 'eye': {
      const input = el.previousElementSibling;
      input.type = input.type === 'password' ? 'text' : 'password';
      break;
    }
    case 'close':
      close();
      break;
    case 'guide':
    case 'tutorial':
      modal('手机通知接入教程', guide(id || 'bark'));
      break;
    case 'account':
      modal(
        '账号设置',
        `<form id="password"><p>共享管理员 admin · 修改密码后，所有人都需要重新登录。</p><label>当前密码<input name="current" type="password" required autocomplete="current-password"></label><label>新密码<input type="password" name="password" required minlength="12" placeholder="至少 12 个字符" autocomplete="new-password"></label><label>再次输入新密码<input type="password" name="again" required autocomplete="new-password"></label><div class="actions end">${button('logout', '退出登录', 'danger')}<button class="primary">修改共享密码</button></div></form>`,
      );
      break;
    case 'logout':
      await post('/logout');
      location.reload();
      break;
    case 'delete':
      modal(
        '删除行程任务',
        `<p>确认删除 ${esc(task(id).owner)} 的 ${esc(task(id).criteria.origin)} → ${esc(task(id).criteria.dest)} 任务及监控状态？此操作无法撤销。</p><div class="actions end">${button('close', '取消')}${button('remove', '确认删除', 'danger', id)}</div>`,
      );
      break;
    case 'remove':
      await api(path(id), 'DELETE');
      close();
      await dashboard();
      break;
    case 'test': {
      const info = await post(path(id) + '/test');
      toast(info.result);
      await dashboard('status');
      break;
    }
    case 'switch':
      await post(path(id) + '/switch', { enabled: !task(id).enabled });
      await dashboard();
      break;
    case 'search':
      await search(id);
      break;
    case 'category':
      category = id;
      renderResults();
      break;
    case 'choose':
    case 'manual': {
      if (!session.demo && !task(action === 'choose' ? searchId : id).key_mask)
        throw Error('请先编辑任务并填写手机通知密钥');
      if (action === 'choose') choose(id);
      else modal('手动登记起售', manualForm(task(id), session));
      break;
    }
  }
}
async function submit(form, intent) {
  const id = form.dataset.id;
  if (form.id === 'login' || form.id === 'password') {
    const { again, ...data } = Object.fromEntries(new FormData(form));
    if (again !== undefined && again !== data.password) throw Error('两次输入的密码不一致');
    await post(form.id === 'password' ? '/password' : session.setup ? '/setup' : '/login', data);
    location.reload();
    return;
  }
  if (form.id === 'task') {
    const t = await api(id ? path(id) : '/tasks', id ? 'PUT' : 'POST', taskData(form));
    close();
    tasks = [t, ...tasks.filter((item) => item.id !== t.id)];
    if (intent === 'search') await search(t.id);
    else await dashboard(view === 'status' ? 'status' : 'tasks');
  } else {
    if (form.id === 'manual') await post(path(id) + '/manual', manualData(form));
    else if (form.id === 'select')
      await post(path(searchId) + '/select', {
        option: id,
        sale_times: Object.fromEntries(new FormData(form)),
      });
    close();
    await dashboard('tasks');
    toast('监控已启动');
  }
}
async function run(button, operation) {
  if (button) button.disabled = true;
  try {
    await operation();
  } catch (e) {
    toast(e.message);
  } finally {
    if (button) button.disabled = false;
  }
}
document.addEventListener('click', (e) => {
  const b = e.target.closest('button[data-do]');
  if (b) run(b, () => click(b));
});
document.addEventListener('submit', (e) => {
  e.preventDefault();
  run(e.submitter, () => submit(e.target, e.submitter?.name));
});
document.addEventListener('change', (e) => {
  const f = e.target;
  if (f.form?.id === 'manual' && f.type === 'checkbox') {
    const group = $('#fields-' + f.name);
    group.hidden = group.disabled = !f.checked;
  }
});
async function start() {
  session = await api('/session');
  $('#service').textContent = session.demo ? '离线演示' : session.local ? '本机服务正常' : '隧道已连接';
  $('#guide').insertAdjacentHTML('afterbegin', icon('book'));
  $('#account').hidden = !session.logged;
  if (session.logged) await dashboard();
  else root.innerHTML = gate(session);
}
start().catch((e) => {
  root.textContent = '无法连接管理服务：' + e.message;
});
