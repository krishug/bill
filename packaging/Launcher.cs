using System;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Windows.Forms;
using System.Diagnostics;
using System.Drawing;
using System.Threading;
[assembly:AssemblyTitle("Bill 发票工作台")]
[assembly:AssemblyVersion("2.0.0.0")]
class Bill {
    static Assembly app=Assembly.GetExecutingAssembly();
    static string root=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"BillDesk");
    static void Install(string name,string path,ProgressBar bar) {
        if(File.Exists(Path.Combine(path,".ready"))) return;
        Directory.CreateDirectory(root);
        string staging=Path.Combine(root,"unpack-"+Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(staging);
        try {
            using(var zip=new ZipArchive(app.GetManifestResourceStream(name),ZipArchiveMode.Read)){
                int i=0;
                foreach(var item in zip.Entries){
                    string dest=Path.GetFullPath(Path.Combine(staging,item.FullName));
                    if(!dest.StartsWith(staging+Path.DirectorySeparatorChar,StringComparison.OrdinalIgnoreCase))
                        throw new IOException("运行包路径无效");
                    Directory.CreateDirectory(Path.GetDirectoryName(dest));
                    item.ExtractToFile(dest);
                    if(++i%40==0 && bar!=null){
                        bar.Value=i*100/zip.Entries.Count;
                        Application.DoEvents();
                    }
                }
            }
            File.WriteAllText(Path.Combine(staging,".ready"),"Bill");
            Directory.Move(staging,path);
        } finally { if(Directory.Exists(staging)) Directory.Delete(staging,true); }
    }
    [STAThread]
    static int Main(string[] args){
        bool prepare=args.Length==1 && args[0]=="--prepare";
        string engine=Path.Combine(root,"engine-RUNTIME_ID");
        string code=Path.Combine(root,"app-"+app.ManifestModule.ModuleVersionId.ToString("N"));
        try{
            Application.EnableVisualStyles();
            using(var gate=new Mutex(false,"Local\\BillDesk2Setup")){
                try {gate.WaitOne();} catch(AbandonedMutexException) {}
                Form f=null;
                try {
                    if(!prepare && !File.Exists(Path.Combine(engine,".ready"))){
                        f=new Form { Text="Bill  ·  发票工作台", ClientSize=new Size(432,119),StartPosition=FormStartPosition.CenterScreen,
                            FormBorderStyle=FormBorderStyle.FixedDialog,ControlBox=false,BackColor=Color.White };
                        f.Controls.Add(new Label{ Text="首次启动，正在准备本地识别模型和运行库…",Left=24,Top=22,AutoSize=true,Font=new Font("Microsoft YaHei UI",11) });
                        f.Controls.Add(new ProgressBar {Left=26,Top=71,Width=380,Height=12});
                        f.Show();Application.DoEvents();
                    }
                    Install("engine",engine,f==null ? null:(ProgressBar)f.Controls[1]);
                    if(!prepare) Install("application",code,null);
                } finally {if(f!=null) f.Dispose(); gate.ReleaseMutex();}
            }
            if(prepare) return 0;
            var info=new ProcessStartInfo(Path.Combine(engine,"python.exe"),"-I -B -X utf8 \""+Path.Combine(code,"run_bill.py")+"\"");
            info.UseShellExecute=false;
            info.CreateNoWindow=true;
            info.WorkingDirectory=code;
            info.EnvironmentVariables["PADDLE_OCR_BASE_DIR"]=Path.Combine(engine,"models");
            info.EnvironmentVariables["BILL_DIR"]=Path.GetDirectoryName(app.Location);
            info.EnvironmentVariables["BILL_DATA"]=root;
            using(var child=Process.Start(info)){
                if(child.WaitForExit(3000) && child.ExitCode!=0) throw new Exception("工作台无法启动，请重新运行或检查本地运行库。");
            }
            return 0;
        }catch(Exception ex){
            if(prepare){Console.Error.WriteLine(ex);return 2;}
            MessageBox.Show(ex.Message,"Bill 启动失败",MessageBoxButtons.OK,MessageBoxIcon.Error);
            return 1;
        }
    }
}
