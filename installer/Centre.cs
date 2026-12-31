using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net.Sockets;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Threading.Tasks;
using System.Windows.Forms;
using System.Web.Script.Serialization;

class Centre : Form {
    static readonly Color Ink=Color.FromArgb(13,18,25),Card=Color.FromArgb(26,34,46),
        Gold=Color.FromArgb(247,201,115),Muted=Color.FromArgb(180,194,214),White=Color.WhiteSmoke,
        Green=Color.FromArgb(114,223,189);
    readonly FlowLayoutPanel page=new FlowLayoutPanel();
    readonly JavaScriptSerializer json=new JavaScriptSerializer();
    readonly Label health,broker,detail,hint,link;
    readonly TextBox remote,code;
    readonly Button start,stop,trade,member,pair,token,phone,choose;
    readonly CheckBox startup,previous;
    readonly System.Windows.Forms.Timer timer=new System.Windows.Forms.Timer{Interval=1500};
    readonly string prefs=Path.Combine(Aurum.Home,"desktop-preferences");
    readonly object logLock=new object();
    Process worker;
    readonly Label updateStatus;
    readonly Button updateButton;
    readonly CheckBox autoUpdate;
    DesktopUpdates.Release pending;
    bool checking,preparing,installing,resumeAfter;
    DateTime nextCheck=DateTime.UtcNow.AddSeconds(30);
    bool closing,stopping,ready,waiting,skip,remoteMode,selecting;
    DateTime lastReport,started,openingSince;
    string opening;
    string selected="",data="";
    Button hostTab,remoteTab;
    readonly List<Control> hostControls=new List<Control>(),remoteControls=new List<Control>();
    string Pref(string name){return Path.Combine(prefs,name+".txt");}
    string Read(string name){return File.Exists(Pref(name))?File.ReadAllText(Pref(name)).Trim():"";}
    void Save(string name,string val){File.WriteAllText(Pref(name),val);}
    Label L(string text,Color clr,int size,int h) {
        return new Label{Text=text,Width=544,Height=h,ForeColor=clr,Font=new Font("Segoe UI",size,size>12?FontStyle.Bold:FontStyle.Regular),Margin=new Padding(0,4,0,0),TextAlign=ContentAlignment.MiddleLeft,AutoEllipsis=true};
    }
    sealed class ActionButton : Button {
        protected override void OnPaint(PaintEventArgs e){
            if(Enabled){base.OnPaint(e);return;}
            e.Graphics.Clear(Color.FromArgb(22,29,39));
            TextRenderer.DrawText(e.Graphics,Text,Font,ClientRectangle,Color.FromArgb(142,158,179),
                TextFormatFlags.HorizontalCenter|TextFormatFlags.VerticalCenter|TextFormatFlags.SingleLine);
        }
    }
    Button B(string text,Action action,bool gold=false) {
        var b=new ActionButton{Text=text,Width=265,Height=39,FlatStyle=FlatStyle.Flat,BackColor=gold?Gold:Card,ForeColor=gold?Ink:White,Margin=new Padding(0,3,10,3),Cursor=Cursors.Hand};
        b.FlatAppearance.BorderSize=0;
        b.Click+=(s,e)=>{try{action();}catch(Exception ex){Warn(ex.Message);}};
        return b;
    }
    TextBox Field() {return new TextBox{Width=534,BackColor=Card,ForeColor=White,BorderStyle=BorderStyle.FixedSingle,Margin=new Padding(0,4,0,4),Font=new Font("Segoe UI",12)};}
    FlowLayoutPanel Row(params Control[] buttons){
        var p=new FlowLayoutPanel{Width=554,Height=46,WrapContents=false,Margin=Padding.Empty};
        p.Controls.AddRange(buttons);return p;
    }
    void Warn(string msg){MessageBox.Show(this,msg,"Aurum Desktop",MessageBoxButtons.OK,MessageBoxIcon.Information);}
    void ShowMode(bool client){
        if(client && (worker!=null || waiting)){Warn("Stop this host before switching to remote access.");return;}
        if(client && Aurum.Auto){Aurum.SetAuto(false);startup.Checked=false;}
        remoteMode=client;
        if(WindowState==FormWindowState.Normal) {
            int desired=client?470:802;
            ClientSize=new Size(610,Math.Min(desired,Screen.FromControl(this).WorkingArea.Height-80));
        }
        foreach(var c in remoteControls)c.Visible=client;
        foreach(var c in hostControls)c.Visible=!client;
        previous.Visible=!client && Platform.Legacy;
        hostTab.ForeColor=client?Muted:Gold;remoteTab.ForeColor=client?Gold:Muted;
        Save("role",client?"remote":"host");
        UpdateControls();
    }
    internal Centre(bool auto,bool resume=false) {
        Directory.CreateDirectory(prefs);
        Text="Aurum Desktop  "+Aurum.Version;BackColor=Ink;ForeColor=White;
        Font=new Font("Segoe UI",10);StartPosition=FormStartPosition.CenterScreen;
        Icon=Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        ClientSize=new Size(610,Math.Min(802,Screen.PrimaryScreen.WorkingArea.Height-80));
        MinimumSize=new Size(480,470);AutoScaleMode=AutoScaleMode.Dpi;
        page.Dock=DockStyle.Fill;page.AutoScroll=true;page.WrapContents=false;page.FlowDirection=FlowDirection.TopDown;
        page.Padding=new Padding(24,14,12,16);Controls.Add(page);
        page.Controls.Add(L("Aurum",Gold,23,48));
        hostTab=B("Host on this PC",()=>ShowMode(false));
        remoteTab=B("Connect to another PC",()=>ShowMode(true));
        page.Controls.Add(Row(hostTab,remoteTab));
        updateStatus=L("Updates: checking GitHub releases automatically",Muted,10,34);
        updateButton=B("Check and install update",()=>CheckUpdate(true));
        autoUpdate=new CheckBox{Text="Automatic updates",Width=265,Height=39,Checked=Read("auto-update")!="off"};
        autoUpdate.CheckedChanged+=(s,e)=>Save("auto-update",autoUpdate.Checked?"on":"off");
        page.Controls.Add(Row(updateButton,autoUpdate));page.Controls.Add(updateStatus);
        health=L("Host stopped",White,15,34);
        broker=L("",Muted,10,27);detail=L("Open MT5 and sign in, then start the host.",Muted,10,42);
        hint=L("",Muted,10,38);link=L("Member portal  /  Local test billing",Gold,11,30);
        start=B("Start host",StartHost,true);stop=B("Stop host",()=>StopHost(false));
        trade=B("Trading dashboard",()=>OpenDashboard("trading"));
        member=B("Member dashboard",()=>OpenDashboard("member"));
        token=B("Copy dashboard token",()=>{Clipboard.SetText(File.ReadAllText(Path.Combine(data,"admin_token.txt")).Trim());Warn("Copied. Paste into your own trading dashboard. Keep this token private.");});
        choose=B("Select MT5 terminal",Choose);
        phone=B("Get private phone link",Phone);
        code=Field();code.UseSystemPasswordChar=true;code.MaxLength=16;
        pair=B("Pair with local code",()=>{if(!System.Text.RegularExpressions.Regex.IsMatch(code.Text,@"^[a-fA-F0-9]{16}$"))throw new Exception("Enter the 16-character pairing code from the local member dashboard.");Send(new {pair=code.Text});code.Clear();});
        startup=new CheckBox{Text="Start host at Windows sign-in, once MT5 is open",Width=528,Height=29,Checked=Aurum.Auto,Margin=Padding.Empty};
        startup.CheckedChanged+=(s,e)=>{if(skip)return;try{Aurum.SetAuto(startup.Checked);}catch(Exception ex){skip=true;startup.Checked=Aurum.Auto;skip=false;Warn(ex.Message);}};
        previous=new CheckBox{Text="Use the existing 0.33.2 engine and its separate data",Width=528,Height=27,Checked=Platform.Legacy && Read("engine")!="main",Margin=Padding.Empty};
        previous.CheckedChanged+=(s,e)=>{Save("engine",previous.Checked?"previous":"main");UpdateControls();};
        selected=Read("terminal");
        hostControls.AddRange(new Control[]{health,broker,detail,Row(start,stop),Row(trade,token),
            Row(choose,B("Install MT5",()=>Install(true))),previous,startup,hint,
            Row(phone,B("Install Tailscale",()=>Install(false))),link,Row(member,B("Open logs and local data",()=>{string dir=Platform.DataFor(previous.Checked);Directory.CreateDirectory(dir);Aurum.Open(dir);})),
            L("Optional pairing code from Membership > MT5 connection",Muted,10,26),code,
            Row(pair,B("Check for conflicts",Conflicts)),L("Minimise to keep running. Closing this window stops this host.",Muted,9,30)});
        page.Controls.AddRange(hostControls.ToArray());
        remote=Field();remote.Text=Read("address");
        remoteControls.AddRange(new Control[]{L("Remote dashboard",White,16,44),
          L("Use the private link from your always-on PC. Sign into Tailscale on both devices. This mode starts no local bot or terminal.",Muted,11,78),
          L("Private HTTPS address",Gold,10,28),remote,Row(B("Open dashboard",()=>{string url=Platform.PrivateUrl(remote.Text);Save("address",url);Aurum.Open(url);},true),B("Install Tailscale",()=>Install(false))),
          L("Use the dashboard token from the host PC when prompted.",Muted,10,48)});
        page.Controls.AddRange(remoteControls.ToArray());
        ShowMode(Read("role")=="remote" && !auto && !resume);
        timer.Tick+=(s,e)=>{try{Tick();}catch(Exception ex){waiting=false;detail.Text=ex.Message;UpdateControls();}};
        timer.Start();
        Shown+=(s,e)=>{if((auto && Aurum.Auto)||resume){waiting=true;WindowState=FormWindowState.Minimized;UpdateControls();}};
        FormClosing+=(s,e)=>{if(preparing||installing){e.Cancel=true;return;}if(worker!=null){e.Cancel=true;if(!stopping)StopHost(true);}};
    }
    void UpdateControls(){
        bool active=worker!=null || waiting;
        choose.Enabled=worker==null && !checking && !preparing && !installing && !selecting;
        start.Enabled=previous.Enabled=!active && !preparing && !installing;stop.Enabled=active && !stopping && !preparing;updateButton.Enabled=!checking && !preparing && !installing;
        remoteTab.Enabled=!active;
        token.Enabled=pair.Enabled=phone.Enabled=ready && !stopping;
        trade.Enabled=member.Enabled=ready && !stopping && !preparing && !installing && opening==null;
        if(!active) {
            broker.Text=previous.Checked?"Existing 0.33.2 engine  /  Separate data":"GitHub engine 0.32.10  /  Local demo billing";
            if(selected!="")broker.Text+="  /  "+Path.GetFileName(Path.GetDirectoryName(selected));
        }
        hint.Text=File.Exists(Platform.Tail)?"Phone access  /  Tailscale installed. Sign in on both devices.":"Phone access  /  Install Tailscale on this PC and your phone.";
    }
    async void Install(bool mt5) {
        try{await Platform.Install(mt5);UpdateControls();}catch(Exception e){Warn(e.Message);}
    }
    async void Phone() {
        if(MessageBox.Show(this,"Share this host's trading dashboard over your private Tailscale network? Devices with network access will still need the dashboard token. The link stays configured until removed in Tailscale.","Private phone link",MessageBoxButtons.OKCancel)!=DialogResult.OK)return;
        try{string url=await Task.Run(()=>Platform.Phone());Clipboard.SetText(url);Warn("Private address copied. Open it on your phone with Tailscale connected.\n\n"+url);}
        catch(Exception ex){Warn(ex.Message);}
    }
    void Choose() {
        if(worker!=null || checking || preparing || installing || selecting)return;
        // A Windows file picker runs a nested message loop. Pause auto-start and
        // update polling until the user confirms or cancels the selection.
        selecting=true;
        try{
            using(var dlg=new OpenFileDialog{Title="Choose the terminal already running on this PC",Filter="MetaTrader 5|terminal64.exe",CheckFileExists=true,RestoreDirectory=true}){
                var scan=TerminalSelection.Scan(selected);
                if(scan.Matches.Count==0 && scan.Suggested!=null && File.Exists(scan.Suggested)){
                    dlg.InitialDirectory=Path.GetDirectoryName(scan.Suggested);
                    dlg.FileName=Path.GetFileName(scan.Suggested);
                }
                if(dlg.ShowDialog(this)!=DialogResult.OK)return;
                if(!String.Equals(Path.GetFileName(dlg.FileName),"terminal64.exe",StringComparison.OrdinalIgnoreCase))throw new IOException("Select terminal64.exe.");
                Save("terminal",dlg.FileName);selected=dlg.FileName;
            }
        }finally{selecting=false;UpdateControls();}
        if(waiting)StartHost();
    }
    static bool Busy(int port) {
        // A refused Windows TCP connect can take a full second. Probe the bind directly.
        using(var socket=new Socket(AddressFamily.InterNetwork,SocketType.Stream,ProtocolType.Tcp)) {
            socket.ExclusiveAddressUse=true;
            try{socket.Bind(new System.Net.IPEndPoint(System.Net.IPAddress.Loopback,port));return false;}
            catch(SocketException){return true;}
        }
    }
    [StructLayout(LayoutKind.Sequential)]
    struct TcpOwnerRow {
        public uint state,localAddr,localPort,remoteAddr,remotePort,owningPid;
    }
    [DllImport("iphlpapi.dll",SetLastError=true)]
    static extern uint GetExtendedTcpTable(IntPtr table,ref int size,bool order,int family,int tableClass,int reserved);
    static int PortOwner(int port) {
        int size=0;
        GetExtendedTcpTable(IntPtr.Zero,ref size,true,2,3,0);
        if(size<=0)return 0;
        IntPtr table=Marshal.AllocHGlobal(size);
        try {
            if(GetExtendedTcpTable(table,ref size,true,2,3,0)!=0)return 0;
            int count=Marshal.ReadInt32(table);
            int rowSize=Marshal.SizeOf(typeof(TcpOwnerRow));
            for(int i=0;i<count;i++) {
                var row=(TcpOwnerRow)Marshal.PtrToStructure(IntPtr.Add(table,4+i*rowSize),typeof(TcpOwnerRow));
                int local=(int)(((row.localPort&0xFF)<<8)|((row.localPort>>8)&0xFF));
                if(local==port)return (int)row.owningPid;
            }
        } finally { Marshal.FreeHGlobal(table); }
        return 0;
    }
    static string PortHolder(int port,bool includePath) {
        int pid=PortOwner(port);
        if(pid<=0)return "In use - close the previous app";
        try {
            using(var process=Process.GetProcessById(pid)) {
                string path="";
                if(includePath)try{if(process.MainModule!=null)path=process.MainModule.FileName;}catch(Exception){}
                return "In use by "+process.ProcessName+" (PID "+pid+")"+(path.Length>0?" · "+path:"")+". Close that process, then start again.";
            }
        } catch(Exception) {
            return "In use by PID "+pid+". Close that process, then start again.";
        }
    }
    string PortStatus(int port) {
        if(!Busy(port))return "Available";
        return ready?"Aurum running":PortHolder(port,true);
    }
    void Conflicts(){
        var legacy=Aurum.OldStarts();
        string message="Older startup shortcuts: "+legacy.Length+"\n";
        foreach(int p in new[]{8765,8790})message+="Port "+p+": "+PortStatus(p)+"\n";
        message+="MT5 processes: "+Process.GetProcessesByName("terminal64").Length+"\nData: "+Platform.DataFor(previous.Checked);
        if(legacy.Length>0) {
            if(MessageBox.Show(message+"\n\nMove old Aurum startup shortcuts to a backup folder? Sign out and back in to clear older workers.","Startup check",MessageBoxButtons.YesNo)==DialogResult.Yes)Aurum.Park();
        }else Warn(message);
    }
    void StartHost(){
        if(worker!=null || remoteMode || preparing || installing || selecting)return;
        waiting=false;
        if(Aurum.OldStarts().Length>0 || Busy(8765)||Busy(8790)) {
            health.Text="Another launch may be active";
            detail.Text=Busy(8765)?"Port 8765: "+PortHolder(8765,false):Busy(8790)?"Port 8790: "+PortHolder(8790,false):"Check for conflicts. Close any old session before starting this one.";
            UpdateControls();return;
        }
        var scan=TerminalSelection.Scan(selected);
        var paths=scan.Matches;
        if(paths.Count!=1){
            waiting=paths.Count==0;health.ForeColor=Gold;
            health.Text=waiting?"Waiting for MT5":"Select one MT5 terminal";
            detail.Text=scan.Message();
            link.Text="Dashboards offline  /  Waiting for a matching terminal";
            UpdateControls();return;
        }
        foreach(var entry in paths) {
            data=Platform.DataFor(previous.Checked);
            Platform.EnsureToken(data);
            string log=Path.Combine(data,"desktop.log");
            if(File.Exists(log) && new FileInfo(log).Length>2097152)File.Copy(log,log+".previous",true);
            if(File.Exists(log) && new FileInfo(log).Length>2097152)File.WriteAllText(log,"");
            var p=new Process{StartInfo=Platform.Host(data,previous.Checked,entry.Value,entry.Key)};
            p.OutputDataReceived+=(s,e)=>{if(e.Data!=null && !IsDisposed)try{BeginInvoke(new Action(()=>{if(worker==p && !stopping)Report(e.Data);}));}catch(InvalidOperationException){}};
            p.ErrorDataReceived+=(s,e)=>{if(e.Data!=null)try{lock(logLock)File.AppendAllText(log,e.Data+Environment.NewLine);}catch(IOException){}};
            p.Start();worker=p;started=lastReport=DateTime.UtcNow;
            p.BeginOutputReadLine();p.BeginErrorReadLine();
            health.ForeColor=Gold;health.Text="Starting dashboards";detail.Text="Checking the terminal, local ports and account...";UpdateControls();
        }
    }
    void Send(object msg){worker.StandardInput.WriteLine(json.Serialize(msg));worker.StandardInput.Flush();}
    void OpenDashboard(string target){
        if(!ready || stopping || preparing || installing || opening!=null || worker==null || worker.HasExited)return;
        Send(new {open_dashboard=target});
        opening=target;openingSince=DateTime.UtcNow;UpdateControls();
    }
    void DashboardResult(string target,bool ok){
        if(opening==null || target!=opening)return;
        opening=null;UpdateControls();
        if(stopping || preparing || installing || worker==null || worker.HasExited)return;
        string port=target=="trading"?"8765":"8790";
        if(!ok || !ready){
            Warn("Aurum could not verify the dashboard on 127.0.0.1 port "+port+". Wait for the host to be ready, then try again. If it persists, use Check for conflicts and Open logs and local data. Leave this window open.");
            return;
        }
        try{Aurum.Open("http://127.0.0.1:"+port+"/");}catch(Exception e){Warn(e.Message);}
    }
    void Report(string line){
        Dictionary<string,object> x;
        try{x=json.Deserialize<Dictionary<string,object>>(line);}catch{return;}
        if(x==null)return;
        if(x.ContainsKey("dashboard_ready")){DashboardResult((string)x["dashboard_ready"],true);return;}
        if(x.ContainsKey("dashboard_failed")){DashboardResult((string)x["dashboard_failed"],false);return;}
        if(x.ContainsKey("update_check")){CheckUpdate(true);return;}
        if(x.ContainsKey("update_deferred") && preparing){
            preparing=false;pending=null;nextCheck=DateTime.UtcNow.AddMinutes(10);
            updateStatus.Text="Update deferred: "+Convert.ToString(x["update_deferred"]);UpdateControls();return;
        }
        if(x.ContainsKey("update_allowed") && preparing){
            preparing=false;installing=true;stopping=true;started=DateTime.UtcNow;
            updateStatus.Text="Stopping host safely for update";UpdateControls();return;
        }
        if(x.ContainsKey("notice")){Warn((string)x["notice"]);return;}
        if(x.ContainsKey("unavailable")){
            ready=false;lastReport=DateTime.UtcNow;health.Text="Dashboard unavailable";health.ForeColor=Gold;
            detail.Text=(string)x["unavailable"];UpdateControls();return;
        }
        if(!x.ContainsKey("ready"))return;
        ready=true;lastReport=DateTime.UtcNow;
        bool connected=(string)x["connection"]=="connected" && String.IsNullOrEmpty((string)x["issue"]);
        health.Text=connected?"MT5 connected":"Dashboards running  /  MT5 waiting";
        health.ForeColor=connected?Green:Gold;
        broker.Text="Engine "+x["version"]+"   /   "+x["broker"]+"  "+((string)x["account"]!=""?"..."+x["account"]:"")+"   /   "+((bool)x["active"]?"Order controls active":"Disarmed");
        detail.Text=connected?(((bool)x["fresh"]?"Quote reader responding":"Quotes unavailable or stale")+"   /   Training "+x["training"]):Convert.ToString(x["issue"]);
        link.Text="Local test billing  /  "+x["link"];
        UpdateControls();
    }
    void StopHost(bool exit){
        waiting=false;
        if(worker==null){link.Text="Member portal  /  Stopped";health.Text="Host stopped";health.ForeColor=White;detail.Text="No background session started.";UpdateControls();return;}
        if(MessageBox.Show(this,"Stop the local dashboards, connector and trading workers? MT5 stays open. Existing positions stay at the broker without Aurum management while stopped. Unused Instant Demo batches resume on the same verified account at restart. To cancel them, choose Stop entries before stopping the host.","Stop host",MessageBoxButtons.OKCancel,MessageBoxIcon.Warning)!=DialogResult.OK)return;
        closing=exit;stopping=true;health.Text="Stopping local services";started=DateTime.UtcNow;
        try{Send(new {stop=true});worker.StandardInput.Close();}catch(IOException){}catch(InvalidOperationException){}
        UpdateControls();
    }
    async void CheckUpdate(bool manual){
        if(checking||preparing||installing||stopping)return;
        if(!remoteMode && previous.Checked){updateStatus.Text="Legacy engine selected; switch to GitHub engine to update.";nextCheck=DateTime.UtcNow.AddHours(6);return;}
        checking=true;nextCheck=DateTime.UtcNow.AddHours(6);updateStatus.Text="Checking and verifying published update...";UpdateControls();
        try{
            pending=await Task.Run(()=>DesktopUpdates.Check(DesktopUpdates.InstalledSequence(Aurum.Base),Aurum.Home));
            if(IsDisposed)return;
            if(pending==null){updateStatus.Text="Aurum is up to date.";return;}
            if(stopping || (!remoteMode && previous.Checked)){pending=null;nextCheck=DateTime.UtcNow.AddMinutes(10);updateStatus.Text="Update deferred until host is ready.";return;}
            resumeAfter=worker!=null||waiting;
            if(worker==null){waiting=false;ApplyUpdate();return;}
            if(!ready){pending=null;nextCheck=DateTime.UtcNow.AddMinutes(10);updateStatus.Text="Update deferred: host health unavailable.";return;}
            preparing=true;updateStatus.Text="Waiting for safe restart clearance...";Send(new {prepare_update=true});
        }catch(Exception ex){preparing=false;pending=null;nextCheck=DateTime.UtcNow.AddMinutes(10);updateStatus.Text="Update check failed: "+ex.Message;}
        finally{checking=false;if(!IsDisposed)UpdateControls();}
    }
    void ApplyUpdate(){
        try{
            if(worker!=null || pending==null)throw new IOException("Host is still running.");
            DesktopUpdates.Verify(pending,pending.File);
            string args="--apply-update "+Process.GetCurrentProcess().Id+" "+(resumeAfter?"1":"0")+" "+(Aurum.Auto?"1":"0")+" "+pending.Sequence+" "+Aurum.Q(Application.ExecutablePath);
            Process.Start(new ProcessStartInfo(pending.File,args){UseShellExecute=true});
            pending=null;installing=false;preparing=false;Close();
        }catch(Exception ex){
            pending=null;installing=false;preparing=false;waiting=resumeAfter;
            nextCheck=DateTime.UtcNow.AddMinutes(10);updateStatus.Text="Update not installed: "+ex.Message;UpdateControls();
        }
    }
    void Tick(){
        if(selecting)return;
        if(autoUpdate.Checked && DateTime.UtcNow>=nextCheck)CheckUpdate(false);
        if(waiting){StartHost();return;}
        if(worker==null)return;
        if(worker.HasExited){
            bool clean=stopping && worker.ExitCode==0;
            worker.Dispose();worker=null;opening=null;ready=false;stopping=false;
            if(installing && clean){ApplyUpdate();return;}
            if(preparing||installing){preparing=false;installing=false;pending=null;nextCheck=DateTime.UtcNow.AddMinutes(10);updateStatus.Text="Update cancelled: unexpected host exit.";}
            health.Text=clean?"Host stopped":"Host exited";health.ForeColor=clean?White:Gold;
            detail.Text=clean?"Local dashboards are offline. Use Start host before opening the dashboard.":"Host offline. Check desktop.log under Open logs and local data and use Check for conflicts.";
            link.Text="Member portal  /  Stopped";UpdateControls();if(closing)Close();return;
        }
        if(opening!=null && (DateTime.UtcNow-openingSince).TotalSeconds>7){DashboardResult(opening,false);return;}
        if(stopping && installing){if((DateTime.UtcNow-started).TotalSeconds>20)updateStatus.Text="Waiting for safe host shutdown (not forcing it).";}
        else if(stopping && (DateTime.UtcNow-started).TotalSeconds>20){
            started=DateTime.UtcNow;
            if(MessageBox.Show("The worker is still closing. Force this Aurum session to exit? Unsaved updates may be lost.","Aurum",MessageBoxButtons.YesNo)==DialogResult.Yes)worker.Kill();
        }else if(!stopping && (DateTime.UtcNow-lastReport).TotalSeconds>12){
            ready=false;health.ForeColor=Gold;health.Text="Waiting for a health report";detail.Text="No recent response. Check desktop.log.";UpdateControls();
        }
    }
}
