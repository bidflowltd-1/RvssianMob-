"""Isolated native workers. No inherited host control pipe or multiprocessing bootstrap."""
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import time


class FileStop:
    def __init__(self,path):
        self.path=Path(path)
    def set(self):
        self.path.touch()
    def is_set(self):
        return self.path.exists()
    def wait(self,seconds):
        deadline=time.monotonic()+seconds
        while not self.is_set():
            remaining=deadline-time.monotonic()
            if remaining<=0:return False
            time.sleep(min(.1,remaining))
        return True


class LatestFile:
    """Single writer, atomic snapshot replacement; readers never consume partial JSON."""
    def __init__(self,path):
        self.path=Path(path)
        self.serial=0
        self.seen=None
    def put_nowait(self,report):
        self.serial+=1
        raw=json.dumps({'serial':self.serial,'report':report},allow_nan=False,default=str)
        temporary=self.path.with_suffix('.tmp')
        temporary.write_text(raw,encoding='utf-8')
        try:os.replace(temporary,self.path)
        except PermissionError:
            # Windows may briefly lock a snapshot while the parent reads it.
            # Keep the previous snapshot; the next broker poll will replace it.
            pass
    def get_nowait(self):
        try:
            data=json.loads(self.path.read_text(encoding='utf-8'))
        except (OSError,ValueError):
            raise queue.Empty
        if data['serial']==self.seen:raise queue.Empty
        self.seen=data['serial']
        return data['report']
    def close(self):
        pass


class NativeWorker:
    def __init__(self,kind):
        self.kind=kind
        self.folder=tempfile.TemporaryDirectory(prefix='aurum-native-')
        root=Path(self.folder.name)
        self.channel=LatestFile(root/'snapshot.json')
        self.stop=FileStop(root/'stop')
        self.log=root/'worker.log'
        try:
            with self.log.open('wb') as log:
                self.proc=subprocess.Popen([sys.executable,'-E','-s','-B','-u',
                    str(Path(__file__).resolve()),kind,str(root)],
                    cwd=Path(__file__).resolve().parent,stdin=subprocess.DEVNULL,
                    stdout=log,stderr=log,close_fds=True,
                    creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        except BaseException:
            self.folder.cleanup()
            raise
    @property
    def pid(self):return self.proc.pid
    @property
    def exitcode(self):return self.proc.poll()
    def is_alive(self):return self.proc.poll() is None
    def join(self,timeout=None):
        try:self.proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:pass
    def terminate(self):self.proc.terminate()
    def close(self):
        if self.is_alive():raise RuntimeError('Cannot remove a running worker session.')
        try:
            with self.log.open('rb') as f:
                f.seek(max(0,self.log.stat().st_size-3000))
                detail=f.read().decode('utf-8','replace').strip()
            if detail:print(f'{self.kind} native worker log:\n{detail}',file=sys.stderr,flush=True)
        except OSError:pass
        self.folder.cleanup()


def main():
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    kind,folder=sys.argv[1:]
    root=Path(folder)
    stop=FileStop(root/'stop')
    channel=LatestFile(root/'snapshot.json')
    if kind in ('quote','scalp'):
        from live_feed import _worker
        _worker(channel,stop,analysis=kind=='scalp')
    elif kind=='uno':
        import uno_forward
        try:uno_forward.main(stop)
        finally:uno_forward.mt5.shutdown()
    else:
        raise ValueError('Unknown native reader.')


if __name__=='__main__':
    main()
