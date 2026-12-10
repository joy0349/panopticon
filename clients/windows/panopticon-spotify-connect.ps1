#Requires -Version 5.1
<#
Connects Panopticon to your Spotify account (again after six months, when Spotify ends the sign-in).
Opens Spotify's consent page, catches the one-time code on this computer and sends it straight to the
server over SSH. It asks only to read your recently played tracks. Nothing is saved here.

Needs your own app from https://developer.spotify.com/dashboard (Web API, Premium account) with the
redirect URI http://127.0.0.1:8888/callback. Only its Client ID is used; no client secret.
#>
param([Parameter(Mandatory)][string]$Via, [Parameter(Mandatory)][int]$Container, [int]$Port = 8888)
$ErrorActionPreference = 'Stop'

function ConvertTo-Base64Url([byte[]]$bytes) { [Convert]::ToBase64String($bytes).TrimEnd('=').Replace('+', '-').Replace('/', '_') }
function New-Random([int]$count) {
    $bytes = New-Object byte[] $count
    [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    ConvertTo-Base64Url $bytes
}

$id = (Read-Host 'Spotify app Client ID').Trim()
if ($id -notmatch '^[0-9a-fA-F]{32}$') { throw 'A Client ID is 32 letters and digits.' }
$verifier = New-Random 64
$state = New-Random 16
$challenge = ConvertTo-Base64Url ([Security.Cryptography.SHA256]::Create().ComputeHash([Text.Encoding]::ASCII.GetBytes($verifier)))
$redirect = "http://127.0.0.1:$Port/callback"
$url = 'https://accounts.spotify.com/authorize?response_type=code&scope=user-read-recently-played' +
    "&client_id=$id&state=$state&code_challenge_method=S256&code_challenge=$challenge" +
    "&redirect_uri=$([uri]::EscapeDataString($redirect))"

$listener = New-Object Net.Sockets.TcpListener ([Net.IPAddress]::Loopback), $Port
$listener.Start()
$code = $null
try {
    'Your browser will open Spotify. Approve the request there.'
    Start-Process $url
    $until = (Get-Date).AddMinutes(5)
    while (-not $code) {
        if ((Get-Date) -gt $until) { throw 'No answer from Spotify within 5 minutes.' }
        if (-not $listener.Pending()) { Start-Sleep -Milliseconds 200; continue }
        $client = $listener.AcceptTcpClient()
        try {
            $client.ReceiveTimeout = 5000
            $stream = $client.GetStream()
            $line = (New-Object IO.StreamReader $stream).ReadLine()
            $query = @{}
            if ($line -match '^GET /callback\?(\S+) ') {
                foreach ($pair in $Matches[1] -split '&') {
                    $k, $v = $pair -split '=', 2
                    $query[$k] = [uri]::UnescapeDataString("$v")
                }
            }
            $text = 'Waiting.'
            if ($query['state'] -ceq $state) {
                if ($query['error']) { throw "Spotify refused: $($query['error'])" }
                $code = $query['code']
                $text = 'Received. You can close this tab and return to the terminal.'
            }
            $reply = [Text.Encoding]::ASCII.GetBytes("HTTP/1.1 200 OK`r`nContent-Type: text/plain`r`nContent-Length: $($text.Length)`r`nConnection: close`r`n`r`n$text")
            $stream.Write($reply, 0, $reply.Length)
        } catch [IO.IOException] {
            # a connection the browser opened and never used
        } finally {
            $client.Close()
        }
    }
} finally {
    $listener.Stop()
}

$body = @{ client_id = $id; code = $code; verifier = $verifier; redirect_uri = $redirect } | ConvertTo-Json -Compress
$body | & ssh $Via "sudo -n /usr/sbin/pct exec $Container -- /usr/local/sbin/panopticon-spotify-connect"
if ($LASTEXITCODE) { throw "The server did not accept it (exit $LASTEXITCODE)." }
