# Código activo sincronizado el 14 de diciembre de 2026

La base es `origin/main` en `b74484e94d06c508ab5ffe590add92f20484d6e8`.
Se incorporan exclusivamente diferencias de aplicación presentes en la copia
activa, sin desplegar ni modificar sus archivos.

## Cambios incorporados

- Pesaje SBH QA: reconocimiento de patentes alfanuméricas, reutilización de
  tickets con trazabilidad del registro original y validación de patente en PDF.
  La excepción depende de la política QA del backend; Terramar y SBH fuera de QA
  conservan el bloqueo de tickets usados y sus validaciones temporales.
- Despacho Terramar: identidad contractual desde `CITACION.PRO_NID`, coherencia
  con tarifa y ruta, sin completar el transportista físico desde la citación.
  Se conserva el fallback histórico desde la tarifa y la excepción de Servicio.
- Proformas: selección, filtros, transportista mensual y carpeta usan la
  identidad contractual; el cierre rechaza relaciones contradictorias.
- Traslado entre bodegas: la planificación guarda también el transportista
  contractual en `PRO_NID`.

Son ocho archivos de ejecución: `general_postgres.py`, `views.py`,
`traslado_bodegas.py` y los servicios `camion_patio_modalidad.py`,
`proforma_mensual.py`, `proforma_service.py`, `proforma_terramar.py` y
`ticket_pesaje.py`. Se integraron sus bloques sobre la base publicada.

El cierre New Jersey P3, su regla del último lote, validación P2, conciliación,
rutas e indicador P3/Estanque ya están en la base y se conservan. No se vuelven
a incorporar ni se reemplazan sus pruebas por versiones anteriores del servidor.

## Comparación con la copia activa

Los 595 archivos de código de aplicación comparados (`.py`, `.html`, `.js` y
`.css`, excluyendo pruebas y migraciones) coinciden tras normalizar finales de
línea. No queda una diferencia funcional de aplicación pendiente en ese conjunto.
Se revisaron 270 estáticos servidos: 169 coinciden con sus fuentes de aplicación
y 99 con la distribución de Django instalada, cuya versión está fijada en
`requirements.txt`. Los otros dos no tienen fuente ni referencias activas.

Se excluyen deliberadamente:

- `.env`, modificaciones locales de `.env.example` y `core/settings.py`: son
  configuración privada del entorno, destinos, rutas y controles del servidor.
  Los valores efectivos de flags como `QA_PESAJE_SBH` deben configurarse por
  entorno; el repositorio no fuerza la configuración de producción en el PC.
- Dos estáticos `transix-loader.css` y `transix-loader.js` presentes únicamente
  en el directorio recolectado: no tienen referencias en las fuentes activas.
- PDFs, logs, respaldos, datos operacionales, diagnósticos y evidencias.
- Un script visual local de planificación sugerida: no agrega comportamiento
  activo pendiente de sincronizar y depende de estáticos recolectados locales.

Las diferencias entre pruebas del servidor y Git no son diferencias de
ejecución. Se conservan las pruebas P3 publicadas y se agregan las regresiones
pertinentes de QA y transporte contractual, con datos sintéticos.

## Validación reproducible

```text
python -m apps.home.tests.run_produccion_sincronizada
```

El ejecutor usa configuración sintética, SQLite en memoria y tablas creadas
directamente desde los modelos. No ejecuta migraciones. Bloquea solicitudes
HTTP, HANA, ODBC, DI API y sockets, y usa directorios temporales para archivos.
Las pruebas SQL específicas de PostgreSQL se omiten en SQLite: su integración
con PostgreSQL queda fuera de esta validación, sin consultar la base activa.

Resultado focalizado: 377 pruebas, 369 correctas y 8 omitidas por requerir
PostgreSQL. Incluye las regresiones del parche QA, transporte contractual,
proformas, traslados y las 148 pruebas de P3/Estanque conservadas de la base.

La exploración ampliada de los módulos heredados
`test_ticket_pesaje_parser_fecha`, `test_iniciar_lote_proforma`,
`test_proforma_terramar_fase3` y `test_proforma_terramar_fase4` reproduce los
mismos 11 fallos y 13 errores al cargar en memoria el código de `b74484e`.
La comparación de los 24 resultados fallidos coincide exactamente: no se
cambia el código activo para corregirlos en esta sincronización. Corresponden
a contratos antiguos de pruebas (firmas, fechas y formatos), casos de proformas
y una consulta PostgreSQL ejecutada desde SQLite. La selección focalizada
incluye únicamente la clase de extracción PDF de ese módulo antiguo de pesaje;
las pruebas actuales de política por empresa cubren el comportamiento vigente.

Se corrige además una ruta de plantilla en `test_iniciar_proforma.py` para que
la prueba encuentre el repositorio tanto en desarrollo como en un worktree.

La sincronización no modifica esquemas, citaciones, SAP ni IIS.
