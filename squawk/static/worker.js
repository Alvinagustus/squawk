"use strict";

// Runs in the browser even when the page is closed. It only shows what the tower said.
addEventListener("push", (event) => {
  const { id, say } = event.data.json();
  const [first, ...rest] = say.split(/(?<=\.) /);
  event.waitUntil(registration.showNotification(first, {
    body: rest.join(" "), icon: "/static/icon.png", tag: id, renotify: true, data: `/#${id}`,
  }));
});

addEventListener("notificationclick", (event) => {
  event.notification.close();
  const address = new URL(event.notification.data, location.origin).href;
  event.waitUntil(clients.matchAll({ type: "window", includeUncontrolled: true }).then((open) => {
    const page = open.find((client) => client.url === address);
    return page ? page.focus() : clients.openWindow(address);
  }));
});
