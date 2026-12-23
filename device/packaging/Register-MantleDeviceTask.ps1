param(
    [Parameter(Mandatory)]
    [string]$MantleExecutable
)

$executable = (Resolve-Path -LiteralPath $MantleExecutable).Path
# Installed next to it from client 0.3.8: the same command without a black window.
$background = Join-Path (Split-Path $executable) 'mantle-background.exe'
if (Test-Path -LiteralPath $background) { $executable = $background }
$user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$action = New-ScheduledTaskAction -Execute $executable -Argument 'device run'
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew `
    -StartWhenAvailable -RestartCount 5 -RestartInterval (New-TimeSpan -Minutes 1) `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName 'Mantle Device' -Action $action -Trigger $trigger -Principal $principal -Settings $settings
