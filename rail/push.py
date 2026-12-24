"""四个官方推送渠道。每次调用只发送一次，不负责调度或重试。"""

import re

import httpx


_BARK = 'https://api.day.app/'
_NTFY = 'https://ntfy.sh/'
_ENTRY = 'https://www.12306.cn/'
_LABEL = '打开 12306 官网'
_PATTERNS = {
    'bark': r'[\w-]{1,256}',
    'ntfy': r'[\w-]{1,64}',
    'serverchan': r'SCT[\w-]{1,253}',
    'pushplus': r'[\w-]{1,256}',
}


class PushError(Exception):
    """可直接展示的推送错误，不包含请求地址、密钥或服务商原文。"""


def validate_key(channel: str, key: str) -> str:
    """返回去掉首尾空白和可选官方前缀的裸密钥或主题，保留大小写。"""
    if not isinstance(channel, str) or channel not in _PATTERNS:
        raise ValueError('不支持该推送渠道')
    if not isinstance(key, str) or not key.strip():
        raise ValueError('请填写推送密钥或主题')
    key = key.strip()
    prefix = {'bark': _BARK, 'ntfy': _NTFY}.get(channel)
    if prefix and key[: len(prefix)].lower() == prefix:
        key = key[len(prefix) :].removesuffix('/')
    # 只接受单个 ASCII 标识符，不解析用户提供的主机、端口或编码路径。
    if not re.fullmatch(_PATTERNS[channel], key, re.ASCII):
        raise ValueError('推送密钥或主题格式不正确，请核对渠道和输入')
    return key


def mask_key(key: str) -> str:
    """短密钥全部遮盖，其他密钥最多显示末四位。"""
    key = key.strip()
    if not key:
        return ''
    return '****' + (key[-4:] if len(key) > 4 else '')


def _request(channel: str, key: str, title: str, body: str) -> httpx.Request:
    text = f'{body}\n\n{_LABEL}：{_ENTRY}'
    if channel == 'bark':
        return httpx.Request(
            'POST',
            _BARK + 'push',
            json={
                'device_key': key,
                'title': title,
                'body': text,
                'url': _ENTRY,
            },
        )
    if channel == 'ntfy':
        # JSON 发布避免把中文标题写进 HTTP 头，也不在路径里暴露主题。
        return httpx.Request(
            'POST',
            _NTFY,
            json={
                'topic': key,
                'title': title,
                'message': text,
                'click': _ENTRY,
            },
        )
    markdown = f'{body}\n\n[{_LABEL}]({_ENTRY})'
    if channel == 'serverchan':
        return httpx.Request(
            'POST',
            f'https://sctapi.ftqq.com/{key}.send',
            data={
                'title': title,
                'desp': markdown,
            },
        )
    return httpx.Request(
        'POST',
        'https://www.pushplus.plus/send',
        json={
            'token': key,
            'title': title,
            'content': markdown,
            'template': 'markdown',
        },
    )


def _accepted(channel: str, key: str, result: object) -> bool:
    if not isinstance(result, dict):
        return False
    if channel == 'ntfy':
        # ntfy 成功时返回消息事件，而不是数字业务码。
        message_id = result.get('id')
        return (
            result.get('event') == 'message'
            and isinstance(message_id, str)
            and bool(message_id.strip())
            and result.get('topic', key) == key
            and 'error' not in result
            and 'code' not in result
        )
    code = result.get('code')
    if channel == 'serverchan':
        data = result.get('data', {})
        if not isinstance(data, dict):
            return False
        # False 在 Python 中等于 0，不能将其当成成功码。
        codes = (code, result.get('errno', 0), data.get('errno', 0))
        return all(type(value) is int and value == 0 for value in codes)
    return type(code) is int and code == 200


async def _post(request: httpx.Request) -> httpx.Response:
    # 直接单次传输：不处理 Location，避免 AsyncClient 的 INFO 日志记录 SCT 路径。
    request.extensions['timeout'] = httpx.Timeout(10, connect=5).as_dict()
    async with httpx.AsyncHTTPTransport(trust_env=False) as transport:
        response = await transport.handle_async_request(request)
        try:
            if response.is_success:
                await response.aread()
            return response
        finally:
            await response.aclose()


async def send(channel: str, key: str, title: str, body: str) -> None:
    """成功表示服务商已受理，不保证手机已收到。"""
    try:
        key = validate_key(channel, key)
    except ValueError as exc:
        raise PushError(str(exc)) from None

    try:
        response = await _post(_request(channel, key, title, body))
        if not response.is_success:
            error = '推送服务请求未成功，请检查配置或稍后重试'
        elif not _accepted(channel, key, response.json()):
            error = '推送服务未确认受理，请检查密钥、主题和额度'
        else:
            return
    except httpx.TimeoutException:
        error = '推送请求超时，请稍后重试'
    except (httpx.HTTPError, OSError):
        error = '推送网络请求失败，请检查网络连接'
    except ValueError:
        error = '推送服务响应格式异常'
    except Exception:
        error = '推送失败，请检查配置或稍后重试'
    # 在 except 块外抛出，避免异常链携带底层请求、响应或密钥。
    raise PushError(error)
