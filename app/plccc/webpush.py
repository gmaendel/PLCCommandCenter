"""Web Push (v2.4): free, standards-based phone/desktop notifications for alarms. No paid service.

* VAPID key pair: generated once on first use and stored in data/vapid_private.pem (chmod 600,
  gitignored). Browsers tie each subscription to the public key, so keep that file (it is part of
  data/ backups); losing it means every device has to tap "Turn on alerts" again.
* Subscriptions live in the push_subscriptions table (one row per browser/device). A push service
  answer of 404/410 means the device unsubscribed or the app was removed: the row is pruned.
* Sending goes straight to the browser vendor's push service (Apple, Google, Mozilla, Microsoft)
  over HTTPS with pywebpush. Payloads are end-to-end encrypted (RFC 8291).
* Ack links: each alarm push carries a signed, expiring token so "Acknowledge" from the notification
  works without typing the dashboard password (only devices that subscribed with the password get it).

Settings (app_settings): webpush_enabled "1"/"0" (default on), webpush_subject (learned origin).
"""
import base64
import hashlib
import hmac
import json
import logging
import os
import threading
import time
from urllib.parse import urlparse

import plccc_settings as settings
from . import db as dbmod

log = logging.getLogger('plccc.webpush')

TIMEOUT_S = 10
DEFAULT_TTL_S = 4 * 3600           # an alarm older than 4 h is not worth delivering late
ACK_TOKEN_TTL_S = 24 * 3600
MAX_DEVICES = 50
MAX_BODY = 900                     # push payload limit is ~4 KB; keep well under
ACK_KINDS = ('alarm', 'escalation_1', 'final')
KIND_TITLES = {'alarm': '\U0001f6a8 Alarm', 'escalation_1': '\u26a0\ufe0f Escalation 1', 'final': '\U0001f6a8 FINAL WARNING',
               'clear': '\u2705 Alarm cleared', 'comm_loss': '\U0001f534 Comm loss', 'recovery': '\u2705 Comm restored',
               'test': '\u2705 Test notification'}
TEST_BODY = 'PLC Command Center test notification. Push alerts are working on this device.'
_key_lock = threading.Lock()
_vapid_cache = {}


class PushUnavailable(Exception):
    pass


def library_available():
    try:
        import pywebpush  # noqa: F401
        import py_vapid  # noqa: F401
        return True
    except Exception:
        return False


# ── VAPID keys ───────────────────────────────────────────────────────────────
def _b64u(b):
    return base64.urlsafe_b64encode(b).rstrip(b'=').decode('ascii')


def ensure_keys(path=None):
    """Create the VAPID private key file once (atomic, 0600). Returns the PEM bytes."""
    path = path or settings.VAPID_FILE
    with _key_lock:
        if not os.path.exists(path):
            from cryptography.hazmat.primitives import serialization
            from cryptography.hazmat.primitives.asymmetric import ec
            key = ec.generate_private_key(ec.SECP256R1())
            pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption())
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
            try:
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:      # the other service created it a moment ago
                pass
            else:
                with os.fdopen(fd, 'wb') as f:
                    f.write(pem)
                log.info('Generated a new VAPID key pair for web push: %s', path)
        with open(path, 'rb') as f:
            return f.read()


def _private_key(path=None):
    from cryptography.hazmat.primitives import serialization
    pem = ensure_keys(path)
    k = _vapid_cache.get(pem)
    if k is None:
        k = serialization.load_pem_private_key(pem, password=None)
        _vapid_cache.clear()
        _vapid_cache[pem] = k
    return pem, k


def public_key(path=None):
    """applicationServerKey for PushManager.subscribe(): base64url uncompressed P-256 point."""
    from cryptography.hazmat.primitives import serialization
    _, k = _private_key(path)
    raw = k.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return _b64u(raw)


def _vapid(path=None):
    from py_vapid import Vapid02          # RFC 8292 'vapid t=…, k=…' (what Apple's push service requires)
    pem, _ = _private_key(path)
    return Vapid02.from_pem(pem)


# ── ack tokens ───────────────────────────────────────────────────────────────
def _secret(path=None):
    pem, _ = _private_key(path)
    return hashlib.sha256(b'plccc-ack:' + pem).digest()


def make_ack_token(alert_id, now=None, path=None):
    exp = int((now or time.time()) + ACK_TOKEN_TTL_S)
    msg = ('%s.%d' % (alert_id, exp)).encode()
    sig = _b64u(hmac.new(_secret(path), msg, hashlib.sha256).digest()[:18])
    return '%s.%d.%s' % (alert_id, exp, sig)


def check_ack_token(token, now=None, path=None):
    """-> alert_id (int) if the token is genuine and unexpired, else None."""
    try:
        aid, exp, sig = str(token).split('.')
        msg = ('%s.%s' % (aid, exp)).encode()
        good = _b64u(hmac.new(_secret(path), msg, hashlib.sha256).digest()[:18])
        if not hmac.compare_digest(good, sig) or int(exp) < (now or time.time()):
            return None
        return int(aid)
    except Exception:
        return None


# ── settings ─────────────────────────────────────────────────────────────────
def enabled(conn=None, db_path=None):
    return str(dbmod.get_setting('webpush_enabled', '1', conn=conn, db_path=db_path)) != '0'


def subject(conn=None, db_path=None):
    s = settings.VAPID_SUBJECT or dbmod.get_setting('webpush_subject', None, conn=conn, db_path=db_path)
    if s and (s.startswith('mailto:') or s.startswith('https://')):
        return s
    return 'mailto:plccc@example.com'


def remember_origin(origin, conn=None, db_path=None):
    """Store the dashboard's https origin as the VAPID 'sub' contact (Apple rejects localhost ones)."""
    if not origin or not origin.startswith('https://'):
        return
    host = urlparse(origin).hostname or ''
    if host in ('localhost', '127.0.0.1') or host.endswith('.local'):
        return
    if dbmod.get_setting('webpush_subject', None, conn=conn, db_path=db_path) != origin:
        dbmod.set_setting('webpush_subject', origin, conn=conn, db_path=db_path)


# ── subscriptions ────────────────────────────────────────────────────────────
def validate_subscription(sub):
    """Browser PushSubscription.toJSON() -> (endpoint, p256dh, auth). Raises ValueError."""
    if not isinstance(sub, dict):
        raise ValueError('subscription is required')
    ep = sub.get('endpoint')
    keys = sub.get('keys') or {}
    if not isinstance(ep, str) or not ep.startswith('https://') or len(ep) > 1000:
        raise ValueError('Invalid push endpoint')
    p256, auth = keys.get('p256dh'), keys.get('auth')
    for v in (p256, auth):
        if not isinstance(v, str) or not v or len(v) > 200:
            raise ValueError('Invalid subscription keys')
        try:
            base64.urlsafe_b64decode(v + '=' * (-len(v) % 4))
        except Exception:
            raise ValueError('Invalid subscription keys')
    return ep, p256, auth


def clean_name(name, default='Device'):
    name = ''.join(ch for ch in str(name or '') if ord(ch) >= 32).strip()[:60]
    return name or default


def endpoint_label(endpoint):
    host = urlparse(endpoint or '').hostname or ''
    if 'apple' in host:
        return 'Apple'
    if 'google' in host or 'fcm' in host:
        return 'Google / Chrome'
    if 'mozilla' in host:
        return 'Mozilla / Firefox'
    if 'windows' in host or 'microsoft' in host:
        return 'Microsoft / Edge'
    return host


def public_device(r):
    return {'id': r['id'], 'name': r['name'], 'service': endpoint_label(r['endpoint']),
            'created_at': r['created_at'], 'last_ok': r['last_ok'], 'last_error': r['last_error'],
            'fail_count': r['fail_count'] or 0, 'endpoint_hash': endpoint_hash(r['endpoint'])}


def endpoint_hash(endpoint):
    return hashlib.sha256((endpoint or '').encode()).hexdigest()[:16]


def list_devices(conn):
    return [public_device(r) for r in conn.execute('SELECT * FROM push_subscriptions ORDER BY id')]


def save_subscription(conn, sub, name, user_agent=''):
    ep, p256, auth = validate_subscription(sub)
    row = conn.execute('SELECT id FROM push_subscriptions WHERE endpoint=?', (ep,)).fetchone()
    if row:
        conn.execute('UPDATE push_subscriptions SET p256dh=?, auth=?, name=?, user_agent=?, fail_count=0, last_error=NULL '
                     'WHERE id=?', (p256, auth, clean_name(name), (user_agent or '')[:300], row['id']))
        return row['id'], False
    n = conn.execute('SELECT COUNT(*) FROM push_subscriptions').fetchone()[0]
    if n >= MAX_DEVICES:
        raise ValueError('Too many devices (max %d). Remove an old one first.' % MAX_DEVICES)
    cur = conn.execute('INSERT INTO push_subscriptions (endpoint,p256dh,auth,name,user_agent) VALUES (?,?,?,?,?)',
                       (ep, p256, auth, clean_name(name), (user_agent or '')[:300]))
    return cur.lastrowid, True


# ── sending ──────────────────────────────────────────────────────────────────
def build_payload(text, kind='alarm', source='', alert_id=None, ack=True, now=None):
    title = KIND_TITLES.get(kind, '\U0001f514 PLC alert')
    if source:
        title = '%s \u00b7 %s' % (title, source)
    body = (text or '').strip()
    if len(body) > MAX_BODY:
        body = body[:MAX_BODY - 1] + '\u2026'
    url = '/#overview'
    payload = {'title': title[:120], 'body': body, 'kind': kind, 'source': source, 'ts': int(now or time.time()),
               'tag': 'plccc-%s-%s' % (kind if kind in ('test',) else 'alarm', source or 'all'),
               'alert_id': alert_id, 'urgent': kind in ACK_KINDS or kind == 'comm_loss'}
    if ack and alert_id is not None and kind in ACK_KINDS:
        payload['ack'] = make_ack_token(alert_id, now=now)
        url = '/?ack=%s#overview' % payload['ack']
    payload['url'] = url
    return payload


def _default_sender(sub_info, data, vapid, claims, ttl, headers):
    from pywebpush import webpush
    return webpush(sub_info, data=data, vapid_private_key=vapid, vapid_claims=claims, ttl=ttl,
                   headers=headers, timeout=TIMEOUT_S)


def send_one(row, payload, *, vapid=None, sub=None, ttl=DEFAULT_TTL_S, sender=None):
    """-> (status, http_code|None). status 'ok' | 'gone' (pruned) | 'error: …'."""
    sender = sender or _default_sender
    info = {'endpoint': row['endpoint'], 'keys': {'p256dh': row['p256dh'], 'auth': row['auth']}}
    claims = {'sub': sub or 'mailto:plccc@example.com'}            # fresh dict: pywebpush adds aud/exp
    headers = {'Urgency': 'high' if payload.get('urgent') or payload.get('kind') == 'test' else 'normal'}
    try:
        resp = sender(info, json.dumps(payload, separators=(',', ':')), vapid, claims, ttl, headers)
        code = getattr(resp, 'status_code', 201)
        if code in (200, 201, 202, 204):
            return 'ok', code
        return 'error: HTTP %s' % code, code
    except Exception as e:
        resp = getattr(e, 'response', None)
        code = getattr(resp, 'status_code', None)
        if code in (404, 410):
            return 'gone', code
        detail = ''
        try:
            detail = (resp.text or '')[:120] if resp is not None else ''
        except Exception:
            pass
        msg = ('HTTP %s %s' % (code, detail)).strip() if code else str(e)[:160]
        return 'error: %s' % msg, code


def send_all(payload, *, db_path=None, ids=None, sender=None, ttl=DEFAULT_TTL_S):
    """Send to every subscribed device (or just ids). Prunes 404/410 rows. -> list of result dicts."""
    if sender is None and not library_available():
        raise PushUnavailable('pywebpush is not installed (pip install -r requirements.txt)')
    conn = dbmod.connect(db_path)
    try:
        rows = conn.execute('SELECT * FROM push_subscriptions ORDER BY id').fetchall()
        if ids is not None:
            rows = [r for r in rows if r['id'] in set(ids)]
        if not rows:
            return []
        vapid = _vapid() if sender is None else None
        sub = subject(conn=conn)
        results = []
        for r in rows:
            st, code = send_one(r, payload, vapid=vapid, sub=sub, ttl=ttl, sender=sender)
            if st == 'ok':
                conn.execute("UPDATE push_subscriptions SET last_ok=datetime('now'), last_error=NULL, fail_count=0 "
                             'WHERE id=?', (r['id'],))
            elif st == 'gone':
                conn.execute('DELETE FROM push_subscriptions WHERE id=?', (r['id'],))
                log.info('Push subscription %s (%s) expired (HTTP %s) - removed', r['id'], r['name'], code)
            else:
                conn.execute('UPDATE push_subscriptions SET last_error=?, fail_count=COALESCE(fail_count,0)+1 WHERE id=?',
                             (st[:300], r['id']))
                log.error('Push to %s (%s) failed: %s', r['id'], r['name'], st)
            results.append({'id': r['id'], 'name': r['name'], 'status': st, 'code': code})
        return results
    finally:
        conn.close()


def summarize(results):
    """alert_log.webpush text: 'ok (2)', 'no devices', '1/2 ok; Bob: error…'."""
    if not results:
        return 'no devices'
    ok = [r for r in results if r['status'] == 'ok']
    gone = [r for r in results if r['status'] == 'gone']
    bad = [r for r in results if r['status'] not in ('ok', 'gone')]
    if not bad and not gone:
        return 'ok (%d)' % len(ok)
    parts = ['%d/%d ok' % (len(ok), len(results))]
    if gone:
        parts.append('%d expired removed' % len(gone))
    parts += ['%s: %s' % (r['name'], r['status']) for r in bad[:3]]
    return '; '.join(parts)
