"""Do not let the Python bridge search for or boot a closed MT5 installation."""
import ctypes as C
from ctypes import wintypes as W
import os
import json
from functools import lru_cache
from pathlib import Path
import threading
import time


def terminals():
    if os.name != "nt":
        return {}
    api = C.WinDLL("kernel32", use_last_error=True)
    def bind(name, result, *inputs):
        fn = getattr(api, name)
        fn.argtypes, fn.restype = inputs, result
        return fn
    listing = bind("CreateToolhelp32Snapshot", W.HANDLE, W.DWORD, W.DWORD)
    close = bind("CloseHandle", W.BOOL, W.HANDLE)
    class Entry(C.Structure):
        _fields_ = [("size",W.DWORD),("usage",W.DWORD),("pid",W.DWORD),("heap",C.c_size_t),
                    ("module",W.DWORD),("threads",W.DWORD),("parent",W.DWORD),("priority",W.LONG),
                    ("flags",W.DWORD),("exe",W.WCHAR*260)]
    first = bind("Process32FirstW", W.BOOL, W.HANDLE, C.POINTER(Entry))
    nxt = bind("Process32NextW", W.BOOL, W.HANDLE, C.POINTER(Entry))
    session = bind("ProcessIdToSessionId",W.BOOL,W.DWORD,C.POINTER(W.DWORD))
    open_proc = bind("OpenProcess",W.HANDLE,W.DWORD,W.BOOL,W.DWORD)
    image = bind("QueryFullProcessImageNameW",W.BOOL,W.HANDLE,W.DWORD,W.LPWSTR,C.POINTER(W.DWORD))
    sid, other = W.DWORD(), W.DWORD()
    if not session(os.getpid(), C.byref(sid)):
        return {}
    snapshot = listing(2,0)
    if snapshot in (None,C.c_void_p(-1).value):
        return {}
    found = {}
    try:
        e = Entry()
        e.size = C.sizeof(e)
        ok = first(snapshot,C.byref(e))
        while ok:
            if e.exe.lower() == "terminal64.exe" and session(e.pid,C.byref(other)) and other.value == sid.value:
                handle = open_proc(0x1000,False,e.pid)
                if handle:
                    try:
                        size = W.DWORD(32768)
                        buf = C.create_unicode_buffer(size.value)
                        if image(handle,0,buf,C.byref(size)):
                            found[e.pid] = Path(buf.value)
                    finally:
                        close(handle)
            ok = nxt(snapshot,C.byref(e))
    finally:
        close(snapshot)
    return found


def choose(running, selected=None):
    matches = [(pid, path) for pid, path in running.items() if not selected or path == Path(selected)]
    if len(matches) != 1:
        if not matches:
            raise RuntimeError("MT5 is closed. Open the selected terminal and sign in.")
        raise RuntimeError("Several MT5 terminals are open. Select one in Aurum.")
    return matches[0]


# Recovery is opt-in for the managed desktop session only. The host provides
# a private, per-run file; only its broker owner may establish the identity.
def _recovery_file():
    name = os.environ.get("AURUM_MT5_RECOVERY_IDENTITY")
    return Path(name) if name else None


def account_identity(account):
    if (not account or type(account.login) is not int or account.login <= 0
            or not isinstance(account.server, str) or not account.server
            or type(getattr(account, "trade_mode", None)) is not int
            or type(getattr(account, "margin_mode", None)) is not int):
        raise RuntimeError("MT5 account identity is unavailable.")
    return [account.login, account.server, account.trade_mode, account.margin_mode]


@lru_cache(maxsize=1)
def _process_api():
    api = C.WinDLL("kernel32", use_last_error=True)
    api.OpenProcess.argtypes = (W.DWORD, W.BOOL, W.DWORD)
    api.OpenProcess.restype = W.HANDLE
    api.WaitForSingleObject.argtypes = (W.HANDLE, W.DWORD)
    api.WaitForSingleObject.restype = W.DWORD
    api.CloseHandle.argtypes = (W.HANDLE,)
    api.CloseHandle.restype = W.BOOL
    return api


def process_running(pid):
    """Cheap liveness test, without enumerating every process on every quote."""
    if os.name != "nt":
        return False
    api = _process_api()
    handle = api.OpenProcess(0x100000, False, pid)  # SYNCHRONIZE
    if not handle:
        return False
    try:
        return api.WaitForSingleObject(handle, 0) == 258  # WAIT_TIMEOUT
    finally:
        api.CloseHandle(handle)


class Attachment:
    def __init__(self):
        self.lock = threading.Lock()
        self.next_retry = 0
        self.delay = 2
        self.session = None
        self.identity = None

    def expected(self):
        path = _recovery_file()
        if path is None:
            return None
        if self.identity is not None:
            return self.identity
        try:
            identity = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as exc:
            raise RuntimeError("MT5 recovery identity cannot be read. Restart the host.") from exc
        if (not isinstance(identity, list) or len(identity) != 4
                or type(identity[0]) is not int or identity[0] <= 0
                or not isinstance(identity[1], str) or not identity[1]
                or any(type(x) is not int for x in identity[2:])):
            raise RuntimeError("MT5 recovery identity is invalid. Restart the host.")
        self.identity = identity
        return identity

    def verify_process(self):
        # Existing standalone and legacy hosts retain their original pinning.
        if _recovery_file() is not None and (not self.session or not process_running(self.session[0])):
            raise RuntimeError("MT5 process stopped; waiting to reconnect to the same terminal.")

    def verify_current(self, account, terminal):
        if _recovery_file() is None:
            return
        self.verify_process()
        if not terminal or not terminal.connected:
            raise RuntimeError("MT5 terminal is disconnected.")
        expected = self.expected()
        if expected is not None and account_identity(account) != expected:
            raise RuntimeError("MT5 account changed. Restart the host manually to select a different account.")

    def connect(self, mt5, register=False):
        with self.lock:
            selected = os.environ.get("AURUM_MT5_PATH")
            running = terminals()
            pid, path = choose(running, selected)
            pinned = os.environ.get("AURUM_MT5_PID")
            recovery = _recovery_file()
            expected = self.expected()
            changed = ((pinned and int(pinned) != pid) or
                       (self.session and self.session != (pid, path)))
            if changed:
                # Never search for another installation or automatically launch MT5.
                # Require a previously verified broker identity and one running
                # instance of the exact approved executable.
                if (recovery is None or expected is None or not selected or not pinned
                        or int(pinned) in running
                        or (self.session and self.session[1] != path)):
                    raise RuntimeError("MT5 changed. Waiting for the original terminal or a manual host restart.")
            if time.monotonic() < self.next_retry:
                raise RuntimeError("Waiting to reconnect to MT5.")
            if not path.is_file() or terminals().get(pid) != path:
                raise RuntimeError("The selected terminal closed.")
            self.next_retry = time.monotonic() + self.delay
            self.delay = min(60, self.delay*2)
            if not mt5.initialize(str(path), timeout=5000):
                return False
            try:
                if terminals().get(pid) != path:
                    raise RuntimeError("MT5 changed while connecting.")
                if recovery is not None:
                    terminal, account = mt5.terminal_info(), mt5.account_info()
                    if not terminal or not terminal.connected:
                        raise RuntimeError("Waiting for MT5 to reconnect to its broker.")
                    actual = account_identity(account)
                    # Re-read during attachment: the broker owner may have
                    # registered its identity while a reader was initializing.
                    expected = self.expected()
                    if expected is not None and actual != expected:
                        raise RuntimeError("MT5 account changed. Restart the host manually to select a different account.")
                    if register and expected is None:
                        if changed or not selected or not pinned or pid != int(pinned):
                            raise RuntimeError("Cannot verify the original MT5 account. Restart the host manually.")
                        temporary = recovery.with_suffix(".tmp")
                        temporary.write_text(json.dumps(actual), encoding="utf-8")
                        os.replace(temporary, recovery)
                        self.identity = actual
                # Verify the same process is still there after account queries.
                if recovery is not None and not process_running(pid):
                    raise RuntimeError("MT5 stopped while verifying its account.")
            except Exception:
                mt5.shutdown()
                raise
            self.session = (pid,path)
            self.delay = 2
            self.next_retry = 0
            return True


_attachment = Attachment()
attach = _attachment.connect
verify_current = _attachment.verify_current
verify_process = _attachment.verify_process


def attached_pid():
    return _attachment.session[0] if _attachment.session else None
