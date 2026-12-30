"""Lifetime of one desktop session. The control centre owns stdin and the stop signal."""
import json
import os
from pathlib import Path
import socket
import sys
import threading
import tempfile
import time
import traceback
from http.server import ThreadingHTTPServer
from update_guard import blocker

BASE = Path(__file__).resolve().parent
DATA = Path(os.environ["AURUM_DATA_DIR"])
ENGINE = Path(os.environ.get("AURUM_ENGINE") or BASE)
if ENGINE != BASE:
    # Legacy 0.33.2 already uses a single attach helper in all three processes.
    # Install the same running-terminal guard before any engine modules import it.
    from terminal_guard import attach
    sys.path.insert(0, str(ENGINE))
    import aurum_runtime
    aurum_runtime.initialize_mt5 = attach

class Exclusive(ThreadingHTTPServer):
    allow_reuse_address = False
    allow_reuse_port = False
    def server_bind(self):
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

def scope_children():
    # Windows x64 job object. Only the host and its spawned readers join it.
    # The handle is deliberately retained until process exit and is non-inheritable.
    import ctypes as c
    k=c.WinDLL("kernel32",use_last_error=True)
    k.CreateJobObjectW.restype=c.c_void_p
    job=k.CreateJobObjectW(None,None)
    info=c.create_string_buffer(144)  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION on x64
    c.c_uint32.from_buffer(info,16).value=0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not job or not k.SetInformationJobObject(c.c_void_p(job),9,c.byref(info),len(info)):
        raise c.WinError(c.get_last_error())
    if not k.AssignProcessToJobObject(c.c_void_p(job),c.c_void_p(-1)):
        raise c.WinError(c.get_last_error())


def host():
    scope_children()
    # Only the current managed engine opts in; a unique per-host binding is
    # shared with its isolated readers, never reused across manual restarts.
    recovery_directory = None
    if ENGINE == BASE:
        recovery_directory = tempfile.TemporaryDirectory(prefix='aurum-mt5-session-')
        os.environ['AURUM_MT5_RECOVERY_IDENTITY'] = str(Path(recovery_directory.name) / 'identity.json')
    # Load native libraries before starting the stdin thread on Windows.
    # Loading NumPy in parallel with a blocking CRT pipe read can deadlock.
    os.environ["OPENBLAS_NUM_THREADS"]="1"
    import MetaTrader5
    import server
    sys.path.insert(0,str(BASE / "membership"))
    import portal
    import connector
    from terminal_guard import terminals, choose, attached_pid
    from urllib.request import ProxyHandler, build_opener
    connector.build_opener = lambda handler: build_opener(ProxyHandler({}), handler)
    connector.ROOT = DATA.parent
    connector.CONFIG = DATA / "desktop-local-pairing.json"
    port = int(os.environ.get("AURUM_LOCAL_PORT","8765"))
    member_port = int(os.environ.get("AURUM_MEMBER_PORT","8790"))
    connector.LOCAL = "http://127.0.0.1:"+str(port)
    origin = "http://127.0.0.1:"+str(member_port)
    portal.ORIGIN = origin
    portal.MODE = "demo"
    portal.DB = DATA/"membership-demo.sqlite"
    portal.init()
    if len(server.TOKEN)<24:
        raise RuntimeError("Invalid local token. Check the data folder.")
    stop = threading.Event()
    link = {"status":"Unpaired"}
    send_lock = threading.Lock()
    output = sys.stdout
    sys.stdout = sys.stderr
    def emit(**value):
        with send_lock:
            print(json.dumps(value, ensure_ascii=True),file=output,flush=True)
    def local(path,body=None):
        return connector.request(connector.LOCAL+"/api/"+path,body,{"X-Admin-Token":server.TOKEN})
    connector.local = local
    def connect_member(code):
        terminal = connector.identity()
        with server.lock:
            if server.state["armed"] or server.state["live"] or getattr(server,"demo_arm",{}) or getattr(server,"scalp_control",{}):
                raise RuntimeError("Disarm both engines before pairing.")
        result = connector.request(origin+"/pair",{"code":code.strip().upper(),"terminal":terminal})
        tmp = connector.CONFIG.with_suffix(".tmp")
        tmp.write_text(json.dumps(dict(terminal=terminal,token=result["token"])), encoding="utf8")
        os.replace(tmp,connector.CONFIG)
        link["status"] = "Paired / waiting for sync"

    def sync():
        permitted = None
        while not stop.is_set():
            if connector.CONFIG.exists():
                try:
                    cfg=json.loads(connector.CONFIG.read_text(encoding="utf8"))
                    actual=connector.identity()
                    if actual!=cfg["terminal"]:
                        raise RuntimeError("MT5 account differs from the paired account.")
                    if permitted!=cfg["token"]:
                        local("member-permit",{"account":actual})
                        permitted=cfg["token"]
                    flags=connector.request(origin+"/sync",dict(terminal=actual,detail=link["status"]),
                                           {"Authorization":"Bearer "+cfg["token"]})
                    result=local("member-control",dict(account=actual,**{k:flags[k] for k in ("main","scalp","premium")}))
                    link["status"]=("Main paper on" if result["main"] else "Main off")+" / "+("Scalp signals on" if result["scalp"] else "Scalp off")
                except (OSError,RuntimeError,ValueError,KeyError) as exc:
                    link["status"]=str(exc)[:140]
            stop.wait(10)

    def control():
        try:
            for line in sys.stdin:
                msg=json.loads(line)
                if msg.get("stop"):
                    break
                if msg.get("open_dashboard") in ("trading","member"):
                    # Only probe our fixed loopback services. Never accept a URL
                    # from the caller or send a credential with this check.
                    target=msg["open_dashboard"]
                    try:
                        check_dashboards(target)
                    except Exception as exc:
                        emit(dashboard_failed=target,detail=str(exc)[:120])
                    else:
                        emit(dashboard_ready=target)
                    continue
                if msg.get("prepare_update"):
                    try:
                        with server.lock:
                            reason = "Legacy engine selected." if ENGINE != BASE else blocker(server, time.time())
                            if not reason:
                                if server.instant_demo_arm:
                                    server.save_batches()
                                    server.signal_journal.disarm("Desktop update. Saved remaining Instant batches.")
                                    server.instant_demo_arm.clear()
                                server.restart_required = True
                        if reason:
                            emit(update_deferred=reason)
                        else:
                            emit(update_allowed=True)
                            break
                    except Exception:
                        emit(update_deferred="Could not verify a safe restart.")
                    continue
                if msg.get("pair"):
                    try:
                        connect_member(msg["pair"])
                        emit(notice="Paired. Allow up to ten seconds for the first sync.")
                    except Exception as exc:
                        emit(notice="Pairing failed. "+str(exc)[:180])
        finally:
            stop.set()

    def check_dashboards(target=None):
        from http.client import HTTPConnection
        for name,number,path,expected in (("trading",port,"/api/status",401),("member",member_port,"/",200)):
            if target and name!=target:continue
            conn = HTTPConnection("127.0.0.1", number, timeout=3)
            try:
                conn.request("GET",path)
                reply = conn.getresponse()
                reply.read(65536)
                if reply.status != expected:
                    raise RuntimeError("Unexpected response from the dashboard on port "+str(number))
            finally:
                conn.close()

    def monitor(http):
        try:
            checked_at = None
            while not stop.is_set():
                if checked_at is None or time.monotonic()-checked_at > 20:
                    try:
                        check_dashboards()
                        checked_at = time.monotonic()
                    except Exception as exc:
                        emit(unavailable="Dashboard check failed. "+str(exc)[:120])
                        if stop.wait(3):
                            return
                        continue
                data = server.snapshot.copy()
                account=data.get("account") or {}
                connection=data.get("connection","starting")
                version=server.VERSION
                health=server.live_feed.read() if server.live_feed else {}
                issue=str(data.get("last_error") or "")[:155]
                try:
                    pid,_ = choose(terminals(), os.environ.get("AURUM_MT5_PATH"))
                    if str(pid)!=os.environ.get("AURUM_MT5_PID") and (ENGINE != BASE or pid != attached_pid()):
                        issue=("Terminal changed. Restart the host to reconnect." if ENGINE != BASE else
                               issue or "MT5 restarted. Reconnecting to the verified account automatically.")
                        connection="error"
                        account={}
                except RuntimeError as exc:
                    issue=str(exc)
                    connection="error"
                    account={}
                active=bool(server.state.get("armed") or server.state.get("live") or
                            getattr(server,"demo_arm",{}) or getattr(server,"instant_demo_arm",{}) or getattr(server,"scalp_control",{}))
                if ENGINE == BASE:
                    from live_feed import fresh_prices
                    fresh = fresh_prices(health,time.time()) and (health.get("account"),health.get("server")) == (account.get("account"),account.get("server"))
                else:
                    fresh = bool(health.get("reader_running") and not health.get("stale") and not health.get("error") and any(q.get("bid") for q in health.get("quotes",{}).values()))
                emit(ready=True,version=version,connection=connection,issue=issue,
                     broker=account.get("server",""),account=str(account.get("account",""))[-4:],
                     fresh=bool(fresh),
                     training=server.training_status.get("status","waiting"),active=active,
                     link=link["status"])
                stop.wait(2)
        except Exception:
            traceback.print_exc()
        finally:
            stop.set()
            http.shutdown()

    class Managed(Exclusive):
        def serve_forever(self, poll_interval=0.2):
            for fn,args in ((monitor,(self,)),(sync,()),(control,())):
                threading.Thread(target=fn,args=args,daemon=True).start()
            try:
                super().serve_forever(poll_interval)
            finally:
                stop.set()

    # Bind both addresses exclusively. No credentials go to a pre-existing server.
    with Exclusive(("127.0.0.1",member_port),portal.Site) as members:
        if hasattr(server,"AurumHTTPServer"):
            server.AurumHTTPServer=Managed
        else:
            server.ThreadingHTTPServer=Managed
        def desktop_update(pull=False):
            if pull:
                emit(update_check=True)
                return {"message":"Update check requested. Aurum will install and restart when safe. See the desktop update status."}
            return {"message":"Automatic updates use verified GitHub desktop releases."}
        server.run_update=desktop_update
        threading.Thread(target=members.serve_forever,daemon=True).start()
        sys.argv=[str(ENGINE/"server.py"),"--port",str(port)]
        try:
            server.main()
        finally:
            stop.set()
            members.shutdown()

if __name__=="__main__":
    try:
        host()
    except BaseException:
        traceback.print_exc()
        sys.exit(1)
