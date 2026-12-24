"""In-process HTTP tests. No external connections or real notifications."""

import tempfile
import time
import unittest
from datetime import timedelta
from unittest.mock import patch, AsyncMock

from fastapi.testclient import TestClient

from rail.demo import DemoRail
from rail.models import now_cn
from rail.web import create_app


class AppTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.app = create_app(folder.name, demo=False, background=False, provider=DemoRail())
        self.c = self.enterContext(
            TestClient(self.app, base_url='http://127.0.0.1:8765', headers={'X-Rail': '1'})
        )
        self.auth = dict(account='admin', password='temporary test passphrase')
        today = now_cn().date()
        self.form = {
            'owner': '测试人',
            'channel': 'ntfy',
            'push_key': 'https://ntfy.sh/example-test-8224',
            'criteria': dict(
                origin='北京南',
                dest='上海虹桥',
                out=dict(day=str(today + timedelta(days=7)), start='07:00', end='11:00'),
                back=dict(day=str(today + timedelta(days=10)), start='15:00', end='19:00'),
            ),
        }

    def post(self, path, data=None, expected=200):
        r = self.c.post('/api/' + path, json=data or {})
        self.assertEqual(r.status_code, expected, r.text)
        return r.json()

    def create(self):
        self.post('setup', self.auth)
        t = self.post('tasks', self.form)
        self.assertEqual(t['key_mask'], '****8224')
        self.assertNotIn('push_key', t)
        return 'tasks/' + t['id']

    def test_demo_search_selection_through_running_scheduler(self):
        # Actual lifespan jobs, temporary database, no live clients or push keys.
        with (
            tempfile.TemporaryDirectory() as folder,
            TestClient(
                create_app(folder, demo=True), base_url='http://127.0.0.1:8766', headers={'X-Rail': '1'}
            ) as client,
        ):
            setup = client.post('/api/setup', json=self.auth)
            self.assertEqual(setup.status_code, 200)
            self.assertIn('rail_session_demo', setup.cookies)
            form = dict(self.form, push_key='')
            form['criteria'] = dict(self.form['criteria'], trains=['D21', 'D38'])
            task = client.post('/api/tasks', json=form).json()
            base = '/api/tasks/' + task['id']
            self.assertEqual(client.post(base + '/search').status_code, 200)
            for _ in range(100):
                job = client.get(base + '/search').json()
                if not job['running']:
                    break
                time.sleep(0.02)
            primary = next(o for o in job['results']['round'] if o['label'] == '主选方案')
            response = client.post(base + '/select', json={'option': primary['id']})
            self.assertTrue(response.json()['enabled'])
            for _ in range(100):
                saved = client.get('/api/tasks').json()['tasks'][0]
                if not saved['pending_count'] and saved['last_check']:
                    break
                time.sleep(0.03)
            self.assertEqual(saved['pending_count'], 0)
            self.assertTrue(saved['last_check'])
            messages = [entry['message'] for entry in client.get('/api/logs').json()]
            self.assertEqual(
                [m for m in messages if m.startswith('演示模拟：')],
                ['演示模拟：【往返组合】目标方案有票，请打开 12306 下单'],
            )

    def test_login_logout_change_password_and_cookie(self):
        self.assertEqual(self.c.get('/api/tasks').status_code, 401)
        self.assertEqual(self.c.get('/api/logs').status_code, 401)
        self.post('setup', dict(self.auth, password='short'), 400)
        self.post('setup', self.auth)
        self.post('setup', self.auth, 403)
        saved = self.c.portal.call(self.app.state.engine.db.password)
        self.assertTrue(saved.startswith('scrypt$'))
        self.assertNotIn(self.auth['password'], saved)
        self.post('logout')
        self.assertEqual(self.c.get('/api/tasks').status_code, 401)
        self.post('login', self.auth)
        self.assertTrue(self.c.get('/api/session').json()['logged'])
        self.post('password', {'current': self.auth['password'], 'password': 'long replacement for tests'})
        self.assertEqual(self.c.get('/api/tasks').status_code, 401)
        self.post('login', self.auth, 401)
        self.post('login', dict(self.auth, password='long replacement for tests'))

    def test_bad_credentials_are_rate_limited(self):
        self.post('setup', self.auth)
        self.post('logout')
        for _ in range(6):
            self.post('login', dict(self.auth, password='incorrect'), 401)
        self.post('login', self.auth, 429)

    def test_tunnel_requires_https_and_cannot_initialize(self):
        host = {'Host': 'example.invalid'}
        self.assertEqual(self.c.get('/api/session', headers=host).status_code, 403)
        host['X-Forwarded-Proto'] = 'https'
        self.assertEqual(self.c.post('/api/setup', headers=host, json=self.auth).status_code, 403)
        self.post('setup', self.auth)
        response = self.c.post('/api/login', headers=host, json=self.auth)
        self.assertEqual(response.status_code, 200)
        for item in ('HttpOnly', 'Secure', 'SameSite=strict'):
            self.assertIn(item, response.headers['set-cookie'])
        self.assertEqual(
            self.c.post('/api/logout', headers={'origin': 'https://other.invalid'}).status_code, 403
        )

    def test_save_search_select_roundtrip_and_pause(self):
        path = self.create()
        self.post(path + '/search')
        for _ in range(40):
            job = self.c.get('/api/' + path + '/search').json()
            if not job['running']:
                break
            time.sleep(0.02)
        self.assertFalse(job['running'])
        self.assertFalse(job['errors'])
        item = next(r for r in job['results']['round'] if r['label'] == '主选方案')
        self.post(path + '/select', {'option': '0' * 20}, 400)
        selected = self.post(path + '/select', {'option': item['id']})
        self.assertTrue(selected['enabled'])
        self.assertEqual(set(selected['selected']), {'out', 'back'})
        self.assertEqual(selected['pending_count'], 2)
        self.assertFalse(self.post(path + '/switch', {'enabled': False})['enabled'])
        self.assertTrue(self.post(path + '/switch', {'enabled': True})['enabled'])
        single = self.post(path + '/select', {'option': job['results']['out'][0]['id']})
        self.assertEqual(list(single['selected']), ['out'])
        response = self.c.put('/api/' + path, json=dict(self.form, owner='另一个昵称', push_key=''))
        self.assertEqual(response.json()['key_mask'], '****8224')
        self.assertTrue(response.json()['enabled'])
        self.assertEqual(self.c.delete('/api/' + path).status_code, 200)
        self.assertEqual(self.c.get('/api/tasks').json()['tasks'], [])

    def test_manual_presale_and_test_notification(self):
        path = self.create()
        depart = self.form['criteria']['out']['day'] + 'T08:00'
        arrive = self.form['criteria']['out']['day'] + 'T12:00'
        sale = (now_cn() + timedelta(minutes=10)).isoformat()
        data = {
            'out': dict(
                train='G103', seat='二等座', depart=depart, arrive=arrive, sale_at=sale, price=56000
            )
        }
        selected = self.post(path + '/manual', data)
        self.assertEqual(selected['pending_count'], 1)
        self.assertEqual(selected['selected']['out'][0]['status'], 'presale')
        with patch('rail.push.send', new_callable=AsyncMock) as sender:
            self.assertTrue(self.post(path + '/test')['ok'])
            self.post(path + '/test', expected=429)
            sender.assert_awaited_once()
        tasks = self.c.get('/api/tasks')
        self.assertTrue(tasks.json()['tasks'][0]['test']['ok'])
        self.assertNotIn('example-test-', tasks.text + self.c.get('/api/logs').text)

    def test_key_required_for_actual_monitoring(self):
        self.form['push_key'] = ''
        self.post('setup', self.auth)
        task = self.post('tasks', self.form)
        self.post('tasks/' + task['id'] + '/test', expected=400)
        self.post('tasks/' + task['id'] + '/switch', {'enabled': True}, 400)
        self.post('tasks', dict(self.form, password='forbidden'), 422)
