# Aislamiento SAP/HANA por empresa

Cambio local en `desarrollo/aislamiento-sap-empresa`. No se modificaron IIS, `.env`, `core/settings.py`, bases operativas ni servidores SAP. Las pruebas usan SQLite desechable y bloquean HTTP, HANA, DI API y conexiones externas.

## Destinos y configuración existente

La configuración local existente declara `SAP_ENVIRONMENT=PROD`, `SAP_TERRAMAR_COMPANY_DB=SBOTERRACHILE` y `SAP_SBH_COMPANY_DB=SBO_TST_SBH_USD`. Las variables antiguas de HANA y diagnóstico también identifican `SBO_TST_SBH_USD` como QA de SBH. **El nombre confirmado es `SBO_TST_SBH_USD`**; no `SBH_TST` ni `SHB_TST`. Esta confirmación proviene de archivos de configuración, sin consultar la citación real #39766 ni conectar a SAP.

| Empresa | Ambiente SAP efectivo actual | Sociedad |
| --- | --- | --- |
| 1, Terramar Chile | PROD | `SBOTERRACHILE` |
| 2, Aceites SBH | QA | `SBO_TST_SBH_USD` |

`sap_config.py` resuelve el ambiente desde `SAP_TERRAMAR_ENVIRONMENT` o `SAP_SBH_ENVIRONMENT`. Si falta esa variable, clasifica la sociedad ya configurada de esa misma empresa. Un destino desconocido o incompatible produce un error; nunca se utiliza `SAP_ENVIRONMENT` global para enrutar.

La misma guardia protege lecturas y escrituras. Los nombres esperados tienen valores predeterminados tomados de la configuración central anterior. Se pueden registrar sociedades validadas mediante `SAP_<EMPRESA>_QA_COMPANY_DB` / `SAP_<EMPRESA>_PROD_COMPANY_DB`, sin cambiar código. Una sociedad conocida de otra empresa o ambiente se rechaza.

## Recorridos auditados

| Recorrido | Fuente del contexto | Resolución aplicada |
| --- | --- | --- |
| Service Layer de recepción, despacho, PROSESA, New Jersey y transferencia | `citacion.EP_NID_id` y validación del flujo | `load_config(empresa_id)` tanto en GET como POST/PATCH; cada cliente mantiene su propia `requests.Session` |
| HANA, incluyendo fecha SAP, POR1, acuerdos, maestros, lotes, existencias, correlativos y conciliación OPDN/ODRF | Empresa del documento; helpers exclusivamente SBH reciben empresa 2 explícita | `_rows` / `_first_row` → `_connect_hana(empresa_id)`; host, credenciales y `SET SCHEMA` de esa empresa |
| DI API de Proformas | `proforma.EP_NID_id` | Configuración DI por empresa y comprobación de `CompanyDB` realmente conectada |
| APIs sin documento | Empresa validada por `_empresa_sap_request` / `Verificar_empresa` y permisos | Se exige contexto autorizado. Cuando se proporciona `citacion_id`, se obtiene la empresa de esa citación y se valida acceso, aunque la sesión indique otra empresa |
| Callback post-Calidad y reintentos sin sesión | Citación recuperada por ID | Se vuelve a resolver desde el documento; no se requiere sesión web |
| Sincronización de transportistas | `empresa_id` explícita del comando | Se valida sociedad y se pasa la empresa a HANA |
| Diagnósticos CLI | `--empresa` obligatorio; diagnóstico de una citación usa su empresa | Sin compañía global por omisión |

SBH requiere sus propios `SAP_SBH_SL_*` y `SAP_SBH_HANA_*`. La ausencia de un parámetro bloquea la operación antes de conectar. No hereda URL, usuario o contraseña de Terramar. Para conservar la compatibilidad de Terramar se permiten sus parámetros globales anteriores de conexión cuando faltan los parámetros `SAP_TERRAMAR_*`; la sociedad siempre corresponde a Terramar.

Los intentos de ingreso SBH conservan una identidad de destino sin secretos en `preparacion.destino_sap`, incluida en la huella de confirmación. Creación, lectura posterior, cierre y conciliación comprueban esa identidad. Los despachos conservan identidad en su JSON local; las bitácoras SAP existentes se comprueban antes de consultar o reutilizar documentos. Si cambia el destino, se exige conciliación en la sociedad original. Un ingreso histórico sin identidad de destino requiere conciliación explícita; no se adopta automáticamente en otra sociedad. No hay migración de DocEntry entre QA y PROD.

## Botones, flags, endpoints y efectos

Las rutas de esta tabla son locales de TerraView. Todos los controles conservan además las comprobaciones de permisos, empresa, flujo y etapa. “QA” significa el ambiente SAP efectivo de la empresa del documento.

| Botón / control | Flujo | Flag | Ambiente | Endpoint y efecto |
| --- | --- | --- | --- | --- |
| Preview de borradores de despacho, en planificación | Despacho SBH con carga operacional | `SAP_DESPACHO_PREVIEW_ENABLED` | QA | `POST /pla-citacion-estanque/<id>/`, `preview_despacho_sap=1`: construye JSON; no envía documentos |
| Preview de actualización de despacho | Autorizar Salida, despacho SBH | `SAP_DESPACHO_PREVIEW_ENABLED` | QA | `POST /operacion-planta/<id>/sap-despacho-preview/`: diagnostica PATCH y disponibilidad; no hace PATCH |
| Preview de recepción en revisión | PROSESA camión, New Jersey P1 y traslado SBH anterior | `SAP_RECEPCION_PREVIEW_ENABLED` | QA | `POST /pla-citacion-estanque/<id>/`, `preview_sap=1`: construye JSON y consulta SAP; no crea documentos |
| Preview de recepción PROSESA Piso 1 | Recepción contenedor PROSESA P1 | `SAP_RECEPCION_PREVIEW_PROSESA_PISO1_ENABLED`, si está definido; de lo contrario `SAP_RECEPCION_PREVIEW_ENABLED` | QA | El mismo endpoint con `preview_sap=1`; sin POST de negocio |
| Previsualizar SAP de Calidad | Recepción Estanque SBH | `preview_recepcion_estanque_sbh_habilitado()` → `SAP_RECEPCION_PREVIEW_ENABLED` | QA | `POST /operacion-planta/<id>/borrador-sap-preview/`: genera JSON informativo, sin token de creación de ingreso |
| Preview de actualización de recepción | Estanque SBH y PROSESA camión | `SAP_RECEPCION_PREVIEW_ENABLED` | QA | `POST /operacion-planta/<id>/sap-recepcion-preview-update/`: informa PATCH; sin escritura |
| Preview transferencia PROSESA P2 | Autorizar Salida | `SAP_RECEPCION_PREVIEW_ENABLED` | QA | `POST /operacion-planta/<id>/prosesa-piso-2/transferencia-sap-preview/`: construye transferencia; sin POST SAP |
| Preview transferencia New Jersey P3 | Autorizar Salida | `SAP_RECEPCION_PREVIEW_ENABLED` | QA | `POST /operacion-planta/<id>/new-jersey-p3/transferencia-sap-preview/`: construye transferencia; sin POST SAP |
| Previsualizar solicitud / transferencia SBH V2 | Transferencia SBH | `SAP_RECEPCION_PREVIEW_ENABLED` | QA | `POST /operacion-planta/<id>/transferencia-sbh/{solicitud,final}/preview/`: solo diagnóstico; no token obligatorio |
| Guardar / restaurar peso SAP QA de transferencia | Transferencia SBH V2 | `SAP_RECEPCION_PREVIEW_ENABLED` | QA | El endpoint anterior con `final/peso-qa/`: guarda ajuste local del payload; conserva el ticket real |
| Peso manual SAP de cierre estanque | Autorizar Salida de Recepción Estanque SBH | `QA_PESAJE` | QA | `POST /operacion-planta/<id>/ingreso-sbh-cierre/peso/`: prepara un peso de prueba local; no modifica el ticket |
| Pesos QA New Jersey P3 | Autorizar Salida | `QA_PESAJE` | QA | `POST /operacion-planta/<id>/new-jersey-p3/aplicar-pesos-qa/`: guarda overrides locales; sin POST SAP |
| Pesos QA PROSESA P2 | Autorizar Salida | `QA_PESAJE` | QA | `POST /operacion-planta/<id>/calcular-peso-real-prosesa/` con campos de override: guarda ajustes locales. El cálculo operativo sin override sigue disponible |
| **Revisar borrador SAP** (antes “Previsualizar SAP”) | Revisión Asistente C/D, Estanque SBH con muestreo patio | **Ningún flag de prueba** | QA o PROD configurado para SBH | `POST /pla-citacion/<id>/ingreso-sbh/revision/`: construye y valida el borrador, consulta pedido/destino y guarda token local. **Ese token es obligatorio para crear el borrador** |
| Preview diagnóstico compatible del ingreso | Mismo ingreso | `SAP_RECEPCION_PREVIEW_ENABLED` | QA | `POST /pla-citacion/<id>/ingreso-sbh/preview/`: conserva la ruta de diagnóstico protegida. La interfaz operativa usa `/revision/` |
| Generar borrador SAP | Mismo ingreso | Ninguno | QA o PROD configurado | `POST /pla-citacion/<id>/ingreso-sbh/borrador/`: concilia por referencia, hace `POST Drafts` si corresponde y verifica por GET. Exige confirmación, fuentes vigentes y token; no es una prueba |
| Reintentar borrador de recepción | Calidad aprobada, etapa Resultado Calidad | Ninguno | QA o PROD configurado | `POST /operacion-planta/<id>/borrador-sap-reintentar/`: recuperación operativa; reutiliza el existente o invoca el orquestador. No depende del flag diagnóstico |
| Reenviar solicitud / completar transferencia SBH | Transferencia SBH V2 | Ninguno | QA o PROD configurado | `POST /operacion-planta/<id>/transferencia-sbh/solicitud/reenviar/` o `final/crear/`: escritura real en `InventoryTransferRequests` o `StockTransfers`. Conserva roles, etapa, Calidad, stock, rechazo confirmado, bloqueo de resultados inciertos y prevención de duplicados |
| Preparar lotes / Autorizar salida de estanque | Cierre real de recepción | Ninguno | QA o PROD configurado | `POST /operacion-planta/<id>/ingreso-sbh-cierre/lotes/` prepara localmente; `/operacion-planta/<id>/autorizar-salida/` verifica ticket y lote, actualiza el borrador y llama `DraftsService_SaveDraftToDocument` |
| Preview genérico de Borrador SAP fuera de estanque SBH | Paso operativo Borrador SAP de otras recepciones | Ninguno | Ambiente configurado de su empresa | `POST /operacion-planta/<id>/borrador-sap-preview/`: revisión operativa, sujeta a Pesaje Salida y responsables del paso. La rama de diagnóstico de estanque SBH sí exige QA + flag |

Un flag de prueba en False oculta su control y bloquea la llamada directa correspondiente. Un flag True tampoco habilita pruebas contra SAP PROD. Los flags nunca seleccionan host, sociedad, credenciales ni conexión.

Otros parámetros auditados:

| Parámetro | Función |
| --- | --- |
| `SAP_RECEPCION_ENVIAR_LOTE_EN_UPDATE_DRAFT` | Regla operativa del payload de actualización; no selecciona conexión ni habilita un botón de prueba |
| `QA_PESAJE_SBH`, `QA_PESAJE_TERRAMAR` | Compatibilidad con tickets históricos por empresa; no seleccionan SAP/HANA ni sustituyen un peso del payload SAP. SBH exige además sociedad/ambiente QA validados, incluso para históricos; en PROD la bandera no habilita excepciones. |
| `SAP_DRAFT_QA_COMPANY_DB` | Comprobación del servicio antiguo de apertura de prueba; sus acciones HTTP de preview/preparación están retiradas (410) y los métodos del servicio rechazan la operación. Ya no condiciona el envío operativo de recepción |
| Series de recepción / despacho | Admiten `SAP_<EMPRESA>_GOODS_RECEIPT_DRAFT_SERIES` y `SAP_<EMPRESA>_DESPACHO_DRAFT_SERIES`, con compatibilidad de los valores generales anteriores. No controlan botones ni destino |

## Configuraciones sin secretos

El archivo [`.env.example`](../.env.example) contiene Terramar PROD + SBH QA, incluyendo conexiones separadas de Service Layer, HANA y DI API. No se aplicó sobre `.env` ni IIS.

```dotenv
# Caso actual, dentro del mismo despliegue:
SAP_TERRAMAR_ENVIRONMENT=PROD
SAP_TERRAMAR_COMPANY_DB=SBOTERRACHILE
SAP_SBH_ENVIRONMENT=QA
SAP_SBH_COMPANY_DB=SBO_TST_SBH_USD
SAP_SBH_QA_COMPANY_DB=SBO_TST_SBH_USD
SAP_DESPACHO_PREVIEW_ENABLED=True
SAP_RECEPCION_PREVIEW_ENABLED=True
QA_PESAJE=False
```

SBH necesita completar sus `SAP_SBH_SL_*`, `SAP_SBH_HANA_*` y, si usa Proformas, sus parámetros DI. La configuración local anterior tenía credenciales SL/HANA generales; esta versión no las hereda para SBH. Si faltan los valores propios, falla de forma explícita, antes de cualquier conexión.

```dotenv
# Futuro SBH PROD; conservar TODOS los valores de Terramar:
SAP_SBH_ENVIRONMENT=PROD
SAP_SBH_PROD_COMPANY_DB=SBO_SBH_USD
SAP_SBH_COMPANY_DB=SBO_SBH_USD
SAP_SBH_SL_BASE_URL=https://sbh-prod.example.invalid/b1s/v1
SAP_SBH_SL_USERNAME=REEMPLAZAR_USUARIO_PROD
SAP_SBH_SL_PASSWORD=REEMPLAZAR_SECRETO_PROD
SAP_SBH_HANA_SERVER_ADDRESS=REEMPLAZAR_HOST_HANA_PROD
SAP_SBH_HANA_SERVER_PORT=30015
SAP_SBH_HANA_DB_USERNAME=REEMPLAZAR_USUARIO_HANA_PROD
SAP_SBH_HANA_DB_PASSWORD=REEMPLAZAR_SECRETO_HANA_PROD
SAP_DESPACHO_PREVIEW_ENABLED=False
SAP_RECEPCION_PREVIEW_ENABLED=False
QA_PESAJE=False
```

`SBO_SBH_USD` es el nombre PROD reconocido por la guardia anterior del repositorio; no se verificó contra un servidor. Si SAP confirma otro nombre, se configuran tanto `SAP_SBH_PROD_COMPANY_DB` como `SAP_SBH_COMPANY_DB` con ese nombre validado. También se sustituyen servidor/usuario/secreto/licencia DI y series SBH según corresponda. No requiere cambiar código, base Django, ambiente global ni parámetros de Terramar. Los documentos QA pendientes deben conciliarse/cerrarse en su sociedad original antes de cambiar el destino de esa empresa.

## Validación automatizada

Ejecutar desde la raíz:

```powershell
venv/Scripts/python.exe -m apps.home.tests.run_sap_empresa_aislamiento
```

El runner configura SQLite `:memory:` antes de cargar Django y crea únicamente tablas desechables. Las prohibiciones de HTTP, HANA, DI API y conexiones externas sobreviven a los `patch.stopall()` de fixtures antiguos. Ninguna prueba utiliza PostgreSQL operativo ni envía documentos reales a SAP.

Resultado final: **105 pruebas aprobadas**, incluyendo configuración central, DI API, caso sintético #39766, rutas de Calidad y 33 pruebas de cierre. `git diff --check` y la auditoría de llamadas SAP/HANA sin contexto también finalizaron correctamente. Resumen reproducible en `tmp/sap_empresa_resultados.json` y salida completa en `tmp/sap_empresa_tests.log`.

Cobertura específica: alternancia 1→2→1→2 en el mismo proceso; conexiones, credenciales y sesiones separadas; misma sociedad para lectura/escritura/DI; configuración SBH ausente o incompatible; no fallback; endpoints de prueba cerrados con flag False o ambiente PROD; revisión operativa y acciones reales disponibles sin flags de prueba; permisos y confirmaciones; cambio de destino durante reintento; reproducción sintética del diagnóstico #39766 con muestreo patio verdadero, constructor real y clientes simulados; conversión kg→MT; rechazo por transporte incompleto; bloqueo del avance sin borrador confirmado; ruta sin muestreo patio y creación post-Calidad.

La regresión ampliada de 220 pruebas se ejecutó además sobre un snapshot local de HEAD con el mismo runner aislado. La versión base y el cambio conservan los mismos 11 casos preexistentes (4 fallos y 7 errores): cinco fixtures de unidades estanque incompletos, tres casos de registro/asociación de transferencia, una concurrencia incompatible con SQLite y dos aserciones de texto de plantillas anteriores. Los nombres completos y resultados se registran en `tmp/sap_empresa_baseline.log` y `tmp/sap_empresa_regression.log`. Las expectativas modificadas por este cambio se actualizaron para conservar las operaciones reales con flags de prueba apagados; no se retiraron validaciones productivas.

Las pruebas no verifican disponibilidad de red, credenciales reales o permisos del usuario SAP. Esa comprobación no se realizó, de acuerdo con la restricción de trabajar localmente y sin envíos reales.


## Longitud del nombre del transportista en borradores de Recepción Estanque SBH

Antes de `POST Drafts`, TerraView consulta `SYS.TABLE_COLUMNS` de la sociedad SBH activa para el UDF `U_NXNombreTransporte` en ODRF y OPDN. Utiliza la menor longitud NVARCHAR encontrada para que el nombre completo sea compatible con el borrador y el ingreso definitivo. La consulta se realiza en cada creación nueva, por lo que una ampliación del campo se reconoce sin cambiar código. La conciliación de un DocEntry existente utiliza su GET y conserva la verificación posterior de los campos de transporte.

Si HANA no permite consultar todos los metadatos, TI puede configurar `SAP_SBH_QA_NOMBRE_TRANSPORTE_MAX_LENGTH` o `SAP_SBH_PROD_NOMBRE_TRANSPORTE_MAX_LENGTH` según la sociedad activa. El valor debe ser el menor máximo entero positivo verificado en ambas tablas de esa sociedad. Si existe un metadato parcial, también se respeta su longitud. El valor `40` corresponde a la definición productiva confirmada para el caso #40146. Determine la longitud de QA con sus propios metadatos o con una configuración verificada para esa sociedad. Los metadatos completos tienen prioridad sobre esta configuración. Una definición visible incompatible (por ejemplo, un tipo distinto de NVARCHAR) bloquea el envío.

Cuando el metadato no está disponible y falta una configuración válida, la creación se bloquea con un mensaje que identifica la variable. Cuando el nombre excede el límite efectivo, se muestran el UDF, la longitud informada y el máximo permitido, se conserva la razón social completa y el intento queda disponible para volver a revisar y enviar después de que SAP amplíe el campo. La ampliación debe aplicarse tanto a ODRF como a OPDN. La razón social debe conservarse íntegra.
