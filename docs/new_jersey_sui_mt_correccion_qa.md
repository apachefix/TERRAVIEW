# Corrección de SUI y MT en apertura New Jersey

Validación de desarrollo del 9 de diciembre de 2026. No se desplegó ni se contabilizó en SAP real. Se conservaron los cambios locales anteriores.

## Referencia vigente verificada antes de editar

Se siguió la ruta ejecutable actual, no una variante histórica de preparación de borradores:

1. `PLANIFICACION_CITACION_REVISION_ASISTENTE` publica el enlace `sbh_apertura_lote` para Estanque SBH. `pla_listone.html` utiliza ese enlace.
2. La ruta `/planificacion/<plan>/citacion/<id>/apertura-lote/` de `apps/home/urls.py` ejecuta `apertura_lote_views.ventana` y `_ventana` con el servicio `apertura_lote`.
3. `apps/templates/home/PLANIFICACION/apertura_lote.html` activa `data-unidad-fija-mt` y `data-sui-comun` para Estanque. Incluye el botón único `confirmar-sui`, su estado y `assets/js/apertura-lote.js?v=sui-confirmar-20261207`.
4. El JavaScript vigente `confirmarSui()` valida la entrada y envía `{accion: "confirmar_sui", sui_comun: valor}` al mismo endpoint. Solo muestra confirmado después de recibir la confirmación del servidor. No vuelve a confirmar al guardar lotes.
5. `_ventana` despacha esa acción a `apertura_lote.confirmar_sui()`. El servicio bloquea la citación, comprueba permisos/etapa/requisito y usa `validar_sui()`: texto obligatorio, espacios recortados y máximo efectivo de 30 caracteres; no trunca.
6. Se persiste un único dato por citación en `SBH_SUI_RECEPCION_CONFIRMADO`, con `sui`, `confirmado`, `usuario_id` y `fecha_iso`. `estado_sui()` recupera ese dato al abrir; antes de confirmar, toma como sugerencia la SUI del camión de ingreso.
7. Una confirmación repetida con el mismo valor es idempotente; un valor diferente se rechaza. `detalle_con_sui_comun()` aplica el valor confirmado a todas las filas. Guardar lotes sin confirmar primero devuelve el mensaje vigente de Estanque.

Las acciones históricas `accion=sap` y `accion=preview` del endpoint no ejecutan el flujo de confirmación: están retiradas de esa pantalla y devuelven 410. Las copias bajo `tmp/sap-empresa-baseline` tampoco son rutas de la aplicación activa.

## Corrección

New Jersey ya usaba el template y JavaScript anteriores, pero su servicio devolvía `captura_en_mt=False` y no conectaba el estado común de SUI. Por ello aparecían el selector y “Cantidad por lote (Sin información)”, y no se ejecutaba la confirmación vigente.

Ahora New Jersey habilita la misma captura fija en MT y delega en el servicio común las funciones de SUI, sus mensajes, persistencia y conversión para captura. El servicio común admite una política explícita de flujo; su valor predeterminado sigue siendo Estanque SBH. No se cambiaron su template, JavaScript, ruta ni reglas de SUI en esta corrección.

- Nuevas aperturas: el backend guarda siempre MT, incluso si el cliente omite la unidad y el pedido SAP no informa unidad. El payload que intente declarar kg se rechaza; no aparece ningún selector ni se pide confirmar unidad al usuario.
- Históricos conocidos en kg: se convierten exactamente a MT para mostrar y editar. La consulta no modifica el dato original. Al guardar la captura convertida se registra MT; al reabrir no se vuelve a dividir. Un payload histórico que siga declarando kg no se relabela como MT.
- Históricos sin unidad de origen: conservan el bloqueo de regularización; no se adivina su unidad.
- La SUI se confirma una sola vez y se recupera confirmada y de solo lectura al cerrar/reabrir. Se conserva el mismo contrato de Estanque.
- Las reservas anteriores de candidatos solo se reutilizan si también coinciden cantidades, fechas, producto Sernapesca y SUI confirmada actuales.
- No cambian la conversión del peso de guía a MT, los disparadores P1/P3, Calidad en Planta ni los permisos de captura. No se agrega Calidad en Patio.

## Archivos de esta corrección

| Archivo | Cambio |
| --- | --- |
| `apps/home/services/apertura_lote.py` | Permite reutilizar la lógica vigente de SUI y normalización de captura con una política explícita; Estanque conserva el comportamiento por defecto. |
| `apps/home/services/apertura_lote_new_jersey.py` | Conecta SUI común, MT fija en backend, conversión explícita de históricos y validación de atributos de candidatos. |
| `apps/home/tests/test_apertura_new_jersey.py` | Regresiones de confirmación, recarga, mensajes inválidos, MT fija y antiguos kg; ajusta expectativas a SUI común. |
| `apps/home/tests/test_sap_recepcion_new_jersey_p1.py` | Actualiza el fixture de apertura previamente capturada para incluir su SUI confirmada. |
| `apps/home/tests/browser_apertura_new_jersey_sui_mt.py` | Prueba real de navegador contra Django y SQLite desechable, con red externa/SAP bloqueados. |
| `docs/new_jersey_apertura_lotes_qa.md` | Actualiza el informe anterior con el contrato vigente y la evidencia nueva. |
| `docs/new_jersey_sui_mt_correccion_qa.md` | Este informe. |
| `reportes/new_jersey_sui_mt_qa/` | Cuatro capturas y traza `resultado.json`. |

No requiere migraciones.

## Pruebas y resultados

```powershell
venv/Scripts/python.exe -m apps.home.tests.run_apertura_new_jersey
venv/Scripts/python.exe -m apps.home.tests.browser_apertura_new_jersey_sui_mt
```

- **127 pruebas aprobadas** en la suite específica, con regresiones de SUI/MT de Estanque, ingreso P1 y traslado P3. Incluyen el peso de guía de 24000 kg convertido a 24 MT, sin modificar esa conversión.
- **1 recorrido de navegador aprobado** en Chrome 158 contra el endpoint, template, JavaScript y persistencia reales de Django, con datos sintéticos en SQLite desechable.
- SUI inválida: vacía, solo espacios, más de 30 caracteres y tipos no textuales rechazados por el servidor, con los mismos mensajes de Estanque. La captura visual verifica también el rechazo de 31 caracteres por el JavaScript vigente.
- Confirmación persistida antes de guardar lotes; tras recargar conserva valor, estado, campo de solo lectura y botón deshabilitado.
- Guardado y reapertura de dos lotes: 10.125001 y 13.874999 MT, total 24 MT, con fechas distintas y SUI común confirmada.
- La traza del navegador contiene exactamente dos POST al endpoint local: `confirmar_sui` y `guardar`. **Cero POST de contabilización**, creación de lotes, borradores o traslados SAP.
- `git diff --check`: sin errores.

Logs: `tmp/new_jersey_sui_mt_tests.log` y `tmp/new_jersey_sui_mt_browser.log`.

## Evidencia visual local y caso de reproducción

Las capturas y trazas de `reportes/` se conservan localmente y se excluyen de Git. Para regenerarlas, definir `CHROMEDRIVER` como indica [desarrollo local](desarrollo_local.md) y ejecutar la prueba de navegador.

No se accedió a la citación operacional #39815 ni se modificaron datos productivos. Se usó un caso equivalente **sintético #39815**, indicado expresamente en las capturas, dentro de la base local desechable. No se validó contra una base QA operacional ni SAP real.

1. Ingreso: MT fija, pedido sin unidad y SUI pendiente: `reportes/new_jersey_sui_mt_qa/01_ingreso_mt_sui_pendiente.png` (evidencia local).
2. SUI inválida sin persistencia: `reportes/new_jersey_sui_mt_qa/02_sui_invalida.png` (evidencia local).
3. SUI confirmada, persistida y recuperada al recargar: `reportes/new_jersey_sui_mt_qa/03_sui_confirmada_tras_recargar.png` (evidencia local).
4. Apertura guardada y reabierta: dos lotes y total 24 MT: `reportes/new_jersey_sui_mt_qa/04_apertura_guardada_reabierta.png` (evidencia local).
5. Traza de resultados y POST locales: `reportes/new_jersey_sui_mt_qa/resultado.json` (evidencia local).

Para repetir: ejecutar los comandos anteriores. Para una validación manual en QA operacional, abrir Ingreso de camión con Asistente de Recepción, entrar en Apertura de lote y repetir los cuatro pasos visuales. Confirmar SUI, cerrar/reabrir, guardar las cantidades en MT y volver a abrir. Estas acciones solo deben persistir datos locales; no ejecutar las acciones SAP de P1/P3 para validar esta corrección.
