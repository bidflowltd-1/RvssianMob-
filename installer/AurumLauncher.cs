using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Net.Sockets;
using System.Reflection;
using System.Security.Cryptography;
using System.Windows.Forms;

static class Aurum {
    static string Install = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Aurum");
    static string Root = AppDomain.CurrentDomain.BaseDirectory;
    static string Startup = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Startup), "Aurum.lnk");
    static string Token = Path.Combine(Root, "private", "admin_token.txt");
    static Color Gold = Color.FromArgb(240,193,109), Ink = Color.FromArgb(17,22,31);
    static bool Port(int port) {
        try { using (var c = new TcpClient()) { var a=c.BeginConnect("127.0.0.1",port,null,null); if(!a.AsyncWaitHandle.WaitOne(250)) return false; c.EndConnect(a); return true; } } catch {return false;}
    }
    static void Open(string target) { Process.Start(new ProcessStartInfo(target){UseShellExecute=true}); }
    static void Link(string path,string target,string args) {
        dynamic shell=Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell"));
        dynamic shortcut=shell.CreateShortcut(path);
        shortcut.TargetPath=target; shortcut.Arguments=args; shortcut.WorkingDirectory=Path.GetDirectoryName(target);
        shortcut.Description="Aurum"; shortcut.Save();
    }
    static void EnsureToken() {
        Directory.CreateDirectory(Path.GetDirectoryName(Token));
        if(!File.Exists(Token)) {
            byte[] bytes=new byte[32]; using(var r=RandomNumberGenerator.Create()) r.GetBytes(bytes);
            using(var file=new FileStream(Token,FileMode.CreateNew)) using(var writer=new StreamWriter(file))
                writer.Write(Convert.ToBase64String(bytes).TrimEnd('=').Replace('+','-').Replace('/','_'));
        }
    }
    static void StartServices() {
        EnsureToken();
        StartPython(8765,"run_background.pyw");
        StartPython(8790,"installed_portal.pyw");
    }
    static void StartPython(int port,string script) {
        if(Port(port)) return;
        string python=Path.Combine(Root,"runtime","pythonw.exe");
        var info=new ProcessStartInfo(python,"\""+Path.Combine(Root,script)+"\""){
            WorkingDirectory=Root,UseShellExecute=false,CreateNoWindow=true
        };
        info.EnvironmentVariables.Remove("PYTHONHOME");
        info.EnvironmentVariables.Remove("PYTHONPATH");
        info.EnvironmentVariables["PYTHONNOUSERSITE"]="1";
        Process.Start(info).Dispose();
    }
    static void Phone() {
        string tailscale=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles),"Tailscale","tailscale.exe");
        if(!File.Exists(tailscale)) {MessageBox.Show("Install Tailscale on this PC and your phone, sign in to the same account, then return and click this button again.","Private phone access");Open("https://tailscale.com/download/windows");return;}
        if(!Port(8765)){MessageBox.Show("Start the Aurum platform first.","Aurum");return;}
        if(MessageBox.Show("Create a private HTTPS link to this local dashboard for devices on your Tailscale network? Keep the dashboard token private.","Aurum",MessageBoxButtons.OKCancel)!=DialogResult.OK)return;
        var psi=new ProcessStartInfo(tailscale,"serve --bg http://127.0.0.1:8765"){UseShellExecute=false,CreateNoWindow=true,RedirectStandardOutput=true,RedirectStandardError=true};
        using(var p=Process.Start(psi)) {
            var output=p.StandardOutput.ReadToEndAsync();var error=p.StandardError.ReadToEndAsync();
            if(!p.WaitForExit(15000)){MessageBox.Show("Tailscale is still configuring. Open Tailscale to finish setup and retry.","Aurum");return;}
            string message=output.Result+"\r\n"+error.Result;
            if(p.ExitCode==0){Clipboard.SetText(message.Trim().Length>0?message.Trim():"Check Tailscale Serve status.");MessageBox.Show("Private access configured. Connection details copied.\r\n"+message,"Aurum");}
            else MessageBox.Show(message.Length>0?message:"Tailscale setup failed. Check sign-in and HTTPS permissions.","Aurum");
        }
    }
    static Button Btn(string text,Action action) {
        var b=new Button{Text=text,Height=39,Width=452,FlatStyle=FlatStyle.Flat,BackColor=Color.FromArgb(32,40,52),ForeColor=Color.White,Margin=new Padding(0,4,0,4)};
        b.FlatAppearance.BorderColor=Color.FromArgb(61,72,90);
        b.Click+=(s,e)=>{try{action();}catch(Exception ex){MessageBox.Show(ex.Message,"Aurum",MessageBoxButtons.OK,MessageBoxIcon.Warning);}};
        return b;
    }
    static void Control(bool auto) {
        bool first; using(var mutex=new System.Threading.Mutex(true,"Local\\AurumInstalledLauncher",out first)) {
            if(!first) {MessageBox.Show("Aurum Control Centre is already open.","Aurum"); return;}
            EnsureToken(); if(auto)StartServices();
            var form=new Form{Text="Aurum | Control Centre",Width=510,Height=600,StartPosition=FormStartPosition.CenterScreen,FormBorderStyle=FormBorderStyle.FixedDialog,MaximizeBox=false,BackColor=Ink,ForeColor=Color.White,Font=new Font("Segoe UI",10)};
            var pane=new FlowLayoutPanel{Dock=DockStyle.Fill,FlowDirection=FlowDirection.TopDown,WrapContents=false,Padding=new Padding(20),AutoScroll=true};
            var title=new Label{Text="AURUM",Font=new Font("Segoe UI",22,FontStyle.Bold),ForeColor=Gold,AutoSize=true};
            var status=new Label{AutoSize=false,Width=452,Height=65,Text="Checking local services…"};
            pane.Controls.Add(title);pane.Controls.Add(status);
            pane.Controls.Add(Btn("Start Aurum platform",StartServices));
            pane.Controls.Add(Btn("Open trading dashboard",()=>Open("http://127.0.0.1:8765/")));
            pane.Controls.Add(Btn("Open member dashboard",()=>Open("http://127.0.0.1:8790/")));
            pane.Controls.Add(Btn("Copy local dashboard access token",()=>{Clipboard.SetText(File.ReadAllText(Token).Trim()); MessageBox.Show("Copied. Paste into your private trading dashboard. Keep this token secret.","Aurum");}));
            pane.Controls.Add(Btn("Install / open MetaTrader 5 setup guide",()=>Open("https://www.metatrader5.com/en/download")));
            pane.Controls.Add(Btn("Enable private phone access",Phone));
            pane.Controls.Add(Btn("Open private diagnostic logs",()=>Open(Path.Combine(Root,"private"))));
            var check=new CheckBox{Text="Start Aurum when I sign into Windows",Width=452,Height=30,Checked=File.Exists(Startup)};
            check.CheckedChanged+=(s,e)=>{try{if(check.Checked)Link(Startup,Path.Combine(Root,"Aurum.exe"),"--autostart");else if(File.Exists(Startup))File.Delete(Startup);}catch(Exception ex){MessageBox.Show(ex.Message,"Startup setup");}};
            pane.Controls.Add(check);
            var note=new Label{Text="MT5 must be signed in. Startup is disarmed; review the account in the dashboard. Closing this window keeps the services running.",Width=452,Height=62,ForeColor=Color.LightGray};pane.Controls.Add(note);
            form.Controls.Add(pane);var timer=new Timer{Interval=1800};
            Action refresh=()=>status.Text="Trading dashboard: "+(Port(8765)?"Port reachable":"Stopped / starting")+"\r\nMember portal: "+(Port(8790)?"Port reachable":"Stopped / starting")+"\r\nMember billing: local demo";
            timer.Tick+=(s,e)=>refresh();refresh();timer.Start();Application.Run(form);timer.Dispose();
        }
    }
    static void Setup() {
        string target=Install;
        if(MessageBox.Show("Install Aurum for your Windows account?\n\n"+target+"\n\nIncludes Python, MT5 connector and dashboards. MT5 terminal sign-in remains separate. Existing project files are untouched.","Aurum Setup",MessageBoxButtons.OKCancel,MessageBoxIcon.Information)!=DialogResult.OK)return;
        if(Directory.Exists(target))throw new Exception("An Aurum installation already exists. This first installer does not overwrite existing installations. Your files are safe.");
        if(Port(8765)||Port(8790))throw new Exception("A dashboard is already running on this PC. Finish the active session before switching installations. Setup has made no changes.");
        string staged=target+".install-"+Guid.NewGuid().ToString("N");
        Directory.CreateDirectory(staged);
        using(var stream=Assembly.GetExecutingAssembly().GetManifestResourceStream("payload.zip"))
        using(var zip=new ZipArchive(stream,ZipArchiveMode.Read)) {
            foreach(var entry in zip.Entries) {
                string path=Path.GetFullPath(Path.Combine(staged,entry.FullName));
                if(!path.StartsWith(staged+Path.DirectorySeparatorChar,StringComparison.OrdinalIgnoreCase))throw new IOException("Unsafe archive entry.");
                if(entry.Name.Length==0){Directory.CreateDirectory(path);continue;}
                Directory.CreateDirectory(Path.GetDirectoryName(path)); entry.ExtractToFile(path,false);
            }
        }
        Directory.Move(staged,target);
        string launcher=Path.Combine(target,"Aurum.exe");
        Link(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory),"Aurum.lnk"),launcher,"");
        string menu=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs),"Aurum");Directory.CreateDirectory(menu);
        Link(Path.Combine(menu,"Aurum.lnk"),launcher,"");
        Open(launcher);
    }
    [STAThread]static void Main(string[] args) {
        Application.EnableVisualStyles();Application.SetCompatibleTextRenderingDefault(false);
        try {
#if SETUP
            Setup();
#else
            Control(Array.IndexOf(args,"--autostart")>=0);
#endif
        }catch(Exception e){MessageBox.Show(e.Message,"Aurum",MessageBoxButtons.OK,MessageBoxIcon.Error);}
    }
}

