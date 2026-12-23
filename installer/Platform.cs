using System;
using System.IO;
using System.Diagnostics;
using System.Collections.Generic;
using System.Net;
using System.Runtime.InteropServices;
using System.Security.Cryptography.X509Certificates;
using System.Threading.Tasks;
using System.Windows.Forms;
using System.Web.Script.Serialization;

static class Platform {
    internal static readonly string Data=Path.Combine(Aurum.Home,"data");
    internal static readonly string OldData=Path.Combine(Aurum.Home,"private");
    internal static readonly string Previous=Path.Combine(Aurum.Home,"releases","0.33.2","app");
    internal static readonly string Tail=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles),"Tailscale","tailscale.exe");
    internal static bool Legacy {get{return File.Exists(Path.Combine(Previous,"server.py")) && File.Exists(Path.Combine(Previous,"aurum_runtime.py"));}}
    internal static string DataFor(bool legacy) {
        if(legacy)return Data;
        if(Directory.Exists(OldData))return OldData;
        return Legacy ? Path.Combine(Aurum.Home,"main-data") : Data;
    }
    internal static ProcessStartInfo Host(string data, bool legacy, string path, int pid) {
        string runtime=Path.Combine(Aurum.Base,"runtime","python.exe");
        var p=new ProcessStartInfo(runtime,"-E -s -B -u host_session.py") {UseShellExecute=false,CreateNoWindow=true,WorkingDirectory=Aurum.Base,RedirectStandardInput=true,RedirectStandardOutput=true,RedirectStandardError=true};
        foreach(string key in new List<string>(Keys(p))) {
            if(key.StartsWith("AURUM_",StringComparison.OrdinalIgnoreCase)||key.StartsWith("PYTHON",StringComparison.OrdinalIgnoreCase))
                p.EnvironmentVariables.Remove(key);
        }
        p.EnvironmentVariables["AURUM_DESKTOP_INSTALL"]="1";
        p.EnvironmentVariables["AURUM_BACKGROUND"]="1";
        p.EnvironmentVariables["AURUM_DATA_DIR"]=data;
        p.EnvironmentVariables["AURUM_MT5_PID"]=pid.ToString();
        p.EnvironmentVariables["AURUM_MT5_PATH"]=path;
        if(legacy)p.EnvironmentVariables["AURUM_ENGINE"]=Previous;
        return p;
    }
    static IEnumerable<string> Keys(ProcessStartInfo info){foreach(string k in info.EnvironmentVariables.Keys)yield return k;}
    internal static void EnsureToken(string dir) {
        Directory.CreateDirectory(dir);
        string path=Path.Combine(dir,"admin_token.txt");
        if(File.Exists(path)){
            if(File.ReadAllText(path).Trim().Length<24)throw new InvalidDataException("Your access token is incomplete. Restore your backup before starting.");
            return;
        }
        var bytes=new byte[32];
        using(var rng=System.Security.Cryptography.RandomNumberGenerator.Create())rng.GetBytes(bytes);
        using(var f=new FileStream(path,FileMode.CreateNew))using(var w=new StreamWriter(f))
            w.Write(Convert.ToBase64String(bytes).TrimEnd('=').Replace('+','-').Replace('/','_'));
    }
    internal static string PrivateUrl(string address) {
        Uri u;
        if(!Uri.TryCreate(address.Trim(),UriKind.Absolute,out u) || u.Scheme!="https" || u.HostNameType!=UriHostNameType.Dns ||
           !u.Host.EndsWith(".ts.net",StringComparison.OrdinalIgnoreCase) || u.UserInfo!="" || u.PathAndQuery!="/" || u.Fragment!="")
            throw new ArgumentException("Enter only the private Tailscale HTTPS address ending in .ts.net.");
        return u.AbsoluteUri;
    }
    static string RunTail(string args) {
        var p=new ProcessStartInfo(Tail,args){CreateNoWindow=true,UseShellExecute=false,RedirectStandardOutput=true,RedirectStandardError=true};
        using(var proc=Process.Start(p)) {
            var output=proc.StandardOutput.ReadToEndAsync();var error=proc.StandardError.ReadToEndAsync();
            if(!proc.WaitForExit(15000)) {
                try{proc.Kill();}catch{}
                throw new IOException("Tailscale timed out. Check sign-in and HTTPS approval in Tailscale.");
            }
            if(proc.ExitCode!=0)throw new IOException("Check Tailscale sign-in and HTTPS permissions. "+error.Result.Trim());
            return output.Result.Trim();
        }
    }
    internal static string Phone() {
        if(!File.Exists(Tail))throw new IOException("Use Install Tailscale first.");
        var decoder=new JavaScriptSerializer();
        var status=decoder.Deserialize<Dictionary<string,object>>(RunTail("status --json"));
        if((string)status["BackendState"]!="Running")throw new IOException("Sign in to Tailscale on the PC first.");
        var self=(Dictionary<string,object>)status["Self"];
        string address=PrivateUrl("https://"+((string)self["DNSName"]).TrimEnd('.')+"/");
        string before=RunTail("serve status --json");
        var config=decoder.Deserialize<Dictionary<string,object>>(before);
        if(config!=null && config.Count>0 && !before.Contains("http://127.0.0.1:8765"))
            throw new IOException("Another Tailscale service is already configured. Its settings were left unchanged.");
        if(before.Contains("AllowFunnel"))throw new IOException("Review existing public sharing in Tailscale first.");
        RunTail("serve --bg http://127.0.0.1:8765");
        string check=RunTail("serve status --json");
        if(!check.Contains("http://127.0.0.1:8765")||!check.Contains(new Uri(address).Host))
            throw new IOException("Could not confirm the Tailscale address. Review Tailscale Serve status.");
        return address;
    }
    [StructLayout(LayoutKind.Sequential,CharSet=CharSet.Unicode)]
    class FileInfoTrust {
        public uint size=(uint)Marshal.SizeOf(typeof(FileInfoTrust));
        public string name;
        public IntPtr handle,known;
    }
    [StructLayout(LayoutKind.Sequential)]
    class TrustData {
        public uint size=(uint)Marshal.SizeOf(typeof(TrustData));
        public IntPtr policy,sip;
        public uint ui=2,revocation=0,choice=1;
        public IntPtr file;
        public uint action=0;
        public IntPtr state,url;
        public uint flags=0,context=0;
        public IntPtr signature;
    }
    [DllImport("wintrust.dll",ExactSpelling=true)]
    static extern int WinVerifyTrust(IntPtr wnd,ref Guid action,[In] TrustData data);
    internal static void Verify(string path,string expected) {
        Guid action=new Guid("00AAC56B-CD44-11D0-8CC2-00C04FC295EE");
        var file=new FileInfoTrust{name=path};
        var data=new TrustData{file=Marshal.AllocHGlobal(Marshal.SizeOf(file))};
        try {
            Marshal.StructureToPtr(file,data.file,false);
            if(WinVerifyTrust(new IntPtr(-1),ref action,data)!=0)throw new IOException("Windows could not verify the digital signature. Setup stopped.");
            using(var cert=new X509Certificate2(X509Certificate.CreateFromSignedFile(path))) {
                if(!String.Equals(cert.GetNameInfo(X509NameType.SimpleName,false),expected,StringComparison.OrdinalIgnoreCase))
                    throw new IOException("Unexpected installer publisher. Setup stopped.");
            }
        } finally {
            Marshal.DestroyStructure(data.file,typeof(FileInfoTrust));Marshal.FreeHGlobal(data.file);
        }
    }
    internal static async Task Install(bool mt5) {
        string name=mt5?"MetaTrader 5":"Tailscale";
        string publisher=mt5?"MetaQuotes Ltd.":"Tailscale Inc.";
        string source=mt5?"https://download.terminal.free/cdn/web/metaquotes.ltd/mt5/mt5setup.exe":"https://pkgs.tailscale.com/stable/tailscale-setup-latest.exe";
        if(MessageBox.Show("Download "+name+" from "+publisher+" and open its signed installer? Complete its setup and sign-in in the vendor window.","Aurum",MessageBoxButtons.OKCancel)!=DialogResult.OK)return;
        string folder=Path.Combine(Path.GetTempPath(),"AurumVendor-"+Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(folder);
        string target=Path.Combine(folder,mt5?"mt5setup.exe":"tailscale-setup.exe");
        try {
            ServicePointManager.SecurityProtocol=SecurityProtocolType.Tls12;
            using(var web=new WebClient())await web.DownloadFileTaskAsync(new Uri(source),target);
            await Task.Run(()=>Verify(target,publisher));
            using(var p=Process.Start(new ProcessStartInfo(target){UseShellExecute=true}))await Task.Run(()=>p.WaitForExit());
        } finally {
            try{File.Delete(target);Directory.Delete(folder);}catch(IOException){}catch(UnauthorizedAccessException){}
        }
    }
}
