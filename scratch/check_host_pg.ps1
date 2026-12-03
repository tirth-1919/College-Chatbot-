$psql = "C:\Program Files\PostgreSQL\17\bin\psql.exe"
foreach ($pw in @("postgres", "")) {
  if ($pw -ne "") { $env:PGPASSWORD = $pw } else { Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue }
  $out = & $psql -U postgres -h 127.0.0.1 -p 5432 -w -t -c "SELECT 'HOSTPG_OK', count(*) FROM pg_database;" 2>$null
  if ($LASTEXITCODE -eq 0) { Write-Output $out; exit }
}
Write-Output "CONNECT_FAILED_HOSTPG"
