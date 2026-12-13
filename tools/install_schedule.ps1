# Register the daily logins as Windows scheduled tasks (run again after changing the times in flow.yaml;
# the panel's 未来运行预设 runs it by itself when a time is changed there, see config\times_<pack>.json).
# Triggers are written in UTC ("Z"), because Beijing has no daylight saving time but this PC's zone does.
#   powershell -ExecutionPolicy Bypass -File tools\install_schedule.ps1
param([string]$Pack = "cherry_tale")

$root = Split-Path -Parent $PSScriptRoot
$py = Join-Path $root ".venv\Scripts\pythonw.exe"
$list = & (Join-Path $root ".venv\Scripts\python.exe") -c @"
import sys, yaml
from pathlib import Path
root = Path(r'$root'); sys.path.insert(0, str(root / 'src'))
from gamepilot import daily
f = yaml.safe_load((root / 'packs' / '$Pack' / 'flow.yaml').read_text(encoding='utf-8'))
for s in daily.load_schedule('$Pack', root, f.get('schedule', [])): print(s['id'], s['time'])
"@

foreach ($line in $list) {
    $id, $bj = $line.Split(" ")
    $h, $m = $bj.Split(":")
    $utc = (Get-Date -Hour 0 -Minute 0 -Second 0).Date.AddHours([int]$h - 8).AddMinutes([int]$m)
    $start = $utc.ToString("yyyy-MM-ddTHH:mm:ss") + "Z"
    $name = "game-pilot $Pack $id"
    $xml = @"
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.4" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>游戏日常助手：$Pack 北京时间 $bj 那次登录（tools\run_slot.py）</Description></RegistrationInfo>
  <Triggers>
    <CalendarTrigger>
      <StartBoundary>$start</StartBoundary>
      <Enabled>true</Enabled>
      <ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay>
    </CalendarTrigger>
  </Triggers>
  <Principals><Principal id="Author"><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <WakeToRun>true</WakeToRun>
    <ExecutionTimeLimit>PT4H</ExecutionTimeLimit>
    <IdleSettings><StopOnIdleEnd>false</StopOnIdleEnd><RestartOnIdle>false</RestartOnIdle></IdleSettings>
    <Enabled>true</Enabled>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>$py</Command>
      <Arguments>tools\run_slot.py $Pack $id</Arguments>
      <WorkingDirectory>$root</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"@
    Register-ScheduledTask -TaskName $name -Xml $xml -Force | Out-Null
    $next = (Get-ScheduledTaskInfo -TaskName $name).NextRunTime
    "{0}  北京 {1}  下次（本机时间）{2}" -f $name, $bj, $next
}
