#Requires -Version 5.1
<#
Connects Panopticon to your Dropbox, once. Signs in through your browser with rclone and sends the
result straight to the server over SSH; nothing is saved on this computer or shown.

Needs rclone here (winget install Rclone.Rclone); it can be removed afterwards.
#>
param([Parameter(Mandatory)][string]$Via, [Parameter(Mandatory)][int]$Container)
$ErrorActionPreference = 'Stop'
if (-not (Get-Command rclone -ErrorAction SilentlyContinue)) {
    throw 'rclone is not installed: winget install Rclone.Rclone, then open a new terminal.'
}
'Your browser will open. Sign in to the Dropbox account that receives the exports.'
$printed = (& rclone authorize dropbox) -join "`n"
if ($printed -notmatch '(?s)--->\s*(.+?)\s*<---End paste') { throw 'rclone did not return a sign-in; nothing was sent.' }
$body = @{ token = $Matches[1] } | ConvertTo-Json -Compress
$body | & ssh $Via "sudo -n /usr/sbin/pct exec $Container -- /usr/local/sbin/panopticon-drive-connect"
if ($LASTEXITCODE) { throw "The server did not accept it (exit $LASTEXITCODE)." }
