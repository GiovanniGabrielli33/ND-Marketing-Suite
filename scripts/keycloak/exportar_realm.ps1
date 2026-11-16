<#
  Respaldo de la configuración de Keycloak (realm nd-marketing) en el repo.

  Exporta el realm SIN usuarios ni contraseñas (export parcial de Keycloak:
  ajustes del realm, clientes, roles y grupos; los secretos salen enmascarados)
  a  keycloak\realm-nd-marketing.raw.json  para revisarlo antes de versionarlo.

  Uso (con Docker corriendo), desde cualquier carpeta:
      powershell -ExecutionPolicy Bypass -File scripts\keycloak\exportar_realm.ps1
#>
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..\..")

$sh = @'
set -e
K=/opt/keycloak/bin/kcadm.sh
$K config credentials --server http://localhost:8080 --realm master \
   --user "$KEYCLOAK_ADMIN" --password "$KEYCLOAK_ADMIN_PASSWORD" >/dev/null
$K create realms/nd-marketing/partial-export -q exportClients=true -q exportGroupsAndRoles=true -o > /tmp/realm.json
grep -q '"realm"' /tmp/realm.json
echo "Exportado: $(wc -c < /tmp/realm.json) bytes"
'@

$sh.Replace("`r", "") | docker compose exec -T keycloak sh -s
if ($LASTEXITCODE -ne 0) { throw "El export fallo ($LASTEXITCODE)." }
New-Item -ItemType Directory -Force keycloak | Out-Null
docker compose cp keycloak:/tmp/realm.json keycloak/realm-nd-marketing.raw.json
if ($LASTEXITCODE -ne 0) { throw "No se pudo copiar el archivo desde el contenedor." }
Write-Host "Listo: keycloak\realm-nd-marketing.raw.json"
