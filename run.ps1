# SPDX-FileCopyrightText: 2026 RoboParty
# SPDX-License-Identifier: GPL-3.0-only

param(
 [string]$Python = '',
 [ValidatePattern('^[A-Za-z0-9_-]+$')][string]$Name = ('demo-' + [Guid]::NewGuid().ToString('N').Substring(0,10)),
 [ValidatePattern('^(red|green|blue|yellow)(,(red|green|blue|yellow))*$')][string]$Order = 'blue,yellow,red,green,red,blue',
 [int]$Seed = 91,
 [ValidateSet('local','vision','skydive')][string]$Provider = 'local',
 [switch]$Record,
 [switch]$UseCodexLogin,
 [ValidatePattern('^(red|green|blue|yellow)(,(red|green|blue|yellow))*$')][string]$Retarget
)
$ErrorActionPreference = 'Stop'
if(-not $Python){
    $local = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
    if(Test-Path -LiteralPath $local){$Python=$local}
    else{$Python=(Get-Command python).Source}
}
$Python=(Resolve-Path -LiteralPath $Python).Path
$dest=Join-Path $PSScriptRoot "runs\$Name"
if(Test-Path -LiteralPath $dest){throw 'Choose a new name. Existing runs are immutable.'}
$opts=@('--headless',('"' + $Python + '"'),'-X','utf8','-u','-m','examples.pads','--name',$Name,'--seed',$Seed,'--order',$Order,'--provider',$Provider,'--patch-threshold','0.16','--limit','72')
if($UseCodexLogin){$opts+='--use-codex-login'}
if($Record){$opts+='--record'}
if($Retarget){$opts+=@('--retarget',$Retarget)}
Write-Output "Output $dest"
$p=Start-Process -FilePath 'C:\Windows\System32\conhost.exe' -ArgumentList $opts -WorkingDirectory $PSScriptRoot -WindowStyle Hidden -PassThru -Wait
if(-not (Test-Path "$dest\result.json")){
    if(Test-Path "$dest\events.jsonl"){Get-Content -LiteralPath "$dest\events.jsonl" -Tail 4}
    throw "Run incomplete. Exit $($p.ExitCode). Check Python dependencies, credentials and the journal."
}
$result=Get-Content -LiteralPath "$dest\result.json" -Raw | ConvertFrom-Json
$result
if(-not ($result.passed -and $result.finished_by_model)){throw 'Task incomplete. Review result.json.'}
