# Analisis SonarQube del backend (Community Build en Docker).
# Uso:  powershell -ExecutionPolicy Bypass -File .\_sonar\ejecutar_sonar.ps1
$ErrorActionPreference = "Continue"
$root = Split-Path -Parent $PSScriptRoot
$out  = Join-Path $PSScriptRoot "resultados_sonar.txt"
$key  = "nd-marketing-backend"
$base = "http://localhost:9000"

docker version *> $null
if ($LASTEXITCODE -ne 0) { Write-Host "Docker no esta corriendo. Abre Docker Desktop y vuelve a ejecutar."; exit 1 }

docker network inspect sonarnet *> $null
if ($LASTEXITCODE -ne 0) { docker network create sonarnet | Out-Null }
docker rm -f sonarqube *> $null

Write-Host "Levantando SonarQube (la primera vez descarga cerca de 1 GB)..."
docker run -d --name sonarqube --network sonarnet -p 9000:9000 -e SONAR_ES_BOOTSTRAP_CHECKS_DISABLE=true sonarqube:community | Out-Null
if ($LASTEXITCODE -ne 0) { Write-Host "No se pudo iniciar el contenedor (puerto 9000 ocupado?)."; exit 1 }

Write-Host "Esperando a que arranque (1 a 3 minutos)..."
$up = $false
for ($n = 0; $n -lt 90; $n++) {
  try { $s = Invoke-RestMethod "$base/api/system/status"; if ($s.status -eq "UP") { $up = $true; break } } catch { }
  Start-Sleep -Seconds 5
}
if (-not $up) { Write-Host "SonarQube no arranco. Mira: docker logs sonarqube"; exit 1 }

$tok = $null
try {
  $adm = @{ Authorization = "Basic " + [Convert]::ToBase64String([Text.Encoding]::ASCII.GetBytes("admin:admin")) }
  $tok = (Invoke-RestMethod -Method Post -Headers $adm -Uri "$base/api/user_tokens/generate?name=gpi-$(Get-Random)").token
} catch { }
if (-not $tok) {
  Write-Host ""
  Write-Host "No pude crear el token solo. Hazlo a mano:"
  Write-Host "  1) Abre $base (usuario admin, clave admin; te pide cambiar la clave)"
  Write-Host "  2) Arriba a la derecha: tu usuario > My Account > Security > Generate Token (tipo User)"
  $tok = Read-Host "  3) Pega aqui el token"
}
$h = @{ Authorization = "Basic " + [Convert]::ToBase64String([Text.Encoding]::ASCII.GetBytes("${tok}:")) }

Write-Host "Analizando el backend..."
docker run --rm --network sonarnet -e SONAR_HOST_URL="http://sonarqube:9000" -e SONAR_TOKEN="$tok" -v "${root}:/usr/src" sonarsource/sonar-scanner-cli "-Dproject.settings=/usr/src/_sonar/sonar-project.properties" "-Dsonar.qualitygate.wait=true"

try { $null = Invoke-RestMethod -Headers $h -Uri "$base/api/components/show?component=$key" } catch { Write-Host "El analisis no se completo. Revisa los mensajes de arriba."; exit 1 }

$lines = @("SonarQube Community - $key - " + (Get-Date -Format "yyyy-MM-dd HH:mm"), "")
$keys = "ncloc","coverage","line_coverage","branch_coverage","sqale_index","sqale_debt_ratio","code_smells","bugs","vulnerabilities","security_hotspots","complexity","cognitive_complexity","duplicated_lines_density","software_quality_maintainability_remediation_effort","software_quality_maintainability_debt_ratio","software_quality_maintainability_issues"
foreach ($k in $keys) {
  try {
    $x = Invoke-RestMethod -Headers $h -Uri "$base/api/measures/component?component=$key&metricKeys=$k"
    $mm = $x.component.measures
    if ($mm) { $lines += ("{0} = {1}" -f $k, $mm[0].value) }
  } catch { }
}
$lines += ""
try {
  $i = Invoke-RestMethod -Headers $h -Uri "$base/api/issues/search?componentKeys=$key&ps=1&facets=types,severities"
  $lines += ("issues_total = " + $i.total)
  foreach ($f in $i.facets) { foreach ($v in $f.values) { $lines += ("{0}:{1} = {2}" -f $f.property, $v.val, $v.count) } }
} catch { }
$lines | Set-Content -Encoding UTF8 $out

Write-Host ""
Write-Host "Listo. Resultados en: $out"
Write-Host "Panel para capturar: $base/dashboard?id=$key"
Write-Host "Cuando termines: docker rm -f sonarqube"
