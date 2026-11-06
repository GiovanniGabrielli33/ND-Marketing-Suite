<#
  RF-MKT-10 - Roles del flujo de aprobacion en Keycloak (realm nd-marketing).

  Crea (si no existen) los roles de realm redactor, revisor y aprobador y tres
  usuarios de prueba, uno por rol:
      rita.redactora  -> redactor
      ruben.revisor   -> revisor
      ana.aprobadora  -> aprobador

  Uso (desde cualquier carpeta, con los contenedores arriba: docker compose up -d):
      powershell -ExecutionPolicy Bypass -File scripts\keycloak\roles_aprobacion.ps1

  La contrasena de los usuarios de prueba se pide por teclado y no queda guardada.
  La del admin de Keycloak la toma el propio contenedor (KEYCLOAK_ADMIN_PASSWORD).
  Se puede correr varias veces: lo que ya existe no se duplica.
#>
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..\..")

$secure = Read-Host "Contrasena para los 3 usuarios de prueba" -AsSecureString
$plain  = [Runtime.InteropServices.Marshal]::PtrToStringAuto(
            [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure))
if ($plain.Length -lt 8) { throw "Usa al menos 8 caracteres." }

$sh = @'
set -e
K=/opt/keycloak/bin/kcadm.sh
R=nd-marketing
$K config credentials --server http://localhost:8080 --realm master \
   --user "$KEYCLOAK_ADMIN" --password "$KEYCLOAK_ADMIN_PASSWORD" >/dev/null

role() {
  if $K get "roles/$1" -r $R >/dev/null 2>&1; then
    echo "  rol $1: ya existia"
  else
    $K create roles -r $R -s "name=$1" -s "description=$2"
    echo "  rol $1: creado"
  fi
}

user() {
  id=$($K get users -r $R -q "username=$1" -q exact=true --fields id --format csv --noquotes)
  if [ -z "$id" ]; then
    $K create users -r $R -s "username=$1" -s enabled=true -s emailVerified=true \
       -s "firstName=$2" -s "lastName=$3" -s "email=$1@noondalton.test" >/dev/null
    echo "  usuario $1: creado"
  else
    echo "  usuario $1: ya existia (se actualiza la contrasena)"
  fi
  $K set-password -r $R --username "$1" --new-password "$KC_TEST_PW"
  $K add-roles -r $R --uusername "$1" --rolename "$4"
  echo "  usuario $1 -> rol $4"
}

echo "Roles:"
role redactor  "RF-MKT-10: escribe contenido y lo envia a revision"
role revisor   "RF-MKT-10: revisa el contenido enviado y lo pasa al aprobador o pide cambios"
role aprobador "RF-MKT-10: aprueba o rechaza el contenido revisado"
echo "Usuarios de prueba:"
user rita.redactora Rita Redactora redactor
user ruben.revisor  Ruben Revisor  revisor
user ana.aprobadora Ana Aprobadora aprobador
echo "Listo."
'@

$sh.Replace("`r", "") | docker compose exec -T -e "KC_TEST_PW=$plain" keycloak sh -s
if ($LASTEXITCODE -ne 0) { throw "kcadm termino con error ($LASTEXITCODE)." }
Write-Host ""
Write-Host "Entra a la app con cada usuario (cierra sesion antes para que el token traiga el rol)."
