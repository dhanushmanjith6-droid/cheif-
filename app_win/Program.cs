using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Text.Json;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Interop;
using System.Windows.Media;
using System.Windows.Shapes;
using System.Windows.Threading;
using SD = System.Drawing;
using WinForms = System.Windows.Forms;

namespace ChiefShell
{
    internal static class NativeMethods
    {
        public const int WM_HOTKEY = 0x0312;
        public const uint MOD_ALT = 0x0001;
        public const uint MOD_CONTROL = 0x0002;
        public const uint MOD_SHIFT = 0x0004;
        public const uint MOD_NOREPEAT = 0x4000;
        public const uint VK_SPACE = 0x20;
        public const int HOTKEY_SUMMON = 0xC1EF;
        public const int HOTKEY_PTT = 0xC1F0;
        public const uint WDA_EXCLUDEFROMCAPTURE = 0x00000011;
        public const int GWL_EXSTYLE = -20;
        public const int WS_EX_TRANSPARENT = 0x00000020;
        public const int WS_EX_LAYERED = 0x00080000;
        public const int WS_EX_TOOLWINDOW = 0x00000080;

        [DllImport("user32.dll", SetLastError = true)]
        public static extern bool RegisterHotKey(IntPtr hWnd, int id, uint fsModifiers, uint vk);

        [DllImport("user32.dll", SetLastError = true)]
        public static extern bool UnregisterHotKey(IntPtr hWnd, int id);

        [DllImport("user32.dll", SetLastError = true)]
        public static extern bool SetWindowDisplayAffinity(IntPtr hWnd, uint dwAffinity);

        [DllImport("user32.dll")]
        public static extern int GetWindowLong(IntPtr hWnd, int nIndex);

        [DllImport("user32.dll")]
        public static extern int SetWindowLong(IntPtr hWnd, int nIndex, int dwNewLong);
    }

    internal static class BrainBridge
    {
        public static string FindRepoRoot()
        {
            string dir = AppContext.BaseDirectory;
            for (int i = 0; i < 6; i++)
            {
                if (File.Exists(System.IO.Path.Combine(dir, "chief.py")))
                {
                    return dir;
                }
                DirectoryInfo? parent = Directory.GetParent(dir);
                if (parent == null) break;
                dir = parent.FullName;
            }
            return Directory.GetCurrentDirectory();
        }

        public static string FindPythonExe(string root)
        {
            string venvPy = System.IO.Path.Combine(root, ".venv", "Scripts", "python.exe");
            if (File.Exists(venvPy)) return venvPy;
            return "python.exe";
        }

        public static Process StartHiddenCli(string root, string arguments)
        {
            string py = FindPythonExe(root);
            ProcessStartInfo psi = new ProcessStartInfo
            {
                FileName = py,
                Arguments = "-m chief_app " + arguments,
                WorkingDirectory = root,
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
            };
            psi.Environment["PYTHONPATH"] = System.IO.Path.Combine(root, "src") + ";" + root;
            psi.Environment["PYTHONIOENCODING"] = "utf-8";
            Process proc = new Process { StartInfo = psi };
            proc.Start();
            return proc;
        }
    }

    /// <summary>
    /// Click-through per-pixel transparent WPF overlay drawing planned target rings/captions.
    /// Excluded from screen capture via WDA_EXCLUDEFROMCAPTURE.
    /// </summary>
    internal sealed class PlannedOverlayWindow : Window
    {
        private readonly Canvas _canvas;
        private readonly DispatcherTimer _clearTimer;

        public PlannedOverlayWindow()
        {
            Title = "Chief Planned Action Overlay";
            WindowStyle = WindowStyle.None;
            AllowsTransparency = true;
            Background = Brushes.Transparent;
            Topmost = true;
            ShowInTaskbar = false;
            ResizeMode = ResizeMode.NoResize;
            Left = SystemParameters.VirtualScreenLeft;
            Top = SystemParameters.VirtualScreenTop;
            Width = SystemParameters.VirtualScreenWidth;
            Height = SystemParameters.VirtualScreenHeight;

            _canvas = new Canvas { IsHitTestVisible = false };
            Content = _canvas;

            _clearTimer = new DispatcherTimer { Interval = TimeSpan.FromSeconds(3.2) };
            _clearTimer.Tick += (_, _) => ClearAnnotations();

            SourceInitialized += (_, _) =>
            {
                IntPtr hwnd = new WindowInteropHelper(this).Handle;
                int ex = NativeMethods.GetWindowLong(hwnd, NativeMethods.GWL_EXSTYLE);
                NativeMethods.SetWindowLong(
                    hwnd,
                    NativeMethods.GWL_EXSTYLE,
                    ex | NativeMethods.WS_EX_TRANSPARENT | NativeMethods.WS_EX_LAYERED | NativeMethods.WS_EX_TOOLWINDOW
                );
                NativeMethods.SetWindowDisplayAffinity(hwnd, NativeMethods.WDA_EXCLUDEFROMCAPTURE);
            };
        }

        public void ShowActionTarget(double normX, double normY, string label)
        {
            _canvas.Children.Clear();
            double px = Math.Clamp(normX / 1000.0, 0.02, 0.98) * SystemParameters.PrimaryScreenWidth;
            double py = Math.Clamp(normY / 1000.0, 0.02, 0.98) * SystemParameters.PrimaryScreenHeight;

            Ellipse ring = new Ellipse
            {
                Width = 56,
                Height = 56,
                Stroke = new SolidColorBrush(Color.FromRgb(245, 158, 11)),
                StrokeThickness = 3.5,
                Fill = new SolidColorBrush(Color.FromArgb(40, 245, 158, 11)),
            };
            Canvas.SetLeft(ring, px - 28);
            Canvas.SetTop(ring, py - 28);
            _canvas.Children.Add(ring);

            Border badge = new Border
            {
                Background = new SolidColorBrush(Color.FromArgb(230, 15, 23, 42)),
                BorderBrush = new SolidColorBrush(Color.FromRgb(245, 158, 11)),
                BorderThickness = new Thickness(1.5),
                CornerRadius = new CornerRadius(6),
                Padding = new Thickness(8, 4, 8, 4),
                Child = new TextBlock
                {
                    Text = label,
                    Foreground = Brushes.White,
                    FontWeight = FontWeights.SemiBold,
                    FontSize = 12,
                },
            };
            Canvas.SetLeft(badge, Math.Min(px + 34, SystemParameters.PrimaryScreenWidth - 240));
            Canvas.SetTop(badge, Math.Max(12, py - 16));
            _canvas.Children.Add(badge);

            if (!IsVisible) Show();
            _clearTimer.Stop();
            _clearTimer.Start();
        }

        public void ClearAnnotations()
        {
            _clearTimer.Stop();
            _canvas.Children.Clear();
            if (IsVisible) Hide();
        }
    }

    internal sealed class PermissionsWizardWindow : Window
    {
        private readonly TextBox _reportBox;
        private readonly string _repoRoot;
        private readonly string _providerSpec;

        public PermissionsWizardWindow(string repoRoot, string providerSpec)
        {
            _repoRoot = repoRoot;
            _providerSpec = providerSpec;
            Title = "Chief — Permissions & Readiness Wizard";
            Width = 600;
            Height = 440;
            WindowStartupLocation = WindowStartupLocation.CenterScreen;
            Background = new SolidColorBrush(Color.FromRgb(15, 23, 42));

            Grid root = new Grid { Margin = new Thickness(14) };
            root.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            root.RowDefinitions.Add(new RowDefinition { Height = new GridLength(1, GridUnitType.Star) });
            root.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });

            TextBlock header = new TextBlock
            {
                Text = "Chief Readiness, Permissions & Key Vault Check",
                Foreground = Brushes.White,
                FontSize = 16,
                FontWeight = FontWeights.Bold,
                Margin = new Thickness(0, 0, 0, 10),
            };
            Grid.SetRow(header, 0);
            root.Children.Add(header);

            _reportBox = new TextBox
            {
                IsReadOnly = true,
                Background = new SolidColorBrush(Color.FromRgb(30, 41, 59)),
                Foreground = new SolidColorBrush(Color.FromRgb(226, 232, 240)),
                BorderThickness = new Thickness(0),
                FontFamily = new FontFamily("Consolas"),
                FontSize = 12,
                Padding = new Thickness(10),
                TextWrapping = TextWrapping.Wrap,
                VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
                Text = "Running `chief doctor`...",
            };
            Grid.SetRow(_reportBox, 1);
            root.Children.Add(_reportBox);

            StackPanel footer = new StackPanel
            {
                Orientation = Orientation.Horizontal,
                HorizontalAlignment = HorizontalAlignment.Right,
                Margin = new Thickness(0, 10, 0, 0),
            };
            Button refreshBtn = new Button { Content = "Re-check", Padding = new Thickness(12, 6, 12, 6), Margin = new Thickness(0, 0, 8, 0) };
            refreshBtn.Click += async (_, _) => await RunDoctorAsync(false);
            Button pingBtn = new Button { Content = "Ping Provider", Padding = new Thickness(12, 6, 12, 6), Margin = new Thickness(0, 0, 8, 0) };
            pingBtn.Click += async (_, _) => await RunDoctorAsync(true);
            Button closeBtn = new Button { Content = "Done", Padding = new Thickness(14, 6, 14, 6) };
            closeBtn.Click += (_, _) => Close();
            footer.Children.Add(refreshBtn);
            footer.Children.Add(pingBtn);
            footer.Children.Add(closeBtn);
            Grid.SetRow(footer, 2);
            root.Children.Add(footer);

            Content = root;
            Loaded += async (_, _) => await RunDoctorAsync(false);
        }

        private async Task RunDoctorAsync(bool ping)
        {
            _reportBox.Text = ping ? "Pinging active provider..." : "Checking permissions, microphone, capture & key vault...";
            string args = $"doctor --provider \"{_providerSpec}\"" + (ping ? " --ping" : "");
            string output = await Task.Run(() =>
            {
                using Process p = BrainBridge.StartHiddenCli(_repoRoot, args);
                string stdout = p.StandardOutput.ReadToEnd();
                string stderr = p.StandardError.ReadToEnd();
                p.WaitForExit(20000);
                return (stdout + "\n" + stderr).Trim();
            });
            _reportBox.Text = string.IsNullOrWhiteSpace(output) ? "Doctor finished with no output." : output;
        }
    }

    internal sealed class CompanionHudWindow : Window
    {
        private readonly string _repoRoot;
        private readonly PlannedOverlayWindow _overlay;
        private readonly WinForms.NotifyIcon _tray;
        private readonly ComboBox _modeBox;
        private readonly ComboBox _providerBox;
        private readonly ComboBox _deciderBox;
        private readonly ComboBox _langBox;
        private readonly CheckBox _localVoiceCheck;
        private readonly TextBox _inputBox;
        private readonly TextBox _logBox;
        private readonly TextBlock _statusBadge;
        private Process? _activeProc;
        private DateTime _lastEsc = DateTime.MinValue;

        private static readonly string[] Providers = new[]
        {
            "gemini:gemini-4-hydrogen",
            "gemini:gemini-3.8-flash",
            "gemini:gemini-3.6-flash",
            "gemini:gemini-2.5-flash",
            "openai:gpt-4.1-mini",
            "openai:gpt-4o-mini",
            "openai:gpt-4.1",
            "openai:gpt-4o",
            "anthropic:claude-sonnet-4-5",
            "anthropic:claude-haiku-4-5",
            "openrouter:google/gemini-2.5-flash",
            "openrouter:anthropic/claude-sonnet-4.5",
            "deepseek:deepseek-chat",
            "ollama:qwen2.5vl",
            "lmstudio:local-model",
            "vllm:local-model",
            "openai-compatible:default",
            "chatgpt:codex",
            "fake:demo",
        };

        private static readonly string[] Deciders = new[]
        {
            "local",
            "openai-decisions",
            "gemini-decisions",
            "structured:openai:gpt-4.1-mini",
            "structured:gemini:gemini-3.6-flash",
            "typesafe",
            "nemotron",
            "fake",
        };

        public CompanionHudWindow(string repoRoot, bool startMinimized)
        {
            _repoRoot = repoRoot;
            _overlay = new PlannedOverlayWindow();

            Title = "Chief Companion HUD";
            Width = 480;
            Height = 410;
            Left = 18;
            Top = 18;
            WindowStyle = WindowStyle.None;
            AllowsTransparency = true;
            Background = Brushes.Transparent;
            Topmost = true;
            ResizeMode = ResizeMode.NoResize;

            Border card = new Border
            {
                Background = new SolidColorBrush(Color.FromArgb(244, 15, 23, 42)),
                BorderBrush = new SolidColorBrush(Color.FromRgb(51, 65, 85)),
                BorderThickness = new Thickness(1.5),
                CornerRadius = new CornerRadius(14),
                Padding = new Thickness(12),
            };

            Grid grid = new Grid();
            grid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            grid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            grid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            grid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            grid.RowDefinitions.Add(new RowDefinition { Height = new GridLength(1, GridUnitType.Star) });

            // Row 0: Draggable title bar
            DockPanel header = new DockPanel { LastChildFill = false, Margin = new Thickness(0, 0, 0, 8) };
            header.MouseLeftButtonDown += (_, e) => { if (e.ButtonState == MouseButtonState.Pressed) DragMove(); };

            TextBlock brand = new TextBlock
            {
                Text = "● CHIEF · NATIVE HUD",
                Foreground = new SolidColorBrush(Color.FromRgb(251, 191, 36)),
                FontWeight = FontWeights.Bold,
                FontSize = 13,
                VerticalAlignment = VerticalAlignment.Center,
            };
            DockPanel.SetDock(brand, Dock.Left);
            header.Children.Add(brand);

            _statusBadge = new TextBlock
            {
                Text = "Ready (Ctrl+Shift+Space)",
                Foreground = new SolidColorBrush(Color.FromRgb(148, 163, 184)),
                FontSize = 11,
                Margin = new Thickness(10, 0, 0, 0),
                VerticalAlignment = VerticalAlignment.Center,
            };
            DockPanel.SetDock(_statusBadge, Dock.Left);
            header.Children.Add(_statusBadge);

            Button hideBtn = MakeFlatButton("—", Color.FromRgb(30, 41, 59));
            hideBtn.ToolTip = "Minimize to System Tray";
            hideBtn.Click += (_, _) => Hide();
            DockPanel.SetDock(hideBtn, Dock.Right);
            header.Children.Add(hideBtn);

            Button stopBtn = MakeFlatButton("Stop (2×Esc)", Color.FromRgb(127, 29, 29));
            stopBtn.Margin = new Thickness(0, 0, 6, 0);
            stopBtn.Click += (_, _) => EmergencyStop();
            DockPanel.SetDock(stopBtn, Dock.Right);
            header.Children.Add(stopBtn);

            Grid.SetRow(header, 0);
            grid.Children.Add(header);

            // Row 1: Command input + Run + PTT
            DockPanel inputRow = new DockPanel { Margin = new Thickness(0, 0, 0, 8) };
            Button runBtn = MakeFlatButton("Run →", Color.FromRgb(37, 99, 235));
            runBtn.Click += async (_, _) => await RunCurrentTextAsync();
            DockPanel.SetDock(runBtn, Dock.Right);
            inputRow.Children.Add(runBtn);

            Button pttBtn = MakeFlatButton("🎤 PTT", Color.FromRgb(15, 118, 110));
            pttBtn.Margin = new Thickness(6, 0, 6, 0);
            pttBtn.ToolTip = "Push-to-Talk (Ctrl+Alt+Space)";
            pttBtn.Click += async (_, _) => await TriggerPushToTalkAsync();
            DockPanel.SetDock(pttBtn, Dock.Right);
            inputRow.Children.Add(pttBtn);

            _inputBox = new TextBox
            {
                Background = new SolidColorBrush(Color.FromRgb(30, 41, 59)),
                Foreground = Brushes.White,
                CaretBrush = Brushes.White,
                BorderBrush = new SolidColorBrush(Color.FromRgb(71, 85, 105)),
                Padding = new Thickness(8, 6, 8, 6),
                FontSize = 13,
            };
            _inputBox.KeyDown += async (_, e) =>
            {
                if (e.Key == Key.Return) await RunCurrentTextAsync();
            };
            inputRow.Children.Add(_inputBox);
            Grid.SetRow(inputRow, 1);
            grid.Children.Add(inputRow);

            // Row 2: Mode + Provider + Decider pickers
            WrapPanel selectors = new WrapPanel { Margin = new Thickness(0, 0, 0, 6) };
            _modeBox = new ComboBox { Width = 96, Margin = new Thickness(0, 0, 6, 4) };
            foreach (string m in new[] { "dry-run", "guide", "background", "drive" }) _modeBox.Items.Add(m);
            _modeBox.SelectedIndex = 0;

            _providerBox = new ComboBox { Width = 205, Margin = new Thickness(0, 0, 6, 4) };
            foreach (string p in Providers) _providerBox.Items.Add(p);
            _providerBox.SelectedIndex = 0;

            _deciderBox = new ComboBox { Width = 136, Margin = new Thickness(0, 0, 0, 4) };
            foreach (string d in Deciders) _deciderBox.Items.Add(d);
            _deciderBox.SelectedIndex = 0;

            selectors.Children.Add(_modeBox);
            selectors.Children.Add(_providerBox);
            selectors.Children.Add(_deciderBox);
            Grid.SetRow(selectors, 2);
            grid.Children.Add(selectors);

            // Row 3: Voice language + Local-only lock + Wizard + Dev Canvas
            WrapPanel toolsRow = new WrapPanel { Margin = new Thickness(0, 0, 0, 8) };
            _langBox = new ComboBox { Width = 64, Margin = new Thickness(0, 0, 8, 0) };
            foreach (string l in new[] { "en", "es", "hi", "te", "fr", "de", "auto" }) _langBox.Items.Add(l);
            _langBox.SelectedIndex = 0;

            _localVoiceCheck = new CheckBox
            {
                Content = "Local Voice Only",
                Foreground = new SolidColorBrush(Color.FromRgb(226, 232, 240)),
                VerticalAlignment = VerticalAlignment.Center,
                Margin = new Thickness(0, 0, 10, 0),
            };

            Button wizardBtn = MakeFlatButton("Readiness", Color.FromRgb(51, 65, 85));
            wizardBtn.Margin = new Thickness(0, 0, 6, 0);
            wizardBtn.Click += (_, _) => OpenWizard();

            Button canvasBtn = MakeFlatButton("Dev Canvas", Color.FromRgb(51, 65, 85));
            canvasBtn.Margin = new Thickness(0, 0, 6, 0);
            canvasBtn.Click += (_, _) => LaunchTkDevConsole();

            Button replayBtn = MakeFlatButton("6-Clock Replay", Color.FromRgb(51, 65, 85));
            replayBtn.Click += async (_, _) => await ShowReplayAsync();

            toolsRow.Children.Add(_langBox);
            toolsRow.Children.Add(_localVoiceCheck);
            toolsRow.Children.Add(wizardBtn);
            toolsRow.Children.Add(canvasBtn);
            toolsRow.Children.Add(replayBtn);
            Grid.SetRow(toolsRow, 3);
            grid.Children.Add(toolsRow);

            // Row 4: Streaming step log
            _logBox = new TextBox
            {
                IsReadOnly = true,
                Background = new SolidColorBrush(Color.FromRgb(17, 24, 39)),
                Foreground = new SolidColorBrush(Color.FromRgb(226, 232, 240)),
                BorderThickness = new Thickness(0),
                FontFamily = new FontFamily("Consolas"),
                FontSize = 11.5,
                Padding = new Thickness(8),
                TextWrapping = TextWrapping.Wrap,
                VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
                Text = "Systems online. Summon: Ctrl+Shift+Space | PTT: Ctrl+Alt+Space | Stop: 2xEsc.\nDefault mode is dry-run (plans & draws target ring without injecting input).\n",
            };
            Grid.SetRow(_logBox, 4);
            grid.Children.Add(_logBox);

            card.Child = grid;
            Content = card;

            PreviewKeyDown += (_, e) =>
            {
                if (e.Key == Key.Escape)
                {
                    DateTime now = DateTime.UtcNow;
                    if ((now - _lastEsc).TotalSeconds <= 1.0)
                    {
                        _lastEsc = DateTime.MinValue;
                        EmergencyStop();
                    }
                    else
                    {
                        _lastEsc = now;
                    }
                }
            };

            _tray = BuildTrayIcon();

            SourceInitialized += (_, _) =>
            {
                IntPtr hwnd = new WindowInteropHelper(this).Handle;
                NativeMethods.SetWindowDisplayAffinity(hwnd, NativeMethods.WDA_EXCLUDEFROMCAPTURE);
                NativeMethods.RegisterHotKey(hwnd, NativeMethods.HOTKEY_SUMMON, NativeMethods.MOD_CONTROL | NativeMethods.MOD_SHIFT | NativeMethods.MOD_NOREPEAT, NativeMethods.VK_SPACE);
                NativeMethods.RegisterHotKey(hwnd, NativeMethods.HOTKEY_PTT, NativeMethods.MOD_CONTROL | NativeMethods.MOD_ALT | NativeMethods.MOD_NOREPEAT, NativeMethods.VK_SPACE);
                HwndSource? src = HwndSource.FromHwnd(hwnd);
                src?.AddHook(WndProc);
            };

            Closed += (_, _) =>
            {
                IntPtr hwnd = new WindowInteropHelper(this).Handle;
                if (hwnd != IntPtr.Zero)
                {
                    NativeMethods.UnregisterHotKey(hwnd, NativeMethods.HOTKEY_SUMMON);
                    NativeMethods.UnregisterHotKey(hwnd, NativeMethods.HOTKEY_PTT);
                }
                _tray.Visible = false;
                _tray.Dispose();
                _overlay.Close();
            };

            if (startMinimized)
            {
                Loaded += (_, _) => Hide();
            }
        }

        private static Button MakeFlatButton(string text, Color bg)
        {
            return new Button
            {
                Content = text,
                Background = new SolidColorBrush(bg),
                Foreground = Brushes.White,
                BorderThickness = new Thickness(0),
                Padding = new Thickness(9, 5, 9, 5),
                FontSize = 11.5,
                FontWeight = FontWeights.SemiBold,
                Cursor = Cursors.Hand,
            };
        }

        private static SD.Icon CreateChiefTrayIcon()
        {
            using SD.Bitmap bmp = new SD.Bitmap(32, 32);
            using (SD.Graphics g = SD.Graphics.FromImage(bmp))
            {
                g.SmoothingMode = SD.Drawing2D.SmoothingMode.AntiAlias;
                using SD.Brush bg = new SD.SolidBrush(SD.Color.FromArgb(15, 29, 48));
                g.FillEllipse(bg, 1, 1, 30, 30);
                using SD.Brush gold = new SD.SolidBrush(SD.Color.FromArgb(245, 166, 35));
                g.FillEllipse(gold, 7, 8, 6, 6);
                using SD.Pen wavePen = new SD.Pen(SD.Color.FromArgb(245, 166, 35), 2.4f);
                g.DrawLine(wavePen, 15, 11, 24, 11);
                using SD.Pen smilePen = new SD.Pen(SD.Color.FromArgb(241, 238, 226), 2.6f);
                g.DrawArc(smilePen, 8, 11, 16, 13, 15, 150);
            }
            return SD.Icon.FromHandle(bmp.GetHicon());
        }

        private WinForms.NotifyIcon BuildTrayIcon()
        {
            WinForms.ContextMenuStrip menu = new WinForms.ContextMenuStrip();
            menu.Items.Add("Summon / Hide HUD (Ctrl+Shift+Space)", null, (_, _) => Dispatcher.Invoke(ToggleSummon));
            menu.Items.Add("Push-to-Talk (Ctrl+Alt+Space)", null, (_, _) => Dispatcher.Invoke(async () => await TriggerPushToTalkAsync()));
            menu.Items.Add(new WinForms.ToolStripSeparator());
            foreach (string m in new[] { "dry-run", "guide", "background", "drive" })
            {
                string captured = m;
                menu.Items.Add($"Mode: {captured}", null, (_, _) => Dispatcher.Invoke(() => _modeBox.SelectedItem = captured));
            }
            menu.Items.Add(new WinForms.ToolStripSeparator());
            menu.Items.Add("Permissions & Readiness Wizard...", null, (_, _) => Dispatcher.Invoke(OpenWizard));
            menu.Items.Add("Toggle Auto-Start on Login", null, (_, _) => Dispatcher.Invoke(ToggleAutoStart));
            menu.Items.Add("Check for Updates...", null, (_, _) => Dispatcher.Invoke(async () => await CheckUpdatesAsync()));
            menu.Items.Add("Open Tkinter Dev Canvas", null, (_, _) => Dispatcher.Invoke(LaunchTkDevConsole));
            menu.Items.Add(new WinForms.ToolStripSeparator());
            menu.Items.Add("Emergency Stop (2×Esc)", null, (_, _) => Dispatcher.Invoke(EmergencyStop));
            menu.Items.Add("Quit Chief", null, (_, _) => Dispatcher.Invoke(() => Application.Current.Shutdown()));

            return new WinForms.NotifyIcon
            {
                Icon = CreateChiefTrayIcon(),
                Text = "Chief Companion (Ctrl+Shift+Space)",
                ContextMenuStrip = menu,
                Visible = true,
            };
        }

        private IntPtr WndProc(IntPtr hwnd, int msg, IntPtr wParam, IntPtr lParam, ref bool handled)
        {
            if (msg == NativeMethods.WM_HOTKEY)
            {
                int id = wParam.ToInt32();
                if (id == NativeMethods.HOTKEY_SUMMON)
                {
                    ToggleSummon();
                    handled = true;
                }
                else if (id == NativeMethods.HOTKEY_PTT)
                {
                    _ = TriggerPushToTalkAsync();
                    handled = true;
                }
            }
            return IntPtr.Zero;
        }

        private void ToggleSummon()
        {
            if (IsVisible)
            {
                Hide();
            }
            else
            {
                Show();
                Activate();
                _inputBox.Focus();
            }
        }

        private void AppendLog(string line)
        {
            _logBox.AppendText(line + Environment.NewLine);
            _logBox.ScrollToEnd();
        }

        private void EmergencyStop()
        {
            try
            {
                if (_activeProc != null && !_activeProc.HasExited)
                {
                    _activeProc.Kill(true);
                }
            }
            catch { }
            _overlay.ClearAnnotations();
            _statusBadge.Text = "Stopped";
            AppendLog("[STOP] Emergency stop triggered.");
        }

        private void OpenWizard()
        {
            string spec = _providerBox.SelectedItem?.ToString() ?? "gemini:gemini-4-hydrogen";
            PermissionsWizardWindow wiz = new PermissionsWizardWindow(_repoRoot, spec);
            wiz.ShowDialog();
        }

        private void LaunchTkDevConsole()
        {
            BrainBridge.StartHiddenCli(_repoRoot, "gui --dev-console");
            AppendLog("Launched Tkinter 800x500 Dev Canvas console.");
        }

        private void ToggleAutoStart()
        {
            using Process p = BrainBridge.StartHiddenCli(_repoRoot, "autostart status");
            string cur = p.StandardOutput.ReadToEnd();
            p.WaitForExit(5000);
            string next = cur.Contains("ON") ? "off" : "on";
            using Process p2 = BrainBridge.StartHiddenCli(_repoRoot, "autostart " + next);
            string res = p2.StandardOutput.ReadToEnd().Trim();
            p2.WaitForExit(5000);
            AppendLog(res);
        }

        private async Task CheckUpdatesAsync()
        {
            string res = await Task.Run(() =>
            {
                using Process p = BrainBridge.StartHiddenCli(_repoRoot, "update-check");
                string o = p.StandardOutput.ReadToEnd().Trim();
                p.WaitForExit(10000);
                return o;
            });
            AppendLog("Update check: " + res);
        }

        private async Task ShowReplayAsync()
        {
            string res = await Task.Run(() =>
            {
                using Process p = BrainBridge.StartHiddenCli(_repoRoot, "replay");
                string o = p.StandardOutput.ReadToEnd().Trim();
                p.WaitForExit(8000);
                return o;
            });
            AppendLog(res);
        }

        private async Task TriggerPushToTalkAsync()
        {
            if (!IsVisible) { Show(); Activate(); }
            _statusBadge.Text = "Listening (PTT)...";
            AppendLog("[PTT] Listening for voice command...");
            string lang = _langBox.SelectedItem?.ToString() ?? "en";
            bool localOnly = _localVoiceCheck.IsChecked == true;
            string pyCode =
                "from chief_app import ChiefTTS, ChiefWakeListener; " +
                "w = ChiefWakeListener(tts=ChiefTTS(enabled=False)); " +
                "print(w.listen_once(3.8))";
            string transcript = await Task.Run(() =>
            {
                string py = BrainBridge.FindPythonExe(_repoRoot);
                ProcessStartInfo psi = new ProcessStartInfo
                {
                    FileName = py,
                    Arguments = $"-c \"{pyCode}\"",
                    WorkingDirectory = _repoRoot,
                    UseShellExecute = false,
                    CreateNoWindow = true,
                    RedirectStandardOutput = true,
                };
                psi.Environment["PYTHONPATH"] = System.IO.Path.Combine(_repoRoot, "src") + ";" + _repoRoot;
                if (localOnly) psi.Environment["CHIEF_LOCAL_VOICE_ONLY"] = "1";
                psi.Environment["CHIEF_STT_LANG"] = lang;
                using Process proc = Process.Start(psi)!;
                string txt = proc.StandardOutput.ReadToEnd().Trim();
                proc.WaitForExit(12000);
                return txt;
            });

            _statusBadge.Text = "Ready";
            if (string.IsNullOrWhiteSpace(transcript))
            {
                AppendLog("[PTT] No speech detected.");
                return;
            }
            _inputBox.Text = transcript;
            await RunCurrentTextAsync();
        }

        private async Task RunCurrentTextAsync()
        {
            string text = _inputBox.Text.Trim();
            if (string.IsNullOrEmpty(text)) return;
            _inputBox.Clear();

            string mode = _modeBox.SelectedItem?.ToString() ?? "dry-run";
            string provider = _providerBox.SelectedItem?.ToString() ?? "gemini:gemini-4-hydrogen";
            string decider = _deciderBox.SelectedItem?.ToString() ?? "local";
            string lang = _langBox.SelectedItem?.ToString() ?? "en";
            bool localOnly = _localVoiceCheck.IsChecked == true;

            AppendLog($"> ({mode}) {text}");
            _statusBadge.Text = $"Acting ({mode})...";

            string escaped = text.Replace("\"", "\\\"");
            string args = $"run --mode {mode} --provider \"{provider}\" --decider \"{decider}\" --stt-language {lang}" +
                          (localOnly ? " --local-voice" : "") +
                          $" --text \"{escaped}\"";

            await Task.Run(() =>
            {
                using Process proc = BrainBridge.StartHiddenCli(_repoRoot, args);
                _activeProc = proc;
                while (!proc.StandardOutput.EndOfStream)
                {
                    string? line = proc.StandardOutput.ReadLine();
                    if (string.IsNullOrWhiteSpace(line)) continue;
                    Dispatcher.Invoke(() =>
                    {
                        AppendLog(line);
                        TryHighlightPlannedOverlay(line);
                    });
                }
                string err = proc.StandardError.ReadToEnd().Trim();
                proc.WaitForExit(60000);
                if (!string.IsNullOrWhiteSpace(err))
                {
                    Dispatcher.Invoke(() => AppendLog("[WARN] " + err));
                }
                _activeProc = null;
            });

            _statusBadge.Text = "Ready";
        }

        private void TryHighlightPlannedOverlay(string line)
        {
            int idx = line.IndexOf('{');
            if (idx < 0) return;
            try
            {
                using JsonDocument doc = JsonDocument.Parse(line.Substring(idx));
                JsonElement root = doc.RootElement;
                string op = root.TryGetProperty("do", out JsonElement dEl) ? (dEl.GetString() ?? "act") : "act";
                double x = root.TryGetProperty("x", out JsonElement xEl) ? xEl.GetDouble() : 500;
                double y = root.TryGetProperty("y", out JsonElement yEl) ? yEl.GetDouble() : 500;
                _overlay.ShowActionTarget(x, y, $"Chief: {op}");
            }
            catch { }
        }
    }

    internal static class Program
    {
        [STAThread]
        public static int Main(string[] args)
        {
            string repoRoot = BrainBridge.FindRepoRoot();
            bool selfTest = Array.Exists(args, a => a == "--self-test");
            bool minimized = Array.Exists(args, a => a == "--minimized");

            if (selfTest)
            {
                string py = BrainBridge.FindPythonExe(repoRoot);
                Console.WriteLine($"CHIEFSHELL_OK root={repoRoot} python={py}");
                return File.Exists(System.IO.Path.Combine(repoRoot, "chief.py")) ? 0 : 1;
            }

            Application app = new Application { ShutdownMode = ShutdownMode.OnExplicitShutdown };
            CompanionHudWindow win = new CompanionHudWindow(repoRoot, minimized);
            if (!minimized)
            {
                win.Show();
            }
            app.Run();
            return 0;
        }
    }
}
