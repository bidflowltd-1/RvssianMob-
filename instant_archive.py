"""Durable host diagnostics. The broker and quote observers only enqueue copies."""
from contextlib import closing
import json
from queue import Queue, Full, Empty
from time import monotonic
import sqlite3
from threading import Thread
from uuid import uuid4


class Archive:
    def __init__(self,path):
        self.path=path
        self.session=uuid4().hex
        self.problem=None
        self.queue=Queue(maxsize=8192)
        self.worker=None
        try:
            with closing(sqlite3.connect(path)) as db:
                db.execute("PRAGMA journal_mode=WAL")
                db.executescript("""
                    CREATE TABLE IF NOT EXISTS decisions_v1(
                        account TEXT, symbol TEXT, stamp REAL, session TEXT, inactive INTEGER, payload TEXT,
                        PRIMARY KEY(account,symbol,stamp)) WITHOUT ROWID;
                    CREATE INDEX IF NOT EXISTS inactive_quotes ON decisions_v1(account,symbol,stamp)
                        WHERE inactive=1;
                    CREATE TABLE IF NOT EXISTS imports_v1(
                        account TEXT PRIMARY KEY, payload TEXT);
                    CREATE TABLE IF NOT EXISTS adaptive_reviews_v1(
                        account TEXT PRIMARY KEY, payload TEXT);
                """)
            self.worker=Thread(target=self._write,daemon=True)
            self.worker.start()
        except (sqlite3.Error,OSError):self._failed()

    def _failed(self):
        self.problem='Local history storage error. Some decisions may be missing. Check disk space and restart Aurum.'

    def record(self,row):
        if self.worker is not None:
            try:self.queue.put_nowait(dict(row))
            except Full:self._failed()

    def _write(self):
        try:
            with closing(sqlite3.connect(self.path)) as db:
                db.execute("PRAGMA synchronous=FULL")
                while True:
                    row=self.queue.get()
                    if row is None:return
                    # Group rapid state transitions into one transaction, with
                    # a short bounded wait on this dedicated thread only.
                    pending=[row]
                    stop=False
                    until=monotonic()+.025
                    while len(pending)<256:
                        try:row=self.queue.get(timeout=max(0.,until-monotonic()))
                        except Empty:break
                        if row is None:
                            stop=True
                            break
                        pending.append(row)
                    batch={}
                    passive=set()
                    for row in pending:
                        key=row['account'],row['symbol'],row['stamp']
                        off=row['profile']=='off'
                        if off:passive.add(key[:2])
                        batch[key]=(self.session,off,row)
                    try:
                        with db:
                            db.executemany("""INSERT INTO decisions_v1 VALUES(?,?,?,?,?,?)
                                ON CONFLICT(account,symbol,stamp) DO UPDATE SET payload=excluded.payload
                                WHERE session=excluded.session""",
                                [(*key,session,off,json.dumps(row)) for key,(session,off,row) in batch.items()])
                            # Bound passive observations. Never prune armed skips or fills.
                            for key in passive:
                                db.execute("""DELETE FROM decisions_v1 WHERE account=? AND symbol=?
                                    AND inactive=1 AND stamp<(SELECT stamp FROM decisions_v1
                                    WHERE account=? AND symbol=? AND inactive=1
                                    ORDER BY stamp DESC LIMIT 1 OFFSET 179)""",(*key,*key))
                    except (sqlite3.Error,ValueError,TypeError,KeyError):self._failed()
                    if stop:return
        except sqlite3.Error:self._failed()

    def close(self):
        if self.worker and self.worker.is_alive():
            try:self.queue.put(None,timeout=5)
            except Full:
                self._failed()
                return
            self.worker.join(timeout=10)
            if self.worker.is_alive():self._failed()

    def page(self,key,symbol,before,limit):
        if self.problem and not self.worker:return []
        result=[]
        try:
            with closing(sqlite3.connect(self.path,timeout=.1)) as db:
                for session,payload in db.execute("""SELECT session,payload FROM decisions_v1
                        WHERE account=? AND symbol=? AND stamp<? ORDER BY stamp DESC LIMIT ?""",
                        (key,symbol,before,limit)):
                    row=json.loads(payload)
                    if row['account']!=key or row['symbol']!=symbol:continue
                    if session!=self.session:
                        row['restored']=True
                        if row['state']=='ready':
                            row.update(state='skipped',reason='Host stopped before a final decision was recorded.')
                        elif row['state']=='checking':
                            row.update(state='uncertain',reason='Host stopped during the order check. Verify the outcome in MT5.')
                    result.append(row)
        except (sqlite3.Error,ValueError,KeyError,TypeError):self._failed()
        return result

    def save_review(self,report):
        if not report.get('account'):return
        kind=report.get('kind','superficial')
        table='adaptive_reviews_v1' if kind=='adaptive_exit' else 'imports_v1'
        data={k:report[k] for k in ('status','message','finished_at','results','kind') if k in report}
        try:
            with closing(sqlite3.connect(self.path)) as db,db:
                db.execute(f'INSERT OR REPLACE INTO {table} VALUES(?,?)',
                           (report['account'],json.dumps(data)))
        except sqlite3.Error:self._failed()

    def review(self,key,kind='superficial'):
        if not key:return {}
        table='adaptive_reviews_v1' if kind=='adaptive_exit' else 'imports_v1'
        try:
            with closing(sqlite3.connect(self.path,timeout=.1)) as db:
                row=db.execute(f'SELECT payload FROM {table} WHERE account=?',(key,)).fetchone()
                return dict(json.loads(row[0]),restored=True) if row else {}
        except (sqlite3.Error,ValueError,TypeError):
            self._failed()
            return {}
