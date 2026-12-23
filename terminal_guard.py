"""Do not let the Python bridge search for or boot a closed MT5 installation."""
import ctypes as C
from ctypes import wintypes as W
import os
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


class Attachment:
    def __init__(self):
        self.lock = threading.Lock()
        self.next_retry = 0
        self.delay = 2
        self.session = None

    def connect(self, mt5):
        with self.lock:
            pid, path = choose(terminals(), os.environ.get("AURUM_MT5_PATH"))
            pinned = os.environ.get("AURUM_MT5_PID")
            if (pinned and int(pinned) != pid) or (self.session and self.session != (pid, path)):
                raise RuntimeError("MT5 changed. Stop and start Aurum to reconnect.")
            if time.monotonic() < self.next_retry:
                raise RuntimeError("Waiting to reconnect to MT5.")
            if not path.is_file() or terminals().get(pid) != path:
                raise RuntimeError("The selected terminal closed.")
            self.next_retry = time.monotonic() + self.delay
            self.delay = min(60, self.delay*2)
            if not mt5.initialize(str(path), timeout=5000):
                return False
            if terminals().get(pid) != path:
                mt5.shutdown()
                raise RuntimeError("MT5 changed while connecting.")
            self.session = (pid,path)
            self.delay = 2
            self.next_retry = 0
            return True

attach = Attachment().connect

