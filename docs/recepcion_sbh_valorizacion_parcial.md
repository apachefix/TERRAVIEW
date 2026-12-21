# Valorización de recepciones parciales SBH

## Construcción

La corrección parte de main en `feature/recepcion-sbh-valorizacion-parcial`. El constructor compartido de recepciones SBH omite `LineTotal` y `RowTotalFC` del payload. Conserva `BaseType=22`, `BaseEntry` y `BaseLine`, y envía las condiciones comerciales de la línea del pedido mediante `UnitPrice`, `DiscountPercent`, `Currency`, unidad y factor de unidad. El precio ya corresponde a la unidad del documento y el factor de inventario no vuelve a multiplicar el importe.

Se calcula un neto de control con Decimal y redondeo ROUND_HALF_UP. La precisión procede de OCRN.Decimals y, cuando corresponde al valor predeterminado, de OADM.SumDec. Se verifica LineTotal en moneda local o RowTotalFC en moneda extranjera. El cálculo usa UnitPrice y aplica el descuento de línea una vez. El descuento de cabecera se conserva por separado y no se vuelve a aplicar al neto de fila. Se bloquea la operación si faltan precio, moneda, unidad, factor o precisión. Las conversiones entre moneda de precio y moneda de documento diferentes requieren una definición explícita y quedan bloqueadas.

El PATCH de Estanque SBH reconstruye las condiciones desde el pedido actual. Una captura histórica con el total completo del pedido no se reutiliza como importe de la cantidad parcial. Los datos documentales y las reglas de lotes conservan sus controles vigentes.

## Cierre y conciliación

Antes del PATCH, el cierre consulta la línea base y contrasta el payload con las condiciones autorizadas. Guarda las condiciones esperadas en la preparación del intento.

Después del PATCH, realiza un GET del borrador. Comprueba cantidad, precio, descuentos de línea y documento, moneda, unidad, factor, referencias al pedido y neto. Solo una verificación conforme permite llamar a DraftsService_SaveDraftToDocument. Una diferencia devuelve los valores esperado y recibido y conserva el caso pendiente de revisión.

El ingreso definitivo pasa por la misma verificación comercial y por las comprobaciones vigentes de referencias, lotes y documentos. El DocEntry se guarda en cuanto SAP lo comunica o la conciliación lo encuentra, antes de cualquier validación posterior que pueda fallar. Si el documento creado difiere, se conservan su DocEntry y respuesta y se registra INCIERTO con verificación pendiente. Un reintento con ese DocEntry consulta el documento existente y conserva la referencia original. No vuelve a reservar lotes, hacer PATCH ni convertir otro borrador. Las consultas repetidas que encuentran la misma diferencia conservan una sola entrada equivalente de error en el historial.

## Reproducción con SAP simulado

| Referencia | Cantidad MT | Precio USD/MT | Neto USD esperado | Total incorrecto del pedido |
|---|---|---|---|---|
| #40149 | 29,65 | 1.630 | 48.329,50 | 1.643.040,00 |
| #40144 | 25,76 | 1 | 25,76 | 11.886,578 |

Para ambos casos se verifican creación y PATCH sin el total heredado, resultado correcto y bloqueo de la conversión si el GET devuelve el importe incorrecto. También se cubren descuento legítimo, descuento de cabecera separado, redondeo monetario, factor de unidad, moneda extranjera, condiciones modificadas antes del PATCH y reintento de un ingreso materializado con valorización incorrecta.

Los escenarios específicos usan SQLite en memoria y SAP simulado. Los tests de cierre sin apertura y de producción simulada ejercitan los validadores comerciales reales. Los fixtures históricos mínimos de lotes y transiciones aíslan los nuevos controles comerciales mediante mocks y mantienen sus comprobaciones operacionales.

La batería ampliada contiene cinco fallos preexistentes en `test_sap_recepcion_update_marcha_blanca`. Cuatro casos esperan la antigua acción de actualización o generación de lote en una etapa donde main ya la bloquea. El quinto espera una llamada al generador sin el argumento empresa_id. Se reprodujeron los mismos cinco fallos ejecutando las funciones originales de main en memoria. Las pruebas y sus expectativas ajenas a esta corrección se conservan.

La ejecución final comprende 125 casos, con 120 aprobados y los cinco fallos históricos descritos. Los chequeos de Django y de migraciones finalizaron correctamente.

## Verificación local

```powershell
venv/Scripts/python.exe -m apps.home.tests.run_sbh_cierre apps.home.tests.test_recepcion_sbh_valorizacion apps.home.tests.test_sap_recepcion_estanque_sbh_udf apps.home.tests.test_sap_recepcion_estanque_sbh_unidades apps.home.tests.test_sbh_cierre_sin_sui apps.home.tests.test_sbh_cierre_produccion_sin_apertura
venv/Scripts/python.exe manage.py check
venv/Scripts/python.exe manage.py makemigrations --check --dry-run
```

No se requieren migraciones. Las reproducciones no modifican documentos SAP reales ni las citaciones locales de referencia.

## Referencias SAP

- Precio unitario bruto usado con el descuento autorizado. [UnitPrice](https://help.sap.com/doc/089315d8d0f8475a9fc84fb919b501a3/10.0/en-US/SDKHelp/SAPbobsCOM~Document_Lines~UnitPrice.html)
- Precisión por moneda. [OCRN](https://help.sap.com/doc/089315d8d0f8475a9fc84fb919b501a3/10.0/en-US/SDKHelp/OCRN.html)
- Moneda local y parámetros generales. [OADM](https://help.sap.com/doc/089315d8d0f8475a9fc84fb919b501a3/10.0/en-US/SDKHelp/OADM.html)
