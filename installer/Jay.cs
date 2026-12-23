using System;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Windows.Forms;

static class Jay
{
    [STAThread]
    static int Main(string[] args)
    {
        string home = AppDomain.CurrentDomain.BaseDirectory;
        string python = Path.Combine(home, @"venv\Scripts\pythonw.exe");
        string script = Path.Combine(home, @"app\main.py");
        if (!File.Exists(python) || !File.Exists(script))
        {
            MessageBox.Show("Файлы Jay повреждены. Запусти установку ещё раз.", "J\u039BY");
            return 1;
        }
        StringBuilder line = new StringBuilder("\"" + script + "\"");
        foreach (string a in args)
        {
            if (a == "--tray") line.Append(" --tray");
        }
        ProcessStartInfo info = new ProcessStartInfo(python, line.ToString());
        info.UseShellExecute = false;
        info.WorkingDirectory = Path.Combine(home, "app");
        try
        {
            Process.Start(info);
        }
        catch (Exception e)
        {
            MessageBox.Show("Не удалось запустить Jay: " + e.Message, "J\u039BY");
            return 1;
        }
        return 0;
    }
}
