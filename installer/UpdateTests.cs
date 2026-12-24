using System;
using System.IO;
using System.Security.Cryptography;
using System.Web.Script.Serialization;
static class UpdateTests {
    static void Assert(bool ok){if(!ok)throw new Exception("Updater test failed.");}
    static int Main(){
        string tag="desktop-12-123456789abc";
        string url="https://github.com/bidflowltd-1/RvssianMob-/releases/download/"+tag+"/Aurum-Desktop-x64.exe";
        byte[] bytes={77,90,1,2,3};
        string hash;using(var sha=SHA256.Create())hash=BitConverter.ToString(sha.ComputeHash(bytes)).Replace("-","").ToLowerInvariant();
        var serializer=new JavaScriptSerializer();
        Func<string,string,bool,string> candidate=(u,h,pre)=>serializer.Serialize(new[]{new{tag_name=tag,draft=false,prerelease=pre,assets=new[]{new{name="Aurum-Desktop-x64.exe",state="uploaded",size=bytes.Length,digest="sha256:"+h,browser_download_url=u}}}});
        var r=DesktopUpdates.Select(candidate(url,hash,false),11);
        Assert(r!=null && r.Sequence==12);
        Assert(DesktopUpdates.Select(candidate(url,hash,false),12)==null);
        Assert(DesktopUpdates.Select(candidate(url,hash,true),0)==null);
        Assert(DesktopUpdates.Select(candidate("https://example.com/a.exe",hash,false),0)==null);
        Assert(DesktopUpdates.Select(candidate(url,"bad",false),0)==null);
        string path=Path.GetTempFileName();
        try{
            File.WriteAllBytes(path,bytes);DesktopUpdates.Verify(r,path);
            File.WriteAllBytes(path,new byte[]{77,90,3,2,1});
            bool rejected=false;try{DesktopUpdates.Verify(r,path);}catch(IOException){rejected=true;}Assert(rejected);
        }finally{File.Delete(path);}
        Console.WriteLine("PASS: updater release selection, downgrade, origin, prerelease, digest and tamper checks.");return 0;
    }
}