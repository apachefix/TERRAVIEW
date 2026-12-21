# Corrección de borradores de Despacho SBH

## Causa y alcance

Rama `feature/despacho-sbh-borradores` desde `main`. La referencia local #40176 es Despacho SBH `EST_SBH_CLIENTE`, salida FE, acuerdo interno 4717, línea AgrLineNum 1, artículo 950066, cantidad planificada 27 y dirección DESTINO CASTRO. La copia local consultada no tenía una carga operacional ni un intento de borrador para esa citación. La reproducción usa entidades sintéticas en SQLite en memoria y clientes SAP simulados.

El constructor operacional original ya distinguía GD, FE y FE_RESERVA. El envoltorio sap_despacho_payload sobrescribía DocObjectCode con 15, ReserveInvoice con tNO e Indicator con 52. La documentación y las pruebas vigentes confirman FE como factura.

## Unidad y trazabilidad

Se consultan OAT1.UomEntry y OAT1.UomCode de la línea seleccionada del acuerdo. Se verifican la identidad en OUOM y la unidad de inventario OITM.IUoMEntry. Se envían UoMEntry y UoMCode en cada DocumentLine. Una unidad ausente, inconsistente o que requiera una conversión a inventario sin implementar bloquea antes del POST e identifica acuerdo, línea y artículo. Las cantidades de inventario y de documento deben compartir unidad y NumPerMsr debe ser 1 cuando está informado.

AgreementNo conserva el AbsID interno. AgreementRowNumber toma exactamente OAT1.AgrLineNum de la línea seleccionada. ShipToCode conserva el código de dirección guardado en CDD_CDESTINO. Se conservan el warehouse y todos los BatchNumbers, cuya suma debe coincidir con Quantity.

## Tipo, serie e indicador

| Salida | DocObjectCode | Indicator | ReserveInvoice |
|---|---|---|---|
| GD | 15 | 52 | ausente |
| FE | 13 | 33 | tNO |
| FE_RESERVA | 13 | 33 | tYES |

Se verifica la serie elegida en NNM1, su objeto, subtipo normal y estado habilitado. También se comprueba que el indicador exista en OIDC. NNM1.Indicator es un indicador de período.

**La serie autorizada de producción para FE de Despacho SBH es 148 / FacElec2**, confirmada por el responsable el 21/12/2026. La configuración que debe aplicar el entorno productivo es la siguiente.

```dotenv
SAP_SBH_DESPACHO_DRAFT_SERIES_FE=148
```

La aplicación obtiene el valor con `company_value(2, 'DESPACHO_DRAFT_SERIES_FE')`, que consulta SAP_SBH_DESPACHO_DRAFT_SERIES_FE mediante la configuración del entorno. La serie sigue siendo configurable por ambiente. El número 148 se usa en la prueba de la configuración productiva con SAP simulado.

La serie 120 del primer ejemplo es exclusivamente sintética. Se conserva en tmp/despacho_sbh_40176_payload_simulado.json como evidencia de aquella prueba. Cada ambiente debe configurar una serie válida de su propia sociedad SAP.

FE exige una serie explícita. Si falta su configuración, el valor es inválido, la serie no existe o su tipo, indicador, subtipo o estado son incompatibles, el envío se bloquea antes del POST. GD conserva SAP_SBH_DESPACHO_DRAFT_SERIES_GD y su respaldo en la serie general existente. FE_RESERVA conserva su configuración específica y su respaldo anterior.

La variable se establece temporalmente dentro de las pruebas. La configuración local persistente y la configuración productiva se administran en sus respectivos entornos. Esta tarea verifica la configuración productiva con metadatos SAP simulados.

## Conciliación

Se busca en Drafts por el Comments original del intento antes de cualquier nuevo POST. Se mantienen el registro CITACION_DESPACHO_DRAFT_SAP y su clave_idempotencia. Una coincidencia única se lee completa y se compara por tipo, serie, indicador, cliente, dirección, referencia, líneas de acuerdo, unidad, estanque, cantidades y lotes. Si coincide, se guarda su DocEntry como CREADO y se registran usuario, fecha y referencia de conciliación.

ERROR puede reenviar únicamente después de una búsqueda correcta sin coincidencias. INCIERTO y ENVIANDO permiten conciliar una coincidencia y quedan pendientes de revisión si no hay coincidencias. Una consulta fallida, paginada, ambigua o un documento distinto bloquean el POST. Los borradores CREADO conservan su reutilización vigente.

El modal muestra el error persistido y la acción disponible. Después de la solicitud refresca el estado guardado, mantiene bloqueada la edición de cargas con envíos iniciados y bloquea envíos mientras procesa o si falla la actualización del resultado.

## Validación

El caso sintético usa acuerdo 4717, línea 1, artículo 950066 sin unidad de venta predeterminada, UoMEntry=2, UoMCode=MT, ShipToCode=DESTINO CASTRO y TK06. Los lotes QA-A y QA-B aportan 12 y 15 MT.

La prueba test_serie_fe_148_se_lee_del_entorno_y_llega_al_post_simulado configura la variable de entorno en 148 y recorre la construcción y el envío con un cliente simulado. Comprueba DocObjectCode=13, Indicator=33, Series=148, UoMEntry=2, UoMCode=MT y el total de 27 MT.

Se prueban también una serie FE ausente, cero, inexistente o asignada a entregas, la configuración GD específica y general, y la lectura de series diferentes por ambiente. Los casos inválidos se detienen antes de crear el cliente de envío.

La validación de la serie confirmada ejecutó 89 pruebas de los módulos de payload, carga operacional y folio documental, todas aprobadas. `manage.py check` y la comprobación de migraciones finalizaron correctamente.

La regresión incluye metadatos de unidad faltantes, unidad incompatible, conversión indefinida, línea no consecutiva 7, combinaciones documentales, conciliación de ERROR e INCIERTO, referencia existente, búsqueda fallida, resultados múltiples, consulta incompleta, documento distinto y visualización del error. La comprobación anterior de Chrome usa el componente JavaScript real con respuestas sintéticas.

La batería ampliada anterior ejecutó 120 casos, con 119 aprobados y un error histórico en test_bloque_historico_permanece_fuera_del_formulario_activo. Esa prueba busca un fragmento ausente de operacion_planta.html. Se comprobó que la plantilla coincide con main y que el fallo se reproduce con ese contenido.

No se requieren migraciones. La #40176 permanece pendiente del reintento autorizado en su entorno correspondiente.

## Referencias

- SAP documenta la línea del acuerdo y sus identificadores de unidad. [Tabla OAT1 de SAP](https://help.sap.com/doc/089315d8d0f8475a9fc84fb919b501a3/10.0/en-US/SDKHelp/OAT1.html)
- Propiedad de línea documental. [AgreementRowNumber](https://help.sap.com/doc/089315d8d0f8475a9fc84fb919b501a3/10.0/en-US/SDKHelp/SAPbobsCOM~Document_Lines~AgreementRowNumber.html)
- Series e indicador de período. [Tabla NNM1 de SAP](https://help.sap.com/doc/089315d8d0f8475a9fc84fb919b501a3/10.0/en-US/SDKHelp/NNM1.html)
- Códigos de documentos tributarios. [Formato DTE del SII](https://www.sii.cl/factura_electronica/factura_mercado/formato_dte.pdf)
