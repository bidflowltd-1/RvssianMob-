"""Read-only feature entitlement for a paired MT5 terminal. Never controls exits."""
from contextlib import closing
import hashlib
import json
import sqlite3
import time

_remote=None


def refresh_remote(folder,terminal):
    """Refresh only from a stored pairing, never from dashboard membership claims."""
    global _remote
    if (folder/'desktop-local-pairing.json').exists():
        return
    try:
        from membership.connector import endpoint,request
        config=json.loads((folder/'member-connector.json').read_text(encoding='utf8'))
        if config['terminal']!=terminal:
            return
        start=time.monotonic()
        proof=request(endpoint(config['portal'])+'/entitlement',{'terminal':terminal},
                      {'Authorization':'Bearer '+config['token']})
        remaining=min(15,float(proof['until'])-time.time())
        _remote=(terminal,config['token'],start+remaining) if proof['premium'] is True and remaining>0 else None
    except Exception:
        _remote=None


def active(folder,terminal):
    try:
        local=folder/'desktop-local-pairing.json'
        desktop=local.is_file()
        config=json.loads((local if desktop else folder/'member-connector.json').read_text(encoding='utf8'))
        if config['terminal']!=terminal or not config['token']:
            return False
        if not desktop:
            proof=_remote
            return bool(proof and proof[:2]==(terminal,config['token']) and time.monotonic()<proof[2])
        path=(folder/'membership-demo.sqlite').resolve().as_uri()+'?mode=ro'
        with closing(sqlite3.connect(path,uri=True,timeout=.02)) as db:
            record=db.execute("""SELECT m.until FROM devices d JOIN members m ON m.id=d.uid
                WHERE d.terminal=? AND d.token=?""",
                (terminal,hashlib.sha256(config['token'].encode()).hexdigest())).fetchone()
        return bool(record and record[0]>time.time())
    except (OSError,sqlite3.Error,ValueError,TypeError,AttributeError,KeyError):
        return False

