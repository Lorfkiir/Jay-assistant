# Удаление JΛY
param([string]$JayHome)
$ErrorActionPreference = 'SilentlyContinue'
Add-Type -AssemblyName PresentationFramework
Add-Type -AssemblyName PresentationCore
Add-Type -AssemblyName WindowsBase
if (-not $JayHome) {
    $JayHome = (Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\JayAssistant').InstallLocation
}
if (-not $JayHome -or -not (Test-Path $JayHome)) { $JayHome = 'C:\Jay' }
$JayHome = $JayHome.TrimEnd('\')
if ($JayHome.Length -le 3) { $JayHome = 'C:\Jay' }                      # корень диска никогда не чистим

$mark = '<Viewbox Height="18" HorizontalAlignment="Center"><Canvas Width="40" Height="14"><Path Stroke="#F5F5F7" StrokeThickness="1.5" StrokeStartLineCap="Round" StrokeEndLineCap="Round" StrokeLineJoin="Round" Data="M7.5,1.2 V8.8 C7.5,11 6,12.6 3.8,12.6 C2.8,12.6 1.9,12.3 1.2,11.7 M12.4,12.8 L18.2,1.2 L24,12.8 M28.6,1.2 L33.1,7.5 L37.6,1.2 M33.1,7.5 V12.8"/></Canvas></Viewbox>'
[xml]$xaml = @"
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="JΛY" Width="420" Height="520" WindowStyle="None" ResizeMode="NoResize"
        AllowsTransparency="True" Background="Transparent" WindowStartupLocation="CenterScreen"
        FontFamily="Segoe UI Variable Display, Segoe UI">
  <Window.Resources>
    <Style x:Key="Pill" TargetType="Button">
      <Setter Property="Cursor" Value="Hand"/><Setter Property="Height" Value="50"/><Setter Property="FontSize" Value="16"/>
      <Setter Property="Template"><Setter.Value><ControlTemplate TargetType="Button">
        <Border x:Name="b" CornerRadius="14" Background="{TemplateBinding Background}"><ContentPresenter HorizontalAlignment="Center" VerticalAlignment="Center"/></Border>
        <ControlTemplate.Triggers>
          <Trigger Property="IsMouseOver" Value="True"><Setter TargetName="b" Property="Opacity" Value="0.88"/></Trigger>
          <Trigger Property="IsEnabled" Value="False"><Setter TargetName="b" Property="Opacity" Value="0.4"/></Trigger>
        </ControlTemplate.Triggers></ControlTemplate></Setter.Value></Setter>
    </Style>
    <Style x:Key="Quiet" TargetType="Button">
      <Setter Property="Cursor" Value="Hand"/><Setter Property="Foreground" Value="#8E8E93"/><Setter Property="FontSize" Value="14"/>
      <Setter Property="Template"><Setter.Value><ControlTemplate TargetType="Button">
        <ContentPresenter HorizontalAlignment="Center" VerticalAlignment="Center"/>
        <ControlTemplate.Triggers><Trigger Property="IsMouseOver" Value="True"><Setter Property="Foreground" Value="#F5F5F7"/></Trigger></ControlTemplate.Triggers>
      </ControlTemplate></Setter.Value></Setter>
    </Style>
  </Window.Resources>
  <Border CornerRadius="22" Background="#000000" BorderBrush="#26262A" BorderThickness="1" x:Name="Frame">
    <Grid Margin="32,28,32,28">
      <Grid.RowDefinitions><RowDefinition Height="Auto"/><RowDefinition Height="*"/><RowDefinition Height="Auto"/></Grid.RowDefinitions>
      $mark
      <StackPanel Grid.Row="1" VerticalAlignment="Center" x:Name="Page1">
        <TextBlock Text="Уже уходишь?" Foreground="#F5F5F7" FontSize="30" FontWeight="Bold" TextAlignment="Center"/>
        <TextBlock Margin="0,14,0,0" Foreground="#8E8E93" FontSize="15" TextAlignment="Center" TextWrapping="Wrap" LineHeight="22"
                   Text="Джей запомнил твои привычки и умеет управлять компьютером голосом. Если что-то не так, лучше расскажи, и мы поправим."/>
      </StackPanel>
      <StackPanel Grid.Row="1" VerticalAlignment="Center" x:Name="Page2" Visibility="Collapsed">
        <TextBlock Text="Что удалить?" Foreground="#F5F5F7" FontSize="30" FontWeight="Bold" TextAlignment="Center"/>
        <TextBlock Margin="0,14,0,18" Foreground="#8E8E93" FontSize="15" TextAlignment="Center" TextWrapping="Wrap" LineHeight="22"
                   Text="Программа будет удалена полностью. Твои данные можно сохранить на случай возвращения."/>
        <Border Background="#1C1C1E" CornerRadius="14" Padding="16,12">
          <CheckBox x:Name="KeepData" IsChecked="True" Foreground="#F5F5F7" FontSize="15" VerticalContentAlignment="Center"
                    Content="Сохранить ключи, факты и настройки"/>
        </Border>
        <TextBlock x:Name="KeepNote" Margin="6,8,0,0" Foreground="#8E8E93" FontSize="12" TextWrapping="Wrap"/>
      </StackPanel>
      <StackPanel Grid.Row="1" VerticalAlignment="Center" x:Name="Page3" Visibility="Collapsed">
        <TextBlock x:Name="DoneTitle" Text="Удаляю…" Foreground="#F5F5F7" FontSize="30" FontWeight="Bold" TextAlignment="Center"/>
        <TextBlock x:Name="DoneText" Margin="0,14,0,18" Foreground="#8E8E93" FontSize="15" TextAlignment="Center" TextWrapping="Wrap" LineHeight="22"/>
        <ProgressBar x:Name="Bar" Height="4" IsIndeterminate="True" Background="#1C1C1E" Foreground="#F5F5F7" BorderThickness="0"/>
      </StackPanel>
      <StackPanel Grid.Row="2">
        <Button x:Name="Primary" Style="{StaticResource Pill}" Content="Остаться" Background="#F5F5F7" Foreground="#000000" FontWeight="SemiBold"/>
        <Button x:Name="Secondary" Style="{StaticResource Quiet}" Content="Всё равно удалить" Height="40" Margin="0,8,0,0"/>
      </StackPanel>
    </Grid>
  </Border>
</Window>
"@
$window = [Windows.Markup.XamlReader]::Load((New-Object System.Xml.XmlNodeReader $xaml))
$ui = @{}; foreach ($n in 'Frame','Page1','Page2','Page3','KeepData','KeepNote','DoneTitle','DoneText','Bar','Primary','Secondary') { $ui[$n] = $window.FindName($n) }
$window.Add_MouseLeftButtonDown({ try { $window.DragMove() } catch {} })
$script:step = 1

function Show-Page($n) {
    $script:step = $n
    $ui.Page1.Visibility = if ($n -eq 1) { 'Visible' } else { 'Collapsed' }
    $ui.Page2.Visibility = if ($n -eq 2) { 'Visible' } else { 'Collapsed' }
    $ui.Page3.Visibility = if ($n -ge 3) { 'Visible' } else { 'Collapsed' }
}
function Update-Note {
    $ui.KeepNote.Text = if ($ui.KeepData.IsChecked) { "Останется папка $JayHome\data. Установишь JΛY снова, и всё вернётся." } else { 'Ключи API, факты и предпочтения будут стёрты безвозвратно.' }
}
$ui.KeepData.Add_Click({ Update-Note })

function Remove-Jay {
    $keep = [bool]$ui.KeepData.IsChecked
    Get-Process -Name pythonw, python, Jay |
        Where-Object { $_.Path -and $_.Path.StartsWith("$JayHome\", 'OrdinalIgnoreCase') } | Stop-Process -Force
    Start-Sleep -Seconds 1
    $marker = "$JayHome\cache\python-installed.txt"
    if (Test-Path $marker) {
        $setup = (Get-Content $marker -TotalCount 1)
        if (Test-Path $setup) {
            $copy = Join-Path $env:TEMP 'jay-python-uninstall.exe'
            Copy-Item $setup $copy -Force
            Start-Process $copy -ArgumentList '/uninstall /quiet' -Wait
            Remove-Item $copy -Force
        }
    }
    foreach ($folder in [Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs')) {
        Remove-Item (Join-Path $folder 'Jay.lnk') -Force
        Remove-Item (Join-Path $folder 'JAY.lnk') -Force
        Remove-Item (Join-Path $folder 'JΛY.lnk') -Force
    }
    Remove-ItemProperty -Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run' -Name Jay
    Remove-Item 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\JayAssistant' -Recurse -Force
    Set-Location $env:TEMP
    if ($keep) {
        Get-ChildItem $JayHome -Force | Where-Object { $_.Name -notin 'data', '.jay-home' } | Remove-Item -Recurse -Force
    } else {
        Remove-Item $JayHome -Recurse -Force
    }
    return (-not $keep -and (Test-Path $JayHome))
}

$ui.Primary.Add_Click({ $window.Close() })      # «Остаться» и «Закрыть» просто закрывают окно
$ui.Secondary.Add_Click({
    if ($script:step -eq 1) {
        Show-Page 2; Update-Note
        $ui.Primary.Content = 'Остаться'; $ui.Secondary.Content = 'Удалить JΛY'
        return
    }
    if ($script:step -eq 2) {
        Show-Page 3
        $ui.Primary.Visibility = 'Collapsed'; $ui.Secondary.Visibility = 'Collapsed'
        $ui.DoneText.Text = 'Это займёт несколько секунд.'
        $window.Dispatcher.Invoke([Action]{}, 'Render')
        $left = Remove-Jay
        $ui.Bar.IsIndeterminate = $false; $ui.Bar.Value = 100
        $ui.DoneTitle.Text = 'Готово'
        $ui.DoneText.Text = if ($left) { "Часть файлов занята. Удали папку $JayHome вручную после перезагрузки." } else { 'JΛY удалён. Будем рады видеть тебя снова.' }
        $ui.Primary.Content = 'Закрыть'; $ui.Primary.Visibility = 'Visible'; $script:step = 4
    }
})
Show-Page 1
[void]$window.ShowDialog()
