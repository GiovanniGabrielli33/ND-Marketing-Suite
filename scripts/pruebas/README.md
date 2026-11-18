# Verificador de requerimientos (RF-MKT-01..12)

Script que ejercita la API real y reporta PASS / FAIL / WARN / SKIP por requerimiento.
Todo lo que crea lleva el prefijo `[TEST-RF]` y se borra al terminar.

## Uso (stack docker)

```bash
docker compose cp scripts/pruebas/verificar_requerimientos.py api:/tmp/verificar.py

# 1) Sin IA: rápido, no gasta tokens
docker compose exec api python /tmp/verificar.py --usuario <tu_usuario>

# 2) Con IA: gasta tokens de Gemini y demora varios minutos
docker compose exec api python /tmp/verificar.py --usuario <tu_usuario> --ia

# 3) RF-10 con roles (redactor / revisor / aprobador)
docker compose exec api python /tmp/verificar.py --usuario <tu_usuario> --roles
```

Las contraseñas se piden por `getpass`, o se leen de las variables de entorno
`ND_PASS`, `ND_PASS_RITA`, `ND_PASS_RUBEN`, `ND_PASS_ANA`.

## Flags

| Flag | Qué hace |
|------|----------|
| `--ia` | Incluye pruebas que llaman al LLM |
| `--ia-completo` | Además corre la orquestación completa (RF-03) |
| `--roles` | Flujo de 3 usuarios (RF-10) |
| `--solo RF-04,RF-12` | Solo esos requerimientos |
| `--usuario`, `--usuario-b` | Usuario principal y segundo usuario (aislamiento entre cuentas) |
| `--base`, `--keycloak` | URLs de la API y de Keycloak |
| `--token`, `--token-b`, `--tokens-roles` | Usar tokens ya emitidos en vez de login |
| `--reporte` | Ruta del JSON de salida (`reporte_rf.json`) |
| `--verbose` | Detalle de cada request |

Código de salida distinto de 0 si hay algún FAIL.
