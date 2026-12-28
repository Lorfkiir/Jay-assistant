# Установщик Jay: Windows PowerShell 5.1, STA, окно WPF
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName PresentationFramework, PresentationCore, WindowsBase
Add-Type -AssemblyName System.Windows.Forms

$Source = Split-Path -Parent $PSScriptRoot
$LogFile = Join-Path $env:TEMP 'jay-install.log'
Set-Content -Path $LogFile -Value "Jay: установка $(Get-Date)" -Encoding UTF8

# ---- шар: рисуется в C# (быстро и плавно), PowerShell только вызывает Render ----
$orbCode = @'
using System;
using System.Windows;
using System.Windows.Media;
using System.Windows.Media.Imaging;

public class JayOrb
{
    const int N = 1600;
    int size;
    int[] buf;
    float[] px, py, pz, seed;
    double angle, lastT, energy;
    double cr = 0.80, cg = 0.84, cb = 0.92;
    int bg = (5 << 16) | (5 << 8) | 6;
    public WriteableBitmap Bitmap;

    public JayOrb(int size)
    {
        this.size = size;
        buf = new int[size * size];
        Bitmap = new WriteableBitmap(size, size, 96, 96, PixelFormats.Bgr32, null);
        px = new float[N]; py = new float[N]; pz = new float[N]; seed = new float[N];
        double golden = Math.PI * (3.0 - Math.Sqrt(5.0));
        for (int i = 0; i < N; i++)
        {
            double y = 1.0 - 2.0 * (i + 0.5) / N;
            double ring = Math.Sqrt(1.0 - y * y);
            double a = i * golden;
            px[i] = (float)(Math.Cos(a) * ring);
            py[i] = (float)y;
            pz[i] = (float)(Math.Sin(a) * ring);
            seed[i] = (float)((i * 37 % 100) / 100.0);
        }
    }

    public void SetColor(double r, double g, double b) { cr = r; cg = g; cb = b; }

    void Put(int x, int y, double r, double g, double b, double w)
    {
        if (x < 0 || y < 0 || x >= size || y >= size) return;
        int idx = y * size + x;
        int c = buf[idx];
        int rr = ((c >> 16) & 255) + (int)(r * w);
        int gg = ((c >> 8) & 255) + (int)(g * w);
        int bb = (c & 255) + (int)(b * w);
        if (rr > 255) rr = 255;
        if (gg > 255) gg = 255;
        if (bb > 255) bb = 255;
        buf[idx] = (rr << 16) | (gg << 8) | bb;
    }

    void Splat(double sx, double sy, double r, double g, double b, double sigma)
    {
        int x0 = (int)Math.Floor(sx) - 1, y0 = (int)Math.Floor(sy) - 1;
        double k = -0.5 / (sigma * sigma);
        for (int yy = y0; yy < y0 + 4; yy++)
        {
            for (int xx = x0; xx < x0 + 4; xx++)
            {
                double dx = xx - sx, dy = yy - sy;
                double w = Math.Exp(k * (dx * dx + dy * dy));
                if (w > 0.05) Put(xx, yy, r, g, b, w);
            }
        }
    }

    public void Render(double t, double target)
    {
        double dt = t - lastT;
        if (dt <= 0 || dt > 0.2) dt = 0.016;
        lastT = t;
        energy += (target - energy) * (1.0 - Math.Exp(-dt * 3.0));
        double e = energy;
        angle += dt * (0.12 + 0.28 * e);
        for (int i = 0; i < buf.Length; i++) buf[i] = bg;
        double breath = (0.010 + 0.012 * e) * Math.Sin(t * (1.2 + 1.2 * e) * 2.0);
        double wob = 0.012 + 0.012 * e;
        double radius = size * 0.34, cx = size * 0.5;
        double ct = Math.Cos(0.3), st = Math.Sin(0.3);
        double c2r = cr * 0.55, c2g = cg * 0.62, c2b = cb * 0.85;
        double ca = Math.Cos(angle), sa = Math.Sin(angle);
        for (int i = 0; i < N; i++)
        {
            double x0 = px[i], y0 = py[i], z0 = pz[i], sd = seed[i];
            double k = 1.0 + breath + Math.Sin(t * 2.2 + sd * 20.0 + y0 * 5.0) * wob;
            double x = (x0 * ca - z0 * sa) * k, z = (x0 * sa + z0 * ca) * k, y = y0 * k;
            double y2 = y * ct - z * st, z2 = y * st + z * ct;
            double depth = (z2 + 1.1) / 2.2;
            if (depth < 0) depth = 0;
            if (depth > 1) depth = 1;
            double sx = cx + x * radius, sy = cx + y2 * radius;
            double b = (0.20 + 0.80 * depth) * (0.80 + 0.20 * e + 0.20);
            double m = depth;
            double R = (c2r + (cr - c2r) * m) * 255.0 * b;
            double G = (c2g + (cg - c2g) * m) * 255.0 * b;
            double B = (c2b + (cb - c2b) * m) * 255.0 * b;
            Splat(sx, sy, R, G, B, 0.65 + 0.35 * depth);
        }
        Bitmap.WritePixels(new Int32Rect(0, 0, size, size), buf, size * 4, 0);
    }
}
'@
$orb = $null
try {
    Add-Type -ReferencedAssemblies 'PresentationCore', 'WindowsBase' -TypeDefinition $orbCode -ErrorAction Stop
    $orb = New-Object JayOrb -ArgumentList 480
} catch {
    Add-Content -Path $LogFile -Value "шар на C# не собрался, запасной вариант: $($_.Exception.Message)" -Encoding UTF8
}

[xml]$xaml = @'
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="Установка JΛY" Width="440" Height="660" WindowStyle="None" ResizeMode="NoResize"
        AllowsTransparency="True" Background="Transparent" WindowStartupLocation="CenterScreen" FontFamily="Segoe UI Variable Display, Segoe UI">
  <Window.Resources>
    <Style x:Key="Btn" TargetType="Button">
      <Setter Property="Cursor" Value="Hand"/>
      <Setter Property="Template">
        <Setter.Value>
          <ControlTemplate TargetType="Button">
            <Border x:Name="b" CornerRadius="12" Background="{TemplateBinding Background}"
                    BorderBrush="{TemplateBinding BorderBrush}" BorderThickness="{TemplateBinding BorderThickness}">
              <ContentPresenter HorizontalAlignment="Center" VerticalAlignment="Center"/>
            </Border>
            <ControlTemplate.Triggers>
              <Trigger Property="IsMouseOver" Value="True"><Setter TargetName="b" Property="Opacity" Value="0.85"/></Trigger>
              <Trigger Property="IsEnabled" Value="False"><Setter TargetName="b" Property="Opacity" Value="0.55"/></Trigger>
            </ControlTemplate.Triggers>
          </ControlTemplate>
        </Setter.Value>
      </Setter>
    </Style>
  </Window.Resources>
  <Border CornerRadius="16" BorderBrush="#26262A" BorderThickness="1" Background="#000000">
    <Grid Margin="24">
      <Grid.RowDefinitions>
        <RowDefinition Height="Auto"/><RowDefinition Height="*"/><RowDefinition Height="Auto"/>
        <RowDefinition Height="Auto"/><RowDefinition Height="Auto"/><RowDefinition Height="Auto"/>
      </Grid.RowDefinitions>
      <Viewbox Height="16" HorizontalAlignment="Left" VerticalAlignment="Top"><Canvas Width="40" Height="14"><Path Stroke="#F5F5F7" StrokeThickness="1.5" StrokeStartLineCap="Round" StrokeEndLineCap="Round" StrokeLineJoin="Round" Data="M7.5,1.2 V8.8 C7.5,11 6,12.6 3.8,12.6 C2.8,12.6 1.9,12.3 1.2,11.7 M12.4,12.8 L18.2,1.2 L24,12.8 M28.6,1.2 L33.1,7.5 L37.6,1.2 M33.1,7.5 V12.8"/></Canvas></Viewbox>
      <Button x:Name="Close" Style="{StaticResource Btn}" Content="✕" HorizontalAlignment="Right" Width="30" Height="26"
              Background="#0D0E11" Foreground="#C9CED8" BorderBrush="#1B1D22" BorderThickness="1"/>
      <Grid Grid.Row="1">
        <Image x:Name="OrbImage" Stretch="Uniform" RenderOptions.BitmapScalingMode="HighQuality"/>
        <Canvas x:Name="Orb" Width="280" Height="280"/>
      </Grid>
      <StackPanel Grid.Row="2" MinHeight="86">
        <TextBlock x:Name="Status" Text="Голосовой ассистент" Foreground="#C9CED8"
                   TextAlignment="Center" TextWrapping="Wrap" FontSize="13"/>
        <TextBlock x:Name="Tip" Text="" Foreground="#7D8493" FontStyle="Italic" Margin="6,8,6,0"
                   TextAlignment="Center" TextWrapping="Wrap" FontSize="12" Opacity="0"/>
      </StackPanel>
      <StackPanel Grid.Row="3" Margin="0,10,0,0">
        <TextBlock Text="Папка установки" Foreground="#7D8493" FontSize="12" Margin="2,0,0,4"/>
        <Grid>
          <Grid.ColumnDefinitions><ColumnDefinition Width="*"/><ColumnDefinition Width="Auto"/></Grid.ColumnDefinitions>
          <TextBox x:Name="PathBox" Text="C:\Jay" Height="34" Padding="8,0" VerticalContentAlignment="Center" FontSize="13"
                   Background="#08090B" Foreground="#E6E8EC" CaretBrush="#E6E8EC" BorderBrush="#1B1D22" BorderThickness="1"/>
          <Button x:Name="Browse" Style="{StaticResource Btn}" Grid.Column="1" Content="Обзор…" Height="34" Margin="8,0,0,0" Padding="14,0"
                  Background="#0D0E11" Foreground="#C9CED8" BorderBrush="#1B1D22" BorderThickness="1"/>
        </Grid>
      </StackPanel>
      <ProgressBar x:Name="Bar" Grid.Row="4" Height="4" Maximum="100" Margin="0,14,0,18"
                   Background="#0D0E11" Foreground="#C9CED8" BorderThickness="0"/>
      <Grid Grid.Row="5">
        <Grid.ColumnDefinitions><ColumnDefinition Width="*"/><ColumnDefinition Width="Auto"/></Grid.ColumnDefinitions>
        <Button x:Name="Install" Style="{StaticResource Btn}" Content="Установить" Height="44" FontSize="15" FontWeight="SemiBold"
                Background="#C9CED8" Foreground="#0A0B0D" BorderThickness="0"/>
        <Button x:Name="LogBtn" Style="{StaticResource Btn}" Grid.Column="1" Content="Открыть лог" Height="44" Margin="10,0,0,0" Padding="16,0"
                Background="#0D0E11" Foreground="#C9CED8" BorderBrush="#1B1D22" BorderThickness="1" Visibility="Collapsed"/>
      </Grid>
    </Grid>
  </Border>
</Window>
'@
$window = [Windows.Markup.XamlReader]::Load((New-Object System.Xml.XmlNodeReader $xaml))
$ui = @{}
foreach ($n in 'Close', 'Orb', 'OrbImage', 'Status', 'Tip', 'Bar', 'Install', 'LogBtn', 'PathBox', 'Browse') { $ui[$n] = $window.FindName($n) }

# уже установленный Jay: предлагаем обновление в ту же папку; данные, ключи и факты остаются на месте
$script:isUpdate = $false
try {
    $found = (Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\JayAssistant' -ErrorAction Stop).InstallLocation
    if ($found -and (Test-Path (Join-Path $found 'app\main.py'))) {
        $script:isUpdate = $true
        $ui.PathBox.Text = $found
        $ui.Install.Content = 'Обновить'
        $ui.Status.Text = 'Найден JΛY. Ключи и факты сохранятся'
    }
} catch { }
$window.Add_MouseLeftButtonDown({ try { $window.DragMove() } catch { } })

# ---- шар ----
$points = @()
if ($orb) {
    $ui.OrbImage.Source = $orb.Bitmap
    $ui.Orb.Visibility = 'Collapsed'
} else {
    # запасной вариант, если C# не скомпилировался: простой шар из эллипсов
    $count = 500
    for ($i = 0; $i -lt $count; $i++) {
        $y = 1 - 2 * ($i + 0.5) / $count
        $r = [Math]::Sqrt(1 - $y * $y)
        $dot = New-Object Windows.Shapes.Ellipse
        $dot.Fill = [Windows.Media.Brushes]::Silver
        [void]$ui.Orb.Children.Add($dot)
        $points += , @(([Math]::Cos($i * 2.39996) * $r), $y, ([Math]::Sin($i * 2.39996) * $r), $dot)
    }
}

$state = [hashtable]::Synchronized(@{ Progress = 0; Text = ''; Done = $false; Error = ''; Running = $false })
$script:angle = 0.0
$script:shown = 0.0
$script:finished = $false
$script:clock = [Diagnostics.Stopwatch]::StartNew()
$timer = New-Object Windows.Threading.DispatcherTimer
# подсказки во время установки: что умеет Джей, с шутками, как загрузочные экраны в Террарии
$script:tips = @(
    'Скажи «Джей, который час» — и он ответит. Без «Джей» он молчит и никого не слушает.',
    'Джей слышит только своё имя. Всё остальное для него — приятный шум комнаты.',
    'Пока ты не позвал Джея, твои слова не уходят с компьютера. Он проверяет только одно слово.',
    'Попроси «Джей, сделай сводку» — получишь погоду, курс доллара, крипту и новости красивыми карточками.',
    'Джей умеет открывать программы, сайты и папки. Только не заставляй его убираться в комнате.',
    'Скажи «Джей, поставь таймер на пять минут» — и макароны больше не сгорят.',
    'Напоминания переживают перезапуск. Даже если ты выключил компьютер, Джей скажет, что ты пропустил.',
    'Джей запоминает факты о тебе. Но не помнит, куда ты положил ключи. Увы.',
    'У Джея есть питомец. Он тоже Джей. Идентичность — сложная штука.',
    'Чем больше общаешься, тем больше сердечек у питомца. Сердечки открывают шляпы. Да, шляпы.',
    'Питомец иногда глючит. Это не баг, это характер.',
    'Скажи «стоп» посреди ответа — Джей замолчит, не обидевшись.',
    'Можно перебить Джея на полуслове. Он воспитан и тут же замолчит.',
    'Чистка диска в Джее безопасна: он убирает только временный мусор и сначала спрашивает.',
    'Курс биткоина с графиком — одной фразой. Паниковать при этом необязательно.',
    'Окно Джея можно тянуть за края и переносить куда угодно. Даже на второй монитор.',
    'Ключ от нейросети хранится зашифрованно, на твоём компьютере. Никто его не увидит.',
    'Джей не требует подписок и ключей активации. Только твой ключ API.',
    'Спроси «Джей, что в новостях про космос» — он подберёт по твоим интересам.',
    'Новости Джей берёт из больших мировых изданий, а не из первого попавшегося сайта.',
    'Джей умеет рассказать анекдот. Качество анекдота зависит от настроения нейросети.',
    'Если Джей что-то не понял — переспроси. Он не станет делать вид, что всё понял.',
    'Совет дня: пей воду. Джей напомнит, если попросишь.',
    '«Джей, посмотри на экран» — и он расскажет, что там происходит. Подглядывает только по твоей просьбе.',
    'Скопируй кривой текст и скажи «Джей, исправь то, что в буфере». Орфография сдаётся без боя.',
    'Режим диктовки: «Джей, включи диктовку» — и слова сами печатаются там, где мигает курсор.',
    'Забыл, в каком файле это было? Скажи, что помнишь из текста, и Джей поищет по содержимому.',
    'Сценарии: «Джей, запомни режим кино — выключи звук и открой плеер». Один раз объяснил — работает всегда.',
    'Если ты каждый вечер открываешь одну и ту же программу, Джей это заметит и предложит открыть сам.',
    '«Джей, не напоминай сегодня» — и он тихо уйдёт заниматься своими делами.',
    'В играх и фильмах Джей молчит. Даже если очень хочется что-нибудь подсказать.',
    'Батарея на исходе? Джей скажет об этом заранее, а не когда экран уже погас.',
    'Мало места на диске? Джей заметит раньше, чем Windows начнёт ругаться.',
    'Горячая клавиша Ctrl+Alt+J: нажал, сказал, и слово «Джей» не нужно.',
    'Проверка на вирусы в Джее ничего не удаляет сама. Сначала объясняет, что нашла и почему.',
    'Майнер греет компьютер и ничего не даёт тебе. Джей умеет такие подозрительные штуки искать.',
    'Проверку Защитником можно остановить в любой момент одной кнопкой. Без драм.',
    'Фактам о тебе можно менять формулировку прямо в «Памяти». Джей не обидится на правки.',
    'Джей умеет громкость, яркость, окна и музыку. Пульт от телевизора ему не нужен, а вот тебе, возможно, уже нет.',
    'Скажи «Джей, разложи окна» — и рабочий стол перестанет быть свалкой.',
    'Джей слушает микрофон, но слышит только тебя. Телевизор на фоне он вежливо игнорирует.',
    'Голос Руслан работает без интернета. Руслан, кстати, не обижается, когда его перебивают.',
    'Двойной щелчок по шапке окна возвращает обычный размер. Маленький секрет интерфейса.',
    'Нужно сказать что-то длинное? Включи диктовку, а Джея оставь отдыхать.',
    'Каждый ответ Джея можно остановить, не дожидаясь точки. Мы тоже иногда хотим так с людьми.',
    'Хочешь, чтобы Джей звал тебя по имени? Скажи, как тебя зовут. Он запомнит.',
    'Хочешь погоду в другом городе? Просто скажи: «Джей, а в Казани что?».',
    'Джей не читает твои письма и не лезет в личные папки. Только то, о чём ты просишь.',
    'Если пропал интернет, голос Руслан и таймеры продолжат работать. Мыслить Джей начнёт, когда сеть вернётся.',
    'Все настройки в одном окне, и их там сознательно мало. Остальное Джей решает сам.'
)
$script:tipIndex = -1; $script:tipClock = [Diagnostics.Stopwatch]::StartNew(); $script:tipOrder = $null
function Next-Tip {
    if (-not $script:tipOrder -or $script:tipOrder.Count -eq 0) { $script:tipOrder = [System.Collections.ArrayList]@(0..($script:tips.Count - 1) | Sort-Object { Get-Random }) }
    $i = $script:tipOrder[0]; $script:tipOrder.RemoveAt(0)
    return $script:tips[$i]
}
function Tick-Tip($running) {
    # советы меняются по часам, а не по числу тиков: окно может перерисовываться редко
    if (-not $running) { $ui.Tip.Opacity = 0; $script:tipClock.Restart(); return }
    $t = $script:tipClock.Elapsed.TotalSeconds
    if ($ui.Tip.Text -eq '' -or $t -ge 5) { $ui.Tip.Text = Next-Tip; $script:tipClock.Restart(); $t = 0 }
    if ($t -lt 0.6) { $o = $t / 0.6 } elseif ($t -gt 4.4) { $o = (5 - $t) / 0.6 } else { $o = 1 }
    $ui.Tip.Opacity = [Math]::Max(0, [Math]::Min(1, $o))
}

$timer.Interval = [TimeSpan]::FromMilliseconds(16)
$timer.Add_Tick({
    $energy = 0.18
    if ($state.Running) { $energy = 0.85 }
    if ($orb) {
        $orb.Render($script:clock.Elapsed.TotalSeconds, $energy)
    } else {
        $script:angle += 0.012 + $energy * 0.03
        $cos = [Math]::Cos($script:angle); $sin = [Math]::Sin($script:angle)
        foreach ($p in $points) {
            $x = $p[0] * $cos - $p[2] * $sin
            $depth = ($p[0] * $sin + $p[2] * $cos + 1.3) / 2.6
            $size = 1 + $depth * 2.5
            $p[3].Width = $size; $p[3].Height = $size; $p[3].Opacity = 0.15 + $depth * 0.8
            [Windows.Controls.Canvas]::SetLeft($p[3], 140 + $x * 105)
            [Windows.Controls.Canvas]::SetTop($p[3], 140 + $p[1] * 105)
        }
    }
    Tick-Tip $state.Running
    if ($state.Text) { $ui.Status.Text = $state.Text }
    $script:shown += ($state.Progress - $script:shown) * 0.12
    $ui.Bar.Value = $script:shown
    if ($state.Error) {
        $state.Running = $false
        if ($orb) { $orb.SetColor(1.0, 0.50, 0.38) }
        $ui.Status.Text = $state.Error
        $ui.PathBox.IsEnabled = $true; $ui.Browse.IsEnabled = $true
        $ui.Install.Content = 'Повторить'; $ui.Install.IsEnabled = $true; $ui.Close.IsEnabled = $true
        $ui.LogBtn.Visibility = 'Visible'
        $state.Error = ''; $state.Text = ''
    } elseif ($state.Done) {
        $state.Done = $false; $state.Running = $false
        if ($orb) { $orb.SetColor(0.45, 0.95, 0.68) }
        $ui.Install.Content = 'Запустить JΛY'; $ui.Install.IsEnabled = $true; $ui.Close.IsEnabled = $true
        $script:finished = $true
    }
})

# ---- сама установка (в отдельном потоке, чтобы окно не замирало) ----
$work = {
    param($Source, $LogFile, $state, $JayHome)
    $ErrorActionPreference = 'Stop'
    $ProgressPreference = 'SilentlyContinue'
    $PyVersion = '3.12.10'

    function Log($m) { Add-Content -Path $LogFile -Value "$(Get-Date -Format HH:mm:ss) $m" -Encoding UTF8 }
    function Step($percent, $text) { $state.Progress = $percent; $state.Text = $text; Log $text }
    function Exec($file, $arguments, $title) {
        $out = [IO.Path]::GetTempFileName(); $err = [IO.Path]::GetTempFileName()
        Log "> $file $arguments"
        $p = Start-Process -FilePath $file -ArgumentList $arguments -NoNewWindow -Wait -PassThru `
            -RedirectStandardOutput $out -RedirectStandardError $err
        Get-Content $out, $err -Encoding UTF8 -ErrorAction SilentlyContinue | Add-Content -Path $LogFile -Encoding UTF8
        $tail = (Get-Content $err -Encoding UTF8 -Tail 2 -ErrorAction SilentlyContinue) -join ' '
        Remove-Item $out, $err -Force -ErrorAction SilentlyContinue
        if ($title -and $p.ExitCode -ne 0) { throw "$title (код $($p.ExitCode)) $tail".Trim() }
        return $p.ExitCode
    }

    # прокси для загрузок: файл installer\proxy.txt, например http://127.0.0.1:10809
    $proxy = ''
    $proxyFile = Join-Path $Source 'installer\proxy.txt'
    if (Test-Path $proxyFile) { $proxy = ((Get-Content $proxyFile -Raw -Encoding UTF8) + '').Trim() }
    if ($proxy) { Log "прокси для загрузок: $proxy" }

    function Test-PythonSigned($file) {
        $sig = Get-AuthenticodeSignature -FilePath $file
        return ($sig.Status -eq 'Valid' -and $sig.SignerCertificate.Subject -like '*Python Software Foundation*')
    }

    # Скачивание: каждый адрес тремя способами (curl.exe, Invoke-WebRequest, WebClient с системным прокси).
    function Download($urls, $target, $validate) {
        $errors = @()
        foreach ($url in $urls) {
            $hostName = ([Uri]$url).Host
            foreach ($method in 'curl', 'web', 'client') {
                try {
                    Remove-Item $target -Force -ErrorAction SilentlyContinue
                    Log "скачиваю ($method) $url"
                    if ($method -eq 'curl') {
                        $curl = Join-Path $env:WINDIR 'System32\curl.exe'
                        if (-not (Test-Path $curl)) { throw 'curl.exe не найден' }
                        $a = "-L --fail --silent --show-error --connect-timeout 15 --max-time 900 --retry 2 -o `"$target`""
                        if ($proxy) { $a += " -x `"$proxy`"" }
                        [void](Exec $curl "$a `"$url`"" 'curl')
                    } elseif ($method -eq 'web') {
                        $args2 = @{ Uri = $url; OutFile = $target; UseBasicParsing = $true; TimeoutSec = 300 }
                        if ($proxy) { $args2.Proxy = $proxy }
                        Invoke-WebRequest @args2
                    } else {
                        $wc = New-Object Net.WebClient
                        if ($proxy) { $wc.Proxy = New-Object Net.WebProxy($proxy) }
                        else { $wc.Proxy = [Net.WebRequest]::GetSystemWebProxy(); $wc.Proxy.Credentials = [Net.CredentialCache]::DefaultCredentials }
                        $wc.DownloadFile($url, $target)
                    }
                    if (-not ((Test-Path $target) -and (Get-Item $target).Length -gt 100000)) { throw 'файл пустой или неполный' }
                    if ($validate -and -not (& $validate $target)) { throw 'цифровая подпись файла не совпала' }
                    return
                } catch {
                    $msg = ($_.Exception.Message -replace '\s+', ' ')
                    Log "  $hostName ($method): $msg"
                    $errors += "$hostName ($method): $msg"
                }
            }
        }
        $last = ($errors | Select-Object -Last 3) -join ' | '
        throw "не удалось скачать: $last"
    }

    function Test-Python($exe) {
        if (-not $exe -or -not (Test-Path $exe)) { return $false }
        try { return (Exec $exe '-c "import sys,venv; sys.exit(0 if sys.version_info[:2]==(3,12) and sys.maxsize>2**32 else 1)"' $null) -eq 0 }
        catch { return $false }
    }
    function Find-Python {
        $list = @("$JayHome\python\python.exe", "$JayHome\python\tools\python.exe")
        foreach ($root in 'HKCU:\Software\Python\PythonCore\3.12\InstallPath', 'HKLM:\Software\Python\PythonCore\3.12\InstallPath') {
            $item = Get-Item $root -ErrorAction SilentlyContinue
            if ($item -and $item.GetValue('')) { $list += Join-Path $item.GetValue('') 'python.exe' }
        }
        foreach ($exe in $list) { if (Test-Python $exe) { return $exe } }
        return $null
    }

    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        if (-not [Environment]::Is64BitOperatingSystem) { throw 'нужна 64-разрядная Windows' }

        Step 3 'Подготовка'
        Get-Process -Name pythonw, python, Jay -ErrorAction SilentlyContinue |
            Where-Object { $_.Path -and $_.Path.StartsWith("$JayHome\", 'OrdinalIgnoreCase') } | Stop-Process -Force
        Start-Sleep -Milliseconds 500
        New-Item -ItemType Directory -Force -Path $JayHome, "$JayHome\cache", "$JayHome\data", "$JayHome\logs" | Out-Null
        Set-Content -LiteralPath "$JayHome\.jay-home" -Value 'Jay' -Encoding ASCII     # метка «эта папка наша»: прерванную установку повторяем туда же
        (Get-Item $JayHome -Force).Attributes = 'Directory, Hidden'
        # доступ только текущему пользователю, системе и администраторам
        $sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
        [void](Exec 'icacls.exe' "`"$JayHome`" /inheritance:r /grant `"*${sid}:(OI)(CI)F`" `"*S-1-5-18:(OI)(CI)F`" `"*S-1-5-32-544:(OI)(CI)F`"" $null)

        Step 10 'Установка Python'
        $python = Find-Python
        if (-not $python) {
            Step 15 'Установка Python'
            $setup = "$JayHome\cache\python-$PyVersion-amd64.exe"
            $exeName = "python-$PyVersion-amd64.exe"
            try {
                # зеркала допустимы: файл принимается, только если подписан Python Software Foundation
                Download @("https://www.python.org/ftp/python/$PyVersion/$exeName",
                           "https://registry.npmmirror.com/-/binary/python/$PyVersion/$exeName",
                           "https://mirrors.huaweicloud.com/python/$PyVersion/$exeName") $setup { param($f) Test-PythonSigned $f }
                Step 25 'Установка Python'
                $code = Exec $setup "/quiet InstallAllUsers=0 TargetDir=`"$JayHome\python`" Include_launcher=0 PrependPath=0 AssociateFiles=0 Shortcuts=0 Include_test=0 Include_doc=0" $null
                Log "установщик Python: код $code"
                if (Test-Path "$JayHome\python\python.exe") { Set-Content "$JayHome\cache\python-installed.txt" $setup }
                $python = Find-Python
            } catch { Log "обычная установка Python не удалась: $($_.Exception.Message)" }
        }
        if (-not $python) {
            Step 28 'Установка Python'
            $zip = "$JayHome\cache\python-nuget.zip"
            try {
                Download @("https://www.nuget.org/api/v2/package/python/$PyVersion",
                           "https://api.nuget.org/v3-flatcontainer/python/$PyVersion/python.$PyVersion.nupkg") $zip $null
            } catch {
                throw "не удалось скачать Python: $($_.Exception.Message)"
            }
            if (Test-Path "$JayHome\python") { Remove-Item "$JayHome\python" -Recurse -Force }
            Expand-Archive -Path $zip -DestinationPath "$JayHome\python" -Force
            $python = "$JayHome\python\tools\python.exe"
            if (-not (Test-Python $python)) { throw 'Python 3.12 не установился ни одним способом' }
        }
        Log "Python: $python"

        Step 35 'Установка библиотек'
        if (-not (Test-Python "$JayHome\venv\Scripts\python.exe")) {
            if (Test-Path "$JayHome\venv") { Remove-Item "$JayHome\venv" -Recurse -Force }
            [void](Exec $python "-m venv `"$JayHome\venv`"" 'не создалось окружение')
        }
        $vpy = "$JayHome\venv\Scripts\python.exe"

        Step 40 'Копирование файлов'
        # страховка: копия личных данных (ключи, факты, настройки) перед обновлением; остаются последние 3
        if (Get-ChildItem "$JayHome\data" -File -ErrorAction SilentlyContinue) {
            try {
                $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
                $bk = "$JayHome\backup\$stamp"
                New-Item -ItemType Directory -Force -Path $bk | Out-Null
                Get-ChildItem "$JayHome\data" -File -ErrorAction SilentlyContinue | Copy-Item -Destination $bk -Force
                Get-ChildItem "$JayHome\backup" -Directory | Sort-Object Name -Descending | Select-Object -Skip 3 |
                    Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
            } catch { Log "резервная копия не создана: $($_.Exception.Message)" }
        }
        $oldConfig = $null
        if (Test-Path "$JayHome\app\config.yaml") { $oldConfig = [IO.File]::ReadAllBytes("$JayHome\app\config.yaml") }
        if (Test-Path "$JayHome\app") { Remove-Item "$JayHome\app" -Recurse -Force }
        Copy-Item "$Source\app" "$JayHome\app" -Recurse -Force
        if ($oldConfig) {
            # Настройки пользователя лежат в data\settings.json, а config.yaml - значения по умолчанию: берём новый, прежний кладём рядом
            [IO.File]::WriteAllBytes("$JayHome\app\config.yaml.old", $oldConfig)
        }
        if (Test-Path "$Source\extra\xray.exe") {
            New-Item -ItemType Directory -Force -Path "$JayHome\data\xray" | Out-Null
            if (-not (Test-Path "$JayHome\data\xray\xray.exe")) { Copy-Item "$Source\extra\xray.exe" "$JayHome\data\xray\xray.exe" -Force }
        }
        Copy-Item "$Source\installer\uninstall.ps1", "$Source\installer\uninstall.vbs", "$Source\installer\setup_assets.py", "$Source\installer\Jay.cs" $JayHome -Force

        $proxyArg = ''
        if ($proxy) { $proxyArg = " --proxy `"$proxy`"" }
        Step 50 'Установка библиотек (пара минут)'
        [void](Exec $vpy "-m pip install --disable-pip-version-check --no-input --upgrade pip$proxyArg" $null)
        Step 55 'Установка библиотек (пара минут)'
        [void](Exec $vpy "-m pip install --disable-pip-version-check --no-input --retries 3 --timeout 30$proxyArg -r `"$JayHome\app\requirements.txt`"" 'pip не установил библиотеки')

        Step 75 'Установка компонентов'
        $guid = '{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}'
        $found = @("HKLM:\SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\$guid", "HKCU:\Software\Microsoft\EdgeUpdate\Clients\$guid") |
            Where-Object { Test-Path $_ }
        if (-not $found) {
            Step 77 'Установка компонентов'
            $wv = "$JayHome\cache\webview2.exe"
            Download @('https://go.microsoft.com/fwlink/p/?LinkId=2124703') $wv $null
            [void](Exec $wv '/silent /install' $null)
        }

        Step 80 'Загрузка голоса'
        $env:PYTHONIOENCODING = 'utf-8'
        if ($proxy) { $env:HTTPS_PROXY = $proxy; $env:HTTP_PROXY = $proxy }
        [void](Exec $vpy "`"$JayHome\setup_assets.py`" `"$JayHome`"" 'проверка библиотек не прошла')

        Step 87 'Завершение'
        $csc = "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
        if (-not (Test-Path $csc)) { throw 'не найден csc.exe (.NET Framework 4)' }
        [void](Exec $csc "/nologo /codepage:65001 /target:winexe /platform:anycpu /r:System.Windows.Forms.dll /win32icon:`"$JayHome\jay.ico`" /out:`"$JayHome\Jay.exe`" `"$JayHome\Jay.cs`"" 'Jay.exe не скомпилировался')

        Step 92 'Завершение'
        $shell = New-Object -ComObject WScript.Shell
        foreach ($folder in [Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs')) {
            # обычный ярлык с именем Jay (латиница, A с перекладиной); старые варианты имён убираем
            foreach ($old in 'JAY.lnk', ('J' + [char]0x39B + 'Y.lnk')) { Remove-Item (Join-Path $folder $old) -Force -ErrorAction SilentlyContinue }
            $link = $shell.CreateShortcut((Join-Path $folder 'Jay.lnk'))
            $link.TargetPath = "$JayHome\Jay.exe"
            $link.WorkingDirectory = $JayHome
            $link.IconLocation = "$JayHome\jay.ico,0"
            $link.Save()
        }

        Step 96 'Завершение'
        $appVersion = '0'
        try { $appVersion = (Get-Content "$JayHome\app\VERSION" -Raw -Encoding UTF8).Trim() } catch { }
        $key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\JayAssistant'
        New-Item -Path $key -Force | Out-Null
        $values = @{ DisplayName = ('J' + [char]0x39B + 'Y'); DisplayVersion = $appVersion; Publisher = ('J' + [char]0x39B + 'Y'); InstallLocation = $JayHome
                     DisplayIcon = "$JayHome\jay.ico"; UninstallString = "wscript.exe `"$JayHome\uninstall.vbs`"" }
        foreach ($v in $values.GetEnumerator()) { Set-ItemProperty -Path $key -Name $v.Key -Value $v.Value }
        Set-ItemProperty -Path $key -Name NoModify -Value 1 -Type DWord
        Set-ItemProperty -Path $key -Name NoRepair -Value 1 -Type DWord

        Step 100 'Готово. Запусти Jay и вставь ключ в настройках.'
        $state.Done = $true
    } catch {
        Log "ОШИБКА: $($_ | Out-String)"
        $m = $_.Exception.Message
        if ($m -match 'скачат') { $short = 'Не удалось скачать файлы. Проверь интернет или включи VPN и нажми «Повторить».' }
        elseif ($m -match 'pip') { $short = 'Не удалось установить библиотеки. Проверь интернет и нажми «Повторить».' }
        elseif ($m -match 'ccess|доступ|denied') { $short = 'Нет доступа к выбранной папке. Выбери другую.' }
        else { $short = 'Установка не завершилась. Открой лог и пришли его.' }
        $state.Error = $short
    }
}

$ui.Browse.Add_Click({
    $dialog = New-Object System.Windows.Forms.FolderBrowserDialog
    $dialog.Description = 'Выбери папку, куда установить Jay'
    if ($dialog.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) {
        $chosen = $dialog.SelectedPath.TrimEnd('\')
        if ((Split-Path $chosen -Leaf) -ne 'Jay') { $chosen = Join-Path $dialog.SelectedPath 'Jay' }
        $ui.PathBox.Text = $chosen
    }
})
$ui.Close.Add_Click({ if (-not $state.Running) { $window.Close() } })
$ui.LogBtn.Add_Click({ Start-Process notepad.exe -ArgumentList "`"$LogFile`"" })
$window.Add_Closing({ if ($state.Running) { $_.Cancel = $true } })
$ui.Install.Add_Click({
    if ($script:finished) { Start-Process (Join-Path $script:installPath 'Jay.exe'); $window.Close(); return }
    $path = $ui.PathBox.Text.Trim().TrimEnd('\')
    if ($path -notmatch '^[A-Za-z]:\\.+') {
        $ui.Status.Text = 'Укажи полный путь с буквой диска, например D:\Jay'
        return
    }
    if ($path -match '[*?"<>|]' -or $path.Substring(2) -match ':') {
        $ui.Status.Text = 'В пути есть недопустимые символы: * ? " < > |'
        return
    }
    # чужая непустая папка (D:\Games, Документы): ставим в подпапку Jay, чтобы удаление не снесло лишнего
    if (-not $script:isUpdate -and (Test-Path -LiteralPath $path -PathType Container) -and
        -not (Test-Path -LiteralPath (Join-Path $path 'app\main.py')) -and -not (Test-Path -LiteralPath (Join-Path $path '.jay-home')) -and
        @(Get-ChildItem -LiteralPath $path -Force -ErrorAction SilentlyContinue | Where-Object { $_.Name -ne 'data' }).Count -gt 0) {      # одна папка data — остаток прежнего удаления с сохранением данных
        $path = Join-Path $path 'Jay'
        $ui.PathBox.Text = $path
    }
    $script:installPath = $path
    # кнопка и статус меняются сразу, до начала работы
    $ui.Install.IsEnabled = $false; $ui.Close.IsEnabled = $false
    $ui.PathBox.IsEnabled = $false; $ui.Browse.IsEnabled = $false
    $ui.Install.Content = $(if ($script:isUpdate) { 'Обновляю…' } else { 'Устанавливаю…' })
    $ui.LogBtn.Visibility = 'Collapsed'
    $ui.Status.Text = $(if ($script:isUpdate) { 'Запускаю обновление…' } else { 'Запускаю установку…' })
    if ($orb) { $orb.SetColor(0.80, 0.84, 0.92) }
    $state.Running = $true; $state.Progress = 0; $script:shown = 0.0
    $runspace = [runspacefactory]::CreateRunspace()
    $runspace.Open()
    $script:ps = [powershell]::Create()
    $script:ps.Runspace = $runspace
    [void]$script:ps.AddScript($work.ToString()).AddArgument($Source).AddArgument($LogFile).AddArgument($state).AddArgument($path)
    [void]$script:ps.BeginInvoke()
})

$timer.Start()
[void]$window.ShowDialog()
$timer.Stop()
