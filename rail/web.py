"""Local-only FastAPI admin. Run a single Uvicorn worker via main.py."""

import secrets
from contextlib import asynccontextmanager
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path
from time import monotonic

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import push
from .auth import Auth, Change, COOKIE, Credentials
from .demo import DemoRail
from .engine import Engine
from .models import Criteria, DIRECTIONS, Manual, SEATS, Segment, Selection, Switch, TaskForm, now_cn
from .planner import hubs, nearby
from .public import PublicRail
from .store import Store

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / 'web'


def local(request):
    host = request.headers.get('host', '').split(':')[0].lower()
    return host in ('127.0.0.1', 'localhost') and not any(
        h in request.headers
        for h in ('forwarded', 'cf-ray', 'cf-connecting-ip', 'x-forwarded-for', 'x-forwarded-host')
    )


def visible(t):
    allowed = (
        'id',
        'owner',
        'criteria',
        'cheaper',
        'channel',
        'selected',
        'enabled',
        'test',
        'last_check',
        'last_error',
    )
    return {
        **{k: t[k] for k in allowed},
        'key_mask': push.mask_key(t['push_key']),
        'hubs': hubs(Criteria.model_validate(t['criteria'])),
        'pending_count': len(t['pending']),
    }


def create_app(data_dir=None, demo=False, background=True, provider=None):
    data_dir = Path(data_dir or (ROOT / 'data'))
    cookie = COOKIE + '_demo' if demo else COOKIE

    @asynccontextmanager
    async def lifespan(app):
        nonlocal db, auth, engine
        db = Store(data_dir / ('demo.sqlite3' if demo else 'rail.sqlite3'))
        auth = Auth(db)
        engine = Engine(db, provider or (DemoRail() if demo else PublicRail()), demo)
        app.state.engine = engine
        db.log('离线演示已启动，不连接铁路与推送服务' if demo else '本机服务已启动')
        if background:
            engine.start()
        try:
            yield
        finally:
            await engine.close()
            db.log('本机服务已停止')
            db.close()

    db = auth = engine = None
    api = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @api.middleware('http')
    async def protect(req: Request, call_next):
        if not local(req) and req.headers.get('x-forwarded-proto', '').lower() != 'https':
            return JSONResponse({'detail': '外部访问必须使用 HTTPS 隧道并保留原始 Host'}, 403)
        if req.method not in ('GET', 'HEAD'):
            host = req.headers.get('host', '')
            origin = ('http://' if local(req) else 'https://') + host
            if req.headers.get('origin', origin) != origin or req.headers.get('x-rail') != '1':
                return JSONResponse({'detail': '请从管理页面发起操作'}, 403)
            if int(req.headers.get('content-length', '0')) > 32768:
                return JSONResponse({'detail': '请求内容过长'}, 413)
        response = await call_next(req)
        response.headers.update(
            {
                'Cache-Control': 'no-store',
                'X-Content-Type-Options': 'nosniff',
                'Referrer-Policy': 'no-referrer',
                'X-Frame-Options': 'DENY',
                'Content-Security-Policy': "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
            }
        )
        return response

    @api.exception_handler(RequestValidationError)
    async def invalid(req, exc):
        # Never echo passwords, notification keys or requests into error responses.
        first = exc.errors()[0]
        text = (
            first['msg'].removeprefix('Value error, ')
            if first['type'] == 'value_error'
            else '请检查输入格式和数值范围'
        )
        return JSONResponse({'detail': text}, 422)

    @api.get('/')
    async def home():
        return FileResponse(WEB / 'index.html')

    @api.get('/api/session')
    async def session(request: Request):
        token = request.cookies.get(cookie)
        return dict(
            setup=not db.password(),
            demo=demo,
            local=local(request),
            logged=auth.sessions.get(token, 0) > monotonic(),
            today=now_cn().date(),
            seats=SEATS,
        )

    @api.post('/api/setup')
    async def setup(form: Credentials, request: Request, response: Response):
        async with auth.lock:
            if db.password() or not local(request) or form.account != 'admin':
                raise HTTPException(403, '仅允许首次在本机初始化 admin')
            await auth.set_password(form.password)
            auth.login(response, False, cookie)
        return {'ok': True}

    @api.post('/api/login')
    async def login(form: Credentials, request: Request, response: Response):
        async with auth.lock:
            await auth.verify(form.account, form.password)
            auth.login(response, not local(request), cookie)
        return {'ok': True}

    async def authenticated(request: Request):
        auth.check(request.cookies.get(cookie))

    router = APIRouter(prefix='/api', dependencies=[Depends(authenticated)])

    @router.post('/logout')
    async def logout(request: Request, response: Response):
        auth.sessions.pop(request.cookies.get(cookie), None)
        response.delete_cookie(cookie)
        db.log('已退出登录')
        return {'ok': True}

    @router.post('/password')
    async def password(form: Change, response: Response):
        async with auth.lock:
            await auth.verify('admin', form.current)
            await auth.set_password(form.password)
        response.delete_cookie(cookie)
        return {'ok': True}

    @router.get('/logs')
    async def logs():
        return db.logs()

    @router.get('/tasks')
    async def tasks():
        return dict(
            tasks=[visible(t) for t in reversed(db.tasks.values())],
            next_round=engine.next_round,
            last_round=engine.last_round,
            now=now_cn(),
        )

    def find(tid):
        if tid not in db.tasks:
            raise HTTPException(404, '未找到该任务，请刷新')
        return db.tasks[tid]

    def require_key(t):
        if not t['push_key'] and not demo:
            raise HTTPException(400, '请先编辑任务并填写手机通知密钥')

    def save_form(form, old=None):
        if old is None and len(db.tasks) >= 24:
            raise HTTPException(400, '本机最多保留 24 个任务，请先清理过期行程')
        key = old['push_key'] if old and old['channel'] == form.channel and not form.clear_key else ''
        if form.push_key:
            try:
                key = push.validate_key(form.channel, form.push_key)
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from None
        criteria = form.criteria.model_dump(mode='json')
        if not old or old['criteria'] != criteria:
            today = now_cn().date()
            if not today <= form.criteria.out.day <= form.criteria.back.day <= today + timedelta(days=366):
                raise HTTPException(400, '去返日期应在今天到未来一年内')
            task = dict(
                id=old['id'] if old else secrets.token_hex(8),
                enabled=False,
                state={},
                selected={},
                pending={},
                last_check=None,
                last_error='',
                test=None,
            )
            engine.searches.pop(task['id'], None)
        else:
            task = deepcopy(old)
        if old and (old['push_key'], old['channel']) == (key, form.channel):
            task['test'] = old['test']
        else:
            task['test'] = None
            if old:
                task['enabled'] = False
                task['pending'] = {}
        task.update(
            owner=form.owner, criteria=criteria, cheaper=form.cheaper, push_key=key, channel=form.channel
        )
        db.save(task)
        db.log(
            ('已更新任务' if old else '已创建任务') + ' · ' + form.channel + ' ' + push.mask_key(key), task
        )
        return visible(task)

    @router.post('/tasks')
    async def create(form: TaskForm):
        return save_form(form)

    @router.put('/tasks/{tid}')
    async def edit(tid: str, form: TaskForm):
        return save_form(form, find(tid))

    @router.delete('/tasks/{tid}')
    async def remove(tid: str):
        task = find(tid)
        engine.searches.pop(tid, None)
        engine.tested.pop(tid, None)
        db.delete(tid)
        db.log('已删除任务', task)
        return {'ok': True}

    @router.post('/tasks/{tid}/search')
    async def search(tid: str):
        engine.start_search(find(tid))
        return {'ok': True}

    @router.get('/tasks/{tid}/search')
    async def results(tid: str):
        find(tid)
        return engine.searches.get(tid, {})

    @router.post('/tasks/{tid}/select')
    async def select(tid: str, form: Selection):
        original = find(tid)
        require_key(original)
        job = engine.searches.get(tid, {})
        now = now_cn()
        if not job.get('at') or now - datetime.fromisoformat(job['at']) > timedelta(minutes=10):
            raise HTTPException(400, '比价结果已过期，请重新查询')
        option = next(
            (o for group in job['results'].values() for o in group if o['id'] == form.option), None
        )
        if not option:
            raise HTTPException(400, '方案不存在，请重新查询')
        selected = {k: deepcopy(leg['segments']) for k, leg in option['legs'].items()}
        for name, rows in selected.items():
            for i, row in enumerate(rows):
                if datetime.fromisoformat(row['depart']) <= now:
                    raise HTTPException(400, '该方案已出发')
                sale = form.sale_times.get(f'{name}:{i}')
                if row['status'] == 'presale' and not row['sale_at']:
                    if not sale or sale.tzinfo or sale >= datetime.fromisoformat(row['depart']):
                        raise HTTPException(400, '请根据官方信息补充北京时间起售时刻')
                    row['sale_at'] = sale.isoformat()
        task = deepcopy(original)
        if original['selected'] == selected and original['enabled']:
            return visible(original)
        engine.activate(task, selected, now)
        return visible(task)

    @router.post('/tasks/{tid}/manual')
    async def manual(tid: str, form: Manual):
        task = deepcopy(find(tid))
        require_key(task)
        c = Criteria.model_validate(task['criteria'])
        now = now_cn()
        selected = {}
        for direction in DIRECTIONS:
            leg = getattr(form, direction)
            if not leg:
                continue
            if leg.depart <= now or leg.depart.date() not in nearby(getattr(c, direction), now.date()):
                raise HTTPException(400, '手动登记日期须在任务日期偏移范围内，且车次尚未出发')
            a, b = (c.origin, c.dest) if direction == 'out' else (c.dest, c.origin)
            s = Segment(
                **leg.model_dump(), origin=a, dest=b, status='presale' if leg.sale_at > now else 'unknown'
            )
            selected[direction] = [s.model_dump(mode='json')]
        if not selected or (
            form.out
            and form.back
            and form.back.depart < form.out.arrive + timedelta(minutes=c.min_transfer)
        ):
            raise HTTPException(400, '请选择方向并确保往返衔接时间充足')
        engine.activate(task, selected, now)
        return visible(task)

    @router.post('/tasks/{tid}/switch')
    async def switch(tid: str, form: Switch):
        task = deepcopy(find(tid))
        if form.enabled:
            require_key(task)
            if not task['selected']:
                raise HTTPException(400, '请先选择或登记目标方案')
            engine.wake.set()
        task['enabled'] = form.enabled
        db.save(task)
        db.log('恢复监控' if form.enabled else '暂停监控', task)
        return visible(task)

    @router.post('/tasks/{tid}/test')
    async def test(tid: str):
        task = find(tid)
        require_key(task)
        if monotonic() - engine.tested.get(tid, -1000) < 15:
            raise HTTPException(429, '请等待 15 秒再测试')
        engine.tested[tid] = monotonic()
        return await engine.test_push(task)

    api.include_router(router)
    api.mount('/static', StaticFiles(directory=WEB), name='static')
    return api
