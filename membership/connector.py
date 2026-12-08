"""Outbound bridge between a member account and a local Aurum installation."""
import argparse
import getpass
import json
import os
import time
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, HTTPRedirectHandler, build_opener
from urllib.error import HTTPError

ROOT=Path(__file__).resolve().parent.parent
CONFIG=ROOT/"private"/"member-connector.json"
LOCAL="http://127.0.0.1:8765"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None


def request(url,body=None,headers=None):
    data=None if body is None else json.dumps(body).encode()
    req=Request(url,data=data,headers={"Content-Type":"application/json",**(headers or {})})
    try:
        with build_opener(NoRedirect()).open(req,timeout=8) as response:
            return json.load(response)
    except HTTPError as error:
        path=urlsplit(url).path
        if path.startswith('/api/'):
            try:
                message=json.loads(error.read()).get('error')
            except (ValueError,AttributeError):
                message=None
            if isinstance(message,str) and message:
                raise RuntimeError(message) from None
        raise RuntimeError(f"{path} returned HTTP {error.code}") from None


def endpoint(value):
    parts=urlsplit(value)
    if (parts.scheme!="https" and not (parts.scheme=="http" and parts.hostname in ("localhost","127.0.0.1"))) or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment or parts.path not in ("","/"):
        raise ValueError("Use the member portal HTTPS origin, or localhost for development.")
    return value.rstrip("/")


def local(path,body=None):
    token=(ROOT/"private"/"admin_token.txt").read_text().strip()
    return request(LOCAL+"/api/"+path,body,{"X-Admin-Token":token})


def identity():
    runtime=local("status")["runtime"]
    account=runtime.get("account") or {}
    if runtime.get("connection")!="connected" or not account.get("connected"):
        raise RuntimeError("Waiting for the local MT5 account")
    return f"{account['server']}:{account['account']}"


def publish(origin):
    key=os.environ.get("AURUM_MARKET_KEY","")
    if not key:raise ValueError("Set the market publisher key on this operator machine.")
    reports=local("analyzer")
    payload={}
    for symbol in ("XAUUSDm","BTCUSDm"):
        r=reports.get(symbol) or {}
        if r.get("reaction") and r.get("last"):
            payload[symbol]={"at":int(r["last"])+900,"headline":r["reaction"]["action"]}
    request(origin+"/market",payload,{"Authorization":"Bearer "+key})


def main():
    cli=argparse.ArgumentParser()
    cli.add_argument("action",choices=("pair","run","publish","forget"))
    cli.add_argument("--portal")
    args=cli.parse_args()
    origin=endpoint(args.portal or (input("Member website origin [http://127.0.0.1:8790]: ").strip()
                                   if args.action=="pair" else "") or "http://127.0.0.1:8790")
    if args.action=="pair":
        terminal=identity()
        code=getpass.getpass("One-time pairing code: ").strip().upper()
        result=request(origin+"/pair",{"code":code,"terminal":terminal})
        temp=CONFIG.with_suffix(".tmp")
        temp.write_text(json.dumps(dict(portal=origin,terminal=terminal,token=result["token"])))
        os.replace(temp,CONFIG)
        print("Paired. Start the connector to apply the member's paper selections.")
    elif args.action=="forget":
        CONFIG.unlink(missing_ok=True)
        print("Local credential removed. Disconnect the terminal in the member dashboard to revoke it.")
    elif args.action=="publish":
        while True:
            try:publish(origin)
            except (OSError,RuntimeError,ValueError) as error:print(error,flush=True)
            time.sleep(60)
    else:
        if not CONFIG.exists():
            raise ValueError("Pair your terminal before starting the connector.")
        permitted=False
        detail="Awaiting first synchronization"
        while CONFIG.exists():
            try:
                cfg=json.loads(CONFIG.read_text())
                portal=endpoint(cfg["portal"])
                actual=identity()
                if actual!=cfg["terminal"]:raise RuntimeError("Sign into the paired MT5 account before starting the connector.")
                if not permitted:
                    local("member-permit",{"account":actual})
                    permitted=True
                control=request(portal+"/sync",dict(terminal=actual,detail=detail),{"Authorization":"Bearer "+cfg["token"]})
                result=local("member-control",dict(account=actual,**{k:control[k] for k in ("main","scalp","premium")}))
                detail=("Main paper on" if result["main"] else "Main off")+(" · Scalp signals enabled" if result["scalp"] else " · Scalp off")
            except (OSError,ValueError,RuntimeError,KeyError) as error:
                detail=str(error)
            print(detail,flush=True)
            time.sleep(10)


if __name__=="__main__":
    try:
        main()
    except (OSError,ValueError,RuntimeError,KeyError) as error:
        raise SystemExit(str(error)) from None
