# Recepción SBH · Prueba de transporte, folio y Comments

Empresa 2. Solo QA. El experimento de comentarios se ejecutó por Service Layer contra la sociedad de prueba configurada. HANA confirmó el esquema, los campos y los documentos. Las citaciones nuevas se reservaron en una copia PostgreSQL aislada de TerraView local. No se creó ni modificó ninguna citación en la base original.

## Diagnóstico del caso histórico

La copia local para la citación 40345, guía 251024, muestra la secuencia 58 (RECEPCION_TRASVASIJE), sin apertura, almacén PATIO SBH y bodega PATIO_LF. CAMION_PATIO y DATO_OPERACION permiten recuperar seis UDF. El registro del camión no tenía patente de rampla. La razón social local tiene 16 caracteres. El POST histórico del Draft 3621 carece de la cabecera. El constructor cargaba la cabecera SBH solo en Estanque y el cierre de Trasvasije copiaba el POST histórico. El estanque de destino por sí solo no determina el flujo.

La copia es anterior a Pesaje Salida y al intento 96. La omisión en el cierre y la EM 15134 (DocEntry 24150) vienen del reporte del caso. Se comprobó por consulta de solo lectura que el documento no está en esta sociedad QA. No se reabrió ni se hizo PATCH del caso original. La regresión en Django parte de un borrador abierto histórico con los mismos identificadores operacionales, con UDF vacíos, cabecera de prueba de 51 caracteres y SAL simulado. Retiene el intento, aplica el PATCH al mismo DocEntry y verifica borrador y entrada. La HANA QA se verificó con documentos nuevos, sin datos personales de ese viaje.

## Rutas habilitadas de recepción en la copia, empresa 2

| Secuencia | Ruta de integración y momento del folio | Estado al salir de TerraView | Evidencia |
|---|---|---|---|
|56 Estanque con apertura, muestreo en patio o en planta | Guía → POST Drafts. Pesaje Salida y conciliación de lotes → PATCH del mismo Draft al Autorizar Salida. | Conversión a entrada, línea con SAL, lotes ajustados y verificación por GET. | QA Estanque y simulación de 40262 con ajuste y lotes. |
|56 Estanque sin apertura, variantes de Calidad | Mismo envío de guía, PATCH y conversión. Lote automático o artículo sin lote según maestro. | Entrada con SAL de la línea. | Comparte ruta QA Estanque. Simulación de cierre sin SUI, rechazo y conciliación. |
|58 Trasvasije sin apertura, incluido destino PATIO_LF | POST de guía → PATCH del mismo borrador al autorizar con SAL, transporte y lote automático. | Entrada verificada. | QA Trasvasije. Reproducción de 40345 con transporte faltante, nombre largo y reintento. |
|58 Trasvasije con apertura, cuando corresponda por planificación | POST por guía. Se actualiza con SAL en el mismo Draft. | Borrador abierto. | Constructor compartido con Patio. El cierre automático excluye esta variante. |
|59 y 60 Patio LF con y sin Calidad, destinos históricos válidos | POST por guía → PATCH al confirmar Peso Salida, releer, verificar folio y cantidad. | Borrador abierto en SAP. Si un operador lo convierte, debe revisar PDN1. | QA Patio. Pruebas simuladas con ambas secuencias, respuesta perdida y SAL modificado. |
|57 Bodega externa, descarga de camión Prosesa | POST de guía en MT y actualización general PATCH con el SAL disponible al Pesaje Salida. | Borrador. | QA Camión y pruebas de construcción de línea. |
|80 Prosesa contenedor piso 1 | POST PurchaseDeliveryNotes directo por guía, sin borrador. Si hay SAL confirmado al construir, lo lleva. | Entrada definitiva. | QA directo Prosesa sin SAL y simulación con folio. |
|82 y 83 New Jersey P1 con y sin Calidad | POST PurchaseDeliveryNotes por guía con Reference2 de la citación. La contabilización de P1 se mantiene en la etapa de guía, independiente del SAL. | Entrada definitiva. | QA directo New Jersey sin SAL y pruebas locales de construcción y lectura. |

Las secuencias 78 (transferencia SBH), 81 (Prosesa piso 2), 84 (New Jersey P2) y 87 (servicio) no generan entradas de mercancías contra pedido en estas rutas. Inventario y solicitudes de transferencia, retiro de vacío y recepción conforme quedan fuera del parche. La apertura modifica lotes dentro de una línea y la Calidad modifica la etapa habilitada. Ninguna genera un campo de ticket por lote. Las rutas que contabilizan con la guía antes del SAL mantienen esa posibilidad. Campo omitido si todavía no hay ticket, sin número de guía sustituto ni actualización retroactiva de documentos históricos.

## New Jersey · Transferencia definitiva P3

En las secuencias 82 y 83, P1 conserva la contabilización por guía. P2 (84) genera la solicitud de traslado. La secuencia 85 envía el folio confirmado de Pesaje Salida de la propia P3 en `StockTransferLines[0].U_NXTicket`. El folio se conserva como texto y forma parte de la confirmación de cierre. La cantidad sigue siendo el peso real que resulta de los cuatro pesajes. El comentario de la transferencia conserva las referencias de New Jersey. El experimento de Comments solo aplica a las entradas de mercancías de Recepción SBH.

Se usaron pesajes sintéticos en la copia local QA y el lote TVQA-40368-01 de la entrada QA 20523 (P1 #40368, guía 8265404). La solicitud P2 #40370 generó el DocEntry 477. El cierre de P3 #40371 trasladó 0,010 MT del artículo 800031 desde EPSBH a TK08. El peso de entrada y salida fue de 15 010 y 10 000 kg en P1 y de 10 000 y 15 000 kg en P3.

En SAP QA, WTR1.U_NXTicket es NVARCHAR(20). El GET de StockTransfers(34890) y la lectura de OWTR y WTR1 por HANA devolvieron el folio `0004037108` en la línea 0, DocNum 29090. La conciliación recuperó el DocEntry 34890 y se encontró una sola transferencia para esa referencia. Una lectura con folio ausente o distinto requiere conciliación antes de autorizar. Para verificar el resultado se pueden ejecutar los SELECT finales de verificacion.sql.

### Regresión de P3

El ejecutor `python -B -m apps.home.tests.run_new_jersey_p3_cierre apps.home.tests.test_sap_transferencia_new_jersey_p3 apps.home.tests.test_new_jersey_p3_cierre_unificado apps.home.tests.test_new_jersey_p3_origen_p2 apps.home.tests.test_new_jersey_p3_conciliacion apps.home.tests.test_operacion_planta_autorizar_salida_visual apps.home.tests.test_sap_recepcion_new_jersey_p1 apps.home.tests.test_operacion_planta_new_jersey_p2` usa SQLite en memoria y bloquea la red. Comprueba los dos modos de P1, la solicitud P2, el cierre de P3, los ceros iniciales, el folio cambiado con peso idéntico, la lectura inmediata y la conciliación tras perder la respuesta. Los ensayos de P2 usan la sociedad de la configuración sintética para el simulador y la bitácora.

Al añadir `apps.home.tests.test_new_jersey_p3`, pasaron 285 de 288 pruebas. Los mismos tres fallos se reprodujeron en el commit base f5a8d533 al ejecutar ese módulo aislado. El GET del ticket devuelve 404, el formato del RUT conserva puntos y la plantilla ya no contiene el texto esperado del botón. Esta regresión de P3 requiere solo código Python.

## Experimento en SAP QA

La confirmación manual existente proviene de la consulta de la línea base y de la fuente de creación del documento en QA. Se usó OPOR, no el DocEntry del extracto de producción.

- OPOR 10001085, DocEntry 6866, línea 0. Texto comercial literal con sus saltos indicados como /: P0826-1879SBH/BVegetal23% / BLEND VEGETAL (CANOLA)-ALGA 23% EWOS ARRIENDO. / Origen Acuerdo global 916.
- Referencia manual OPDN DocEntry 20158, DocNum 13084, guía 507804, DataSource I, sin draftKey, ticket 348711. Comentario completo: P0826-1879SBH/BVegetal23% / BLEND VEGETAL (CANOLA)-ALGA 23% EWOS ARRIENDO. / Origen Acuerdo global 916. Basado en Pedidos 10001085.
- El pedido 10001085, línea 0, tenía 2.863,72 MT abiertas al inicio. El artículo 980047 se usó en las rutas con destino operativo propio. La línea del pedido sigue siendo Z_DESCAR en el origen.
- Se seleccionó el pedido QA 10001097, DocEntry 7003 línea 0, artículo 800031, con uso previo en las bodegas B_TRANSI y EPSBH. El pedido 10001033, línea 0, había dado un rechazo de producto Sernapesca en Prosesa. La consulta de guía y línea confirmó cero ingresos para el envío rechazado. Los dos JSON y el rechazo quedan en el paquete.

| SC | Ruta | Citación local QA | Pedido (BaseEntry/línea) | Bodega | Guía QA | Draft | EM DocEntry | EM DocNum | Ticket de línea |
|---|---|---:|---|---|---:|---:|---:|---:|---|
| 56 | estanque | 40364 | 10001085 (6866/0) | TK03 | 8265400 | 3578 | 20517 | 13231 | QA-SAL-40364 |
| 58 | trasvasije | 40365 | 10001085 (6866/0) | PATIO_LF | 8265401 | 3579 | 20519 | 13232 | QA-SAL-40365 |
| 60 | patio | 40366 | 10001085 (6866/0) | PATIO_LF | 8265402 | 3580 | — | — | QA-SAL-40366 |
| 80 | prosesa | 40367 | 10001097 (7003/0) | B_TRANSI | 8265403 | — | 20522 | 13233 | Sin SAL al crear |
| 83 | new_jersey | 40368 | 10001097 (7003/0) | EPSBH | 8265404 | — | 20523 | 13234 | Sin SAL al crear |
| 57 | camion | 40369 | 10001097 (7003/0) | B_TRANSI | 8265405 | 3581 | — | — | QA-SAL-40369 |

Las pruebas ejecutaron las operaciones SAP de cada ruta desde un cliente local aislado de QA con la forma de los payloads de TerraView. No se ejecutó todo el circuito de pantallas y pesaje contra el ERP real. Se usaron folios SAL sintéticos en los PATCH. Los documentos directos representaron la contabilización anterior a Pesaje Salida. Las 4 líneas parcheadas devolvieron el folio en DRF1 y las 2 conversiones lo conservaron en PDN1. Ambos ingresos directos conservaron el campo nulo. Las entradas están contabilizadas en QA. Los borradores de Patio y Camión permanecen abiertos para la revisión del operador.

### Comparación de comentarios

El emisor experimental omitió la clave Comments en los POST, los PATCH y las conversiones. No modificó el emisor normal. Se guardó cada JSON antes de la llamada. Los 4 borradores nuevos conservaron el texto completo del pedido antes y después del PATCH. Ninguno recibió dos referencias al pedido al actualizar. En ambas conversiones OPDN.Comments fue idéntico a ODRF.Comments. Los dos ingresos directos incluyeron el comentario comercial y la referencia al pedido sin pasar por ODRF.

- OPDN 20517, pedido 10001085. Sufijo observado: `Based On Purchase Orders 10001085.`
- OPDN 20519, pedido 10001085. Sufijo observado: `Based On Purchase Orders 10001085.`
- OPDN 20522, pedido 10001097. Sufijo observado: `Based On Purchase Orders 10001097.`
- OPDN 20523, pedido 10001097. Sufijo observado: `Based On Purchase Orders 10001097.`

La referencia manual y las respuestas de Service Layer usaron idiomas distintos. La redacción depende del idioma de la sesión. La prueba se basó en el vínculo BaseType = 22, BaseEntry y BaseLine. El valor Comments no es una clave única. Las entradas directas no tienen draftKey. Las dos pruebas con conversión conservaron el vínculo de borrador. Los transportes en ODRF y OPDN se compararon campo a campo usando datos ficticios, incluidos camión y semirremolque.

### Conciliación que debe mantenerse

En apps/home/services/ingreso_sap_sbh.py, preparar y generar_borrador fijan el identificador en Comments, verificar_duplicados_borrador y la consulta de Drafts detectan creaciones previas. registrar fija la referencia del ingreso y la busca en PurchaseDeliveryNotes antes de convertir y después de respuestas perdidas. _ingreso_vinculado_trasvasije, _verificar_vinculo_conversion, _errores_documento_trasvasije y habilitar_reintento_cierre_conciliado combinan la referencia y el vínculo al borrador. En Patio se conserva la creación única y se actualiza el DocEntry autenticado. New Jersey conserva su intención persistida, Reference2 y lectura posterior. Prosesa Piso 1 guarda el intento antes del POST y bloquea otro envío si el resultado no es concluyente.

El cambio local mantiene los comentarios técnicos. Los JSON simulados de la rama muestran Comments activo con la clave del intento y los JSON de la prueba temporal lo omiten. Para otra entrega, reservar un UDF de cabecera para la clave idempotente y comprobar su persistencia en ODRF y OPDN. Probar búsqueda por clave, relación con draftKey y sociedad, pedido/línea, artículo, bodega, cantidad, folio SAL y documento no cancelado. Ante cero candidatos o varios candidatos después de una respuesta perdida, conciliar sin reenviar. Para documentos históricos seguir aceptando el UUID existente. Probar pérdida de respuesta en creación, PATCH y conversión, dos clics simultáneos y fallo local después del POST. La coincidencia del comentario comercial por sí sola no permite decidir si hay que reintentar.

## Revisión reproducible

Ejecutar las sentencias de verificacion.sql en el esquema QA. El campo U_NXTicket es NVARCHAR(20) en DRF1 y PDN1. El límite de U_NXNombreTransporte es 40 en ODRF y OPDN. Para conciliar, comprobar las referencias del pedido y la guía, además de draftKey, y mantener separados DocEntry, DocNum, folio de guía y folio del SAL. Los datos de Comments incluyen retornos de carro JSON. La comparación conserva ese texto completo.

El paquete local contiene los cuerpos de envío en *_envio.json, las lecturas por documento y etapa, el resultado HANA, el índice de envíos, la matriz CSV y el diagnóstico local sin nombres ni RUT reales. Los datos de transporte de QA son sintéticos. Los documentos contabilizados y los borradores abiertos se mantienen para revisión del responsable de SAP QA.

## Regresión de TerraView

El ensayo local con SAP simulado reconstruye una citación de Trasvasije con destino de patio. Se probaron por separado el POST nuevo con los siete campos disponibles y el borrador histórico sin cabecera. En el segundo caso se usa una copia sintética con la misma secuencia, PK de citación, guía, intento 96 y Draft 3621. La razón social de 51 caracteres queda completa en CAMION_PATIO y en el servicio de Portería. El envío utiliza 40 caracteres y avisa el recorte. En el reintento hay un solo PATCH y una sola conversión. La guía se conserva en FolioNumber. El SAL viene de la metadata de OP_TICKET_PESAJE_SAL.folio. Se usaron datos ficticios de conductor y transportista. El folio del SAL de prueba es 356086 y el DocEntry definitivo simulado es 924072. El pedido, peso, lote y DocEntry de la respuesta del simulador son datos de prueba. Se respetó la cabecera vacía del POST original almacenado.

Los casos de Estanque verifican lote distribuido, lote automático, saldos, fechas, SUI, pérdida de respuesta y conversión única. Un ticket cambiado al releer el Draft bloquea la conversión y un ticket distinto en la entrada detiene Guardia conservando el DocEntry. Los casos de Patio verifican ambos estados de Calidad, reintento sobre el mismo Draft, respuesta incierta y folio nuevo. Se verificaron las dos unidades, ceros iniciales, tipo SAL, paso, operador y citación. Las rutas directas verifican la construcción de la línea, los casos sin SAL, el control de reintento y lectura del documento.

Resultado ampliado: 367 pruebas locales con red SAP bloqueada. 363 aprobadas, tres fallos de aserción y un error reproducibles sobre la base. Se contrastaron los módulos afectados con el código anterior cargado desde Git. La base también presentaba problemas de aislamiento de pruebas ante la lectura de condiciones comerciales y del contenedor. Los nuevos fixtures cubren esas dependencias. Los cuatro casos que siguen fallando son los siguientes.

- `ProsesaContenedorPiso1EndpointTests.test_endpoint_existente_rutea_al_sender_purchase_delivery_note`
- `ProsesaPreviewModalContractTests.test_endpoint_modal_exige_helper_y_flag`
- `ProsesaPreviewModalContractTests.test_modal_declara_cantidad_de_guia_en_mt`
- `SapSystemDateTests.test_obtiene_current_date_de_hana_configurada`

La verificación automática fue focalizada en las rutas SBH. Se probaron sin acceso a SAP las vistas y los servicios de negocio con requests simulados. Los resultados Service Layer y HANA del experimento de Comments se obtuvieron por separado en QA. Las ocho capturas de simulación están en el subdirectorio simulado. La copia local usada para consultar el caso histórico carecía del detalle final del intento. Se conservaron los mensajes e identificadores históricos para la conciliación.

Los folios QA-SAL de prueba se prepararon para el ensayo de Service Layer en la copia QA. Un SAL confirmado en TerraView se lee desde el campo de salida de la citación, con su folio original y peso neto. No se envía el id de DATO_OPERACION. La referencia a la guía, al DocEntry, al DocNum y al lote se verifica por separado. El folio U_NXTicket no habilita una entrada antigua si SAP ya contabilizó con otro valor.

### Alcance y trazabilidad del experimento

Sociedad QA `SBO_TST_SBH_USD`. Las pruebas usaron 0,010 MT por ingreso directo y 0,011 MT por conversión. La cantidad acumulada nueva en OPDN es 0,042 MT. Se mantienen disponibles los Drafts 3580 y 3581 actualizados a 0,011 MT cada uno. Se puede revisar un borrador sin convertirlo con la consulta ODRF / DRF1 usando el DocEntry de la matriz.

La equivalencia de comentarios se comprobó con el texto del pedido y el número de origen en cada documento. El control de interfaz manual está identificado por DataSource = I, sin draftKey y con vínculo a la línea 0 del pedido de referencia. Los DocEntry de otras sociedades no participaron en la comparación. La guía QA sirve para conciliar este conjunto acotado de prueba y carece de garantía de unicidad global.

## Ejecución de las pruebas locales

La suite focalizada terminó con 298 de 298 casos aprobados. El panel ampliado agregó las comprobaciones generales de Prosesa e identificó los cuatro casos listados arriba en la rama y la base. Esta ejecución usa `apps.home.tests.run_produccion_sincronizada`, una base efímera y red SAP bloqueada. No se requiere migración. Se modificaron plantillas Django y código Python, sin cambios en archivos estáticos.

Para reproducir los casos focalizados, desde este worktree y con el entorno virtual de TerraView activo:

```powershell
python -B -m apps.home.tests.run_produccion_sincronizada `
  apps.home.tests.test_recepcion_borrador_sbh `
  apps.home.tests.test_trasvasije_ingreso_definitivo `
  apps.home.tests.test_sbh_cierre_sin_sui `
  apps.home.tests.test_sap_recepcion_new_jersey_p1 `
  apps.home.tests.test_sap_recepcion_prosesa_piso1.ProsesaContenedorPiso1BuilderTests `
  apps.home.tests.test_sap_recepcion_prosesa_piso1.ProsesaContenedorPiso1SenderTests `
  apps.home.tests.test_sap_recepcion_prosesa_camion.ProsesaDocumentLineBuilderTests `
  apps.home.tests.test_sbh_cierre_40265_saldo_aviso `
  apps.home.tests.test_sbh_cierre_40146_conciliacion `
  apps.home.tests.test_sbh_cierre_40262_romana `
  apps.home.tests.test_sbh_cierre_borrador `
  apps.home.tests.test_sbh_reintento_draft_post `
  apps.home.tests.test_sbh_transporte_borrador `
  apps.home.tests.test_sbh_borrador_calidad_planta `
  apps.home.tests.test_recepcion_sbh_valorizacion `
  apps.home.tests.test_sap_recepcion_estanque_sbh_udf
```

### Límites del ensayo

No se activó la omisión de Comments en el código de uso habitual. El experimento real utilizó solicitudes de Service Layer construidas para cada familia de operaciones. No se enviaron credenciales ni información de producción en los JSON. El SAL y las cantidades QA son valores de prueba. Estanque usa una conversión representativa del camino común. Patio se comprobó con una secuencia y el resto de las variantes de Calidad se verificaron en las pruebas sin red. En los ingresos directos se comprobó la omisión de ticket antes de existir un SAL. No hubo un pesaje físico ni contabilización de un segundo directo para simular el SAL posterior.

Los documentos de simulación, a diferencia de los experimentales de QA, muestran el valor Comments con el UUID activo. El caso 40345 incluye el JSON de guía original, el PATCH con transporte completo y folio de prueba, el resultado del Draft y la entrada simulada.

La cabecera sintética del documento de QA de Trasvasije se comparó en ODRF y en OPDN. Se confirmaron: `U_NXRutTransporte`, `U_NXNombreTransporte`, `U_NXRutChofer`, `U_NXNombreChofer`, `U_NXTelefonoChofer`, `U_NXPatente`, `U_NXSemi`.

## Controles de QA y evidencia

El cambio se mantiene en local. La lectura y escritura SAP se limitaron a la sociedad de pruebas, con los códigos de pedido de la matriz. Los 13 JSON incluyen el rechazo inicial de Prosesa. El comprobante manual 20158 proviene de HANA QA, no de la copia local. Los SAL sintéticos que identifican citaciones locales QA se enviaron una sola vez en cada PATCH.

Los JSON de *tmp/informe_qa/simulado* son resultados de las pruebas de Django. El identificador de la línea del pedido se encuentra en BaseEntry y BaseLine, el folio del pesaje en DocumentLines[0].U_NXTicket y el número de guía en FolioNumber. No usar las pruebas QA para recontabilizar: los documentos de la matriz ya existen.
