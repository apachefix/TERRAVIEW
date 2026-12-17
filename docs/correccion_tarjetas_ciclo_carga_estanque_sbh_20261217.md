Correccion pendiente de revision: tarjetas de Ciclo de Carga / Despacho

Copia de desarrollo: C:/Producción/TERRAVIEW_DESARROLLO/fix-ciclo-carga-sbh-20261217.
Rama local: fix/ciclo-carga-estanque-sbh. Base productiva: f7340f17862e111929d289641a2cc22ea4aa6807.
No se publica en main ni se despliega hasta la revision del usuario. No se recicla IIS.

Causa y revision de Git

Se busco el ajuste en el historial completo disponible de operacion_planta.html y views.py, y se compararon las versiones d03144d, sus padres, b74484e y el codigo activo. Tambien se reviso el historial de la otra copia TERRAVIEW_GIT.

El proceso generico de carga/trasvasije/patio viene de b5b31d9 (Flujo despacho completo). d03144d (Respaldo_14_septiembre) agrego la carga por estanque, el resumen del acuerdo y el indicador canonico de este flujo, pero mantuvo el bucle de procesos genericos fuera de esa condicion. El payload quita carga de ese bucle cuando ya se representa por estanque, pero conserva trasvasije y patio_linea_ferrea. La plantilla termina representando la carga fisica mas esas dos tarjetas.

No se encontro en el historial disponible una condicion posterior que ocultara esas dos tarjetas para EST_SBH_CLIENTE. La logica del bloque ya estaba en d03144d y sigue en el codigo activo. El despliegue f7340f1 de transporte no modifico esta plantilla. Por eso no se atribuye el problema a una eliminacion de condicion en ese ultimo despliegue.

La cobertura anterior verificaba carga_por_estanque.html por separado; no detectaba las tarjetas adicionales que operacion_planta.html renderizaba despues del include.

Alcance y diff

Se usa paso.es_inspeccion_estanque_sbh, que el servidor construye con aplica_inspeccion_inicio_carga: empresa 2, tipo DESPACHO y SC_NID.SE_CCODIGO = EST_SBH_CLIENTE. No se compara el nombre visible del flujo.

En operacion_planta.html, el contenedor y el bucle de tarjetas genericas se renderizan solo cuando ese indicador es falso. La carga por estanque sigue utilizando su include original y su grilla responsive propia, sin dejar una grilla de tres columnas vacia. No se cambia CSS ni JavaScript.

Se conservan el resumen del acuerdo, warehouse_code como fuente del titulo CARGA DESDE, selector punto/bomba, iniciar/finalizar carga y Enviar siguiente etapa. No se fija TK05. No se cambian la distribucion, los endpoints ni la regla de avance: esta ya exige finalizar todas las cargas fisicas por estanque y no depende de las tarjetas genericas. La compatibilidad de datos historicos de trasvasije/patio se conserva.

Archivos modificados:

- apps/templates/home/CITACION/operacion_planta.html: condicion de presentacion y alcance del contenedor.
- apps/home/tests/test_ciclo_carga_estanque_tarjeta_unica.py: seis pruebas nuevas del render completo, controles y avance.
- Este documento.

Validacion

Antes del cambio, las seis regresiones nuevas reproducen cuatro fallos: la pagina renderiza carga, trasvasije y patio cuando debe mostrar solo carga. Tras la correccion, la suite de carga por estanque, inspeccion previa y resumen operacional contiene 53 pruebas: 51 correctas y 2 omitidas por requerir PostgreSQL para concurrencia.

Se probo la plantilla principal completa, no solo el include:

- Flujo EST_SBH_CLIENTE de empresa 2: una tarjeta CARGA DESDE TK05, resumen Acuerdo SAP 412, selector y controles conservados.
- Otro TK guardado (TKMX01): titulo dinamico correcto, sin depender de TK05.
- Otro nombre visible con el mismo codigo: conserva la restriccion.
- Codigos TRASVASIJE_CLIENTE y BODEGA_PATIO_CLIENTE, o empresa 1 aunque coincida el nombre/codigo: conservan trasvasije y linea ferrea.
- Modo de lectura: solo carga y sin botones de accion.
- Carga aun pendiente: no avanza aunque terminen los genericos.
- Carga finalizada: boton siguiente habilitado y POST real del flujo avanza a Pesaje Salida aunque los genericos sigan en proceso.

Todas las operaciones se ejecutaron en SQLite en memoria con datos sinteticos y red HTTP/SAP/HANA/ODBC/DI API bloqueada por el ejecutor existente. No se dispararon avisos ni operaciones reales.

Comando reproducible desde esta copia de desarrollo:

    python -B -m apps.home.tests.run_produccion_sincronizada apps.home.tests.test_ciclo_carga_estanque_tarjeta_unica apps.home.tests.test_carga_por_estanque_sbh apps.home.tests.test_inspeccion_inicio_carga_sbh apps.home.tests.test_resumen_carga_operacional

En este servidor se uso el Python ya instalado de C:/Producción/TERRAVIEW/venv/Scripts/python.exe y GTK_DLL_DIRECTORY/WEASYPRINT_DLL_DIRECTORIES=C:/msys64/ucrt64/bin solo para el proceso de pruebas.

Evidencias: tmp/ciclo_tarjeta_antes.log, tmp/ciclo_tarjeta_despues.log. Diff portable: tmp/ciclo_carga_estanque_sbh.patch. git diff --check correcto.

Caso productivo #40044

Se consulto exclusivamente en transacciones SET TRANSACTION READ ONLY. Se confirmaron codigo EST_SBH_CLIENTE, acuerdo 412 (AbsID 3931), TK05 y 27 MT de articulo 980054 en la distribucion local. El estado EN PROCESO y los registros de la citacion, datos operacionales, etapas y logs conservaron la misma huella al terminar: b6bc3dadccc47072944a1d666da9584b8bc6fd666214b105a8974da2de34281b. No se llamaron endpoints de avance sobre #40044. Produccion permanece en f7340f17862e111929d289641a2cc22ea4aa6807 con sus cambios locales anteriores.
