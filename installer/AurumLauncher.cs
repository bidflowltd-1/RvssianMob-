using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

[assembly:AssemblyProduct("Aurum Desktop")]
[assembly:AssemblyVersion("1.2.0.0")]

static class Aurum {
    internal const string Version="1.2.0";
    internal static readonly string Home=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"Aurum");
    internal static readonly string Base=AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
    internal static readonly string Desktop=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory),"Aurum.lnk");
    internal static readonly string Menu=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs),"Aurum.lnk");
    internal static readonly string Nested=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs),"Aurum","Aurum.lnk");
    internal static readonly string Startup=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Startup),"Aurum.lnk");
    const string Registration=@"Software\Microsoft\Windows\CurrentVersion\Uninstall\AurumDesktop";
    internal static string Q(string path){return "\""+path+"\"";}
    internal static void Open(string file) { Process.Start(new ProcessStartInfo(file){UseShellExecute=true}); }
    static dynamic Shortcut(string path) {
        dynamic shell=Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell"));
        return shell.CreateShortcut(path);
    }
    static bool Owned(string file) {
        if(!File.Exists(file))return false;
        string target=Shortcut(file).TargetPath;
        return !String.IsNullOrEmpty(target) && Path.GetFullPath(target).StartsWith(Home+"\\",StringComparison.OrdinalIgnoreCase)
            && String.Equals(Path.GetFileName(target),"Aurum.exe",StringComparison.OrdinalIgnoreCase);
    }
    internal static void Link(string file,string target,string arg) {
        if(File.Exists(file) && !Owned(file))throw new IOException("Another app owns the shortcut at "+file+". Rename that shortcut first.");
        dynamic link=Shortcut(file);
        link.TargetPath=target;link.Arguments=arg;link.WorkingDirectory=Path.GetDirectoryName(target);
        link.IconLocation=target+",0";link.Description="Aurum Desktop";link.Save();
    }
    internal static bool Auto {get{return Owned(Startup);}}
    internal static void SetAuto(bool enabled) {
        if(enabled)Link(Startup,Application.ExecutablePath,"--host");
        else if(Auto)File.Delete(Startup);
    }
    internal static string[] OldStarts() {
        var found=new List<string>();
        if(!Directory.Exists(Path.GetDirectoryName(Startup)))return found.ToArray();
        foreach(string p in Directory.GetFiles(Path.GetDirectoryName(Startup),"AurumBot-*.lnk")) {
            dynamic shortcut=Shortcut(p);
            string target=shortcut.TargetPath, args=shortcut.Arguments;
            if(target.EndsWith(@"\.venv-mt5\Scripts\pythonw.exe",StringComparison.OrdinalIgnoreCase) &&
               args.IndexOf(@"\run_background.pyw",StringComparison.OrdinalIgnoreCase)>=0) found.Add(p);
        }
        return found.ToArray();
    }
    internal static void Park() {
        string dir=Path.Combine(Home,"saved-shortcuts");
        Directory.CreateDirectory(dir);
        foreach(string p in OldStarts())File.Move(p,Path.Combine(dir,Guid.NewGuid().ToString("N")+"-"+Path.GetFileName(p)));
    }
    static void Extract(string folder) {
        using(var stream=Assembly.GetExecutingAssembly().GetManifestResourceStream("payload.zip"))
        using(var zip=new ZipArchive(stream,ZipArchiveMode.Read)) {
            foreach(var item in zip.Entries) {
                string f=Path.GetFullPath(Path.Combine(folder,item.FullName));
                if(!f.StartsWith(folder+"\\",StringComparison.OrdinalIgnoreCase)||item.FullName.Contains(":"))throw new IOException("Invalid installer path.");
                Directory.CreateDirectory(Path.GetDirectoryName(f));
                if(item.Name.Length>0)item.ExtractToFile(f,false);
            }
        }
        foreach(string p in new[]{"Aurum.exe","runtime\\python.exe","host_session.py","server.py","membership\\portal.py"})
            if(!File.Exists(Path.Combine(folder,p)))throw new IOException("Missing component "+p);
    }
    static void Register(string exe,bool keepAuto=false) {
        foreach(string file in new[]{Menu,Desktop})Link(file,exe,"");
        if(Owned(Nested))Link(Nested,exe,"");
        if(keepAuto)Link(Startup,exe,"--host");else if(Auto)SetAuto(false);
        using(var k=Registry.CurrentUser.CreateSubKey(Registration)) {
            k.SetValue("DisplayName","Aurum Desktop");
            k.SetValue("DisplayVersion",Version);
            k.SetValue("DisplayIcon",exe);
            k.SetValue("UninstallString",Q(exe)+" --remove");
            k.SetValue("NoModify",1); k.SetValue("NoRepair",1);
        }
    }
    static string Setup(string home,bool test,bool automatic=false,bool keepAuto=false,long sequence=0) {
        string apps=Path.Combine(home,"Desktop");
        string fresh=Path.Combine(apps,"release-"+Version+"-"+Guid.NewGuid().ToString("N").Substring(0,8));
        if(!test && !automatic) {
            string message="Install or repair Aurum Desktop "+Version+" for this Windows user?\n\nExisting data stays on this PC. This replaces Aurum shortcuts and turns off desktop auto-start. Choose your PC's role in the app. No broker or VPN software starts during setup.";
            if(OldStarts().Length>0)message+="\n\nAn old Aurum startup shortcut will be moved to a backup folder. Sign out and back in to clear any old background processes.";
            if(MessageBox.Show(message,"Aurum Setup",MessageBoxButtons.OKCancel,MessageBoxIcon.Information)!=DialogResult.OK)return null;
        }
        Directory.CreateDirectory(apps);
        string stage=fresh+".staging";
        Directory.CreateDirectory(stage);
        Extract(stage);
        if(automatic && DesktopUpdates.InstalledSequence(stage)!=sequence)throw new IOException("Update version mismatch.");
        Directory.Move(stage,fresh);
        if(test){Console.WriteLine(fresh);return null;}
        string exe=Path.Combine(fresh,"Aurum.exe");
        Register(exe,keepAuto);
        Park();
        return exe;
    }
    static void Remove() {
        if(!Base.StartsWith(Path.Combine(Home,"Desktop","release-"),StringComparison.OrdinalIgnoreCase))return;
        if(MessageBox.Show("Remove Aurum Desktop and its shortcuts? Your records, tokens and older standalone versions stay on disk. This will not change MT5 or Tailscale.","Remove Aurum Desktop",MessageBoxButtons.YesNo,MessageBoxIcon.Question)!=DialogResult.Yes)return;
        using(var k=Registry.CurrentUser.OpenSubKey(Registration)) {
            if(k==null || (string)k.GetValue("DisplayIcon")!=Application.ExecutablePath)throw new IOException("Use Installed apps to remove the current version.");
        }
        string cleanup=Path.Combine(Path.GetTempPath(),"AurumRemove-"+Guid.NewGuid().ToString("N")+".exe");
        File.Copy(Application.ExecutablePath,cleanup);
        var start=new ProcessStartInfo(cleanup,"--finish-remove "+Process.GetCurrentProcess().Id){UseShellExecute=false,WorkingDirectory=Path.GetTempPath()};
        Process.Start(start);
    }
    static void FinishRemove(int parent) {
        try {using(var p=Process.GetProcessById(parent))if(!p.WaitForExit(10000))return;} catch(ArgumentException){}
        string container=Path.Combine(Home,"Desktop");
        if(!Directory.Exists(container))return;
        foreach(string folder in Directory.GetDirectories(container,"release-*")) {
            if(!System.Text.RegularExpressions.Regex.IsMatch(Path.GetFileName(folder),@"^release-\d+\.\d+\.\d+-[a-f0-9]{8}$"))continue;
            if(!File.Exists(Path.Combine(folder,"host_session.py")) || !File.Exists(Path.Combine(folder,"BUILD_REVISION.txt")))continue;
            if((File.GetAttributes(folder)&FileAttributes.ReparsePoint)!=0)continue;
            Microsoft.VisualBasic.FileIO.FileSystem.DeleteDirectory(folder,Microsoft.VisualBasic.FileIO.UIOption.OnlyErrorDialogs,Microsoft.VisualBasic.FileIO.RecycleOption.SendToRecycleBin);
        }
        foreach(string file in new[]{Desktop,Menu,Nested,Startup}) {
            if(Owned(file) && ((string)Shortcut(file).TargetPath).StartsWith(container+"\\",StringComparison.OrdinalIgnoreCase))File.Delete(file);
        }
        Registry.CurrentUser.DeleteSubKeyTree(Registration,false);
        MessageBox.Show("Aurum Desktop removed. Existing records were kept.","Aurum");
    }
    [STAThread]static int Main(string[] args) {
        try {
#if SETUP
            if(args.Length==2 && args[0]=="--test-install") {
                string test=Path.GetFullPath(args[1]);
                if(Directory.Exists(test))throw new IOException("Test root must be new.");
                Setup(test,true);
                return 0;
            }
#endif
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            if(args.Length==2 && args[0]=="--finish-remove" && Path.GetFileName(Application.ExecutablePath).StartsWith("AurumRemove-")) {
                FinishRemove(Int32.Parse(args[1]));return 0;
            }
#if SETUP
            string launch, old=null;
            bool automatic=args.Length==6 && args[0]=="--apply-update", resume=false, keepAuto=false;
            long sequence=0;
            if(automatic){
                old=Path.GetFullPath(args[5]);
                if(!old.StartsWith(Path.Combine(Home,"Desktop","release-"),StringComparison.OrdinalIgnoreCase) ||
                   Path.GetFileName(old)!="Aurum.exe" || !File.Exists(old))throw new IOException("Invalid current installation.");
                sequence=Int64.Parse(args[4]);
                if(sequence<=DesktopUpdates.InstalledSequence(Path.GetDirectoryName(old)))throw new IOException("Update is not newer.");
                resume=args[2]=="1";keepAuto=args[3]=="1";
                try{using(var p=Process.GetProcessById(Int32.Parse(args[1])))if(!p.WaitForExit(30000))throw new IOException("Aurum did not exit.");}catch(ArgumentException){}
            }
#endif
            bool first;
            using(var mutex=new Mutex(true,@"Local\AurumDesktopSession",out first)) {
                if(!first){MessageBox.Show("Aurum is already open. Use its window on the taskbar. Close it before repairing or updating.","Aurum");return 1;}
#if SETUP
                try{launch=Setup(Home,false,automatic,keepAuto,sequence);}
                catch(Exception error){
                    if(!automatic)throw;
                    launch=old;
                    try{Register(old,keepAuto);}catch{}
                    File.AppendAllText(Path.Combine(Home,"desktop-update.log"),DateTime.Now+" "+error.Message+Environment.NewLine);
                }
#else
                if(args.Length==1 && args[0]=="--remove")Remove();
                else Application.Run(new Centre(args.Length==1 && args[0]=="--host",args.Length==1 && args[0]=="--resume-host"));
#endif
            }
#if SETUP
            if(launch!=null) {
                try{Process.Start(new ProcessStartInfo(launch,automatic&&resume?"--resume-host":""){UseShellExecute=true});}
                catch{if(!automatic || launch==old)throw;Register(old,keepAuto);Process.Start(new ProcessStartInfo(old,resume?"--resume-host":""){UseShellExecute=true});}
            }
#endif
            return 0;
        }catch(Exception e) {
            if(args.Length>0 && args[0]=="--test-install"){Console.Error.WriteLine(e.Message);return 2;}
            MessageBox.Show(e.Message,"Aurum",MessageBoxButtons.OK,MessageBoxIcon.Warning);return 1;
        }
    }
}
