#Requires -Version 5.1
<#
Sends this computer's ActivityWatch history to Panopticon, using ActivityWatch's own local API.

  .\panopticon-aw-sync.ps1 -DryRun     count what would be sent; nothing leaves the computer
  .\panopticon-aw-sync.ps1 -Setup      ask for the device token (Panopticon > Devices) and keep it,
                                       encrypted for your Windows account
  .\panopticon-aw-sync.ps1             send what is new
  .\panopticon-aw-sync.ps1 -Install    also run it every 15 minutes while you are signed in
  .\panopticon-aw-sync.ps1 -Uninstall  stop the schedule and forget the token

Private (incognito) browser tabs are never sent. -NoTitles on -Setup leaves out window titles and
web addresses and sends only program names.
#>
param(
    [switch]$Setup, [switch]$Install, [switch]$Uninstall, [switch]$DryRun, [switch]$NoTitles,
    [string]$Server = '',
    [string]$ActivityWatch = 'http://localhost:5600'
)
$ErrorActionPreference = 'Stop'
$dir = Join-Path $env:LOCALAPPDATA 'Panopticon'
$configFile = Join-Path $dir 'aw-sync.json'
$stateFile = Join-Path $dir 'aw-sync-state.json'
$taskName = 'Panopticon ActivityWatch sync'
$installed = Join-Path $dir 'panopticon-aw-sync.ps1'
$launcher = Join-Path $dir 'run-hidden.vbs'

function Get-Json($url) {
    # ActivityWatch answers UTF-8 without saying so, which Windows PowerShell would garble
    $r = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 120
    [Text.Encoding]::UTF8.GetString($r.RawContentStream.ToArray()) | ConvertFrom-Json
}

if ($Uninstall) {
    Unregister-ScheduledTask -TaskName $taskName -Confirm:$false -ErrorAction SilentlyContinue
    Remove-Item $configFile, $stateFile, $installed, $launcher -ErrorAction SilentlyContinue
    'Schedule removed and token forgotten. Revoke the token on the Panopticon Devices page too.'
    return
}

New-Item -ItemType Directory -Force $dir | Out-Null

if ($Setup) {
    if ($Server -notmatch '^https://') { throw 'Give your Panopticon address: -Setup -Server https://your-panopticon-host' }
    $secret = Read-Host 'Device token from Panopticon > Devices' -AsSecureString
    @{ server = $Server; token = (ConvertFrom-SecureString $secret); titles = -not $NoTitles.IsPresent } |
        ConvertTo-Json | Set-Content -Encoding UTF8 $configFile
    "Saved to $configFile"
}

if ($Install) {
    if (-not (Test-Path $configFile)) { throw 'Run with -Setup first.' }
    Copy-Item $PSCommandPath $installed -Force
    # powershell.exe -WindowStyle Hidden still flashes a console on every run; wscript starts it with none.
    # It waits (True) and passes the exit code on, so the task's result, time limit and no-overlap rule hold.
    Set-Content -Encoding ASCII $launcher 'WScript.Quit CreateObject("WScript.Shell").Run("powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File """ & WScript.Arguments(0) & """", 0, True)'
    $action = New-ScheduledTaskAction -Execute 'wscript.exe' -Argument "//B //Nologo `"$launcher`" `"$installed`""
    $trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 15)
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 30)
    Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
    "Scheduled '$taskName' every 15 minutes."
}
if ($Setup -and -not $Install) { return }

$config = $null
if (-not $DryRun) {
    if (-not (Test-Path $configFile)) { throw 'Not set up: run with -Setup (or -DryRun to look first).' }
    $config = Get-Content -Raw $configFile | ConvertFrom-Json
    $plain = (New-Object System.Net.NetworkCredential('', (ConvertTo-SecureString $config.token))).Password
    $auth = 'Basic ' + [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes("$($env:COMPUTERNAME):$plain"))
}
$titles = if ($config) { [bool]$config.titles } else { -not $NoTitles.IsPresent }

$state = @{}
if (Test-Path $stateFile) {
    (Get-Content -Raw $stateFile | ConvertFrom-Json).PSObject.Properties | ForEach-Object { $state[$_.Name] = $_.Value }
}
$kinds = @{ currentwindow = 'window'; afkstatus = 'afk'; 'web.tab.current' = 'web' }
$buckets = (Get-Json "$ActivityWatch/api/0/buckets/").PSObject.Properties | ForEach-Object { $_.Value }
$total = 0

foreach ($b in $buckets) {
    $kind = $kinds[$b.type]
    if (-not $kind) { continue }
    $url = "$ActivityWatch/api/0/buckets/$([uri]::EscapeDataString($b.id))/events?limit=-1"
    if ($state[$b.id]) {
        # from an hour before the last one sent: ActivityWatch lengthens its newest event
        $from = ([DateTimeOffset]::Parse($state[$b.id], [Globalization.CultureInfo]::InvariantCulture)).AddHours(-1)
        $url += '&start=' + [uri]::EscapeDataString($from.UtcDateTime.ToString('yyyy-MM-ddTHH:mm:ssZ'))
    }
    $events = @(Get-Json $url | ForEach-Object { $_ } | Sort-Object timestamp)
    $batch = New-Object System.Collections.Generic.List[object]
    $sent = 0
    for ($i = 0; $i -lt $events.Count; $i++) {
        $e = $events[$i]
        if ($e.duration -gt 0 -and -not $e.data.incognito) {
            $app = switch ($kind) { 'afk' { $e.data.status } 'web' { '' } default { $e.data.app } }
            $title = ''
            if ($titles -and $kind -eq 'window') { $title = $e.data.title }
            if ($titles -and $kind -eq 'web') { $title = "$($e.data.title)`n$($e.data.url)" }
            if ($kind -ne 'web' -or $titles) {
                $batch.Add(@{ kind = $kind; bucket = $b.id; start = $e.timestamp; duration = [math]::Min([double]$e.duration, 86400); app = "$app"; title = "$title" })
            }
        }
        if ($batch.Count -ge 2000 -or ($i -eq $events.Count - 1 -and $batch.Count)) {
            if (-not $DryRun) {
                $body = [Text.Encoding]::UTF8.GetBytes((ConvertTo-Json @{ events = $batch.ToArray() } -Depth 4 -Compress))
                Invoke-RestMethod -Uri "$($config.server)/api/ingest/activity" -Method Post -Body $body -ContentType 'application/json' `
                    -Headers @{ Authorization = $auth } -MaximumRedirection 0 -TimeoutSec 120 | Out-Null
                $state[$b.id] = $e.timestamp
                $state | ConvertTo-Json | Set-Content -Encoding UTF8 $stateFile
            }
            $sent += $batch.Count
            $batch.Clear()
        }
    }
    '{0}: {1} events {2}' -f $b.type, $sent, $(if ($DryRun) { 'would be sent' } else { 'sent' })
    $total += $sent
}
"total: $total"
