"""Single shared administrator, server-side sessions and bounded login attempts."""

import asyncio
import hashlib
import secrets
from collections import deque
from time import monotonic

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

COOKIE = 'rail_session'
LIFETIME = 12 * 60 * 60


class Credentials(BaseModel):
    model_config = ConfigDict(extra='forbid')
    account: str = Field(max_length=32)
    password: str = Field(max_length=128, repr=False)


class Change(BaseModel):
    model_config = ConfigDict(extra='forbid')
    current: str = Field(max_length=128, repr=False)
    password: str = Field(max_length=128, repr=False)


def digest(password, salt):
    derived = hashlib.scrypt(
        password.encode(), salt=bytes.fromhex(salt), n=32768, r=8, p=3, dklen=32, maxmem=64 * 1024**2
    )
    return 'scrypt$' + salt + '$' + derived.hex()


class Auth:
    def __init__(self, db):
        self.db = db
        self.sessions = {}
        self.failures = deque()
        self.lock = asyncio.Lock()

    def check(self, token):
        if self.sessions.get(token, 0) <= monotonic():
            raise HTTPException(401, '请先登录，或重新登录已过期的会话')

    async def set_password(self, password):
        if len(password.strip()) < 12:
            raise HTTPException(400, '共享密码请至少使用 12 个字符')
        value = await asyncio.to_thread(digest, password, secrets.token_hex(16))
        self.db.set_password(value)
        self.sessions.clear()
        self.failures.clear()
        self.db.log('已设置共享密码，原有会话已注销')

    async def verify(self, account, password):
        now = monotonic()
        while self.failures and self.failures[0] <= now - 300:
            self.failures.popleft()
        if len(self.failures) >= 6:
            raise HTTPException(429, '登录尝试过多，请 5 分钟后再试')
        saved = self.db.password()
        if not saved:
            raise HTTPException(403, '请先在本机设置共享密码')
        candidate = await asyncio.to_thread(digest, password, saved.split('$')[1])
        if not secrets.compare_digest(candidate, saved) or account != 'admin':
            self.failures.append(now)
            self.db.log('共享账号验证失败', level='warn')
            raise HTTPException(401, '账号或密码错误')

    def login(self, response, remote, cookie=COOKIE):
        now = monotonic()
        self.sessions = {key: expiry for key, expiry in self.sessions.items() if expiry > now}
        if len(self.sessions) >= 32:
            self.sessions.pop(next(iter(self.sessions)))
        token = secrets.token_urlsafe(32)
        self.sessions[token] = now + LIFETIME
        response.set_cookie(
            cookie, token, max_age=LIFETIME, httponly=True, secure=remote, samesite='strict'
        )
        self.db.log('共享账号已登录')
