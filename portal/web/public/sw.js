// Service worker портала: push-уведомления. Кэширования нет — интерфейс всегда свежий.

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));

self.addEventListener("push", (event) => {
  let data = {};
  try {
    data = event.data ? event.data.json() : {};
  } catch {
    data = { title: "Новое сообщение", body: event.data ? event.data.text() : "" };
  }
  event.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((clients) => {
      // портал открыт и смотрят на него — уведомление не нужно, сообщение и так видно
      if (clients.some((c) => c.visibilityState === "visible" && c.focused)) return;
      return self.registration.showNotification(data.title || "Портал", {
        body: data.body || "",
        tag: data.tag,
        renotify: true,
        icon: "/icons/icon-192.png",
        badge: "/icons/icon-192.png",
        data: { url: data.url || "/" },
      });
    }),
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const url = (event.notification.data && event.notification.data.url) || "/";
  event.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((clients) => {
      const client = clients.find((c) => new URL(c.url).origin === self.location.origin);
      if (client) {
        client.postMessage({ type: "navigate", url });
        return client.focus();
      }
      return self.clients.openWindow(url);
    }),
  );
});
