Get-NetTCPConnection -LocalPort 5432 -State Listen | ForEach-Object {
  $p = Get-Process -Id $_.OwningProcess
  Write-Output ("LISTEN " + $_.LocalAddress + ":5432 -> " + $p.ProcessName + " (PID " + $p.Id + ")")
}
