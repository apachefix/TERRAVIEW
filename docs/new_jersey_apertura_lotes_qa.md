# Apertura de lotes New Jersey — implementación y validación

Fecha: 9 de diciembre de 2026. Trabajo local de desarrollo; no se desplegó ni se llamó a SAP real.

Actualización posterior: la captura New Jersey es siempre MT y ahora usa la confirmación única y persistida de SUI vigente de Estanque SBH. Los históricos en kg se convierten explícitamente. La suite actual tiene 127 pruebas aprobadas y se completó un recorrido real en Chrome contra Django/SQLite desechable. Ver [corrección, referencia vigente y evidencia visual](new_jersey_sui_mt_correccion_qa.md). Las cifras de 123 pruebas y las limitaciones de navegador indicadas más abajo corresponden a la entrega inicial.

## Contrato y alcance

No se encontró el informe previo. Se revisaron los tres procesos, sus servicios SAP, las rutas, pantallas y pruebas actuales. Durante esta implementación el usuario confirmó conservar el recorrido existente y usar la nomenclatura y los campos por fila de Estanque SBH.

| Proceso vigente | Comportamiento conservado y cambio |
| --- | --- |
| P1, recepción del contenedor | Asistente de Recepción captura la apertura en Ingreso de camión. El ingreso SAP sigue usando la acción existente y un único `POST /PurchaseDeliveryNotes`, con peso de guía convertido de kg a MT. Ahora incorpora todas las filas de lote. |
| P2, operación interna | Conserva toma de muestra, Calidad en Planta, descarga y `InventoryTransferRequests`. No incorpora Calidad en Patio ni asigna lotes nuevos en la solicitud. |
| P3, retiro del contenedor vacío | Conserva su fórmula de peso real, destino confirmado en P2 y `POST /StockTransfers`. Ahora toma todos los lotes del ingreso definitivo confirmado de P1 y valida stock individualmente. |

El repositorio no tiene un cierre denominado Documentación para New Jersey. Por la aclaración del usuario se mantienen los disparadores de P1/P3; no se mueve el ingreso SAP a Autorizar Salida ni se copia el cierre de Estanque SBH.

La captura comparte la pantalla, validaciones de cantidades, fechas, identificadores y catálogo Sernapesca. Guarda información propia en `DATO_OPERACION`, campos `NJ_P1_APERTURA_LOTE` y `NJ_P1_ASIGNACIONES_LOTES`, vinculada a empresa, citación, secuencia, artículo y pedido. No hay cambios de esquema ni migraciones.

Cada fila recibe su código según la regla SBH confirmada: `LOTE-MP-<artículo>-<correlativo>-01-01`, `...-01-02`, etc.; máximo 99 filas por línea. Se conservan `ManufacturingDate`, `ExpiryDate`, `U_SUI`, `U_ItemSerna` y `BaseLineNumber`. Los candidatos se reservan al preparar SAP, no al guardar la apertura. Las reservas locales y SAP se consultan antes de elegir los códigos; New Jersey comparte el bloqueo de empresa usado por el cierre de Estanque SBH.

P1 conserva las referencias `BaseType`, `BaseEntry`, `BaseLine`, bodega virtual, folio, fechas SAP y UDF documentales/de transporte. Envía el contenedor en `U_NXContenedor`; sigue siendo obligatorio en la modalidad que ya lo exige. Las cantidades se trabajan con `Decimal`; la suma convertida a MT debe ser exactamente igual a la cantidad del ingreso. No se ajustan filas automáticamente.

## Fallos, reintentos e históricos

- Backend valida empresa, flujo, perfil, registro vigente y etapa de captura. La apertura tiene control de versión para evitar sobrescrituras desde otra ventana.
- P1 persiste una intención de envío en una transacción durable antes del POST. Un segundo clic encuentra el intento, y no inicia otro POST.
- Después del POST se lee `PurchaseDeliveryNotes(DocEntry)` y se comparan referencias, línea y todos los lotes antes de confirmar localmente.
- Un rechazo explícito conserva la apertura y permite corregir/reintentar dentro de la etapa autorizada. Si la apertura ya existía y hubo rechazo 4xx, Asistente de Recepción también puede corregirla en la etapa compatible de CD; CD conserva su permiso de reintento. Esto no agrega transiciones ni permite completar históricos sin apertura. Los candidatos se mantienen si siguen disponibles y la versión no cambió.
- Un resultado incierto conserva la intención y bloquea cambios de apertura. Al reintentar se busca por `Reference1=TV_NJ_P1`, `Reference2=<citación>` y se verifica el documento completo. Si no hay un único documento coincidente, sigue bloqueado para conciliación; no se repite automáticamente el POST.
- Se conserva el comportamiento aprobado de traslado parcial para un ingreso histórico confirmado con un único lote. No se convierte ese lote histórico en varias filas de apertura.
- Los registros sin apertura siguen siendo visibles. Si aún están en Ingreso de camión, el perfil autorizado puede capturarla. Si ya avanzaron y no tienen apertura, el envío se bloquea indicando regularización por Operaciones. No se migran ni rellenan automáticamente.
- Si un ingreso histórico no conserva el detalle confirmado de lotes, P3 pide conciliación SAP; no utiliza el candidato local para inventar un detalle definitivo.

## Decisiones pendientes

1. Distribución de diferencias entre peso de guía de P1 y peso real de P3 para aperturas nuevas. P3 exige igualdad exacta; si difieren, bloquea el traslado y pide regularización. No se copió el ajuste del último lote de Estanque SBH.
2. Procedimiento operativo para camiones que ya avanzaron sin apertura: quién autoriza la regularización y cómo vuelve a una etapa editable. No se agregaron permisos ni transiciones para resolverlos automáticamente.
3. Una respuesta incierta sin documento inequívoco necesita conciliación manual. No se implementó un desbloqueo que autorice un segundo POST sin evidencia SAP.

## Archivos de esta tarea

| Archivo | Cambio |
| --- | --- |
| `apps/home/services/apertura_lote_new_jersey.py` | Persistencia, permisos, identidad, conversión exacta, reservas y recuperación de lotes confirmados. |
| `apps/home/apertura_lote_views.py` | Reutiliza ventana de captura con servicio New Jersey y consulta histórica. |
| `apps/home/urls.py` | Endpoint exclusivo de apertura New Jersey. |
| `apps/home/views.py` | Acceso desde Ingreso de camión, detalle y preparación de todos los lotes. |
| `apps/templates/home/PLANIFICACION/apertura_lote.html` | Contexto New Jersey y consulta sin edición. |
| `apps/templates/home/PLANIFICACION/pla_listone.html` | Enlaces a apertura sin componentes de Calidad en Patio. |
| `apps/home/sap_recepcion_new_jersey.py` | Payload completo P1, contenedor, intención durable, comprobación de documento y conciliación. |
| `apps/home/sap_transferencia_new_jersey_p3.py` | Todos los lotes confirmados P1, stock por lote y bloqueo de diferencias. |
| `apps/home/services/apertura_lote_sap.py` | Las comprobaciones compartidas de códigos ocupados también reconocen reservas New Jersey. |
| `apps/home/tests/test_apertura_new_jersey.py` | Captura, permisos, validaciones, contabilización simulada, rechazo, doble clic y timeout. |
| `apps/home/tests/test_sap_recepcion_new_jersey_p1.py` | Actualiza el contrato de pruebas al conjunto de lotes y conserva pruebas de candidatos históricos. |
| `apps/home/tests/test_sap_transferencia_new_jersey_p3.py` | Regresiones y casos de varios lotes, stock y diferencias. |
| `apps/home/tests/run_apertura_new_jersey.py` | Ejecutor seguro, SQLite desechable y servicios externos bloqueados. |
| `docs/new_jersey_apertura_lotes_qa.md` | Este informe. |

Los cambios locales previos de catálogo Terramar, formularios, rutas y vistas se conservaron. Los archivos compartidos contienen también esos cambios ajenos; este inventario describe solo los agregados de New Jersey. No se hizo commit ni se alteró el índice.

## Pruebas

Comando reproducible de la suite específica:

```powershell
venv/Scripts/python.exe -m apps.home.tests.run_apertura_new_jersey
```

El ejecutor usa SQLite `:memory:`, catálogo y Service Layer simulados, y bloquea red HTTP, HANA, DI API y conexiones externas. La suite comprende 123 pruebas de captura/contabilización New Jersey y regresiones de apertura Estanque SBH. Resultado de la ejecución específica: **123 aprobadas**. Registro de trabajo: `tmp/new_jersey_focused.log`.

También se ejecutó una regresión más amplia de P1, P2, P3, modalidades y Calidad en Planta, comparada con el código anterior conservando los cambios locales ajenos mediante un cargador de fuentes de prueba.

| Ejecución | Resultado |
| --- | --- |
| Suite específica final | 123/123 aprobadas; incluye la corrección después de rechazo en CD. |
| Regresión amplia | 272 ejecutadas: 261 aprobadas, 9 fallos y 2 errores preexistentes. |
| Comparación con fuentes previas de los módulos afectados | 208 ejecutadas: 197 aprobadas, los mismos 9 fallos y 2 errores. |
| Comparación de nombres de casos fallidos | 11 en cada ejecución; ningún caso fallido agregado ni retirado. |
| `git diff --check` | Sin errores. |

Los fallos previos se distribuyen en pruebas de rutas/contenedor de recepción, presentación y cierre operacional de P1, servicio/UI de P3, y revisión Estanque SBH. Los dos errores previos de P2 son `SapConfigError` por sociedad SAP en fixtures. No se corrigieron esos comportamientos ajenos a apertura. La última corrección de apertura tras rechazo en CD se validó con la suite específica completa después de la regresión amplia.

Evidencia: `tmp/new_jersey_baseline.log`, `tmp/new_jersey_regression_final.log`, `tmp/new_jersey_focused.log`. El cargador diagnóstico `tmp/run_nj_baseline.py` recompone en memoria las fuentes anteriores de los módulos modificados; no cambia los archivos de trabajo ni la base configurada.

## Recorrido breve para QA

1. En una instancia de desarrollo/QA, seleccionar SBH y comprobar que Service Layer y HANA apuntan a la misma sociedad de pruebas. Usar un artículo administrado por lotes, un pedido abierto en MT, una bodega virtual New Jersey y un TK válidos.
2. Planificar/asociar un camión New Jersey P1 y abrir Ingreso de camión como Asistente de Recepción. Conservar el contenedor, la guía y los datos documentales actuales. Abrir **Apertura de lote**.
3. Guardar dos filas, por ejemplo `10.125001 MT` y `13.874999 MT`, con fechas de elaboración/vencimiento distintas, SUI y códigos Sernapesca válidos. Volver a abrir y comprobar los valores. Hasta este punto no debe existir ninguna contabilización ni creación de lote SAP.
4. Con peso de guía `24000 kg`, previsualizar y ejecutar la acción existente de ingreso SAP P1. Comprobar una sola llamada a `PurchaseDeliveryNotes`, `Quantity=24`, dos `BatchNumbers`, sus fechas/UDF, contenedor, folio, referencias base y bodega virtual. Repetir el clic: debe reutilizar el ingreso confirmado.
5. Continuar P1 y P2 con sus acciones actuales. Confirmar que Calidad en Planta conserva sus perfiles/acciones y que no aparecen Calidad en Patio, sus estados o botones.
6. Completar P3 con su fórmula propia. Para el caso exitoso usar peso real `24000 kg`. Previsualizar y ejecutar el traslado actual: debe llevar ambos lotes al TK confirmado en P2, validando su stock y sin otro ingreso `PurchaseDeliveryNotes`.
7. Probar apertura ausente, otra empresa/flujo/perfil, cantidad distinta, fechas inválidas, datos documentales incompletos y stock insuficiente. No debe enviarse la contabilización o traslado bloqueado. Con peso real P3 distinto, comprobar el mensaje de distribución pendiente y que no cambie ninguna cantidad guardada.
8. Con el simulador provocar rechazo 400, timeout posterior a creación y respuesta sin DocEntry. Verificar conservación de apertura, ausencia de confirmación prematura y conciliación por lectura sin un segundo POST. Abrir un registro histórico sin apertura y comprobar consulta y mensaje de regularización.

No se probó contra SAP real, ni siquiera QA SAP. Tampoco se ejecutó una prueba visual completa en un navegador ni concurrencia entre dos procesos PostgreSQL. El doble clic se prueba intercalando otro intento mientras el POST simulado está en curso; los bloqueos de filas se implementaron para PostgreSQL, pero las pruebas automáticas se ejecutaron en SQLite.
