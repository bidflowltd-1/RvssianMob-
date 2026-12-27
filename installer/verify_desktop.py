"""Smoke tests for a real extracted package. Never attach to MT5 or use customer data."""
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from http.client import HTTPConnection

app=Path(sys.argv[1]).resolve()
assert not (app/"private").exists()

def unused():
    with socket.socket() as s:
        s.bind(("127.0.0.1",0))
        return s.getsockname()[1]

def request(port,path="/",token=None):
    con=HTTPConnection("127.0.0.1",port,timeout=5)
    try:
        con.request("GET",path,headers={"X-Admin-Token":token} if token else {})
        r=con.getresponse()
        return r.status,r.read()
    finally:
        con.close()

with tempfile.TemporaryDirectory() as tmp:
    data=Path(tmp)
    token=secrets.token_hex(32)
    (data/"admin_token.txt").write_text(token)
    port,member=unused(),unused()
    assert member!=port
    env={k:v for k,v in os.environ.items() if not k.startswith(("AURUM_","PYTHON"))}
    env.update(AURUM_DATA_DIR=tmp,AURUM_MT5_PID="-1",AURUM_MT5_PATH=str(data/"missing-terminal.exe"),
        AURUM_DESKTOP_INSTALL="1",AURUM_BACKGROUND="1",AURUM_MEMBER_PORT=str(member),AURUM_LOCAL_PORT=str(port))
    if len(sys.argv)>2:env["AURUM_ENGINE"]=sys.argv[2]
    def spawn():
        return subprocess.Popen([str(app/"runtime/python.exe"),"-E","-s","-B","-u","host_session.py"],
                    env=env,cwd=app,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                    creationflags=subprocess.CREATE_NO_WINDOW)
    def wait_ready(p):
        deadline=time.monotonic()+50
        while time.monotonic()<deadline:
            if p.poll() is not None:
                raise AssertionError(p.stderr.read().decode(errors="replace"))
            try:
                if request(port)[0]==200:break
            except OSError:time.sleep(.15)
        else:raise TimeoutError("Trading dashboard did not come up")
        assert request(member)[0]==200
        assert request(port,"/api/status")[0]==401
        s,b=request(port,"/api/status",token)
        assert s==200
        body=json.loads(b)
        assert not body["settings"]["armed"] and not body["settings"]["live"]
        assert body["runtime"]["connection"]!="connected"
        if len(sys.argv)==2:
            deadline=time.monotonic()+25
            while time.monotonic()<deadline:
                status,raw=request(port,'/api/live',token)
                assert status==200
                report=json.loads(raw)
                if (report.get('reader_running') and report.get('scalp_reader_running') and
                        'MT5 is closed' in report.get('error','') and
                        'MT5 is closed' in report.get('scalp',{}).get('status','') and
                        report.get('sampled_at') and report.get('scalp_sampled_at')):
                    assert not report.get('quotes')
                    break
                time.sleep(.3)
            else:raise AssertionError('Packaged reader failed to report missing terminal: '+str(report))
    for explicit in (True,False):
        p=spawn()
        try:
            wait_ready(p)
            if explicit:
                q=spawn()
                out,err=q.communicate(b"",timeout=30)
                assert q.returncode!=0 and (b"10048" in err or b"10013" in err or b"in use" in err),err
                assert request(port)[0]==200
            checks=b'{"open_dashboard":"trading"}\n{"open_dashboard":"member"}\n'
            out,err=p.communicate(checks+b'{"prepare_update":true}\n{"stop":true}\n' if explicit else b"",timeout=30)
            assert p.returncode==0,(p.returncode,err)
            assert any(json.loads(line).get("ready") for line in out.splitlines()),(out,err)
            if explicit:
                assert {json.loads(line).get("dashboard_ready") for line in out.splitlines()} >= {"trading","member"},(out,err)
                print("PASS: trading and member dashboard checks before opening a browser")
            if explicit and len(sys.argv)==2:
                assert any(json.loads(line).get("update_deferred") for line in out.splitlines()),out
                assert not any(json.loads(line).get("update_allowed") for line in out.splitlines()),out
            assert b"Traceback" not in err,err
            for test in (port,member):
                with socket.socket() as sock:
                    sock.settimeout(.3)
                    assert sock.connect_ex(("127.0.0.1",test))!=0
            assert (data/"admin_token.txt").read_text()==token
        finally:
            if p.poll() is None:
                p.kill()
                p.wait(timeout=8)
    assert (data/"membership-demo.sqlite").exists()
    assert not (app/"private").exists()
    print("PASS: package extraction, two local dashboards, authentication, missing terminal, disarmed startup, port conflict, explicit stop, restart, parent disconnect and token retention")
