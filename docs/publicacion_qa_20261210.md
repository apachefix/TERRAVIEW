# Alcance Git de la ronda QA — 10 de diciembre de 2026

Entrega para continuar desarrollo desde `origin/main`. No incluye despliegue, reinicio IIS, migración operacional ni contabilización SAP real.

## Copias y ramas revisadas

| Copia | Resultado |
| --- | --- |
| `C:\Producción\TERRAVIEW` | Copia activa de QA, rama original `desarrollo/catalogo-recepcion-terramar`, HEAD inicial `e306045`. Contiene código/pruebas de diciembre sin commit. |
| `C:\Producción\TERRAVIEW_GIT` | Mismo remoto TerraView, HEAD `a5f5422`; cambios locales de octubre en planificación proveedor/OC SBH, tickets, interfaz y configuración IIS. Se conservan fuera de esta entrega. |
| `C:\Producción\TERRAVIEW_ELIMINAR` | Remoto distinto: `bkterramar/TRANSIX_V1`, rama histórica `feature/operacion-planta`, HEAD `b62a402`; no se integra. |
| `C:\Producción` | Git antiguo de TerraView en `a5f5422`, con archivos ausentes en su raíz. No es la copia QA ni se publican sus borrados. |
| `tmp/sap-empresa-baseline` | Fuentes de comparación, sin `.git` propio; no es otra rama activa. |

Remoto confirmado mediante Git y API de GitHub: `https://github.com/apachefix/TERRAVIEW.git`, rama predeterminada `main`. Tras fetch, base remota `16501ea7bfa09b58e74804240b70102e0c4de76a`; el único commit pendiente en la línea activa era `e306045d3767d62d37f644881bec5d674e4b93c1`, aislamiento de SAP/HANA por empresa. Se incluye ese commit por ser dependencia de la ronda. `reconciliacion-20261004` ya está en la historia de main. El commit `edd6f50` de `respaldo/main-antes-de-limpiar` contiene archivos generados y queda fuera.

GitHub consultado con permisos administrativos: cero workflows, cero webhooks, cero deployments, sin reglas de protección/rulesets para main. No se encontró automatización de despliegue asociada al push. No se modificó configuración de hosting.

## Código incluido

- Aislamiento SAP/HANA por empresa y guardias QA, con su documentación y pruebas.
- Estanque SBH: cierre sin apertura con lote automático solo cuando el artículo SAP lo exige al ingresar; cantidad completa, código reservado estable, conciliación de reintentos y validación del documento definitivo. La SUI opcional se limita al muestreo en patio con apertura explícitamente desactivada; Calidad en Planta conserva su obligación.
- New Jersey: apertura P1 con varias filas, cantidades fijas en MT, confirmación común persistida de SUI, reservas, envío durable/idempotente, conciliación de resultado incierto y traslado P3 de los lotes confirmados. Una diferencia de peso P1/P3 sigue bloqueada para regularización; no se inventa una distribución.
- Tickets: elección/revisión por patente y tipo solo para QA SBH validado, con token de confirmación e integridad del PDF. Se corrigió además la vía antigua de históricos SBH que aceptaba la bandera en PROD. Pruebas de fechas, ciclos, lectura sin recursión y entrada de Servicio.
- Catálogo Recepción Terramar: búsqueda acotada en SAP, validación por empresa, materialización transaccional y selección común en alta/edición. Se conserva el código local `500034`; las pruebas de ampliación por grupo ahora usan el código sintético `599999`, fuera de la lista fija. No se habilita el grupo sintético 103 en configuración real.
- Regresiones relacionadas de asociación de patio, notificaciones y tarjeta de Guardia Terramar. Los SQL de campana incluidos son scripts de revisión, sin ejecución operacional.
- Configuración de desarrollo sin secretos, ejecutores reproducibles desde el clon, documentación local y exclusiones de artefactos generados.

Los ejecutores conservan SQLite en memoria y bloqueo de HTTP/HANA/DI/ODBC. Se corrigió la creación de tablas antes de discovery en el ejecutor de catálogo y se eliminó la dependencia del `core/settings.py` y `.env` privados. El entorno sintético existe únicamente en `apps/home/tests`, con hosts `.invalid`; no se importa desde la aplicación operacional. El navegador acepta ChromeDriver instalado mediante variable de entorno.

## Fuera de Git y conservado localmente

`.env`, respaldos de entorno, credenciales JSON, `core/settings.py`, dumps, logs, tickets/PDF, adjuntos/expedientes, `reportes`, capturas y trazas, `tmp` y fuentes baseline, metadatos Selenium, GTK/venv/staticfiles y respaldos de servidor. No se borraron ni descartaron cambios locales.

También quedan fuera `docs/investigacion_tecnica_proformas.md` (investigación de noviembre), `docs/sql/diagnostico_ent_servicio_39728.sql` (diagnóstico puntual operacional) y `apps/home/tests/browser_planificacion_sugerida.py` (validación visual anterior sin cambios de implementación en esta entrega). Las otras copias y ramas conservan íntegro su trabajo.

Las capturas enlazadas en los informes QA originales se mantienen como evidencia local regenerable; no se publican resultados operacionales ni binarios del servidor. Consultar [desarrollo local](desarrollo_local.md) para repetir las validaciones.

## Validación de la entrega

| Comprobación | Resultado |
| --- | --- |
| Ejecución conjunta sin `.env` ni `core/settings.py` privados | 421 pruebas: 418 aprobadas y 3 omitidas por SQL exclusivo de PostgreSQL; cero fallos/errores. Se repitió sobre una exportación limpia del índice con el mismo resultado. |
| Suites específicas | New Jersey 127/127, aislamiento SAP 105/105, catálogo 40/40; correcciones 149 ejecutadas con 3 omitidas. |
| Navegador New Jersey SUI/MT | Un recorrido aprobado con Chrome, Django local y SQLite desechable. |
| Integración con origin/main | La línea QA ya desciende de la base remota obtenida; integración sin conflictos ni pérdida de trabajo remoto. |
| `git diff --check` | Sin errores. |

La ejecución conjunta es reproducible con `venv/Scripts/python.exe -m apps.home.tests.run_ronda_qa`. La comprobación sin configuración privada detectó una dependencia previa de fixtures SAP en el entorno del servidor; los ejecutores ahora construyen un entorno sintético explícito y no usan ese respaldo. Se corrigió también la prueba del catálogo que confundía un código fijo ya aprobado con un código nuevo sujeto a grupos.

No se validaron SAP/HANA reales ni concurrencia entre procesos PostgreSQL. Las tres pruebas omitidas corresponden a lectura de campana y compilación de SQL de recuperación en PostgreSQL. Los avisos de Fontconfig y fechas sin zona de fixtures heredados no hicieron fallar las pruebas. Los registros completos quedan localmente en `tmp/publish_*.log`.
