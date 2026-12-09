using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

internal static class Launcher
{
    [STAThread]
    private static void Main()
    {
        string directory = AppDomain.CurrentDomain.BaseDirectory;
        string python = Path.Combine(directory, "runtime", "python.exe");
        string script = Path.Combine(directory, "siril_render.pyc");

        try
        {
            if (!File.Exists(python) || !File.Exists(script))
                throw new FileNotFoundException("Extract the entire ZIP and keep the launcher with its runtime and script files.");

            var start = new ProcessStartInfo(python, "-E -s -B \"" + script + "\" --gui")
            {
                WorkingDirectory = directory,
                UseShellExecute = false,
                CreateNoWindow = true
            };
            using (Process.Start(start)) { }
        }
        catch (Exception error)
        {
            MessageBox.Show(error.Message, "Siril Renderer could not start", MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
    }
}