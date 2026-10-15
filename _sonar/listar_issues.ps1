# Lista los hallazgos de SonarQube en _sonar\issues_sonar.txt (SonarQube debe seguir corriendo).
# Uso:  powershell -ExecutionPolicy Bypass -File .\_sonar\listar_issues.ps1
$base = "http://localhost:9000"
$key  = "nd-marketing-backend"
$out  = Join-Path $PSScriptRoot "issues_sonar.txt"
$adm  = @{ Authorization = "Basic " + [Convert]::ToBase64String([Text.Encoding]::ASCII.GetBytes("admin:admin")) }
$tok = $null
try { $tok = (Invoke-RestMethod -Method Post -Headers $adm -Uri "$base/api/user_tokens/generate?name=gpi2-$(Get-Random)").token } catch { }
if (-not $tok) { $tok = Read-Host "Pega un token de SonarQube (My Account > Security)" }
$h = @{ Authorization = "Basic " + [Convert]::ToBase64String([Text.Encoding]::ASCII.GetBytes("${tok}:")) }
$i = Invoke-RestMethod -Headers $h -Uri "$base/api/issues/search?componentKeys=$key&ps=100"
$lines = @("Hallazgos de SonarQube: " + $i.total, "")
foreach ($x in $i.issues) {
  $file = $x.component -replace "^$key`:", ""
  $lines += ("[{0}] {1} | {2} | {3}:{4} | {5}" -f $x.severity, $x.type, $x.rule, $file, $x.line, $x.message)
}
$lines | Set-Content -Encoding UTF8 $out
Write-Host "Listo: $out"
