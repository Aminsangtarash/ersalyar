using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Reflection;
using System.Text;
using System.Threading;
using System.Windows.Forms;

[assembly: AssemblyTitle("EitaaSender Desktop Setup")]
[assembly: AssemblyProduct("EitaaSender Desktop")]
[assembly: AssemblyDescription("EitaaSender graphical installer")]
[assembly: AssemblyVersion("1.0.0.0")]

internal static class Program
{
    [STAThread]
    static void Main()
    {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        bool first;
        using (var guard = new Mutex(true, @"Local\EitaaSenderDesktopSetup", out first))
        {
            if (!first)
            {
                MessageBox.Show("نصب‌کننده از قبل باز است.", "نصب ارسال‌یار", MessageBoxButtons.OK, MessageBoxIcon.Information);
                return;
            }
            Application.Run(new InstallWindow());
        }
    }
}

internal sealed class InstallWindow : Form
{
    private readonly string baseDir = AppDomain.CurrentDomain.BaseDirectory;
    private readonly string appDir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "EitaaSenderDesktop");
    private readonly string progressFile = Path.Combine(Path.GetTempPath(), "EitaaSetup_" + Guid.NewGuid().ToString("N") + ".txt");
    private readonly System.Windows.Forms.Timer poll = new System.Windows.Forms.Timer();
    private Process worker;
    private int stage=0;
    private bool finished=false, started=false, success=false;
    private readonly Label subtitle = new Label();
    private readonly Label phase = new Label();
    private readonly Label count = new Label();
    private readonly Label notice = new Label();
    private readonly ProgressBar progress = new ProgressBar();
    private readonly Button primary = new Button();
    private readonly Button logs = new Button();
    private readonly Label[] stageRows = new Label[6];
    private readonly string[] stages = {
        "بررسی و نصب Python",
        "بررسی و نصب Google Chrome",
        "آماده‌سازی محیط نصب",
        "دریافت و نصب وابستگی‌ها",
        "ساخت فایل اجرایی برنامه",
        "تکمیل نصب و ساخت میان‌بر"
    };
    private readonly Color navy = Color.FromArgb(23,48,75);
    private readonly Color orange = Color.FromArgb(214,99,18);
    private readonly Color muted = Color.FromArgb(100,115,132);
    private readonly Color green = Color.FromArgb(27,145,110);

    public InstallWindow()
    {
        Text="نصب ارسال‌یار ایتا";
        Font=new Font("Tahoma",10F);
        AutoScaleMode=System.Windows.Forms.AutoScaleMode.Font;
        StartPosition=System.Windows.Forms.FormStartPosition.CenterScreen;
        FormBorderStyle=System.Windows.Forms.FormBorderStyle.FixedDialog;
        MaximizeBox=false;
        MinimizeBox=true;
        ClientSize=new Size(572,498);
        BackColor=Color.FromArgb(244,247,250);
        RightToLeft=System.Windows.Forms.RightToLeft.Yes;
        try { Icon=new Icon(Path.Combine(baseDir,"app.ico")); } catch {}
        Build();
        poll.Interval=300;
        poll.Tick += delegate { Tick(); };
        Shown += delegate { BeginInvoke(new Action(StartSetup)); };
        FormClosing += delegate(object sender,FormClosingEventArgs e) {
            if (started && !finished)
            {
                e.Cancel=true;
                MessageBox.Show("نصب در حال اجراست. هنگام نصب وابستگی‌ها پنجره را نبندید؛ گزارش نصب در دسترس است.",Text,MessageBoxButtons.OK,MessageBoxIcon.Information);
            }
        };
        FormClosed += delegate {
            poll.Stop();
            if (worker!=null) worker.Dispose();
            try { if(File.Exists(progressFile)) File.Delete(progressFile); } catch {}
        };
    }

    private Label MakeLabel(string value, int x,int y,int width,int height,Color color, float size, bool bold)
    {
        var label=new Label();
        label.Text=value;label.Location=new Point(x,y);label.Size=new Size(width,height);
        label.ForeColor=color;label.Font=new Font("Tahoma",size,bold?FontStyle.Bold:FontStyle.Regular);
        label.TextAlign=ContentAlignment.MiddleRight;
        label.RightToLeft=System.Windows.Forms.RightToLeft.Yes;
        return label;
    }

    private void Build()
    {
        var header=new Panel();
        header.BackColor=navy;header.SetBounds(0,0,572,96);
        var title=MakeLabel("ارسال‌یار ایتا",24,12,510,42,Color.White,18,true);header.Controls.Add(title);
        subtitle.Text="نصب نسخه دسکتاپ";subtitle.SetBounds(24,56,510,26);
        subtitle.ForeColor=Color.FromArgb(192,207,224);subtitle.TextAlign=ContentAlignment.MiddleRight;
        header.Controls.Add(subtitle);
        Controls.Add(header);

        phase.SetBounds(24,111,524,32);phase.Text="آماده‌سازی نصب…";phase.ForeColor=navy;
        phase.Font=new Font("Tahoma",13F,FontStyle.Bold);phase.TextAlign=ContentAlignment.MiddleRight;
        Controls.Add(phase);
        count.SetBounds(24,146,524,23);count.ForeColor=muted;count.TextAlign=ContentAlignment.MiddleRight;
        count.Text="در انتظار آغاز";Controls.Add(count);
        progress.SetBounds(24,178,524,19);progress.Minimum=0;progress.Maximum=6;
        progress.Style=ProgressBarStyle.Continuous;progress.RightToLeft=System.Windows.Forms.RightToLeft.No;Controls.Add(progress);

        var list=new Panel();list.BackColor=Color.White;list.SetBounds(24,211,524,174);
        for(int i=0;i<stages.Length;i++)
        {
            stageRows[i]=MakeLabel("○  "+stages[i],13,4+i*27,495,25,muted,10,false);
            list.Controls.Add(stageRows[i]);
        }
        Controls.Add(list);
        notice.SetBounds(24,392,524,43);notice.ForeColor=muted;notice.TextAlign=ContentAlignment.MiddleRight;
        notice.Text="نصب معمولاً چند دقیقه طول می‌کشد. زمان دریافت فایل‌ها به اینترنت بستگی دارد.";
        Controls.Add(notice);

        primary.SetBounds(24,446,150,34);primary.Text="در حال نصب…";primary.Enabled=false;
        primary.BackColor=orange;primary.ForeColor=Color.White;primary.FlatStyle=FlatStyle.Flat;
        primary.FlatAppearance.BorderSize=0;primary.Click+=delegate { FinishAction(); };Controls.Add(primary);
        logs.SetBounds(184,446,142,34);logs.Text="مشاهده گزارش";logs.Click+=delegate { OpenLog(); };Controls.Add(logs);
    }

    private static string Quote(string value) { return "\"" + value.Replace("\"", "") + "\""; }
    private string LogPath { get { return Path.Combine(appDir, "setup.log"); } }
    private string DesktopExe { get { return Path.Combine(appDir,"bin","EitaaSenderDesktop.exe"); } }

    private void StartSetup()
    {
        if(started)return;
        started=true;
        try
        {
            string cmd=Path.Combine(baseDir,"Setup.cmd");
            if(!File.Exists(cmd)) throw new FileNotFoundException("فایل Setup.cmd در پوشه نصب پیدا نشد.");
            if(!File.Exists(Path.Combine(baseDir,"desktop.py")) || !File.Exists(Path.Combine(baseDir,"core.py")))
                throw new IOException("ابتدا تمامی فایل‌های ZIP را در یک پوشه استخراج کنید.");
            foreach(var p in Process.GetProcessesByName("EitaaSenderDesktop"))
            {
                p.Dispose();
                throw new IOException("برنامه ارسال‌یار هنوز باز است. ابتدا آن را ببندید و سپس نصب‌کننده را دوباره اجرا کنید.");
            }
            File.WriteAllText(progressFile,"",Encoding.ASCII);
            var psi=new ProcessStartInfo();
            psi.FileName=Path.Combine(Environment.SystemDirectory,"cmd.exe");
            psi.Arguments="/d /s /c \"\"" + cmd + "\" --gui\"";
            psi.WorkingDirectory=baseDir;
            psi.UseShellExecute=false;
            psi.CreateNoWindow=true;
            psi.WindowStyle=ProcessWindowStyle.Hidden;
            psi.EnvironmentVariables["EITAA_SETUP_PROGRESS"]=progressFile;
            worker=Process.Start(psi);
            if(worker==null)throw new IOException("نصب‌کننده اجرا نشد.");
            poll.Start();
        }
        catch(Exception ex) { Complete(false,ex.Message); }
    }

    private void ReadStage()
    {
        try
        {
            using(var file=new FileStream(progressFile,FileMode.Open,FileAccess.Read,FileShare.ReadWrite))
            using(var reader=new StreamReader(file,Encoding.ASCII))
            {
                string line;
                while((line=reader.ReadLine())!=null)
                {
                    int n;
                    if(Int32.TryParse(line.Trim(),out n) && n>=1 && n<=7 && n>stage)stage=n;
                }
            }
        }
        catch(IOException) { }
        catch(UnauthorizedAccessException) { }
    }

    private void Tick()
    {
        if(finished || worker==null)return;
        ReadStage();
        if(stage>=1)
        {
            progress.Value=Math.Min(6,stage-1);
            phase.Text=stage<=6?stages[stage-1]:"در حال بررسی نتیجه نصب…";
            count.Text=stage<=6?("مرحله "+Fa(stage)+" از ۶  •  "+Fa(stage-1)+" مرحله تکمیل شده"):"۶ مرحله تکمیل شده";
            for(int i=0;i<stages.Length;i++)
            {
                bool done=(i+1)<stage;
                bool active=(i+1)==stage;
                stageRows[i].Text=(done?"✓  ":active?"●  ":"○  ")+stages[i];
                stageRows[i].ForeColor=done?green:active?orange:muted;
            }
        }
        try
        {
            if(!worker.HasExited)return;
            ReadStage();
            int exit=worker.ExitCode;
            if(exit==0 && stage==7 && File.Exists(DesktopExe)) Complete(true,"");
            else Complete(false,"نصب کامل نشد. کد خروج: "+exit.ToString()+". گزارش نصب را بررسی کنید.");
        }
        catch(Exception ex) { Complete(false,ex.Message); }
    }

    private static string Fa(int x)
    {
        string s=x.ToString();
        for(int i=0;i<10;i++)s=s.Replace((char)('0'+i),(char)('۰'+i));
        return s;
    }

    private void Complete(bool ok,string detail)
    {
        if(finished)return;
        finished=true;success=ok;poll.Stop();
        primary.Enabled=true;
        if(ok)
        {
            progress.Value=6;phase.Text="نصب با موفقیت انجام شد";phase.ForeColor=green;
            count.Text="۶ مرحله از ۶ مرحله تکمیل شد";
            for(int i=0;i<stages.Length;i++){stageRows[i].Text="✓  "+stages[i];stageRows[i].ForeColor=green;}
            notice.Text="برنامه آماده اجراست. حساب‌های قبلی و گزارش‌ها حفظ می‌شوند.";
            primary.Text="اجرای برنامه";
        }
        else
        {
            phase.Text="نصب متوقف شد";phase.ForeColor=Color.FromArgb(180,35,24);
            notice.Text=detail;
            notice.ForeColor=Color.FromArgb(180,35,24);
            primary.Text="بستن";
        }
    }

    private void OpenLog()
    {
        try
        {
            if(!File.Exists(LogPath))
            {
                MessageBox.Show("گزارش نصب هنوز ایجاد نشده است.",Text,MessageBoxButtons.OK,MessageBoxIcon.Information);return;
            }
            Process.Start(new ProcessStartInfo {FileName="notepad.exe",Arguments=Quote(LogPath),UseShellExecute=true});
        }
        catch(Exception ex) { MessageBox.Show(ex.Message,Text,MessageBoxButtons.OK,MessageBoxIcon.Error); }
    }

    private void FinishAction()
    {
        if(!finished)return;
        if(success)
        {
            try { Process.Start(new ProcessStartInfo {FileName=DesktopExe,WorkingDirectory=Path.GetDirectoryName(DesktopExe),UseShellExecute=true}); }
            catch(Exception ex) { MessageBox.Show(ex.Message,Text,MessageBoxButtons.OK,MessageBoxIcon.Error);return; }
        }
        Close();
    }
}
