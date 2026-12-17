Correccion de transporte planificado: Despacho desde Estanque SBH (empresa 2)

Rama: `fix/transporte-ingreso-estanque-sbh`.
Copia aislada de desarrollo: `C:/Producción/TERRAVIEW_DESARROLLO/fix-transporte-sbh-20261216`.
Base: `96258c5ca29c561c9a4ee7116fba69a9acbec567`.
No se desplego, no se reciclo IIS y no se modifico el repositorio activo.

Diagnostico productivo de solo lectura, 16 de diciembre de 2026

Se consultaron modelos bajo `SET TRANSACTION READ ONLY`, sin invocar el buscador HTTP (que registra auditoria), endpoints de ingreso ni integraciones.

| Registro | Valor persistido |
|---|---|
| Planificacion 1465 | Empresa 2, DESPACHO, sin archivar; la cabecera PLANIFICACION no tiene columna propia de modalidad |
| Citacion 40044 | Despacho Programado; secuencia EST_SBH_CLIENTE; habilitada; no archivada; no arribada |
| Detalle operacional 1494 | CDO_CINF_24HRS = Terramar |
| Detalle despacho 653 | CDD_CPATENTE = TLGR98; CDD_CTRANSPORTE_A_CARGO = NULL |
| Condicion entrega, detalle 653 | CDD_CCONDICION_ENTREGA = Terramar; no se utiliza como fuente de modalidad |
| Ingreso y avance | Sin camion asociado, trazas de ingreso, etapas ni logs de Operacion Planta |

La consulta final devolvio los mismos valores. No se repararon ni actualizaron los registros reales. La #40044 permanece pendiente para la prueba manual; el parche aun no esta desplegado en produccion.

Causa y rastreo

1. La configuracion por camion de etapa 0 SBH viaja en `inf_24hrs`. El JavaScript de `_etapa0_recepcion_scripts.html` conserva ese valor en los borradores.
2. `CREAR_PLANIFICACION_CITACION` llama primero a `guardar_detalle_operacional_citacion`, que lo persiste en `CITACION_DETALLE_OPERACIONAL.CDO_CINF_24HRS`, asociado por CI_NID a la citacion de la planificacion correspondiente.
3. Llama despues a `guardar_detalle_despacho_citacion`. La implementacion base de sap_despacho no asigna `CDD_CTRANSPORTE_A_CARGO`. El complemento que lo asignaba era exclusivo de Despacho Terramar, empresa 1. Para SBH quedaba NULL aunque la fuente planificada estuviera guardada.
4. `_datos_planificacion_despacho_sbh` leia exclusivamente CDD_CTRANSPORTE_A_CARGO. Por eso `_payload_planificacion_estado_camion` enviaba transporte_a_cargo vacio; navigation.html lo mostraba como guion.
5. `estado_camion_registrar_ingreso_despacho_sbh` consume el mismo lector y entrega el valor vacio a `exigir_modalidad_transporte`; se produce MODALIDAD_TRANSPORTE_INVALIDA antes de crear el ingreso.

El dato no se pierde en el guardado original de la seleccion. Falta copiarlo al detalle de despacho y falta recuperarlo al leer una citacion pendiente anterior. CDD_CCONDICION_ENTREGA coincidente no demuestra la modalidad y no se usa para resolverla.

Cambio

`apps/home/views.py` agrega un resolvedor compartido, limitado a empresa 2 / DESPACHO. Una seleccion valida de CDD_CTRANSPORTE_A_CARGO prevalece. Si falta una seleccion valida, lee la fuente persistida CDO_CINF_24HRS de esa misma citacion y empresa, aceptando unicamente TERRAMAR o CLIENTE. No usa condicion entrega, transportista, nombre de secuencia ni valores por defecto.

El guardado SBH copia esa fuente al detalle cuando este carece de una seleccion valida. La lectura compartida recupera las citaciones pendientes anteriores sin reprogramarlas ni escribir al consultar. El payload del modal y la validacion de ingreso usan ese mismo valor efectivo. La consulta directa a la fuente evita utilizar una relacion en cache anterior al guardado.

La validacion sigue bloqueando el ingreso si ambas fuentes estan vacias o son invalidas. El valor enviado por el navegador no sustituye la modalidad persistida. No hay cambios de esquema ni migraciones.

Se conserva el circuito existente: registro de llegada en patio pendiente de asociacion y derivacion oficial al Asistente de Despacho; no se asocia ni avanza automaticamente la citacion. Las pruebas encadenan ambos endpoints y verifican que la modalidad del camion se conserve durante la derivacion. No se modifica el momento de envio de avisos.

Archivos

- `apps/home/views.py`: copia al guardar y lectura efectiva compartida.
- `apps/home/tests/test_estado_camion_transporte_planificado_sbh.py`: ocho regresiones con filas reales sinteticas, endpoints reales y opcion de verificar el renderer del modal en Chrome.
- `apps/home/tests/test_planificacion_despacho_sbh_persistencia.py`: refuerza la creacion completa de cuatro citaciones; guarda el detalle operacional real y comprueba las columnas CDO y CDD para ambas modalidades.
- Este documento.

Pruebas

Los ejecutores usan SQLite en memoria, configuracion sintetica, directorios temporales y barreras para HTTP, SAP/HANA/ODBC/DI API y sockets. Los avisos de las pruebas existen solo como filas SQLite desechables. Chrome se ejecuta sin interfaz sobre un archivo temporal, con CSP sin conexiones y resolucion de hosts bloqueada; se captura el HTML del renderer real de navigation.html y no se confirma el boton.

- Antes del cambio: las nuevas regresiones reproducen cuatro fallos (copia TERRAMAR/CLIENTE y recuperacion del pendiente para ambos valores).
- Final: 11/11 pruebas correctas; incluye las ocho nuevas y las tres de persistencia de planificacion, con cuatro verificaciones de contenido del modal en Chrome. Se cubren valores validos contradictorios entre fuentes, campo vacio/NULL/espacios, fuente ausente/invalida y condicion entrega presente sin seleccion de transporte.
- Revision ampliada: 49 pruebas, 47 correctas y 2 fallos heredados. Ambos se reprodujeron sobre views.py original: una URL de notificacion ahora incluye evento=asistente_despacho, y una prueba busca un campo en la plantilla padre aunque esta separado en un include. No se modificaron esos comportamientos ni pruebas ajenas al defecto.
- `git diff --check` correcto.

Comando reproducible desde esta copia de desarrollo, con el Python del entorno instalado:

```powershell
$env:GTK_DLL_DIRECTORY = 'C:\msys64\ucrt64\bin'
$env:WEASYPRINT_DLL_DIRECTORIES = 'C:\msys64\ucrt64\bin'
$env:TV_TEST_MODAL_CHROME = '1'
& 'C:\Producción\TERRAVIEW\venv\Scripts\python.exe' -B -m apps.home.tests.run_produccion_sincronizada apps.home.tests.test_estado_camion_transporte_planificado_sbh apps.home.tests.test_planificacion_despacho_sbh_persistencia
```

TV_TEST_CHROME permite indicar otra ruta de Chrome. Sin TV_TEST_MODAL_CHROME=1 se ejecutan las mismas pruebas de servidor sin iniciar el navegador.

Evidencias locales: `tmp/transporte_sbh_before.log`, `tmp/transporte_sbh_regresion.log`, `tmp/transporte_sbh_heredadas_base.log` y `tmp/transporte_sbh_final.log`. Parche portable: `tmp/fix-transporte-ingreso-estanque-sbh.patch`.
