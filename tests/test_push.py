"""仅用本地 MockTransport 检查推送协议，不连接推送服务。"""

import asyncio
import json
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs

import httpx

from rail import push


KEYS = {
    'bark': 'BarkSecret_8X9a',
    'ntfy': 'Train_Secret-8X9a',
    'serverchan': 'SCT123Secret8X9a',
    'pushplus': 'PushPlusSecret8X9a',
}
TITLE = '【往返】有票提醒'
BODY = '北京南 → 上海虹桥\n二等座 & 一等座 + 候补'
ENTRY = 'https://www.12306.cn/'
PRIVATE = '服务商原文 https://sctapi.ftqq.com/SCT123Secret8X9a.send'


class KeyTests(unittest.TestCase):
    def test_normalize(self):
        for channel, key in KEYS.items():
            with self.subTest(channel=channel):
                self.assertEqual(push.validate_key(channel, f'  {key}\n'), key)
        self.assertEqual(push.validate_key('bark', ' https://api.day.app/Ab-Cd_12 '), 'Ab-Cd_12')
        self.assertEqual(push.validate_key('ntfy', 'HTTPS://NTFY.SH/Train_42/'), 'Train_42')
        self.assertEqual(push.validate_key('ntfy', 'a' * 64), 'a' * 64)

    def test_invalid_keys(self):
        for channel in KEYS:
            for key in (
                '',
                ' \n',
                None,
                'SCTa b',
                'SCTa\nb',
                'SCT中文',
                'SCTa?x',
                'SCTa/b',
                'SCTa#b',
                'SCTa%2Fb',
                'SCTa\\b',
                'SCTa:b',
                'https://example.org/SCTa',
            ):
                with self.subTest(channel=channel, key=key), self.assertRaises(ValueError):
                    push.validate_key(channel, key)
        for channel, key in [
            ('unknown', 'abc'),
            ('serverchan', 'SC1234'),
            ('serverchan', 'SCT'),
            ('ntfy', 'a' * 65),
            ('pushplus', 'https://www.pushplus.plus/send'),
        ]:
            with self.subTest(channel=channel, key=key), self.assertRaises(ValueError):
                push.validate_key(channel, key)

    def test_only_official_urls_without_ports_or_extra_components(self):
        for channel, host in [('bark', 'api.day.app'), ('ntfy', 'ntfy.sh')]:
            for url in (
                f'http://{host}/Secret',
                f'https://{host}:443/Secret',
                f'https://{host}:8443/Secret',
                f'https://user@{host}/Secret',
                f'https://{host}@example.org/Secret',
                f'https://{host}.example.org/Secret',
                f'https://{host}/',
                f'https://{host}//Secret',
                f'https://{host}/Secret/path',
                f'https://{host}/Secret?',
                f'https://{host}/Secret#',
                f'https://{host}/%53ecret',
            ):
                with self.subTest(url=url), self.assertRaises(ValueError) as caught:
                    push.validate_key(channel, url)
                self.assertNotIn('Secret', str(caught.exception))
                self.assertNotIn(host, str(caught.exception))

    def test_mask(self):
        self.assertEqual(push.mask_key(''), '')
        self.assertEqual(push.mask_key('  '), '')
        self.assertEqual(push.mask_key('abc'), '****')
        self.assertEqual(push.mask_key('abcd'), '****')
        for key in KEYS.values():
            self.assertEqual(push.mask_key(key), '****8X9a')


class SendTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.requests = []
        self.reply = httpx.Response(200, json={'code': 200})
        mock_transport = httpx.MockTransport(self.respond)
        self.transport = self.enterContext(
            patch.object(push.httpx, 'AsyncHTTPTransport', return_value=mock_transport)
        )

    def respond(self, request):
        self.requests.append(request)
        if isinstance(self.reply, BaseException):
            raise self.reply
        return self.reply

    async def check_request(self, channel, url, key=None):
        with self.assertNoLogs('httpx', level='INFO'):
            result = await push.send(channel, key or KEYS[channel], TITLE, BODY)
        self.assertIsNone(result)
        self.transport.assert_called_once_with(trust_env=False)
        self.assertEqual(len(self.requests), 1)
        request = self.requests[0]
        self.assertEqual(request.method, 'POST')
        self.assertEqual(str(request.url), url)
        self.assertGreater(request.extensions['timeout']['read'], 0)
        return request

    def check_text(self, text):
        self.assertIn(BODY, text)
        self.assertIn('打开 12306', text)
        self.assertIn(ENTRY, text)

    async def test_bark_json(self):
        request = await self.check_request(
            'bark', 'https://api.day.app/push', 'https://api.day.app/' + KEYS['bark']
        )
        data = json.loads(request.content)
        self.assertEqual(data['device_key'], KEYS['bark'])
        self.assertEqual(data['title'], TITLE)
        self.assertEqual(data['url'], ENTRY)
        self.check_text(data['body'])

    async def test_ntfy_json_unicode_and_click(self):
        self.reply = httpx.Response(200, json={'event': 'message', 'id': '123', 'topic': KEYS['ntfy']})
        request = await self.check_request('ntfy', 'https://ntfy.sh/', 'https://ntfy.sh/' + KEYS['ntfy'])
        data = json.loads(request.content)
        self.assertEqual(data['topic'], KEYS['ntfy'])
        self.assertEqual(data['title'], TITLE)
        self.assertEqual(data['click'], ENTRY)
        self.check_text(data['message'])

    async def test_serverchan_form(self):
        self.reply = httpx.Response(200, json={'code': 0, 'data': {'errno': 0, 'error': 'SUCCESS'}})
        request = await self.check_request(
            'serverchan', f"https://sctapi.ftqq.com/{KEYS['serverchan']}.send"
        )
        form = parse_qs(request.content.decode())
        self.assertEqual(form['title'], [TITLE])
        self.check_text(form['desp'][0])
        self.assertIn(f']({ENTRY})', form['desp'][0])

    async def test_pushplus_markdown(self):
        request = await self.check_request('pushplus', 'https://www.pushplus.plus/send')
        data = json.loads(request.content)
        self.assertEqual(data['token'], KEYS['pushplus'])
        self.assertEqual(data['title'], TITLE)
        self.assertEqual(data['template'], 'markdown')
        self.check_text(data['content'])
        self.assertIn(f']({ENTRY})', data['content'])

    async def check_failure(self, channel, key=None):
        before = len(self.requests)
        with self.assertRaises(push.PushError) as caught:
            await push.send(channel, key or KEYS[channel], TITLE, BODY)
        message = str(caught.exception)
        self.assertRegex(message, '[一-鿿]')
        for fragment in ('Secret', '服务商原文', 'http', 'ftqq.com', TITLE, BODY):
            self.assertNotIn(fragment, message)
        self.assertEqual(len(self.requests) - before, 0 if key else 1)
        return caught.exception

    async def test_invalid_input_never_sent(self):
        await self.check_failure('bark', 'https://example.org/Secret')
        await self.check_failure('Secret', 'Secret')
        self.transport.assert_not_called()

    async def test_business_errors_despite_http_success(self):
        for channel, result in [
            ('bark', {'code': 400}),
            ('bark', {'code': '200'}),
            ('bark', {}),
            ('ntfy', {'code': 40001, 'error': PRIVATE}),
            ('ntfy', {'event': 'message'}),
            ('ntfy', {'event': 'open', 'id': '1'}),
            ('ntfy', {'event': 'message', 'id': '1', 'topic': 'different'}),
            ('serverchan', {'code': 40001}),
            ('serverchan', {'code': False}),
            ('serverchan', {'code': 0, 'data': {'errno': 1}}),
            ('pushplus', {'code': 500}),
            ('pushplus', {'code': 0}),
        ]:
            with self.subTest(channel=channel, result=result):
                self.reply = httpx.Response(200, json={**result, 'message': PRIVATE})
                await self.check_failure(channel)

    async def test_http_failure_and_redirects_never_followed(self):
        for status in (301, 302, 303, 307, 308, 403, 429, 503):
            with self.subTest(status=status):
                self.reply = httpx.Response(
                    status,
                    headers={'Location': 'https://example.org/Secret'},
                    json={'code': 0, 'message': PRIVATE},
                )
                await self.check_failure('serverchan')

    async def test_unexpected_responses(self):
        for content in (b'', b'null', b'[]', b'\xff', PRIVATE.encode()):
            with self.subTest(content=content):
                self.reply = httpx.Response(200, content=content)
                await self.check_failure('bark')

    async def test_transport_failures_do_not_expose_original_exception(self):
        for error in (httpx.ReadTimeout, httpx.ConnectError, OSError, RuntimeError):
            with self.subTest(error=error):
                self.reply = error(PRIVATE)
                exc = await self.check_failure('serverchan')
                self.assertIsNone(exc.__cause__)
                self.assertIsNone(exc.__context__)

    async def test_cancellation_propagates(self):
        self.reply = asyncio.CancelledError()
        with self.assertRaises(asyncio.CancelledError):
            await push.send('ntfy', KEYS['ntfy'], TITLE, BODY)
