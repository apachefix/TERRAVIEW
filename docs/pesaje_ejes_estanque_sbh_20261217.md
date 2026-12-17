# MOP / pesaje por ejes en Despacho desde Estanque SBH

Base: `dd91fdc4eb4a98adb7891709250196c607d3960e`, que incluye transporte planificado y tarjeta unica de carga. Rama de desarrollo: `fix/pesaje-ejes-estanque-sbh`.

## Alcance acordado

Se reutiliza la consulta y asociacion del PDF MOP/EJES emitido por la romana. No se incorporan campos de digitacion manual ni se reemplaza el COM_SAL. El cambio permanece en desarrollo; no requiere migracion, flags QA ni reprogramar las citaciones existentes.

## Investigacion y causa

Se revisaron las referencias Git y los stashes de produccion y de las dos copias de desarrollo existentes. No hay stashes locales ni historial para `test_ticket_mop_despacho_sbh.py` o `ticket_mop.html` en esas referencias. No se aplico ningun stash. La implementacion reutilizable esta en `apps/home/views.py`, el panel ya incluido en `operacion_planta.html` y `test_ticket_mop_despacho_terramar.py`; su historial incluye `a2e96ca`, `ccae8fc` y `b62a402`.

La condicion autoritativa `es_pesaje_salida_mop_despacho_terramar` excluia toda empresa distinta de 1. Por ello la vista no mostraba MOP en SBH y la consulta/descarga tampoco lo admitia. Ademas, el buscador consultaba siempre QA de Terramar, aunque la citacion fuera de otra empresa.

## Diff funcional

- `apps/home/views.py`: habilita el mecanismo compartido para empresa 2 + DESPACHO + EST_SBH_CLIENTE mediante `aplica_inspeccion_inicio_carga`, con Pesaje Salida y ticket SAL. Mantiene la condicion existente para Terramar y la exclusion de Servicio.
- El buscador MOP recibe `empresa_id` de la citacion; sus llamadas existentes conservan empresa 1 como valor predeterminado. Un contexto QA de Terramar no habilita historicos SBH.
- Se conserva la misma interfaz, permiso Operador Romana, validacion de etapa activa y empresa, asociacion con COM_SAL congelado, persistencia en DATO_OPERACION, copia del PDF, descarga e idempotencia.
- `apps/home/tests/test_ticket_mop_despacho_sbh.py`: pruebas sinteticas nuevas con roles y empresas reales del modelo, QA desactivado y endpoints completos.
- `apps/home/tests/test_ticket_mop_despacho_terramar.py`: actualiza la exclusion antigua de todo SBH, explicita empresa en fixtures y contexto SAP QA sintetico en pruebas historicas. No se relajan reglas productivas.

La plantilla no cambia: su panel y botones existentes se activan al recibir `ticket_mop.requerido`. La finalizacion usa la misma condicion en el servidor. El codigo y la evidencia COM_SAL conservan su mecanismo actual de busqueda, previsualizacion, confirmacion y PDF.

## Validacion manual tras el despliegue posterior

1. Ingresar con Operador Romana, seleccionar empresa 2 y abrir la citacion que ya esta en Pesaje Salida. No se debe reprogramar ni repetir las etapas anteriores.
2. Mantener el COM_SAL confirmado si ya existe; de lo contrario usar Buscar / actualizar ticket, revisar el PDF y confirmar el ticket correcto.
3. Comprobar el panel Ticket MOP / Pesaje por Ejes. Usar Obtener Ticket MOP / Ejes con el PDF MOP o EJES de la misma patente disponible en la carpeta de romana.
4. Verificar nombre, tipo y diferencia respecto al COM_SAL, descargar el MOP y recargar la pantalla. La evidencia debe seguir asociada, sin duplicarse; el PDF COM_SAL debe seguir disponible.
5. Con COM_SAL valido y MOP asociado, Finalizar Pesaje Salida debe quedar habilitado. La accion de finalizar queda para el operador en su prueba manual.
6. Sin MOP, con otra patente, fuera de ventana productiva o sin permisos, el servidor debe conservar el bloqueo. Otro usuario solo puede consultar segun sus permisos vigentes.

La citacion productiva #40044/TLGR98 solo se consulta mediante SET TRANSACTION READ ONLY para comparar su huella antes y despues; las operaciones y los PDF de prueba se limitan a SQLite en memoria y carpetas temporales, con servicios externos bloqueados.

## Resultado de pruebas

- Suite focalizada y regresiones relevantes: 206 ejecutadas, 204 aprobadas y 2 omitidas por requerir PostgreSQL (concurrencia de carga). Incluye las 40 pruebas MOP (12 nuevas SBH y 28 de referencia), COM_SAL, seguridad, politicas por empresa, transporte e inspeccion/carga.
- Regresion ampliada: 311 ejecutadas; 295 aprobadas, 2 omitidas y 14 casos con fallo (15 aserciones fallidas y 2 errores, debido a subcasos).
- Los mismos 14 casos se ejecutaron en main limpio dd91fdc: reprodujeron exactamente 15 fallos y 2 errores. No se detectaron casos fallidos nuevos respecto de la base. Son fixtures/textos de pesaje y QA anteriores y dos fixtures incompletos de cierre/carga. No se modificaron esos modulos ajenos para esconder los fallos.
- Logs locales: tmp/tests_mop_validated.log, tmp/tests_mop_regression.log, tmp/tests_baseline_failures.log; comparacion: tmp/baseline_comparison.json.

Para reproducir las 40 pruebas MOP:

```powershell
python -B -m apps.home.tests.run_produccion_sincronizada apps.home.tests.test_ticket_mop_despacho_sbh apps.home.tests.test_ticket_mop_despacho_terramar
```

El ejecutor configura SQLite en memoria sin migraciones ni configuracion privada y bloquea las conexiones SAP, SQL Server, HTTP y sockets externos. En Windows requiere GTK/Pango en GTK_DLL_DIRECTORY y WEASYPRINT_DLL_DIRECTORIES; se uso C:\msys64\ucrt64\bin.

Verificacion de produccion antes/despues: SHA dd91fdc sin cambios; .env, web.config, credenciales, cambios locales, vistas y plantilla activos conservan sus huellas. #40044 permanece EN PROCESO, paso Pesaje Salida. La huella de sus registros coincide antes/despues: b65e9b8fd5c7123857ce35c6aeee325871a57c31cb69c627d96a9a0a95e458a5. No se desplego ni reciclo IIS; no se registraron avisos ni operaciones SAP.
