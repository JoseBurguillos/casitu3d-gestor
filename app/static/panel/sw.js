self.addEventListener('install', event => event.waitUntil(self.skipWaiting()));
self.addEventListener('activate', event => event.waitUntil(self.clients.claim()));

self.addEventListener('push', event => {
  const aviso = event.data?.json();
  if (!aviso) return;
  event.waitUntil(self.registration.showNotification(aviso.title, {
    body: aviso.body, icon: '/marca/icono-192.png', tag: aviso.tag, data: {url: aviso.url}
  }));
});

self.addEventListener('notificationclick', event => {
  event.notification.close();
  const url = new URL(event.notification.data.url, self.location.origin);
  if (url.origin !== self.location.origin || !url.pathname.startsWith('/panel/')) return;
  event.waitUntil((async () => {
    const ventanas = await self.clients.matchAll({type: 'window', includeUncontrolled: true});
    const panel = ventanas.find(c => new URL(c.url).pathname.startsWith('/panel/'));
    if (!panel) return self.clients.openWindow(url.href);
    await panel.navigate(url.href);
    return panel.focus();
  })());
});
