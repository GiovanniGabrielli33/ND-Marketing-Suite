# Historial de desarrollo — ND Marketing Suite (módulo de Marketing)

Equipo UND_08 (Grupo 2) · Gestión de Proyectos Informáticos 2026-II · Giovanni Gabrielli, Ailyn Strajilevich, Cristobal Muñoz y Martin Vera.
Cliente: NoonDalton (Product Owner: Max Kreimerman). Alcance de este repositorio: solo el área de Marketing.

## Cómo se versionó el proyecto

- **Del 13-ago al 13-oct** el código se desarrolló en forma local, con Docker Compose en el equipo de desarrollo, y no se usó git. Cada cambio se respaldó con una copia fechada de los archivos que se iban a modificar (carpeta `_backups/`, que no forma parte del repositorio; ver la tabla más abajo).
- **14-oct-2026**: al pedir el cliente el despliegue en línea para probar el Hito 3, el código se publicó en este repositorio. Los commits parten de esa fecha; este documento resume lo hecho antes. Desde aquí, el historial de cambios es el de git.

## Hitos y requerimientos

| Hito | Entrega | Requerimientos | Resultado |
|---|---|---|---|
| 1 · Anteproyecto | 03-sep | — | Informe de propuesta, cronograma, compilación y prueba del producto base entregado |
| 2 · Primer avance | 24-sep | RF-01, RF-07 | Ambiente local funcional (Docker, Keycloak, Firestore, LLM), libros y capítulos con IA, contenido con IA y lineamientos de marca |
| 3 · Segundo avance | 15-oct | RF-09, RF-02, RF-12 | Traducción, personalización por segmento y gestión de campañas, más el despliegue en línea para la prueba del cliente |
| 4 · Tercer avance | 05-nov | RF-08, RF-04, RF-05 | Pendiente |
| 5 · Cuarto avance | 26-nov | RF-11, RF-10, RF-06 | Pendiente |
| 6 · Entrega final | diciembre | RF-03 | Pendiente |

## Detalle por requerimiento (fechas del cronograma)

- **RF-01 Generación de contenido con IA** (15 al 23-sep). Agentes que generan artículo, newsletter, one-pager, whitepaper, posts para redes e infografía, desde un tema o desde un libro. Validaciones y reintentos sobre la salida del modelo; descarga en PDF; vista previa por tipo.
- **RF-07 Lineamientos de marca** (15 al 23-sep). Los lineamientos se aplican a todo lo que se genera con IA; detecta palabras prohibidas, incluidas formas flexionadas.
- **RF-09 Traducción y localización B2B** (25 al 28-sep; probado en la app el 02-oct). Traducción de capítulos y títulos con registro corporativo, sin traducir términos como ROI, KPI o lead; modo nueva versión o sobrescribir.
- **RF-02 Personalización por segmento** (28-sep al 05-oct). Variantes por industria, tamaño de empresa y cargo, hasta 5 segmentos por pedido. Se ajustó con 4 rondas de prueba con el modelo real el 05-oct (de 1,6 % a 61 % de oraciones adaptadas, con citas, enlaces y fechas protegidos). Limitación conocida: las variantes son borradores asistidos por IA y requieren revisión humana.
- **RF-12 Gestión de campañas** (05 al 14-oct). Campañas con objetivos numéricos, cronograma de hitos y contenido asociado (libros, capítulos, variantes y assets). API `/api/v1/campaigns` con 24 pruebas; flujo completo probado en la app real el 06-oct.

- **RF-11 Analítica de contenido** (28-oct, Hito 5). Métricas de desempeño de lo publicado: alcance (impresiones, alcance), interacción (clics, me gusta, comentarios, compartidos, con tasa de interacción y CTR) y leads. Como la app no publica sola en las redes (RF-08), las cifras se registran por publicación —a mano o importando el CSV que exportan las redes, asociando cada fila por id o por URL— y cada registro queda con su fecha para ver la evolución. Página *Analítica* con totales, evolución por día/semana/mes, desglose por canal y por campaña, ranking y publicadas sin métricas. Los objetivos de campaña (RF-12) cuya métrica es leads, impresiones, alcance, clics o interacciones toman su valor actual de la analítica. API `/api/v1/analytics`; 44 pruebas de la lógica de cálculo y 22 de los endpoints.

## Correcciones y robustez (06 al 08-oct)

- Deduplicación de jobs en tareas de generación, traducción y personalización.
- Corrección de errores 500 con datos reales de Firestore en Assets, Clientes, Propuestas y Plantillas, con pruebas de regresión.
- Importación de clientes por CSV: validación por fila y mensajes de error claros.
- Editor: estilos de encabezados, listas y citas; refinar con IA con vista previa y aceptación explícita.
- Corrección al editar un libro ya escrito, que sumaba un índice nuevo a los capítulos existentes.
- Coherencia entre capítulos (cada uno se escribe con el índice completo) y dashboard con datos reales.
- Enlaces directos desde campañas al asset o capítulo asociado.

## Despliegue (08-oct)

Docker Compose con Caddy como gateway y ngrok con dominio estático (`docker-compose.public.yml`), Keycloak para el login y una guía de prueba para el cliente.

## Respaldos previos al repositorio

| Fecha | Respaldo | Archivos | Cambio |
|---|---|---|---|
| 06-oct | `rf01` | 7 | Generación de contenido con IA (RF-01) |
| 06-oct | `pdf_capitulos` | 11 | PDF por capítulos |
| 06-oct | `pdf_titulo_idioma` | 4 | PDF: título e idioma |
| 06-oct | `revision_rf` | 2 | Revisión de requerimientos |
| 06-oct | `onepager` | 2 | One-pager |
| 07-oct | `editor_estilos` | 2 | Estilos del editor |
| 07-oct | `ia_dirigida` | 2 | IA dirigida (refinar) |
| 07-oct | `marca` | 3 | Lineamientos de marca |
| 07-oct | `deeplinks` | 3 | Enlaces directos desde campañas |
| 07-oct | `dashboard` | 3 | Dashboard |
| 07-oct | `book_edit_fix` | 9 | Corrección al editar un libro |
| 08-oct | `chapter_outline` | 2 | Índice de capítulos |
| 08-oct | `public_demo` | 5 | Despliegue público (demo) |

Total: 13 respaldos, 55 archivos.

## Mediciones al 14-oct-2026 (backend)

- 208 pruebas automáticas, todas en verde. Cobertura de 80,4 % por líneas (78,2 % en SonarQube, que cuenta también las ramas).
- SonarQube Community: deuda técnica 0,1 %, 0 vulnerabilidades, 0 % de duplicación, 5 code smells (expresiones regulares con backtracking costoso) y 3 bugs: 1 real en el endpoint de análisis SEO (RF-06, aún sin uso en la interfaz) y 2 inofensivos. Configuración y resultados en `_sonar/`.
- Complejidad ciclomática promedio de 3,3 (radon); 17 de 342 bloques superan 10.
- 14-oct: se corrigieron los 10 hallazgos de ruff (7 imports sin usar, 1 variable sin usar, 1 lambda y 1 nombre ambiguo) y se ajustó la CI (`.github/workflows/ci.yml`) para que ruff, las pruebas y la compilación del frontend se ejecuten de verdad.

## Pendiente

RF-08, RF-04 y RF-05 (Hito 4); RF-11, RF-10 y RF-06 (Hito 5); RF-03 (Hito 6). Mejoras identificadas: simular Firestore, Storage y Celery en las pruebas para subir su cobertura, simplificar las 5 expresiones regulares y corregir el endpoint de análisis SEO.
