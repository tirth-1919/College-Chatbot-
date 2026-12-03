Get-Process postgres | Select-Object Id, Path | Format-List
Get-Service | Where-Object { $_.Name -like '*postgres*' } | ForEach-Object {
  Write-Output ($_.Name + " | " + $_.Status + " | " + $_.DisplayName)
}
