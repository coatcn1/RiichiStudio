using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

internal static class DevLauncher
{
    [STAThread]
    private static int Main(string[] args)
    {
        bool check = args.Length == 1 && args[0] == "--self-check";
        if (args.Length != 0 && !check) return 2;
        string root = AppDomain.CurrentDomain.BaseDirectory;
        string python = Path.Combine(root, @".venv\Scripts\pythonw.exe");
        string script = Path.Combine(root, "studio.py");
        try
        {
            if (!File.Exists(python) || !File.Exists(script))
                throw new FileNotFoundException("请从项目根目录启动，并检查 .venv 和 studio.py 是否完整。");
            // 固定工作目录，避免从快捷方式启动时误读其他目录的文件。
            var start = new ProcessStartInfo
            {
                FileName = python,
                Arguments = "-B \"" + script + "\"" + (check ? " --self-check" : ""),
                WorkingDirectory = root,
                UseShellExecute = false,
                CreateNoWindow = true
            };
            using (var app = Process.Start(start))
            {
                app.WaitForExit();
                if (app.ExitCode != 0 && !check)
                    throw new Exception("程序异常退出，退出码 " + app.ExitCode + "。请在项目目录运行 .venv\\Scripts\\python.exe studio.py 查看详细信息。");
                return app.ExitCode;
            }
        }
        catch (Exception error)
        {
            if (!check)
                MessageBox.Show(error.Message, "雀研室 · 开发版", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }
}
