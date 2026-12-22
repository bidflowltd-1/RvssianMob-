"""Build one Windows x64 Aurum installer from a clean tracked revision.
Run from a 64-bit Python 3.12 venv containing MetaTrader5 and NumPy.
"""
import argparse
import importlib.metadata as metadata
import io
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent

def build(repo, output, revision):
    if sys.platform != "win32" or struct.calcsize("P") != 8 or sys.version_info[:2] != (3,12):
        raise RuntimeError("Build requires Windows x64 and Python 3.12")
    base = Path(sys.base_prefix)
    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="aurum-build-") as directory:
        stage = Path(directory)
        root = stage / "app"
        root.mkdir()
        rev = subprocess.check_output(["git","-C",str(repo),"rev-parse",revision],text=True).strip()
        archive = subprocess.check_output(["git","-C",str(repo),"archive","--format=zip",rev])
        with zipfile.ZipFile(io.BytesIO(archive)) as z:
            for item in z.infolist():
                p = Path(item.filename)
                if p.parts[0] in (".github",".gitignore","private",".venv",".venv-mt5","installer"):
                    continue
                if not item.is_dir():
                    z.extract(item, root)
        (root/"BUILD_REVISION.txt").write_text(rev+"\n", encoding="utf-8")
        shutil.copy2(HERE/"installed_portal.pyw",root/"installed_portal.pyw")
        runtime=root/"runtime"
        runtime.mkdir()
        for f in base.iterdir():
            if f.is_file() and (f.suffix.lower() in (".exe",".dll") or f.name=="LICENSE.txt"):
                shutil.copy2(f,runtime/f.name)
        ignore = shutil.ignore_patterns("__pycache__","*.pyc","site-packages","test","tests","idlelib","tkinter","turtledemo","ensurepip")
        for name in ("Lib","DLLs"):
            shutil.copytree(base/name,runtime/name,ignore=ignore)
        site=runtime/"Lib/site-packages"
        site.mkdir()
        # Only the two runtime wheels are copied, including their license files.
        for name in ("MetaTrader5","numpy"):
            dist=metadata.distribution(name)
            for f in dist.files:
                relative=Path(str(f))
                if relative.is_absolute() or ".." in relative.parts or "__pycache__" in relative.parts:
                    continue
                source=Path(dist.locate_file(f))
                if source.is_file():
                    dest=site/relative
                    dest.parent.mkdir(parents=True,exist_ok=True)
                    shutil.copy2(source,dest)
        png=(root/"icon-192.png").read_bytes()
        ico=stage/"aurum.ico"
        ico.write_bytes(struct.pack("<HHHBBBBHHII",0,1,1,192,192,0,0,1,32,len(png),22)+png)
        args=[str(compiler),"/nologo","/target:winexe","/platform:x64","/optimize+","/win32icon:"+str(ico),
              "/r:System.Windows.Forms.dll","/r:System.Drawing.dll","/r:System.IO.Compression.dll",
              "/r:System.IO.Compression.FileSystem.dll","/r:Microsoft.CSharp.dll" ]
        subprocess.run(args+["/out:"+str(root/"Aurum.exe"),str(HERE/"AurumLauncher.cs")],check=True)
        env={k:v for k,v in os.environ.items() if k not in ("PYTHONHOME","PYTHONPATH")}
        env["PYTHONNOUSERSITE"]="1"
        subprocess.run([str(runtime/"python.exe"),"-I","-c","import sys,MetaTrader5,numpy; print(sys.version); print(MetaTrader5.__version__,numpy.__version__)"],cwd=root,env=env,check=True)
        subprocess.run([str(runtime/"python.exe"),"-m","unittest","discover"],cwd=root,env=env,check=True)
        subprocess.run([str(runtime/"python.exe"),"-m","unittest","discover","-s","membership"],cwd=root,env=env,check=True)
        # Tests must not leak generated private data or caches into the installer.
        payload=stage/"payload.zip"
        with zipfile.ZipFile(payload,"w",compression=zipfile.ZIP_DEFLATED,compresslevel=6) as z:
            for f in sorted(root.rglob("*")):
                relative=f.relative_to(root)
                if f.is_file() and "private" not in relative.parts and "__pycache__" not in relative.parts and f.suffix!=".pyc":
                    z.write(f,relative.as_posix())
        with zipfile.ZipFile(payload) as z:
            assert z.testzip() is None
            assert not any(n.startswith("private/") for n in z.namelist())
        subprocess.run(args+["/define:SETUP","/resource:"+str(payload)+",payload.zip","/out:"+str(output),str(HERE/"AurumLauncher.cs")],check=True)
        print("Built", output, output.stat().st_size, "bytes from", rev)

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--repo",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    p.add_argument("--revision",default="HEAD")
    a=p.parse_args()
    build(a.repo.resolve(),a.out.resolve(),a.revision)


