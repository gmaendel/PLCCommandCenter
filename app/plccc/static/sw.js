/* PLC Command Center service worker (v2.4): web push notifications only.
   No offline caching on purpose: the dashboard must always show live data. */
'use strict';
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));

self.addEventListener('push', event => {
  let d = {};
  try { d = event.data ? event.data.json() : {}; } catch (e) { d = {body: event.data ? event.data.text() : ''}; }
  const title = d.title || 'PLC Command Center';
  const opts = {
    body: d.body || '',
    icon: '/static/icons/icon-192.png?v=3',
    badge: '/static/icons/icon-192.png?v=3',
    tag: d.tag || 'plccc',
    renotify: true,
    requireInteraction: !!d.urgent,
    timestamp: d.ts ? d.ts * 1000 : Date.now(),
    data: {url: d.url || '/#overview', ack: d.ack || null, kind: d.kind || ''},
  };
  // Action buttons show on Android/desktop Chrome/Edge; iPhone ignores them (tap opens the dashboard instead).
  if (d.ack) opts.actions = [{action: 'ack', title: 'Acknowledge'}, {action: 'open', title: 'Open'}];
  event.waitUntil((async () => {
    await self.registration.showNotification(title, opts);
    const wins = await self.clients.matchAll({type: 'window', includeUncontrolled: true});
    wins.forEach(c => c.postMessage({type: 'plccc-push', kind: d.kind || ''}));
  })());
});

self.addEventListener('notificationclick', event => {
  const n = event.notification; const data = n.data || {};
  n.close();
  event.waitUntil((async () => {
    if (event.action === 'ack' && data.ack) {
      let msg = 'Could not acknowledge. Open the dashboard.';
      try {
        const r = await fetch('/api/push/ack', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({token: data.ack})});
        const j = await r.json().catch(() => ({}));
        msg = j.message || j.error || msg;
      } catch (e) {}
      await self.registration.showNotification('PLC Command Center', {body: msg, tag: 'plccc-ack', icon: '/static/icons/icon-192.png?v=3'});
      return;
    }
    const url = new URL(data.url || '/#overview', self.location.origin).href;
    const wins = await self.clients.matchAll({type: 'window', includeUncontrolled: true});
    for (const c of wins) {
      if (new URL(c.url).origin === self.location.origin) {
        try { await c.focus(); } catch (e) {}
        try { await c.navigate(url); } catch (e) { c.postMessage({type: 'plccc-open', url}); }
        return;
      }
    }
    await self.clients.openWindow(url);
  })());
});

// The browser rotated this device's push subscription: re-subscribe and tell the server.
self.addEventListener('pushsubscriptionchange', event => {
  event.waitUntil((async () => {
    try {
      const cfg = await (await fetch('/api/push/config')).json();
      if (!cfg.public_key) return;
      const key = Uint8Array.from(atob(cfg.public_key.replace(/-/g, '+').replace(/_/g, '/') + '='.repeat((4 - cfg.public_key.length % 4) % 4)), c => c.charCodeAt(0));
      const sub = await self.registration.pushManager.subscribe({userVisibleOnly: true, applicationServerKey: key});
      const old = event.oldSubscription ? event.oldSubscription.endpoint : null;
      await fetch('/api/push/resubscribe', {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({old_endpoint: old, subscription: sub.toJSON()})});
    } catch (e) {}
  })());
});
