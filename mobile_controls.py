"""Authorize browser controls over Aurum's loopback-only Tailscale Serve proxy."""
import json
import os
from pathlib import Path
import re
import subprocess
import threading
import time

_lock = threading.Lock()
_cached = (0, None)


def local_identity():
    """Use the installed host's own DNS name and owner. Never infer them from a client."""
    global _cached
    with _lock:
        if time.monotonic() < _cached[0]:
            return _cached[1]
        identity = None
        try:
            exe = (Path(os.environ.get('ProgramFiles', r'C:\Program Files'))/'Tailscale'/'tailscale.exe'
                   if os.name == 'nt' else Path('/usr/bin/tailscale'))
            result = subprocess.run([str(exe), 'status', '--json'], check=True, timeout=3,
                                    capture_output=True, creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            status = json.loads(result.stdout)
            node = status['Self']
            host = node['DNSName'].rstrip('.').lower()
            login = status['User'][str(node['UserID'])]['LoginName']
            if (status['BackendState']=='Running' and not node.get('Tags') and
                    re.fullmatch(r'[a-z0-9-]+\.[a-z0-9-]+\.ts\.net',host) and
                    isinstance(login,str) and login and login.isascii()):
                identity = host,login
        except (OSError,subprocess.SubprocessError,ValueError,TypeError,KeyError,AttributeError):
            pass
        _cached = time.monotonic() + (30 if identity else 5), identity
        return identity


def single(headers, name):
    values = headers.get_all(name, [])
    return values[0] if len(values)==1 else None


def desktop(request):
    h = request.headers
    port = request.server.server_address[1]
    host = single(h,'Host')
    return (request.client_address[0] in ('127.0.0.1','::1')
            and host in (f'localhost:{port}',f'127.0.0.1:{port}')
            and single(h,'Origin')=='http://'+host
            and not any(k.lower().startswith(('forwarded','x-forwarded-','tailscale-')) for k in h))


def private_owner(request, *, write):
    h = request.headers
    login = single(h,'Tailscale-User-Login')
    if (not login or request.client_address[0] not in ('127.0.0.1','::1')
            or request.server.server_address[0] not in ('127.0.0.1','::1')
            or 'Forwarded' in h or h.get('Sec-Fetch-Site','same-origin')!='same-origin'):
        return False
    identity = local_identity()
    if not identity:
        return False
    host,owner = identity
    if login!=owner or single(h,'Host')!=host:
        return False
    for key, expected in [('X-Forwarded-Host',host),('X-Forwarded-Proto','https')]:
        if key in h and single(h,key)!=expected:
            return False
    return (not write and 'Origin' not in h) or single(h,'Origin')=='https://'+host
