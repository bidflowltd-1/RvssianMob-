using System;
using System.Collections.Generic;
using System.Diagnostics;

// Diagnostics share the launcher's existing path and Windows session checks.
// A different executable must never replace the saved terminal implicitly.
internal sealed class TerminalSelection {
    internal readonly Dictionary<int,string> Matches=new Dictionary<int,string>();
    internal readonly string Selected;
    internal string Suggested;
    internal int OtherSession,Unreadable,OtherPath;
    internal TerminalSelection(string selected){Selected=selected;}
    internal void Observe(int pid,bool local,string path){
        if(!local){OtherSession++;return;}
        if(String.IsNullOrEmpty(path)){Unreadable++;return;}
        if(String.IsNullOrEmpty(Selected) || String.Equals(path,Selected,StringComparison.OrdinalIgnoreCase)){
            Matches[pid]=path;
        }else{
            OtherPath++;
            Suggested=OtherPath==1?path:null;
        }
    }
    internal static TerminalSelection Scan(string selected){
        var result=new TerminalSelection(selected);
        int session;
        using(var current=Process.GetCurrentProcess())session=current.SessionId;
        foreach(var p in Process.GetProcessesByName("terminal64"))using(p){
            try{
                bool local=p.SessionId==session;
                result.Observe(p.Id,local,local?p.MainModule.FileName:null);
            }catch(InvalidOperationException){result.Unreadable++;}
             catch(System.ComponentModel.Win32Exception){result.Unreadable++;}
             catch(NotSupportedException){result.Unreadable++;}
        }
        return result;
    }
    internal string Message(){
        if(Matches.Count>1)return "Multiple MT5 terminals match. Use Select MT5 terminal or leave one matching instance open, then start the host.";
        if(Unreadable>0)return "Cannot read an MT5 process. Run MT5 and Aurum under the same Windows login and permission level.";
        if(OtherPath>0)return "A different MT5 installation is open. Use Select MT5 terminal to confirm the running terminal64.exe.";
        if(OtherSession>0)return "MT5 is open in another Windows session. Open it in this session and sign in to start the dashboards.";
        return "Dashboards are offline. Open MT5 on this PC and sign in. Aurum will start the host when it detects your terminal.";
    }
}
