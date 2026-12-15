<#
.SYNOPSIS
  Crash dumps of python.exe for the Windows test jobs (issue #263).

.DESCRIPTION
  pytest's faulthandler prints the Python stack of a worker that dies of an access violation,
  but not the native code that faulted. This script makes Windows Error Reporting (WER) keep
  a minidump of every python.exe that crashes, and summarises each dump with the Debugging
  Tools for Windows (cdb.exe, on the GitHub-hosted x64 and arm64 images), so the faulting
  module and native stack are in the job log and the dump is in the job's artifact.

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
               appears, then delete it. Prints the result; never fails the step.
    -Collect   copy the dumps into -OutDir\crash-dumps and print, for each, cdb's
               "!analyze -v" exception, faulting module and native stack. Never fails the
               step.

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
  [string]$DumpDir = (Join-Path ($env:RUNNER_TEMP ?? $env:TEMP) "crash-dumps"),
  [string]$OutDir = "windows-test-results",
  [string]$Python = "python"
)
$ErrorActionPreference = "Stop"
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
  "crash dumps: cdb.exe " + ($(if ($cdb) { "at $cdb" } else { "not found: dumps are kept, not summarised" }))
}

if ($SelfTest) {
  $before = @(Get-Dumps).Count
  & $Python -c "import ctypes; ctypes.c_int.from_address(8).value" 2>&1 | Out-Null
  $code = $LASTEXITCODE
  $deadline = (Get-Date).AddSeconds(30)
  while (@(Get-Dumps).Count -le $before -and (Get-Date) -lt $deadline) { Start-Sleep -Milliseconds 500 }
  $after = @(Get-Dumps)
  if ($after.Count -gt $before) {
    "crash dumps: self-test OK (exit 0x{0:X8}, dump {1})" -f $code, $after[-1].Name
    Remove-Item $after[-1].FullName
  } else {
    "crash dumps: self-test found NO dump within 30 s (exit 0x{0:X8}); crashes will not be dumped" -f $code
  }
  $global:LASTEXITCODE = 0
}

if ($Collect) {
  $dumps = @(Get-Dumps)
  if (-not $dumps) { "crash dumps: none"; exit 0 }
  $dest = Join-Path $OutDir "crash-dumps"
  New-Item -ItemType Directory -Force -Path $dest | Out-Null
  $cdb = Find-Cdb
  foreach ($d in $dumps) {
    Copy-Item $d.FullName $dest
    "== crash dump $($d.Name) ($([math]::Round($d.Length / 1MB, 1)) MB)"
    if (-not $cdb) { "   (no cdb.exe: see the artifact)"; continue }
    $txt = Join-Path $dest ($d.BaseName + ".txt")
    # public Microsoft symbols for the system DLLs; the dump's own module list for the rest
    & $cdb -z $d.FullName -c ".symfix; .reload; !analyze -v; .ecxr; kn 50; lm; q" 2>&1 |
      Out-File -Encoding utf8 $txt
    Get-Content $txt | Select-String -Pattern @(
      "^ExceptionCode:", "^ExceptionAddress:", "^FAULTING_MODULE", "^MODULE_NAME:", "^IMAGE_NAME:",
      "^SYMBOL_NAME:", "^FAILURE_BUCKET_ID:", "^READ_ADDRESS:", "^WRITE_ADDRESS:", "^PROCESS_NAME:"
    ) | ForEach-Object { "   " + $_.Line }
    "   -- stack (kn 50):"
    $in = $false
    foreach ($line in Get-Content $txt) {
      if ($line -match "^ # Child-SP") { $in = $true; continue }
      if ($in) { if ($line -match "^\s*$" -or $line -match "^start\s+end") { break }; "   " + $line }
    }
  }
  exit 0
}
$global:LASTEXITCODE = 0
