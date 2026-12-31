"""Build one Windows x64 Aurum installer from a clean tracked revision.
Run from a 64-bit Python 3.12 venv containing MetaTrader5, NumPy and tzdata.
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
# Windows has no IANA zoneinfo database. Ship tzdata so ZoneInfo works offline.
RUNTIME_PACKAGES = ("MetaTrader5", "numpy", "tzdata")

def copy_distribution(name, site):
    try:
        dist = metadata.distribution(name)
    except metadata.PackageNotFoundError as exc:
        raise RuntimeError("Build requires installed package: " + name) from exc
    for f in dist.files:
        relative = Path(str(f))
        if relative.is_absolute() or ".." in relative.parts or "__pycache__" in relative.parts:
            continue
        source = Path(dist.locate_file(f))
        if source.is_file():
            dest = site / relative
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, dest)


def build(repo, output, revision, sequence=0):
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
        (root/"BUILD_SEQUENCE.txt").write_text(str(sequence)+"\n", encoding="utf-8")
        shutil.copy2(HERE/"update_guard.py",root/"update_guard.py")
        shutil.copy2(HERE/"test_update_guard.py",root/"test_update_guard.py")
        # Only first-party tracked application files and the runtime packages.
        shutil.copy2(HERE/"host_session.py",root/"host_session.py")
        for script in root.iterdir():
            if script.suffix in (".bat",".cmd",".ps1"):
                script.unlink()
        # Remove unavailable Git checkout actions from the installed interface.
        def rewrite(relative, pairs):
            file=root/relative
            content=file.read_text(encoding="utf8")
            for src,dst in pairs:
                if src not in content:
                    raise RuntimeError("Missing desktop text: "+src)
                content=content.replace(src,dst)
            file.write_text(content,encoding="utf8")
        rewrite("dashboard.html", [
            ('Open your Aurum project folder and look for <code>private/admin_token.txt</code>.','Use <b>Copy dashboard token</b> in Aurum Desktop on the host.'),
            ('Check update setup','Check and install update'), ('id="update"','id="update" hidden'),
            ('Disarm before pulling code. Restart the Windows bot after an update.','Updates download automatically from GitHub; restart waits for flat inventory and idle controls. Saved Instant Demo batches resume on the same verified account.')])
        rewrite("dashboard.js",[("Use private/admin_token.txt from the folder you launched.","Copy the token from the host in Aurum Desktop."), ("$(\'check\').onclick=()=>runCodeUpdate(false);","$(\'check\').onclick=()=>runCodeUpdate(true);"), ("Pulling update from GitHub…","Requesting desktop update…")])
        rewrite("membership/pages.py",[
            ('Open <b>Pair-Member-Terminal.cmd</b> in your Aurum folder.', 'Open Aurum Desktop on the host PC.'),
            ("Enter this portal\u2019s address, then the code above. Keep the connector running.","Enter this code in the pairing field and choose Pair with local code."),
            ('Open Start-Member-Connector.cmd on the paired PC','Start the host in Aurum Desktop on the paired PC'),
            ("Open <b>Pair-Member-Terminal.cmd</b> on Windows and enter this portal\u2019s address and the code.","Enter it in Aurum Desktop and choose Pair with local code."),
            ('<b>Start-Member-Connector.cmd</b>', '<b>Start host</b> in Aurum Desktop')])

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
        # Runtime wheels, including tzdata and license files.
        for name in RUNTIME_PACKAGES:
            copy_distribution(name, site)
        png=(root/"icon-192.png").read_bytes()
        ico=stage/"aurum.ico"
        ico.write_bytes(struct.pack("<HHHBBBBHHII",0,1,1,192,192,0,0,1,32,len(png),22)+png)
        args=[str(compiler),"/nologo","/target:winexe","/platform:x64","/optimize+","/win32icon:"+str(ico),
              "/r:System.Windows.Forms.dll","/r:System.Drawing.dll","/r:System.IO.Compression.dll",
              "/r:System.IO.Compression.FileSystem.dll","/r:Microsoft.CSharp.dll","/r:System.Web.Extensions.dll","/r:Microsoft.VisualBasic.dll"]
        sources=[str(HERE/name) for name in ("AurumLauncher.cs","Centre.cs","Platform.cs","DesktopUpdates.cs","TerminalSelection.cs")]
        subprocess.run(args+["/out:"+str(root/"Aurum.exe")]+sources,check=True)
        harness=stage/"UpdateTests.exe"
        subprocess.run([x for x in args if x!="/target:winexe"]+["/target:exe","/out:"+str(harness),str(HERE/"DesktopUpdates.cs"),str(HERE/"TerminalSelection.cs"),str(HERE/"UpdateTests.cs")],check=True)
        subprocess.run([str(harness)],check=True,timeout=30)
        env={k:v for k,v in os.environ.items() if k not in ("PYTHONHOME","PYTHONPATH")}
        env["PYTHONNOUSERSITE"]="1"
        env={k:v for k,v in env.items() if not k.startswith("AURUM_")}
        subprocess.run([str(runtime/"python.exe"),"-I","-c","import sys,MetaTrader5,numpy; from zoneinfo import ZoneInfo; ZoneInfo('America/New_York'); print(sys.version); print(MetaTrader5.__version__,numpy.__version__)"],cwd=root,env=env,check=True)
        subprocess.run([str(runtime/"python.exe"),"-m","unittest","discover"],cwd=root,env=env,check=True)
        subprocess.run([str(runtime/"python.exe"),"-m","unittest","discover","-s","membership"],cwd=root,env=env,check=True)
        # Tests must not leak generated private data or caches into the installer.
        payload=stage/"payload.zip"
        with zipfile.ZipFile(payload,"w",compression=zipfile.ZIP_DEFLATED,compresslevel=6) as z:
            for f in sorted(root.rglob("*")):
                relative=f.relative_to(root)
                if f.is_file() and not (len(relative.parts)<=2 and (f.name.startswith("test_") or f.name.startswith("research_") or f.name=="run_background.pyw")) and "private" not in relative.parts and "__pycache__" not in relative.parts and f.suffix!=".pyc":
                    z.write(f,relative.as_posix())
        with zipfile.ZipFile(payload) as z:
            assert z.testzip() is None
            assert not any(n.startswith("private/") for n in z.namelist())
        subprocess.run(args+["/define:SETUP","/resource:"+str(payload)+",payload.zip","/out:"+str(output)]+sources,check=True)
        subprocess.run([str(output),"--test-install",str(stage/"check")],check=True,timeout=100)
        expanded=next((stage/"check"/"Desktop").glob("release-*"))
        with zipfile.ZipFile(payload) as z:
            for name in z.namelist():
                if (expanded/name).read_bytes()!=z.read(name):
                    raise RuntimeError("Extraction mismatch for "+name)
        subprocess.run([sys.executable,str(HERE/"verify_desktop.py"),str(expanded)],check=True,timeout=180)
        from check_cards import check_cards
        check_cards(expanded)
        print("Built", output, output.stat().st_size, "bytes from", rev)

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--repo",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    p.add_argument("--revision",default="HEAD")
    p.add_argument("--sequence",type=int,default=0)
    a=p.parse_args()
    build(a.repo.resolve(),a.out.resolve(),a.revision,a.sequence)
