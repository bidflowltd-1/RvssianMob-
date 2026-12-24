using System;
using System.Collections.Generic;
using System.IO;
using System.Net;
using System.Security.Cryptography;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;

static class DesktopUpdates {
    const string Repo="bidflowltd-1/RvssianMob-";
    const string Asset="Aurum-Desktop-x64.exe";
    internal sealed class Release {
        internal long Sequence, Size;
        internal string Tag, Digest, Url, File;
    }
    internal static long InstalledSequence(string folder) {
        long value;
        string f=Path.Combine(folder,"BUILD_SEQUENCE.txt");
        return File.Exists(f) && Int64.TryParse(File.ReadAllText(f).Trim(),out value)?value:0;
    }
    static string S(Dictionary<string,object> d,string key){
        object o;return d.TryGetValue(key,out o)?Convert.ToString(o):"";
    }
    internal static Release Select(string json,long installed){
        var serializer=new JavaScriptSerializer{MaxJsonLength=4194304};
        Release best=null;
        foreach(var item in (object[])serializer.DeserializeObject(json)){
            var r=item as Dictionary<string,object>;
            if(r==null || S(r,"draft")!="False" || S(r,"prerelease")!="False")continue;
            string tag=S(r,"tag_name");
            var match=Regex.Match(tag,@"^desktop-(\d+)-[a-f0-9]{12}$");
            long seq;
            if(!match.Success || !Int64.TryParse(match.Groups[1].Value,out seq) || seq<=installed || (best!=null && seq<=best.Sequence))continue;
            object assets;
            if(!r.TryGetValue("assets",out assets) || !(assets is object[]))continue;
            foreach(var entry in (object[])assets){
                var a=entry as Dictionary<string,object>;
                if(a==null || S(a,"name")!=Asset || S(a,"state")!="uploaded")continue;
                string url=S(a,"browser_download_url"), digest=S(a,"digest");
                long size;
                if(url!="https://github.com/"+Repo+"/releases/download/"+tag+"/"+Asset ||
                   !Regex.IsMatch(digest,@"^sha256:[a-fA-F0-9]{64}$") ||
                   !Int64.TryParse(S(a,"size"),out size) || size<2 || size>200*1024*1024)continue;
                best=new Release{Sequence=seq,Tag=tag,Size=size,Digest=digest.Substring(7).ToLowerInvariant(),Url=url};
            }
        }
        return best;
    }
    sealed class Client:WebClient {
        protected override WebRequest GetWebRequest(Uri address){
            var request=base.GetWebRequest(address);request.Timeout=30000;
            var http=request as HttpWebRequest;
            if(http!=null)http.ReadWriteTimeout=30000;
            return request;
        }
    }
    static Client Network(){
        ServicePointManager.SecurityProtocol=SecurityProtocolType.Tls12;
        var c=new Client();c.Headers["User-Agent"]="Aurum-Desktop-Updater";return c;
    }
    internal static void Verify(Release r,string path){
        using(var stream=File.OpenRead(path)){
            if(stream.Length!=r.Size || stream.ReadByte()!=77 || stream.ReadByte()!=90)throw new IOException("Invalid installer size or format.");
            stream.Position=0;
            using(var sha=SHA256.Create()){
                string hash=BitConverter.ToString(sha.ComputeHash(stream)).Replace("-","").ToLowerInvariant();
                if(hash!=r.Digest)throw new IOException("Installer checksum mismatch.");
            }
        }
    }
    internal static Release Check(long installed,string home){
        Release r;
        using(var c=Network()){
            c.Headers["Accept"]="application/vnd.github+json";
            r=Select(c.DownloadString("https://api.github.com/repos/"+Repo+"/releases?per_page=20"),installed);
        }
        if(r==null)return null;
        string folder=Path.Combine(home,"DesktopUpdates");Directory.CreateDirectory(folder);
        r.File=Path.Combine(folder,r.Tag+".exe");
        string part=r.File+"."+Guid.NewGuid().ToString("N")+".part";
        try{
            if(File.Exists(r.File)){try{Verify(r,r.File);return r;}catch(IOException){File.Delete(r.File);}}
            using(var c=Network())c.DownloadFile(r.Url,part);
            Verify(r,part);File.Move(part,r.File);return r;
        }finally{if(File.Exists(part))File.Delete(part);}
    }
}
