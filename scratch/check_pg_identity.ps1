Write-Output "--- postgres.exe process paths (all) ---"
Get-CimInstance Win32_Process -Filter "name='postgres.exe'" | ForEach-Object {
  Write-Output ("PID " + $_.ProcessId + " | path=" + $_.ExecutablePath)
}
Write-Output "--- port 5432 listeners ---"
Get-NetTCPConnection -LocalPort 5432 -State Listen | ForEach-Object {
  $proc = Get-CimInstance Win32_Process -Filter ("ProcessId=" + $_.OwningProcess)
  Write-Output ("addr=" + $_.LocalAddress + " ownerPID=" + $_.OwningProcess + " path=" + $proc.ExecutablePath)
}
Write-Output "--- supabase cli? ---"
$sb = Get-Command supabase -ErrorAction SilentlyContinue
if ($sb) { Write-Output $sb.Source } else { Write-Output "supabase CLI not installed" }
Write-Output "--- PG data env hints ---"
Write-Output ("PGDATA=" + $env:PGDATA)
Get-ChildItem "C:\Program Files\PostgreSQL\17" -ErrorAction SilentlyContinue | Select-Object -First 5 Name
