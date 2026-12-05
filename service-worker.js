// Account data and controls always use the network. No responses are cached.
self.addEventListener('install',()=>self.skipWaiting());
self.addEventListener('activate',event=>event.waitUntil(self.clients.claim()));
self.addEventListener('fetch',event=>{
  if(event.request.mode!=='navigate')return;
  event.respondWith(fetch(event.request).catch(()=>new Response(
    '<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1"><title>Aurum offline</title><body style="background:#0d1717;color:#e4efea;font:16px system-ui;padding:32px"><h1>Aurum is offline</h1><p>Connect Tailscale on both devices and check that Aurum and MT5 are running on Windows.</p><p>Refresh this page after reconnecting.</p></body>',
    {status:503,headers:{'Content-Type':'text/html; charset=utf-8','Cache-Control':'no-store'}}
  )));
});
