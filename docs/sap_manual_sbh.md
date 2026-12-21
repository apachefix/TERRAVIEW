# SAP manual · Aceites SBH

Rama local `feature/sap-manual-sbh`, iniciada desde `investigacion/recepcion-manual-legacy` (commit `57a7916`). La modalidad es propiedad de la citación desde su creación mediante los códigos `RECEPCION_SAP_MANUAL_SBH` y `DESPACHO_SAP_MANUAL_SBH` de SECUENCIA (empresa 2) y el origen `sap_manual` de CITACION_DETALLE_OPERACIONAL. La planificación y su citación se crean en la misma transacción. El menú está en Planificaciones > SAP manual. Las citaciones aparecen en la bandeja habitual de Operación Planta y en Seguimiento Operacional.

## Mapeo de recepción

Legacy secuencia 43, RECEPCION DE ACEITES V-3. Aunque el catálogo de las etapas figuraba en empresa 1, las muestras correspondían a empresa 2. Se crean etapas con códigos propios de TerraView y las responsabilidades de Recepción Estanque SBH con Calidad.

| Legacy | Etapa TerraView · SAP manual | Responsable y evidencia |
| --- | --- | --- |
| 123 | Registro en patio | Asistente Recepción. Identidad y transporte del camión, guía, número y SUI si procede. |
| 123 | Guardia / Autorización ingreso planta | Guardia y Guardia Portería. Revisión documental, autorización de llegada física. |
| 126 | Pesaje Entrada | Operador Romana. COM_ENT cargado, peso kg, folio, patente y fecha. |
| Entre 126 y 127 | Toma de muestra / Analisis y calidad / Resultado Calidad | Asistente C D, Calidad, Asistente C D. Muestra, informe, resultado aprobado y revisión. |
| 127 | Ciclo Descarga | Sala Control o Asistente C D. Reserva de destino, lotes, inicio y fin de descarga. |
| 128 | Pesaje Salida | Operador Romana. COM_SAL vacío, peso kg, folio, patente y fecha. Neto = entrada − salida. Libera reserva. |
| Entre 128 y 129 | Registro movimiento SAP manual | Asistente Recepción. Referencia SAP, lotes definitivos y cantidades que cuadran con el neto. SUI, código Sernapesca y fechas por lote si se requiere apertura. |
| 129 | Autorizar Salida / Confirmar Salida | Asistente Recepción y Guardia Portería. Evidencias completas, checks auditados y salida física. |
| 191 | Rechazo de Calidad | Se registra el rechazo y conserva autorización y confirmación de salida. Se termina como RECHAZADO. |

## Mapeo de despacho

Legacy secuencia 6, DESPACHO DE ACEITES. El catálogo Legacy estaba en empresa 1 y las citaciones de la muestra en empresa 2. Las etapas manuales toman como base el Despacho desde Estanque SBH.

| Legacy | Etapa TerraView · SAP manual | Responsable y evidencia |
| --- | --- | --- |
| 84 | Registro en patio / Guardia / Autorización ingreso planta | Asistente Despacho, Guardia y Guardia Portería. Identidad y transporte, ejes y autorización. |
| 79 | Pesaje Entrada | Operador Romana. COM_ENT vacío, peso kg, folio, patente y fecha. |
| 61 | Aprobar Inicio de Carga / Ciclo Descarga (carga) | Asistente C D. Cinco criterios de inspección de la configuración vigente, ubicación, lotes e inicio/fin de carga. |
| 21 | Pesaje Salida | Operador Romana. COM_SAL cargado, peso kg, folio, patente, fecha y MOP/Ejes. Neto = salida − entrada. |
| 23 | Cierre Proceso de Carga / Emision de documentos | Asistente C D. Sellos, conformidad, tipo, número y archivo de guía o factura. |
| Entre 23 y 91 | Registro movimiento SAP manual | Asistente C D. Referencia SAP y detalle de lotes conciliado con el neto. |
| 91 | Autorizar Salida / Confirmar Salida | Asistente Despacho y Guardia Portería. Evidencias, checks y salida física. |
| 141 | Rechazo de inspección | Se registra qué controles fallaron, autorización y confirmación de salida. Se termina como RECHAZADO. |

## Persistencia y controles

- Los datos provenientes de SAP en la planificación se capturan localmente, incluidos código, producto, socio, documento base cuando existe, cantidad y almacén/ubicación. Se conserva el maestro de destinos y se vincula el ITEM local si existe.
- Los pesos se registran en kg y en DO_NPESO, además de DO_CVALOR. Se valida que sean positivos, que el neto tenga el sentido correcto, que los tickets pertenezcan a la patente/ciclo, sus fechas estén en orden y que el archivo no haya sido usado en otro pesaje manual. Si el PDF incluye patente o folio legible, también se contrasta con los campos capturados.
- Los documentos se registran en CITACION_DOCUMENTO mediante el expediente vigente. Se exige archivo legible y se comprueba su existencia al cierre.
- La apertura de lote se indica en la planificación. Si el ITEM local requiere trazabilidad Sernapesca, el servidor exige apertura. Para ese caso se usa la validación local vigente de SUI, producto Sernapesca, cantidades y fechas. El catálogo externo de SAP deberá ser constatado por el responsable cuando contabilice el documento.
- El movimiento SAP exitoso queda acreditado por MANUAL_REFERENCIA_SAP en DATO_OPERACION, con US_NID y DO_FFECHAREGISTRO. Se exige el número de guía/factura, lote(s), saldo neto, documentos y autorizaciones previas para el cierre exitoso. El rechazo previo al movimiento conserva su propia autorización y salida.
- Las transiciones bloquean la citación en una transacción y verifican empresa, etapa activa y perfil. Registran ETAPA_LOG, OPERACION_PLANTA_LOG y SYSLOGGER. NOTIFICACION usa el servicio existente y los usuarios activos con el perfil responsable y membresía de la empresa. Se resuelve el aviso anterior y el identificador de etapa evita avisos duplicados por reintento.
- Las rutas integradas rechazan citaciones de modalidad manual. La correlación de Calidad externa excluye estos registros. Se mantienen los identificadores de los flujos integrados existentes.

## Accesos verificados y asignados (desarrollo local)

El 18-12-2026 se confirmó la identidad de PostgreSQL del PC antes de escribir: proceso `postgres` (PID 7180) escucha el puerto 5432, servidor SQL `127.0.0.1:5432`, base `TERRAVIEW_DB`, PostgreSQL 16.13, sin réplica. Se utilizó el perfil RBAC existente `PRIORIZAR_PLANIFICACION_SBH` (ID 35), habilitado y sin permisos de vistas adicionales. El alcance se interpreta solo para empresa 2 conforme a `alcance_planificacion_por_empresa`.

| Cuenta | Cambio local | Recepción | Despacho |
| --- | --- | --- | --- |
| MAESC | Agregado PRIORIZAR_PLANIFICACION_SBH; membresía 2 existente | Sí | Sí |
| JNOVOA | Agregada relación USERS_EMPRESA con empresa 2 y PRIORIZAR_PLANIFICACION_SBH | Sí | Sí |
| ELI | Ya tenía membresía 2 y perfil de planificación completo | Sí | Sí |
| RGONZALEZ | Agregado PRIORIZAR_PLANIFICACION_SBH; membresía 2 existente | Sí | Sí |

Las cuatro cuentas conservan los perfiles anteriores. Asistente Bodega de JNOVOA sigue circunscrito a Terramar (empresa 1). Los perfiles de cada etapa determinan sus acciones operativas. No se incorporaron nombres de cuenta en las reglas del módulo.

Comprobación con sesión autenticada de cada cuenta, sobre PostgreSQL local: menú con ambas opciones en empresa 2, GET a las dos páginas 200, POST de creación 302 con datos sintéticos (revertido tras verificar la creación). En empresa 1 el menú está oculto y GET/POST a las dos rutas devuelven 403. Los dos recorridos completos que siguen se conservaron como evidencia.

## Variantes y reglas aplicadas

En el formulario SAP manual, se elige el flujo operativo equivalente. Las secuencias manuales por variante conservan su identidad desde planificación; las de Estanque de la implementación inicial mantienen sus códigos.

| Operación / variante | Código integrado de referencia | Calidad / control de carga | Pesaje y MOP/Ejes |
| --- | --- | --- | --- |
| Recepción Estanque SBH | RECEPCION_ESTANQUE_SBH | Calidad en planta, toma, análisis y resultado; destino con reserva | COM_ENT cargado y COM_SAL vacío |
| Recepción Estanque SBH – Calidad en patio | RECEPCION_ESTANQUE_SBH | Inicio y fin de toma por Calidad, resultado e informe aprobado para el camión vigente, revisión por Asistente C D y autorización Portería. Reutiliza la misma condición de muestra aprobada en patio; se omite repetir la toma en planta. Registro MUESTREO_PATIO | COM_ENT cargado y COM_SAL vacío |
| Recepción Bodega externa | RECEPCION_BODEGA_EXTERNA | Muestreo y decisión de Calidad (en flujo integrado es un control paralelo); en manual se finaliza antes de autorizar salida a bodega. Asistente C D autoriza salida temporal y Guardia Portería registra el retorno | COM_ENT cargado y COM_SAL vacío |
| Recepción Trasvasije | RECEPCION_TRASVASIJE | Misma toma, análisis, revisión y ciclo que la recepción con Calidad; destino del maestro local | COM_ENT cargado y COM_SAL vacío |
| Despacho Estanque SBH | EST_SBH_CLIENTE | Cinco criterios de inspección, ciclo de carga por Asistente C D, cierre, sellos y documentos | COM_ENT vacío, COM_SAL cargado y MOP/Ejes obligatorio según la función vigente |
| Despacho Bodega externa | BODEGA_EXTERNA_CLIENTE | Asistente Recepción autoriza salida inicial, Guardia Portería registra retorno. Asistente C D registra lotes cargados y documentos; sin inspección ni cierre de carga en planta | COM_ENT vacío, COM_SAL cargado; MOP no requerido |
| Despacho Trasvasije | TRASVASIJE_CLIENTE | Sala Control realiza ciclo; Asistente C D cierra carga y registra documentos. Asistente Recepción autoriza salida | COM_ENT vacío, COM_SAL cargado; MOP no requerido |
| Despacho Patio | BODEGA_PATIO_CLIENTE | Sala Control realiza ciclo; Asistente C D cierra carga y registra documentos. Asistente Recepción autoriza salida | COM_ENT vacío, COM_SAL cargado; MOP no requerido |

Se reutilizan los pasos y responsables de las configuraciones vigentes, así como la función `es_pesaje_salida_mop_despacho_terramar` sobre el identificador de la variante equivalente. En Bodega Externa se captura su nombre efectivo y se registra el estado temporal fuera de planta y el retorno físico antes del pesaje de salida.

**Lotes:** para las recepciones se confirma apertura de lotes en planificación, con la condición del ITEM local de TerraView que obliga apertura cuando corresponde trazabilidad Sernapesca. Requiere SUI y validación local de código, elaboración, vencimiento y cantidades si se selecciona apertura. Cuando no aplica apertura se conservan identificador y cantidad del lote conciliados con el neto. Para los despachos, se registran lotes del ciclo y se concilian con el neto real antes de acreditar el movimiento SAP. El responsable verifica el catálogo específico y la contabilización directamente en SAP, sin conexión del flujo manual.

**Supuestos de desarrollo:** en Bodega Externa se solicita el nombre de la bodega de operación porque el maestro de destinos de recepción enumera ubicaciones físicas de planta. En despacho externo, el lote efectivo se registra al documentar la carga realizada fuera de planta. La aprobación de Calidad externa se registra de forma secuencial antes de salida, para preservar el control sin generar esperas automáticas. El rechazo en patio conduce a autorización y confirmación de retirada sin acreditar un movimiento que todavía no se realizó. El cierre exitoso exige referencia SAP y la conciliación de lotes. Las secuencias especializadas de Prosesa por pisos, New Jersey por procesos, Transferencia entre bodegas y Servicios conservan sus flujos específicos; su operación física difiere del recorrido general de aceite cargado/vacío. Este menú manual cubre las variantes de aceite descritas en la tabla, sin asumir el cierre de un proceso de contenedor especializado.

## Evidencia de pruebas en PostgreSQL local

Migración 0150 aplicada en la base local. Ejecución con sesiones autenticadas de los responsables vigentes y documentos PDF sintéticos. Se bloquearon las conexiones de red y los disparadores de SAP/Romana durante la ejecución HTTP. Se comprobaron la fila de cada citación en la bandeja y en Seguimiento Operacional, las notificaciones de los destinatarios, cierre de cada etapa, existencia y descarga de sus archivos. Las citaciones cerradas están persistidas en la base de desarrollo.

| Flujo | Planificación | Citación | Patente | Destino | Peso neto | Referencia SAP | Resultado |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Recepción | 1476 | 39872 | QA52B9 | SBH / TK07 | 20.000 kg | QA-SAP-981100 (BAROS) | TERMINADO, 4 documentos, 40 avisos resueltos |
| Despacho | 1477 | 39873 | QAAFBE | SBH / TK16 | 20.000 kg | QA-SAP-981200 (Asistente_C_D) | TERMINADO, 4 documentos, 44 avisos resueltos |

Se validó que los avisos de la citación estén todos resueltos, sin duplicados por usuario y etapa, los cuatro archivos de cada citación sean descargables y el camión quede con estado SALIDA_CONFIRMADA. La primera selección de TK05 fue bloqueada por una reserva real vigente. Se repitió la prueba usando un destino libre, preservando esa reserva. Los intentos de prueba revertidos no dejaron citaciones ni documentos registrados.

Informe estructurado con los usuarios, etapas, permisos y documentos: `tmp/sap_manual_validacion/20261218_134324_997e/resultados.json`.

## Prueba manual en navegador

En el servidor de desarrollo local (127.0.0.1:8000), iniciar sesión y seleccionar Aceites SBH. Abrir Planificaciones > SAP manual. Rutas:

- Nueva recepción: `http://127.0.0.1:8000/planificaciones/sap-manual/recepcion/`.
- Nuevo despacho: `http://127.0.0.1:8000/planificaciones/sap-manual/despacho/`.
- Citaciones de evidencia cerradas: `/sap-manual/citacion/39872/` y `/sap-manual/citacion/39873/`.
- Seguimiento: `/seguimiento-operacional/`. La etiqueta de cada variante identifica SAP manual y el botón Cita abre el registro.
- Bandeja Operación Planta: `/cit_listall_recepciones/?contexto=operacion_planta&tipo=RECEPCION&_empresa_id=2` (cambiar tipo por DESPACHO).

### Datos nuevos para tu prueba

Se generaron PDF diferentes de los ya utilizados. Directorio `C:/Dev/TERRAVIEW/tmp/sap_manual_validacion/20261218_134324_997e`, carpetas `navegador_recepcion` y `navegador_despacho`. No reutilizar los documentos de las citaciones cerradas porque el servidor detecta un ticket repetido.

| Dato | Recepción de prueba | Despacho de prueba |
| --- | --- | --- |
| Planificador (cualquiera de las cuatro cuentas) | MAESC | JNOVOA |
| Variante | Estanque SBH | Estanque SBH |
| Proveedor / cliente | SOCIO QA | SOCIO QA |
| Código / producto | QA-SAP-MANUAL / Aceite sintético QA | QA-SAP-MANUAL / Aceite sintético QA |
| Cantidad estimada | 20.000 kg | 20.000 kg |
| Almacén / ubicación | SBH / TK07 (comprobar disponibilidad) | SBH / TK16 |
| Destino despacho | — | Destinatario QA |
| Apertura de lote | Sí | — |
| Motivo | Ensayo navegador SAP manual | Ensayo navegador SAP manual |
| Patente | QA41B5 | QA422D |
| Número guía / factura | 982100 | 982200 |
| Conductor / RUT / teléfono | Conductor QA / 11111111-1 / 912345678 | Igual |
| Transportista / RUT / modalidad | Transporte QA / 11111111-1 / Cliente | Igual; 5 ejes |
| COM_ENT folio / peso | 982101 / 32.000 kg | 982201 / 12.000 kg |
| COM_SAL folio / peso | 982102 / 12.000 kg | 982202 / 32.000 kg |
| SUI | QA-SUI-982100 | — |
| Lote al iniciar ciclo | QA-LOTE-982100 | QA-LOTE-982200 |
| Lotes definitivos al registrar SAP | QA-LOTE-982100 \| 20000 \| 44970 \| 2026-01-01 \| 2027-12-31 | QA-LOTE-982200 \| 20000 |
| Referencia SAP manual sintética | QA-SAP-982100 | QA-SAP-982200 |

Seleccionar fecha de citación disponible. Registrar las fechas de tickets desde la hora de llegada y el inicio/fin del ciclo en orden, sin usar horas futuras. Los PDF contienen la patente y el folio indicados.

### Recepción

| Usuario | Acción y archivo |
| --- | --- |
| MAESC | Crear planificación y citación. |
| BAROS | Registro en patio, guía `guia_982100.pdf`, número, SUI y transporte. |
| Guardia | Confirmar revisión de identidad y documentos. |
| Guardia_Porteria | Autorizar ingreso a planta. |
| Operador_romana1 | COM_ENT `ent_982101.pdf`, 32.000 kg. |
| Asistente_C_D | Confirmar toma de muestra. |
| Calidad | Aprobar resultado y adjuntar `calidad_982103.pdf`. |
| Asistente_C_D | Revisar aprobación; iniciar descarga con TK07 y lote; finalizar descarga. |
| Operador_romana1 | COM_SAL `sal_982102.pdf`, 12.000 kg. |
| BAROS | Registrar referencia y lotes definitivos, después autorizar salida. |
| Guardia_Porteria | Confirmar salida física. |

### Despacho

| Usuario | Acción y archivo |
| --- | --- |
| JNOVOA | Crear planificación y citación. |
| Asistente_Despacho | Registro en patio con patente, cinco ejes y datos de transporte. |
| Guardia | Confirmar revisión de identidad y documentos. |
| Guardia_Porteria | Autorizar ingreso. |
| Operador_romana1 | COM_ENT `ent_982201.pdf`, 12.000 kg. |
| Asistente_C_D | Cumplir cinco criterios de inspección, iniciar ciclo con TK16 y lote, finalizar carga. |
| Operador_romana1 | COM_SAL `sal_982202.pdf`, 32.000 kg, y MOP/Ejes `mop_982204.pdf`. |
| Asistente_C_D | Confirmar cierre con sello SELLO-QA; emitir factura FE 982200, adjuntar `guia_982200.pdf`. Registrar referencia y lotes definitivos. |
| Asistente_Despacho | Autorizar salida. |
| Guardia_Porteria | Confirmar salida física. |

**Resultado esperado:** antes de concluir cada etapa existe aviso para el responsable; tras guardar se resuelve y aparece el siguiente. El neto debe ser 20.000 kg, con cuatro documentos, referencia manual, usuario/fecha, bitácora completa, estado TERMINADO y salida confirmada. Si se omite un documento, se ingresa un peso invertido, se utiliza una patente/folio incompatible con el PDF, se intenta avanzar con otro perfil o se reenvía una etapa ya procesada, la transición se bloquea. Para probar rechazo, en Despacho seleccionar NO_CUMPLE en la inspección; la etapa de autorización de salida permite terminar como RECHAZADO. El control MOP/Ejes solo es obligatorio en Estanque.

## Pruebas automatizadas

Runner de SQLite desechable con los casos sintéticos y regresiones de planificación, permisos, SAP, Romana, Calidad y Sernapesca:

```powershell
venv/Scripts/python.exe -m apps.home.tests.run_sbh_cierre apps.home.tests.test_sap_manual apps.home.tests.test_planificador_terramar_multiperfil apps.home.tests.test_ticket_mop_despacho_sbh apps.home.tests.test_planificacion_despacho_sbh_persistencia apps.home.tests.test_sbh_cierre_borrador apps.home.tests.test_calidad_revision_manual apps.home.tests.test_planificacion_tipo_presentacion apps.home.tests.test_navigation_empresa_url apps.home.tests.test_trazabilidad_sernapesca_sbh apps.home.tests.test_muestreo_patio apps.home.tests.test_sbh_ruta_calidad_planta
```

Resultado final: 146 pruebas ejecutadas, 145 aprobadas, una omitida histórica, cero errores o fallos.

Servidor de desarrollo iniciado en 127.0.0.1:8000 (lanzador PID 44316, escucha PID 33212). Las solicitudes sin sesión redirigen al login.

Despliegue y permisos de producción se gestionan aparte.
