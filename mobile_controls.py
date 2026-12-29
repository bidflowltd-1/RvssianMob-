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
        request.owner_lookup_delayed=True
        return False
    host,owner = identity
    if login!=owner or single(h,'Host')!=host:
        return False
    for key, expected in [('X-Forwarded-Host',host),('X-Forwarded-Proto','https')]:
        if key in h and single(h,key)!=expected:
            return False
    return (not write and 'Origin' not in h) or single(h,'Origin')=='https://'+host


# Opt-in phone sessions live only in the current host process. Every request
# still requires Tailscale Serve to identify the owner and the original host.
PHONE_TTL = 8 * 3600
_COOKIE = '__Host-AurumPhone'
_sessions = {}
_session_lock = threading.Lock()


def phone_cookie(request):
    from http.cookies import SimpleCookie, CookieError
    try:
        cookie = SimpleCookie(single(request.headers, 'Cookie') or '')
        return cookie[_COOKIE].value if _COOKIE in cookie else ''
    except CookieError:
        return ''


def phone_session(request, token, action='check'):
    import hashlib
    import secrets
    h = request.headers
    if not token or not private_owner(request, write=request.command == 'POST'):
        return False
    owner = single(h,'Host'), single(h,'Tailscale-User-Login'), hashlib.sha256(token.encode()).digest()
    key = phone_cookie(request)
    now = time.monotonic()
    with _session_lock:
        for old, (_, expiry) in list(_sessions.items()):
            if expiry <= now:
                del _sessions[old]
        valid = key in _sessions and _sessions[key][0] == owner
        if action == 'check':
            return valid
        if valid:
            del _sessions[key]
        age, value = 0, ''
        if action == 'start':
            if len(_sessions) >= 32:
                del _sessions[next(iter(_sessions))]
            age, value = PHONE_TTL, secrets.token_urlsafe(32)
            _sessions[value] = owner, now + age
        request.phone_cookie_header = (f'{_COOKIE}={value}; Path=/; Max-Age={age}; '
                                       'HttpOnly; Secure; SameSite=Strict')
        return True
