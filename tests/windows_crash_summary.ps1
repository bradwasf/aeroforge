# Offline CDB formatting regression for #263. No registry access or live crashes.
$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "../scripts/windows/crash_dumps.ps1")

$sample = @(
  'ExceptionAddress: 00007ffe`12340000 (python313!PyObject_Call+0x82)',
  '   ExceptionCode: c0000005 (Access violation)',
  '   ExceptionInformation[1]: 00000000`12345678',
  '   rax=00007ffe12345678',
  ' # Child-SP          RetAddr               Call Site',
  '00 00000011`00100000 00007ffe`00002000     python313!PyObject_Call+0x82 [C:\private\object.c @ 77]',
  '01 00000011`00100080 00007ffe`00001000     example+0x1fa',
  '02 00000011`00100100 00007ffe`00008000     0x00007ffe`12340000',
  '03 00000011`00100180 00007ffe`00000000     unexpected text',
  '04 00000011`00100200 00007ffe`00000000     ntdll!RtlUserThreadStart',
  'arbitrary debugger output'
)
$expected = @(
  '   fault: python313!PyObject_Call+0x82',
  '   exception: c0000005',
  '   frame 00: python313!PyObject_Call+0x82',
  '   frame 01: example+0x1fa',
  '   frame 04: ntdll!RtlUserThreadStart'
)
$actual = @(Format-CrashSummary -Lines $sample)
if (($actual -join "`n") -cne ($expected -join "`n")) {
  throw "Unexpected public crash summary"
}
