// Account data and controls always use the network. No responses are cached.
self.addEventListener('install',()=>self.skipWaiting());
self.addEventListener('activate',event=>event.waitUntil(self.clients.claim()));
self.addEventListener('fetch',event=>{
  if(event.request.mode!=='navigate'||new URL(event.request.url).pathname!=='/')return;
  event.respondWith(fetch(event.request).catch(()=>new Response(
    `<!doctype html><html lang="en"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Aurum is offline</title>
    <body style="background:#0c1016;color:#f3f5fa;font:16px/1.6 system-ui;margin:0;padding:24px">
    <main style="max-width:400px;margin:12vh auto;padding:30px;border-radius:16px;border:1px solid #28313e;background:#141a23">
    <strong style="color:#f0cd86;letter-spacing:3px">AURUM</strong>
    <h1>Aurum is offline</h1>
    <p style="color:#bac5d4">Check the Windows PC, MT5 and Aurum. If you are connecting remotely, check Tailscale on both devices.</p>
    <p>Trading may still be running. Check positions in MT5.</p>
    <a href="/" style="display:inline-block;border-radius:8px;background:#ecc477;color:#141a23;font-weight:600;padding:9px 18px;text-decoration:none">Reconnect</a>
    </main></body></html>`,
    {status:503,headers:{'Content-Type':'text/html; charset=utf-8','Cache-Control':'no-store'}}
  )));
});
