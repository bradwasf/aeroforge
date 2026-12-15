<#
.SYNOPSIS
  Crash dumps of python.exe for the Windows test jobs (issue #263).

.DESCRIPTION
  pytest's faulthandler prints the Python stack of a worker that dies of an access violation,
  but not the native code that faulted. This script makes Windows Error Reporting (WER) keep
  a minidump of every python.exe that crashes, and summarises each dump with the Debugging
  Tools for Windows (cdb.exe, on the GitHub-hosted x64 and arm64 images), so the faulting
  module and native call sites can be identified in the job log. Raw dumps and debugger
  output stay on the disposable runner. Never copy them into the uploaded test directory.

    -Enable    set WER "LocalDumps" for python.exe (HKLM; needs an elevated shell, as on
               GitHub-hosted runners): minidumps (DumpType 1), at most 25, into -DumpDir.
               It also clears SEM_NOGPFAULTERRORBOX from the error mode of the PowerShell
               process that calls it, so call it with & in the step that runs the tests:
               GitHub-hosted runners start steps with error mode 0x8003, which every child
               process inherits and with which a crash never reaches WER (no dump is
               written). SEM_FAILCRITICALERRORS and SEM_NOOPENFILEERRORBOX stay set, and WER
               is configured with DontShowUI there, so no dialog can block a job.
    -SelfTest  crash a throwaway python.exe (a read of address 8 through a ctypes object,
               which, unlike a ctypes foreign call, has no SEH guard), check that a dump
               appears, then delete only that PID's dump. The workflow catches diagnostic errors.
    -Collect   print only the exception code and recognised native call sites.

  Some suite tests crash a process on purpose (the CAD import worker's containment tests,
  whose OpenCASCADE TKDE*/TKernel DLLs fault on hostile files, and the s5 worker-crash
  tests); their dumps are expected. A dump of a pytest worker (whose Python stack the
  faulthandler printed in the log) is the one to read.

  Microsoft Learn: "SetErrorMode function (errhandlingapi.h)"; "Collecting User-Mode Dumps"
  (WER LocalDumps: DumpFolder, DumpCount, DumpType); "CDB Command-Line Options" (-z, -c).
#>
param(
  [switch]$Enable,
  [switch]$SelfTest,
  [switch]$Collect,
  [string]$DumpDir = (Join-Path ($env:RUNNER_TEMP ?? [IO.Path]::GetTempPath()) "aeroforge-crashes"),
  [string]$Python = "python"
)
$ErrorActionPreference = "Stop"
if (($Enable -or $SelfTest) -and
    (-not $IsWindows -or $env:GITHUB_ACTIONS -ne "true" -or $env:AEROFORGE_RUNNER_ENVIRONMENT -ne "github-hosted")) {
  throw "Crash capture requires an ephemeral GitHub-hosted Windows runner."
}
$key = "HKLM:\SOFTWARE\Microsoft\Windows\Windows Error Reporting\LocalDumps\python.exe"

function Find-Cdb {
  $osArch = $env:PROCESSOR_ARCHITEW6432
  if (-not $osArch) { $osArch = $env:PROCESSOR_ARCHITECTURE }
  $arch = if ($osArch -eq "ARM64") { "arm64" } else { "x64" }
  foreach ($root in @(${env:ProgramFiles(x86)}, $env:ProgramFiles)) {
    if (-not $root) { continue }
    $p = Join-Path $root "Windows Kits\10\Debuggers\$arch\cdb.exe"
    if (Test-Path $p) { return $p }
  }
  return $null
}

function Get-Dumps {
  Get-ChildItem -Path $DumpDir -Filter *.dmp -ErrorAction SilentlyContinue | Sort-Object LastWriteTime
}

if ($Enable) {
  if (Test-Path $key) { throw "Refusing to overwrite an existing python.exe WER policy." }
  New-Item -ItemType Directory -Force -Path $DumpDir | Out-Null
  New-Item -Force -Path $key | Out-Null
  New-ItemProperty -Force -Path $key -Name DumpFolder -PropertyType ExpandString -Value $DumpDir | Out-Null
  New-ItemProperty -Force -Path $key -Name DumpCount -PropertyType DWord -Value 25 | Out-Null
  New-ItemProperty -Force -Path $key -Name DumpType -PropertyType DWord -Value 1 | Out-Null
  if (-not ("AeroForgeCrashDumps.ErrorMode" -as [type])) {
    Add-Type -Namespace AeroForgeCrashDumps -Name ErrorMode -MemberDefinition @'
[DllImport("kernel32.dll")] public static extern uint GetErrorMode();
[DllImport("kernel32.dll")] public static extern uint SetErrorMode(uint mode);
'@
  }
  $mode = [AeroForgeCrashDumps.ErrorMode]::GetErrorMode()
  [void][AeroForgeCrashDumps.ErrorMode]::SetErrorMode([uint32]($mode -band (-bnot 2)))  # SEM_NOGPFAULTERRORBOX
  "crash dumps: python.exe minidumps go to $DumpDir (error mode 0x{0:X} -> 0x{1:X})" -f `
    $mode, [AeroForgeCrashDumps.ErrorMode]::GetErrorMode()
  $cdb = Find-Cdb
  "crash dumps: cdb.exe " + ($(if ($cdb) { "at $cdb" } else { "unavailable, native summary disabled" }))
}

if ($SelfTest) {
  $probePid = & $Python -c "import ctypes, os; print(os.getpid(), flush=True); ctypes.c_int.from_address(8).value" 2>$null
  if ($probePid -notmatch '^\d+$') { throw "Could not identify the crash probe." }
  $probeDump = Join-Path $DumpDir "python.exe.$probePid.dmp"
  $deadline = (Get-Date).AddSeconds(30)
  while (-not (Test-Path -LiteralPath $probeDump)) {
    if ((Get-Date) -ge $deadline) { throw "No crash probe dump appeared within 30 seconds." }
    Start-Sleep -Milliseconds 500
  }
  Remove-Item -LiteralPath $probeDump
  "crash dumps: self-test OK"
  $global:LASTEXITCODE = 0
}

# CDB also prints registers, absolute addresses and arbitrary process data. Never
# echo a full line. Accept only a module with a symbol or module-relative offset.
function Format-CrashSummary {
  param([string[]]$Lines)
  $site = '[a-zA-Z_][a-zA-Z0-9_.-]{0,95}(?:![a-zA-Z_?$@][a-zA-Z0-9_?$@.]{0,159}(?:\+0x[0-9a-f]{1,16})?|\+0x[0-9a-f]{1,16})'
  $frames = $false
  foreach ($line in $Lines) {
    if ($line -match '^\s*ExceptionCode:\s+([0-9a-f]{8})\b') {
      "   exception: $($Matches[1])"
    } elseif ($line -match "^\s*ExceptionAddress:\s+[0-9a-f``]+\s+\(($site)\)\s*$") {
      "   fault: $($Matches[1])"
    } elseif ($line -match '^\s*#\s+Child-SP\s+RetAddr\s+Call Site') {
      $frames = $true
    } elseif ($frames -and $line -match "^\s*([0-9a-f]{1,2})\s+[0-9a-f``]+\s+[0-9a-f``]+\s+($site)(?:\s|$)") {
      "   frame $($Matches[1]): $($Matches[2])"
    }
  }
}

if ($Collect) {
  $dumps = @(Get-Dumps)
  "crash dumps: $($dumps.Count)"
  if (-not $dumps) { exit 0 }
  $cdb = Find-Cdb
  if (-not $cdb) { "Native summary unavailable (no cdb.exe)"; exit 0 }
  foreach ($d in $dumps) {
    if ($d.Name -notmatch '^python\.exe\.(\d+)\.dmp$') { continue }
    "== python.exe PID $($Matches[1])"
    # Local symbols only. Do not send module lookups to a symbol server.
    $lines = & $cdb -sins -y $DumpDir -z $d.FullName -c ".exr -1; .ecxr; kn 50; q" 2>&1
    $summary = @(Format-CrashSummary -Lines $lines)
    if ($summary) { $summary } else { "Native summary unavailable" }
  }
  exit 0
}
$global:LASTEXITCODE = 0
