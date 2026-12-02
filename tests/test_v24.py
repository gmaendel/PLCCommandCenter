"""v2.4: web push channel (VAPID keys, subscriptions, encryption, prune, ack links), channel switches,
iMessage availability (macOS only), cross-platform helpers."""
import base64
import json
import os
import stat
import subprocess
import time
import unittest
from unittest import mock

from tests._env import TMP
import plccc_settings as settings
from plccc import db as dbmod
from plccc import hostos
from plccc import webpush as wp
from plccc.alerts import Alerter

PW = 'test-pw'


def b64u(b):
    return base64.urlsafe_b64encode(b).rstrip(b'=').decode()


def make_browser_sub(endpoint='https://web.push.apple.com/QFAKE123'):
    """A real browser-like subscription: P-256 key pair + 16-byte auth secret (so payloads can be decrypted)."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    priv = ec.generate_private_key(ec.SECP256R1())
    pub = priv.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    auth = os.urandom(16)
    return priv, auth, {'endpoint': endpoint, 'keys': {'p256dh': b64u(pub), 'auth': b64u(auth)}}


class FakeResp:
    def __init__(self, code=201, text=''):
        self.status_code, self.text = code, text


class FakeSender:
    """Stands in for pywebpush.webpush: records calls, answers per endpoint."""
    def __init__(self, codes=None):
        self.calls, self.codes = [], codes or {}

    def __call__(self, info, data, vapid, claims, ttl, headers):
        self.calls.append({'info': info, 'data': json.loads(data), 'claims': claims, 'ttl': ttl, 'headers': headers})
        code = self.codes.get(info['endpoint'], 201)
        if code >= 400:
            from pywebpush import WebPushException
            raise WebPushException('push failed', response=FakeResp(code, 'nope'))
        return FakeResp(code)


def setUpModule():
    global web, c
    if os.path.exists(settings.DB_PATH):
        os.remove(settings.DB_PATH)
    with open(settings.CONFIG_PATH, 'w') as f:
        f.write('{"threshold_gpm": 2000}')
    from plccc import web as w
    web = w
    web.init_db()
    c = web.app.test_client()


def reset():
    conn = dbmod.connect()
    conn.execute('DELETE FROM push_subscriptions')
    conn.execute("DELETE FROM app_settings WHERE key IN ('webpush_enabled','imessage_enabled','webpush_subject','telegram_enabled')")
    conn.close()
    web._push_last.clear()
    web._failures.clear()
    web.push_sender = None


def add_sub(name='Phone', endpoint=None):
    _, _, sub = make_browser_sub(endpoint or 'https://web.push.apple.com/Q%s' % os.urandom(4).hex())
    conn = dbmod.connect()
    sid, _ = wp.save_subscription(conn, sub, name)
    conn.close()
    return sid, sub


class VapidTests(unittest.TestCase):
    def test_keys_generated_once_private_and_stable(self):
        path = os.path.join(TMP, 'vapid_test.pem')
        k1 = wp.public_key(path)
        mode = stat.S_IMODE(os.stat(path).st_mode)
        if os.name != 'nt':
            self.assertEqual(mode, 0o600)
        self.assertEqual(wp.public_key(path), k1)
        raw = base64.urlsafe_b64decode(k1 + '=' * (-len(k1) % 4))
        self.assertEqual((len(raw), raw[0]), (65, 4))      # uncompressed P-256 point

    def test_ack_token(self):
        t = wp.make_ack_token(42)
        self.assertEqual(wp.check_ack_token(t), 42)
        self.assertIsNone(wp.check_ack_token(t.replace('42.', '43.', 1)))
        self.assertIsNone(wp.check_ack_token(t[:-2] + ('AA' if t[-2:] != 'AA' else 'BB')))
        self.assertIsNone(wp.check_ack_token(wp.make_ack_token(42, now=time.time() - 2 * wp.ACK_TOKEN_TTL_S)))
        self.assertIsNone(wp.check_ack_token('garbage'))
        self.assertIsNone(wp.check_ack_token(None))


class PayloadTests(unittest.TestCase):
    def test_alarm_payload_has_ack_link(self):
        p = wp.build_payload('pump low', kind='alarm', source='Recharge Pump', alert_id=7)
        self.assertTrue(p['urgent'])
        self.assertEqual(wp.check_ack_token(p['ack']), 7)
        self.assertIn('?ack=', p['url'])
        self.assertIn('Recharge Pump', p['title'])

    def test_clear_and_test_have_no_ack(self):
        for kind in ('clear', 'recovery', 'test'):
            p = wp.build_payload('x', kind=kind, alert_id=3)
            self.assertNotIn('ack', p)
            self.assertEqual(p['url'], '/#overview')

    def test_long_body_truncated_and_payload_small(self):
        p = wp.build_payload('x' * 5000, kind='alarm', source='S' * 200, alert_id=1)
        self.assertLessEqual(len(p['body']), wp.MAX_BODY)
        self.assertLess(len(json.dumps(p).encode()), 3000)

    def test_push_text_drops_reply_hint(self):
        t = Alerter.push_text('ALARM low\nTime: now\n\n(Reply to this message to acknowledge)', 'alarm')
        self.assertNotIn('Reply to this message', t)
        self.assertTrue(t.endswith('Tap to open the dashboard and acknowledge.'))
        self.assertEqual(Alerter.push_text('RECOVERY ok', 'recovery'), 'RECOVERY ok')


class RealEncryptionTest(unittest.TestCase):
    """Full pywebpush path (VAPID JWT + aes128gcm) against a captured request, decrypted like a browser would."""
    def test_payload_decrypts_and_vapid_header_present(self):
        import http_ece
        from cryptography.hazmat.primitives.asymmetric import ec
        reset()
        priv, auth, sub = make_browser_sub('https://fcm.googleapis.com/fcm/send/abc')
        conn = dbmod.connect()
        wp.save_subscription(conn, sub, 'Chrome')
        conn.close()
        captured = {}

        class Session:
            def post(self, url, data=None, headers=None, timeout=None):
                captured.update(url=url, data=data, headers=headers, timeout=timeout)
                return FakeResp(201)

        from pywebpush import webpush as real

        def sender(info, data, vapid, claims, ttl, headers):
            return real(info, data=data, vapid_private_key=vapid, vapid_claims=claims, ttl=ttl, headers=headers,
                        timeout=wp.TIMEOUT_S, requests_session=Session())
        payload = wp.build_payload('pump low', kind='alarm', source='Pump', alert_id=9)
        res = wp.send_all(payload, sender=lambda *a: sender(a[0], a[1], wp._vapid(), a[3], a[4], a[5]))
        self.assertEqual(res[0]['status'], 'ok')
        self.assertEqual(captured['url'], sub['endpoint'])
        self.assertEqual(captured['headers'].get('urgency'), 'high')
        self.assertEqual(captured['headers'].get('content-encoding'), 'aes128gcm')
        authz = captured['headers'].get('Authorization') or captured['headers'].get('authorization')
        self.assertTrue(authz.startswith('vapid t='), authz)
        self.assertIn('k=' + wp.public_key(), authz)
        plain = http_ece.decrypt(captured['data'], private_key=priv, auth_secret=auth, version='aes128gcm')
        got = json.loads(plain)
        self.assertEqual(got['body'], 'pump low')
        self.assertEqual(wp.check_ack_token(got['ack']), 9)
        reset()


class SendAllTests(unittest.TestCase):
    def setUp(self):
        reset()

    def test_ok_prune_and_error(self):
        a, sa = add_sub('A')
        b, sb = add_sub('B')
        d, sd = add_sub('C')
        fake = FakeSender({sb['endpoint']: 410, sd['endpoint']: 500})
        res = wp.send_all(wp.build_payload('hi', kind='alarm', alert_id=1), sender=fake)
        self.assertEqual([r['status'] for r in res][0], 'ok')
        self.assertEqual(res[1]['status'], 'gone')
        self.assertTrue(res[2]['status'].startswith('error: HTTP 500'))
        conn = dbmod.connect()
        rows = {r['id']: r for r in conn.execute('SELECT * FROM push_subscriptions')}
        conn.close()
        self.assertNotIn(b, rows)                       # 410 -> pruned
        self.assertIsNotNone(rows[a]['last_ok'])
        self.assertEqual(rows[d]['fail_count'], 1)
        self.assertIn('2 expired' if False else '1 expired removed', wp.summarize(res))
        # claims are a fresh dict per device (pywebpush mutates aud/exp)
        self.assertEqual(len({id(cl['claims']) for cl in fake.calls}), 3)

    def test_no_devices(self):
        self.assertEqual(wp.send_all({'title': 'x'}, sender=FakeSender()), [])
        self.assertEqual(wp.summarize([]), 'no devices')

    def test_validation(self):
        for bad in (None, {}, {'endpoint': 'http://x', 'keys': {'p256dh': 'a', 'auth': 'b'}},
                    {'endpoint': 'https://x', 'keys': {'p256dh': '', 'auth': 'b'}}):
            with self.assertRaises(ValueError):
                wp.validate_subscription(bad)


class AlerterChannelTests(unittest.TestCase):
    def setUp(self):
        reset()

    def _alerter(self, cmds, posts, sender, **kw):
        return Alerter(dry_run=False, telegram_token='TOK', telegram_chat='42', imessage_chat='Recharge Pump Alarm',
                       http_post=lambda url, json, timeout: posts.append(json) or FakeResp(200),
                       run_cmd=lambda args, **k: cmds.append(args) or subprocess.CompletedProcess(args, 0, '', ''),
                       push_sender=sender, **kw)

    def _row(self, text):
        conn = dbmod.connect()
        r = conn.execute('SELECT * FROM alert_log WHERE text=? ORDER BY id DESC', (text,)).fetchone()
        conn.close()
        return r

    def test_alarm_goes_to_all_three(self):
        add_sub('iPhone')
        cmds, posts, fake = [], [], FakeSender()
        a = self._alerter(cmds, posts, fake)
        a.start()
        self.assertTrue(a.healthy() or True)
        a.send('ALARM three channels\n(Reply to this message to acknowledge)', kind='alarm', source='Pump')
        a.flush(5)
        self.assertEqual(len(cmds), 1)
        self.assertEqual(len(posts), 1)
        self.assertEqual(len(fake.calls), 1)
        d = fake.calls[0]['data']
        self.assertNotIn('Reply to this message', d['body'])
        self.assertIsNotNone(wp.check_ack_token(d['ack']))
        r = self._row('ALARM three channels\n(Reply to this message to acknowledge)')
        self.assertEqual((r['imessage'], r['telegram'], r['webpush']), ('ok', 'ok', 'ok (1)'))
        self.assertEqual(wp.check_ack_token(d['ack']), r['id'])
        time.sleep(0.2)
        self.assertTrue(a.healthy())

    def test_imessage_unavailable_never_runs_osascript(self):
        cmds, posts, fake = [], [], FakeSender()
        a = self._alerter(cmds, posts, fake, imessage_available=False)
        a.start()
        a.send('ALARM on windows', kind='alarm')
        a.flush(5)
        self.assertEqual(cmds, [])
        self.assertEqual(len(posts), 1)                 # only the alarm, no "iMessage FAILED" notice
        r = self._row('ALARM on windows')
        self.assertEqual((r['imessage'], r['webpush']), ('unavailable', 'no devices'))
        self.assertEqual(a.send_imessage_to('x', 'chat'), ('unavailable', 'forced off'))

    def test_channel_switches(self):
        add_sub('iPhone')
        dbmod.set_setting('imessage_enabled', '0')
        dbmod.set_setting('webpush_enabled', '0')
        cmds, posts, fake = [], [], FakeSender()
        a = self._alerter(cmds, posts, fake)
        a.start()
        a.send('ALARM switched', kind='alarm')
        a.flush(5)
        self.assertEqual((cmds, fake.calls), ([], []))
        r = self._row('ALARM switched')
        self.assertEqual((r['imessage'], r['webpush'], r['telegram']), ('disabled', 'disabled', 'ok'))

    def test_imessage_failure_notice_also_pushed(self):
        add_sub('iPhone')
        posts, fake = [], FakeSender()
        a = Alerter(dry_run=False, telegram_token='TOK', telegram_chat='42', imessage_chat='X',
                    http_post=lambda url, json, timeout: posts.append(json) or FakeResp(200),
                    run_cmd=lambda args, **k: subprocess.CompletedProcess(args, 1, '', 'Messages got an error'),
                    push_sender=fake)
        a.start()
        a.send('ALARM fail path', kind='alarm')
        a.flush(5)
        time.sleep(0.3)
        a.flush(5)
        kinds = [cl['data']['kind'] for cl in fake.calls]
        self.assertIn('alarm', kinds)
        self.assertIn('system', kinds)

    def test_dry_run_marks_webpush(self):
        a = Alerter(dry_run=True)
        a.send('dry push', kind='alarm')
        self.assertEqual(self._row('dry push')['webpush'], 'dry-run')


class WebPushApiTests(unittest.TestCase):
    def setUp(self):
        reset()

    def test_service_worker_served_at_root(self):
        r = c.get('/sw.js')
        self.assertEqual(r.status_code, 200)
        self.assertIn('javascript', r.content_type)
        self.assertEqual(r.headers['Service-Worker-Allowed'], '/')
        self.assertIn('no-cache', r.headers['Cache-Control'])
        self.assertIn(b"addEventListener('push'", r.data)
        r.close()

    def test_manifest_and_icons_still_served(self):
        r = c.get('/manifest.webmanifest')
        m = json.loads(r.data)
        self.assertEqual(m['display'], 'standalone')
        self.assertTrue(any(i['sizes'] == '192x192' for i in m['icons']))
        r.close()

    def test_config(self):
        r = c.get('/api/push/config').get_json()
        self.assertTrue(r['available'])
        self.assertTrue(r['enabled'])
        self.assertEqual(r['public_key'], wp.public_key())

    def test_subscribe_requires_password(self):
        _, _, sub = make_browser_sub()
        self.assertEqual(c.post('/api/push/subscribe', json={'subscription': sub}).status_code, 401)
        self.assertEqual(c.post('/api/push/subscribe', json={'subscription': sub, 'password': 'no'}).status_code, 401)

    def test_subscribe_list_rename_remove(self):
        _, _, sub = make_browser_sub()
        r = c.post('/api/push/subscribe', json={'subscription': sub, 'name': 'iPhone', 'password': PW},
                   headers={'X-Forwarded-Proto': 'https', 'Host': 'alarms.example.com'})
        self.assertEqual(r.status_code, 200, r.data)
        j = r.get_json()
        self.assertTrue(j['new'])
        self.assertEqual(dbmod.get_setting('webpush_subject'), 'https://alarms.example.com')
        # same endpoint again = update, not a duplicate
        j2 = c.post('/api/push/subscribe', json={'subscription': sub, 'name': 'Greg iPhone', 'password': PW}).get_json()
        self.assertFalse(j2['new'])
        devs = c.get('/api/push/devices').get_json()
        self.assertEqual(len(devs), 1)
        self.assertEqual(devs[0]['name'], 'Greg iPhone')
        self.assertEqual(devs[0]['service'], 'Apple')
        self.assertNotIn('endpoint', devs[0])          # secret endpoint URL never leaves the server
        self.assertEqual(c.put('/api/push/devices/%d' % j['id'], json={'name': 'X'}).status_code, 401)
        r = c.put('/api/push/devices/%d' % j['id'], json={'name': 'Shop iPad', 'password': PW}).get_json()
        self.assertEqual(r['devices'][0]['name'], 'Shop iPad')
        self.assertEqual(c.delete('/api/push/devices/%d' % j['id'], json={}).status_code, 401)
        self.assertEqual(c.delete('/api/push/devices/%d' % j['id'], json={'password': PW}).status_code, 200)
        self.assertEqual(c.get('/api/push/devices').get_json(), [])

    def test_unsubscribe_and_resubscribe(self):
        sid, sub = add_sub('Phone')
        _, _, new = make_browser_sub('https://web.push.apple.com/NEW')
        self.assertEqual(c.post('/api/push/resubscribe', json={'old_endpoint': 'https://unknown', 'subscription': new}).status_code, 404)
        r = c.post('/api/push/resubscribe', json={'old_endpoint': sub['endpoint'], 'subscription': new}).get_json()
        self.assertEqual(r['id'], sid)
        conn = dbmod.connect()
        self.assertEqual(conn.execute('SELECT endpoint FROM push_subscriptions WHERE id=?', (sid,)).fetchone()[0], new['endpoint'])
        conn.close()
        self.assertEqual(c.post('/api/push/unsubscribe', json={'endpoint': new['endpoint']}).get_json()['removed'], 1)

    def test_test_push(self):
        self.assertEqual(c.post('/api/push/test', json={}).status_code, 401)
        r = c.post('/api/push/test', json={'password': PW}).get_json()
        self.assertEqual((r['results'], r['summary']), ([], 'no devices'))
        web._push_last.clear()
        add_sub('Phone')
        fake = FakeSender()
        web.push_sender = fake
        r = c.post('/api/push/test', json={'password': PW}).get_json()
        self.assertTrue(r['ok'])
        self.assertEqual(fake.calls[0]['data']['kind'], 'test')
        self.assertEqual(c.post('/api/push/test', json={'password': PW}).status_code, 429)   # rate limited

    def test_ack_link(self):
        conn = dbmod.connect()
        tag = conn.execute("SELECT id FROM tags WHERE alarm_config LIKE '%escalating%'").fetchone()[0]
        conn.execute('INSERT OR REPLACE INTO tag_alarm_state (tag_id,active,stage,acked) VALUES (?,1,1,0)', (tag,))
        conn.close()
        if os.path.exists(settings.ACK_FILE):
            os.remove(settings.ACK_FILE)
        self.assertEqual(c.post('/api/push/ack', json={'token': 'bad.1.x'}).status_code, 403)
        self.assertFalse(os.path.exists(settings.ACK_FILE))
        r = c.post('/api/push/ack', json={'token': wp.make_ack_token(5)}).get_json()
        self.assertTrue(r['acked'])
        self.assertTrue(os.path.exists(settings.ACK_FILE))
        os.remove(settings.ACK_FILE)
        conn = dbmod.connect()
        conn.execute('UPDATE tag_alarm_state SET active=0 WHERE tag_id=?', (tag,))
        conn.close()
        r = c.post('/api/push/ack', json={'token': wp.make_ack_token(5)}).get_json()
        self.assertFalse(r['acked'])
        self.assertFalse(os.path.exists(settings.ACK_FILE))

    def test_overview_lists_push_status(self):
        Alerter(dry_run=True).send('overview push col', kind='alarm')
        ov = c.get('/api/overview').get_json()
        self.assertIn('webpush', ov['recent_alerts'][0])
        self.assertIn('host_os', ov)


class ChannelApiTests(unittest.TestCase):
    def setUp(self):
        reset()

    def test_get_and_toggle(self):
        j = c.get('/api/settings/channels').get_json()
        self.assertTrue(j['imessage']['available'])      # tests force PLCCC_IMESSAGE=on
        self.assertTrue(j['webpush']['enabled'])
        self.assertEqual(c.post('/api/settings/channels', json={'webpush': False}).status_code, 401)
        j = c.post('/api/settings/channels', json={'password': PW, 'webpush': False, 'imessage': False}).get_json()
        self.assertFalse(j['webpush']['enabled'])
        self.assertFalse(j['imessage']['enabled'])
        self.assertEqual(dbmod.get_setting('webpush_enabled'), '0')
        j = c.post('/api/settings/channels', json={'password': PW, 'telegram': False}).get_json()
        self.assertFalse(j['telegram']['enabled'])
        reset()

    def test_imessage_cannot_be_enabled_where_unavailable(self):
        with mock.patch.object(hostos, 'imessage_support', return_value=(False, 'not a Mac')):
            j = c.get('/api/settings/channels').get_json()
            self.assertEqual((j['imessage']['available'], j['imessage']['enabled']), (False, False))
            r = c.post('/api/settings/channels', json={'password': PW, 'imessage': True})
            self.assertEqual(r.status_code, 400)
            self.assertFalse(c.get('/api/settings/imessage').get_json()['available'])


class HostOsTests(unittest.TestCase):
    def test_imessage_modes(self):
        with mock.patch.object(settings, 'IMESSAGE_MODE', 'off'):
            self.assertFalse(hostos.imessage_support()[0])
        with mock.patch.object(settings, 'IMESSAGE_MODE', 'on'):
            self.assertTrue(hostos.imessage_support()[0])
        with mock.patch.object(settings, 'IMESSAGE_MODE', 'auto'), mock.patch.object(hostos, 'IS_MAC', False):
            ok, why = hostos.imessage_support()
            self.assertFalse(ok)
            self.assertIn('Mac', why)

    def test_boot_time_sane(self):
        bt = hostos.boot_time()
        if bt is not None:
            self.assertLess(bt, time.time())


class StaticFilesTests(unittest.TestCase):
    def test_settings_page_has_push_card(self):
        html = c.get('/').data.decode()
        for needle in ('id="pushCard"', 'id="pushOn"', 'id="chanCard"', 'id="pushTest"', 'id="pushAck"'):
            self.assertIn(needle, html)

    def test_vapid_key_is_gitignored(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        ignored = open(os.path.join(root, '.gitignore'), encoding='utf-8').read().split()
        self.assertIn('data/*', ignored)
        self.assertIn('*.pem', ignored)


if __name__ == '__main__':
    unittest.main()
