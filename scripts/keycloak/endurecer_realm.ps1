<#
  Endurecimiento del realm nd-marketing (auditoría de seguridad, notas de Keycloak).

    1. nd-frontend exige PKCE con S256: un código de autorización robado no sirve
       sin el code_verifier que solo tiene el navegador que inició el login.
    2. admin-cli del realm nd-marketing ya no acepta usuario + contraseña directo
       (password grant): el endpoint de token no sirve para probar contraseñas.
       kcadm sigue funcionando porque inicia sesión en el realm master.

  Uso (con los contenedores arriba: docker compose up -d):
      powershell -ExecutionPolicy Bypass -File scripts\keycloak\endurecer_realm.ps1

  Se puede correr varias veces. El realm versionado del repo
  (keycloak/import/realm-nd-marketing.json) ya trae estos valores para instalaciones
  nuevas; este script los aplica al realm que ya existe en tu Keycloak.
#>
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..\..")

$sh = @'
set -e
K=/opt/keycloak/bin/kcadm.sh
R=nd-marketing
$K config credentials --server http://localhost:8080 --realm master \
   --user "$KEYCLOAK_ADMIN" --password "$KEYCLOAK_ADMIN_PASSWORD" >/dev/null

client_id() {
  $K get clients -r $R -q "clientId=$1" --fields id --format csv --noquotes
}

FRONT=$(client_id nd-frontend)
[ -n "$FRONT" ] || { echo "No existe el cliente nd-frontend"; exit 1; }
$K update "clients/$FRONT" -r $R -s 'attributes."pkce.code.challenge.method"=S256'
echo "  nd-frontend: PKCE S256 obligatorio"

CLI=$(client_id admin-cli)
[ -n "$CLI" ] || { echo "No existe el cliente admin-cli"; exit 1; }
$K update "clients/$CLI" -r $R -s directAccessGrantsEnabled=false
echo "  admin-cli (realm $R): password grant desactivado"

echo "Comprobacion:"
$K get "clients/$FRONT" -r $R --fields 'clientId,attributes(pkce.code.challenge.method)'
$K get "clients/$CLI" -r $R --fields clientId,directAccessGrantsEnabled
echo "Listo."
'@

$sh.Replace("`r", "") | docker compose exec -T keycloak sh -s
if ($LASTEXITCODE -ne 0) { throw "kcadm termino con error ($LASTEXITCODE)." }
Write-Host ""
Write-Host "Cierra sesion en la app y vuelve a entrar para comprobar que el login sigue funcionando."
