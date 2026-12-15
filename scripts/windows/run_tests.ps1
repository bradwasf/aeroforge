<#
.SYNOPSIS
  AeroForge Windows test run (issue #25, #90 Windows items), described in docs/platforms.md
  ("Windows test plan"): run by .github/workflows/windows-tests.yml on GitHub-hosted runners,
  or by hand on a Windows machine.

.DESCRIPTION
  Run from the repository root of a clean checkout, in Windows PowerShell 5.1 or PowerShell 7:

      powershell -ExecutionPolicy Bypass -File scripts\windows\run_tests.ps1

  Steps (each writes JUnit XML and a log into -OutDir):
    0. Record the machine: Windows build, CPU count, uv, Python, Rust.
    1. Install the locked environment: uv sync --locked --all-extras --all-groups.
       This also builds the Rust extension (needs the Rust toolchain of rust-toolchain.toml
       and the MSVC C++ build tools). uv downloads the pinned Python when none is found.
       On Windows arm64 the extras and groups in $Arm64NoExtras and $Arm64NoGroups are left
       out (--no-extra/--no-group): a locked package they need has no win_arm64 wheel and no
       source distribution that builds there (docs/platforms.md, "Windows arm64"). Their tests
       skip with the reason that the extra is not installed.
       Unless -SkipSuite: the web dependencies from the lockfile, npm ci in web\ (project-local
       web\node_modules, as scripts/check.sh installs them), for step 4: the C18 live checks
       of tests/verify_web_recheck_live.py start a real Vite dev server. Needs Node.js 22 or
       later (web/package.json "engines") with npm.
    2. GATE: the Windows-only tests (pytest -m windows_only, tests/test_windows_only.py).
       Fails if any test fails, errors or is SKIPPED, or if fewer than -MinWindowsTests ran.
    3. GATE: with -ToolsDir, the AVL and XFOIL adapter tests (none may fail or skip for a
       missing binary). Then the portable-code tests that also run on POSIX (Job Object fields and layouts,
       lock dispatch, process limits, parent watch, simulated-Windows imports), and the
       tests of files that processes replace while others read them (the result store,
       #163; the component store, #160 and #161).
    4. REPORT: the whole suite, pytest -m "not slow and not network". Its failures are
       listed for triage (many POSIX-only tests are not yet marked); they make the exit
       code non-zero but do not stop the report.

  Solvers: with -ToolsDir, AEROFORGE_TOOLS_DIR is that folder, which must hold bin\avl.exe and
  bin\xfoil.exe built by scripts/build_avl.sh and scripts/build_xfoil.sh (in MSYS2; see
  docs/platforms.md, "AVL and XFOIL on Windows"), and step 3 also runs the AVL and XFOIL
  adapter tests as a gate. On Windows arm64 step 4 then runs with XFOIL only (most AVL tests
  need the 'aero' extra, which cannot be installed there). Without it AEROFORGE_TOOLS_DIR
  points at an empty folder, so no solver is found and the solver tests skip with their reason.

  Nothing is installed system-wide. Missing prerequisites are reported and the run stops.
  No network access is needed after step 1.

.PARAMETER OutDir
  Folder for logs and JUnit XML (default: .\windows-test-results\<UTC timestamp>).
.PARAMETER SkipSuite
  Run steps 0-3 only.
.PARAMETER ToolsDir
  A tools folder with bin\avl.exe and bin\xfoil.exe (scripts/build_avl.sh and
  scripts/build_xfoil.sh install there): the solver tests run against these builds, and the
  AVL and XFOIL adapter tests become part of the step-3 gate. Default: none (an empty folder;
  solver tests skip).
.PARAMETER MinWindowsTests
  The number of tests tests/test_windows_only.py must run (default 16, its count when this
  script was written). Lower it only together with that file.
.PARAMETER SuiteOnly
  Run steps 0, 1 and 4 only (no gates): for the sharded step-4 jobs of
  .github/workflows/windows-tests.yml, whose gates run in a job of their own.
.PARAMETER SuiteShard
  "k/n": step 4 runs only every n-th test file (pytest's python_files under tests, sorted by
  path), starting with the k-th. The n shards together are the whole suite.
.PARAMETER SuiteWorkers
  Run step 4 on this many pytest-xdist workers (default 0: one process). With workers, step 4
  runs as scripts/check.sh does: the tests not marked serial in parallel (--dist loadfile,
  suite.xml), then the serial ones alone (suite-serial.xml); together the same tests.
  .github/workflows/windows-tests.yml passes the runner's logical CPU count.
#>
[CmdletBinding()]
param(
  [string]$OutDir = "",
  [switch]$SkipSuite,
  [int]$MinWindowsTests = 16,
  [int]$SuiteWorkers = 0,
  [switch]$SuiteOnly,
  [string]$SuiteShard = "",
  [string]$ToolsDir = ""
)

# "Continue", not "Stop": Windows PowerShell 5.1 turns a native command's stderr under 2>&1
# into terminating errors under "Stop". Every native call checks $LASTEXITCODE instead.
$ErrorActionPreference = "Continue"
Set-StrictMode -Version 3.0

if ([System.Environment]::OSVersion.Platform -ne "Win32NT") {
  Write-Error "run_tests.ps1 is for Windows; on macOS/Linux use scripts/check.sh"
  exit 2
}
if (-not (Test-Path "pyproject.toml") -or -not (Test-Path "Cargo.toml")) {
  Write-Error "run from the AeroForge repository root (pyproject.toml and Cargo.toml)"
  exit 2
}
if ($SuiteOnly -and $SkipSuite) {
  Write-Error "-SuiteOnly and -SkipSuite exclude each other"
  exit 2
}
$shardK = 1
$shardN = 1
if ($SuiteShard -ne "") {
  if ($SuiteShard -notmatch '^([0-9]+)/([0-9]+)$') {
    Write-Error "-SuiteShard must be k/n, e.g. 2/3"
    exit 2
  }
  $shardK = [int]$Matches[1]
  $shardN = [int]$Matches[2]
  if ($shardN -lt 1 -or $shardK -lt 1 -or $shardK -gt $shardN) {
    Write-Error "-SuiteShard k/n needs 1 <= k <= n"
    exit 2
  }
}

if ($OutDir -eq "") {
  $stamp = (Get-Date).ToUniversalTime().ToString("yyyyMMddTHHmmssZ")
  $OutDir = Join-Path "windows-test-results" $stamp
}
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$OutDir = (Resolve-Path $OutDir).Path
$summary = Join-Path $OutDir "summary.txt"
"AeroForge Windows test run, $((Get-Date).ToUniversalTime().ToString('u'))" | Set-Content $summary

function Note([string]$line) {
  Write-Host $line
  Add-Content -Path $summary -Value $line
}

function Need([string]$cmd, [string]$hint) {
  if (-not (Get-Command $cmd -ErrorAction SilentlyContinue)) {
    Note "MISSING: $cmd ($hint)"
    return $false
  }
  return $true
}

# Read a pytest JUnit file: tests, failures, errors, skipped (summed over test suites).
function Read-JUnit([string]$path) {
  $r = @{ tests = 0; failures = 0; errors = 0; skipped = 0 }
  if (-not (Test-Path $path)) { return $null }
  [xml]$x = Get-Content -Raw -Path $path
  foreach ($s in $x.SelectNodes("//testsuite")) {
    foreach ($k in @("tests", "failures", "errors", "skipped")) {
      $r[$k] += [int]$s.GetAttribute($k)
    }
  }
  return $r
}

# The skip messages of a pytest JUnit file, one per skipped test.
function Get-SkipMessages([string]$path) {
  if (-not (Test-Path $path)) { return @() }
  [xml]$x = Get-Content -Raw -Path $path
  return @($x.SelectNodes("//testcase/skipped") | ForEach-Object { $_.GetAttribute("message") })
}

function Run-Pytest([string]$name, [string[]]$pytestArgs) {
  $xml = Join-Path $OutDir "$name.xml"
  $log = Join-Path $OutDir "$name.log"
  $all = @("run", "--locked", "pytest", "-p", "no:cacheprovider", "-ra",
           "--junitxml=$xml") + $pytestArgs
  Note "`n== $name : uv $($all -join ' ')"
  & uv @all 2>&1 | Tee-Object -FilePath $log | Out-Host
  $code = $LASTEXITCODE
  $j = Read-JUnit $xml
  if ($null -eq $j) {
    Note "$name : no JUnit file (exit $code)"
  } else {
    Note ("{0} : exit {1}; tests {2}, failures {3}, errors {4}, skipped {5}" -f `
          $name, $code, $j.tests, $j.failures, $j.errors, $j.skipped)
  }
  return @{ code = $code; junit = $j }
}

# --- 0. machine --------------------------------------------------------------------------------
$ok = (Need "uv" "https://docs.astral.sh/uv/ ; per-user install") -and `
      (Need "cargo" "Rust via rustup; the channel in rust-toolchain.toml is installed on first use") -and `
      (Need "git" "Git for Windows")
if (-not $ok) { Note "prerequisites missing: stopped"; exit 2 }

$os = Get-CimInstance Win32_OperatingSystem
Note ("Windows: {0} build {1} ({2})" -f $os.Caption, $os.BuildNumber, $env:PROCESSOR_ARCHITECTURE)
Note ("logical CPUs: {0}" -f [Environment]::ProcessorCount)
Note ("uv: {0}" -f (& uv --version))
Note ("rustc: {0}" -f (& rustc --version))
Note ("commit: {0}" -f (& git rev-parse HEAD))

# --- 1. locked environment ---------------------------------------------------------------------
# Optional extras and dependency groups that cannot be installed on Windows arm64, each because
# a locked package it pulls in has no win_arm64 wheel and no source distribution that builds on
# the runner (docs/platforms.md, "Windows arm64"):
#   extra aero    aerosandbox -> casadi    (win_amd64 wheel only; the sdist needs a full CasADi build)
#   extra cad     cadquery-ocp, vtk        (no sdist; win_amd64 wheels only)
#   extra io      pyarrow                  (win_amd64 wheels only; the sdist needs Arrow C++)
#   group oracle  aerosandbox -> casadi, jsbsim (win_amd64 wheels only)
# Every other extra and group is installed; group notebooks builds turbohtml from its sdist.
# tests/test_windows_arm64_extras.py derives these lists again from uv.lock and fails when they
# drift (a new wheel, a new dependency).
$Arm64NoExtras = @("aero", "cad", "io")
$Arm64NoGroups = @("oracle")

# The OS architecture, not the PowerShell process's (an x64 shell may run emulated on arm64).
$osArch = $env:PROCESSOR_ARCHITEW6432
if (-not $osArch) { $osArch = $env:PROCESSOR_ARCHITECTURE }
$syncArgs = @("sync", "--locked", "--all-extras", "--all-groups")
if ($osArch -eq "ARM64") {
  foreach ($e in $Arm64NoExtras) { $syncArgs += @("--no-extra", $e) }
  foreach ($g in $Arm64NoGroups) { $syncArgs += @("--no-group", $g) }
  Note ("Windows arm64: not installed (no win_arm64 build): extras {0}; groups {1}" -f `
        ($Arm64NoExtras -join ", "), ($Arm64NoGroups -join ", "))
}
Note "`n== install: uv $($syncArgs -join ' ')"
& uv @syncArgs 2>&1 | Tee-Object -FilePath (Join-Path $OutDir "install.log") | Out-Host
if ($LASTEXITCODE -ne 0) { Note "install failed (exit $LASTEXITCODE): stopped"; exit 1 }
Note ("python: {0}" -f (& uv run --locked python -c "import platform, sys, sysconfig; print(sys.version.split()[0], platform.platform(), sysconfig.get_platform())"))
Note ("psutil: {0}" -f (& uv run --locked python -c "import psutil; print(psutil.__version__)"))

# web dependencies for step 4 (Vite for the C18 live checks), locked, into web\node_modules
if (-not $SkipSuite) {
  $ok = (Need "node" "Node.js 22 or later (web/package.json engines); step 4 needs it") -and `
        (Need "npm" "comes with Node.js")
  if (-not $ok) { Note "prerequisites missing: stopped"; exit 2 }
  $nodeVersion = (& node --version)
  Note ("node: {0}; npm: {1}" -f $nodeVersion, (& npm --version))
  if ($nodeVersion -notmatch '^v([0-9]+)\.' -or [int]$Matches[1] -lt 22) {
    Note "node $nodeVersion is older than web/package.json engines (>=22): stopped"
    exit 2
  }
  Note "`n== install: npm ci --no-audit --no-fund (in web)"
  Push-Location web
  & npm ci --no-audit --no-fund 2>&1 | Tee-Object -FilePath (Join-Path $OutDir "npm-install.log") | Out-Host
  $npmCode = $LASTEXITCODE
  Pop-Location
  if ($npmCode -ne 0) { Note "npm ci failed (exit $npmCode): stopped"; exit 1 }
}

# solvers: the given tools folder (AVL and XFOIL built for this machine), or an empty one so
# that no solver is found
if ($ToolsDir -ne "") {
  if (-not (Test-Path $ToolsDir)) { Note "MISSING: -ToolsDir $ToolsDir"; exit 2 }
  $tools = (Resolve-Path $ToolsDir).Path
  foreach ($exe in @("avl.exe", "xfoil.exe")) {
    if (-not (Test-Path (Join-Path $tools "bin\$exe"))) {
      Note "MISSING: $tools\bin\$exe (scripts/build_avl.sh, scripts/build_xfoil.sh): stopped"
      exit 2
    }
  }
  Note ("solvers: AVL and XFOIL from {0}" -f $tools)
} else {
  $tools = Join-Path $OutDir "empty-tools"
  New-Item -ItemType Directory -Force -Path $tools | Out-Null
  Note "solvers: none (empty tools folder; solver tests skip)"
}
$env:AEROFORGE_TOOLS_DIR = $tools
$env:PYTHONUTF8 = "1"

$failed = @()

# --- 2. GATE: Windows-only tests ---------------------------------------------------------------
if (-not $SuiteOnly) {
  $w = Run-Pytest "windows-only" @("-m", "windows_only", "tests/test_windows_only.py")
  if ($null -eq $w.junit -or $w.code -ne 0 -or $w.junit.failures -ne 0 -or $w.junit.errors -ne 0) {
    $failed += "windows-only: failures"
  }
  if ($null -ne $w.junit -and $w.junit.skipped -ne 0) {
    $failed += "windows-only: $($w.junit.skipped) skipped (none may be skipped on Windows)"
  }
  if ($null -ne $w.junit -and $w.junit.tests -lt $MinWindowsTests) {
    $failed += "windows-only: only $($w.junit.tests) tests ran (expected >= $MinWindowsTests)"
  }

# --- 3. GATE: portable-code tests --------------------------------------------------------------
  # With -ToolsDir: the AVL and XFOIL adapter tests against the Windows builds (#169). None may
  # fail, and none may skip because a binary is missing.
  if ($ToolsDir -ne "") {
    $sv = Run-Pytest "solvers" @("tests/test_solvers_avl.py", "tests/test_solvers_xfoil.py")
    if ($null -eq $sv.junit -or $sv.code -ne 0 -or $sv.junit.failures -ne 0 -or $sv.junit.errors -ne 0) {
      $failed += "solvers: failures"
    }
    $missing = @(Get-SkipMessages (Join-Path $OutDir "solvers.xml") |
                 Where-Object { $_ -match "not built" })
    if ($missing.Count -ne 0) {
      $failed += "solvers: $($missing.Count) skipped for a missing binary"
    }
  }

  $p = Run-Pytest "portable" @(
    "tests/test_windows_portability.py", "tests/test_portable_limits.py",
    "tests/test_portable_locks.py", "tests/test_execution_limits.py",
    "tests/test_parent_watch.py", "tests/test_ai_kill_tree.py",
    "tests/test_ai_agents.py::test_cancel_kills_the_whole_process_tree",
    "tests/verify_graph_engine.py::test_process_timeout_kills_child_and_blocks_downstream",
    "tests/test_license_audit.py::test_jsbsim_expression_covers_its_licensed_files")
  if ($p.code -ne 0) { $failed += "portable: failures" }

  # Files one process replaces while others read them (#163): result-store refs (the stress
  # test spawns real processes, so Windows' file-sharing rules apply between them),
  # checkpoints, engines sharing a project's store, and the home lock's activity file. On
  # xdist workers, so the files run side by side as in the suite.
  $rs = Run-Pytest "result-store-sharing" @("-n", "4", "--dist", "loadfile",
    "tests/test_result_store_sharing.py", "tests/test_checkpoint.py",
    "tests/test_home_lock_heartbeat.py",
    "tests/test_graph.py::test_concurrent_engines_share_a_project_store")
  if ($rs.code -ne 0) { $failed += "result-store-sharing: failures" }

  # The component store under concurrent processes (#160, #161): removes while a file of the
  # component is open or its program runs, index refreshes racing installs, crash recovery.
  # Exactly two tests skip on Windows, both POSIX permission bits: the read-only object
  # check in verify_components_r2_store.py and the chmod-0 record in
  # test_components_store_integrity.py. Any other skip, or fewer tests, fails the gate.
  $csSkips = 2
  $csMinTests = 90
  $cs = Run-Pytest "component-store-sharing" @("-n", "4", "--dist", "loadfile",
    "tests/test_components_store.py", "tests/test_components_index_snapshot.py",
    "tests/test_components_store_inuse.py", "tests/test_components_store_race.py",
    "tests/test_components_store_integrity.py",
    "tests/verify_components_r2_store.py", "tests/verify_components_r3_store.py")
  if ($null -eq $cs.junit -or $cs.code -ne 0 -or $cs.junit.failures -ne 0 -or $cs.junit.errors -ne 0) {
    $failed += "component-store-sharing: failures"
  }
  if ($null -ne $cs.junit -and $cs.junit.skipped -ne $csSkips) {
    $failed += "component-store-sharing: $($cs.junit.skipped) skipped (expected exactly $csSkips)"
  }
  if ($null -ne $cs.junit -and $cs.junit.tests -lt $csMinTests) {
    $failed += "component-store-sharing: only $($cs.junit.tests) tests ran (expected >= $csMinTests)"
  }
}  # -not $SuiteOnly

# --- 4. REPORT: whole suite --------------------------------------------------------------------
if (-not $SkipSuite) {
  $previousTools = $env:AEROFORGE_TOOLS_DIR
  $suiteTools = $null
  try {
    # Windows arm64 has no 'aero' extra (step 1), and most AVL tests take Mach and dynamic
    # pressure from its ISA atmosphere: with AVL present they fail with "Mach needs the ISA speed
    # of sound". There step 4 gets a tools folder with XFOIL only, so the AVL tests skip as they
    # do without a build; step 3 has run the AVL adapter tests against the arm64 build. The
    # folder is in the temporary directory, not in $OutDir, which the workflow uploads.
    if ($ToolsDir -ne "" -and $osArch -eq "ARM64") {
      $candidate = Join-Path ([System.IO.Path]::GetTempPath()) ("aeroforge-suite-" + [guid]::NewGuid())
      # Take ownership only after exclusive creation succeeds (including on Windows PowerShell 5.1).
      $suiteTools = (New-Item -ItemType Directory -Path $candidate -ErrorAction Stop).FullName
      $bin = (New-Item -ItemType Directory -Path (Join-Path $suiteTools "bin") -ErrorAction Stop).FullName
      Copy-Item -LiteralPath (Join-Path $tools "bin\xfoil.exe") -Destination $bin -ErrorAction Stop
      # Keep the build record beside the executable when provided by the build.
      $record = Join-Path $tools "bin\xfoil-build.txt"
      if (Test-Path -LiteralPath $record -ErrorAction Stop) {
        Copy-Item -LiteralPath $record -Destination $bin -ErrorAction Stop
      }
      $env:AEROFORGE_TOOLS_DIR = $suiteTools
      Note "step 4 (Windows arm64, no 'aero' extra): XFOIL only from $suiteTools; AVL tests skip"
    }
    $m = "not slow and not network"
    $targets = @("tests")
    if ($shardN -gt 1) {
      $root = (Get-Location).Path
      $files = @(Get-ChildItem -Path tests -Recurse -File -Include "test_*.py", "verify_*.py" |
                 Where-Object { $_.FullName -notmatch '[\\/]__pycache__[\\/]' } |
                 ForEach-Object { $_.FullName.Substring($root.Length + 1) } | Sort-Object)
      $targets = @()
      for ($i = 0; $i -lt $files.Count; $i++) {
        if (($i % $shardN) -eq ($shardK - 1)) { $targets += $files[$i] }
      }
      Note ("suite shard {0}/{1}: {2} of {3} test files" -f $shardK, $shardN, $targets.Count, $files.Count)
    }
    if ($SuiteWorkers -gt 0) {
      $s = Run-Pytest "suite" (@("-q", "-n", "$SuiteWorkers", "--dist", "loadfile",
                                 "-m", "$m and not serial") + $targets)
      if ($s.code -ne 0) { $failed += "suite: failures (see suite.log; triage, not a gate)" }
      $s = Run-Pytest "suite-serial" (@("-q", "-p", "no:xdist", "-m", "$m and serial") + $targets)
      # exit status 5: no test selected (a shard without serial tests)
      if ($s.code -ne 0 -and $s.code -ne 5) {
        $failed += "suite-serial: failures (see suite-serial.log; triage, not a gate)"
      }
    } else {
      $s = Run-Pytest "suite" (@("-q", "-m", $m) + $targets)
      if ($s.code -ne 0) { $failed += "suite: failures (see suite.log; triage, not a gate)" }
    }
  } finally {
    $env:AEROFORGE_TOOLS_DIR = $previousTools
    if ($null -ne $suiteTools) {
      Remove-Item -LiteralPath $suiteTools -Recurse -Force -ErrorAction Stop
    }
  }
}

Note "`n== result"
if ($failed.Count -eq 0) {
  if ($SuiteOnly) { Note "SUITE REPORT: no failures (gates not run here)" } else { Note "ALL GATES PASSED" }
  exit 0
}
foreach ($f in $failed) { Note "FAILED: $f" }
exit 1
