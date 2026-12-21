# Integración SBH, 21 de diciembre de 2026

Base: `origin/main` en `1291502d2646ffce21800a3185cdb0815e77067a`.
Rama de preparación: `integracion/correcciones-sbh-20261221`.
Se conservan los commits de las cinco ramas mediante merges.

## Contenido

- Recepciones parciales: `2e072d69b3657793a4d101e073cb2b36c9539f7f`. Construcción sin el total completo del pedido, condiciones comerciales verificadas antes y después del PATCH y en el documento definitivo, conciliación con DocEntry conservado.
- Despacho SBH: `24cda04`. Unidad del acuerdo, FE objeto 13 / indicador 33, serie configurable, conciliación de reintentos y error visible en el modal.
- Archivo por usuario y empresa: `5558795`, migración 0151 y comando administrable. Se mantienen las autorizaciones previas de perfil y se exige membresía real.
- Inicio y mapa: `dfd1e6f` y `8990ea0`. Ver planta, plano apaisado, cuadros intercambiados y estado de espera de Calidad basado en el ciclo.
- ENT histórico Estanque SBH: `a05f037667c38b1835a67f121967704bd8d26684`. Consulta histórica según validez al cierre de Pesaje Entrada, conservando controles de tickets nuevos.
- Parche auditado de Despacho SBH / CLIENTE: datos declarados sin conductor maestro, validación de identidad, guardado, asociación y propagación operacional. TERRAMAR mantiene sus requisitos de maestro.

## Integridad del parche de Patio

Artefacto recibido: `tmp/terraview_cliente_audit_20261221_162758/despacho_sbh_cliente_declarado.patch`.

SHA-256 comprobado:
`92e9de31134c54d8fedc94996078c671a5066fee63991edd904697d6985d98ae`.

Incluye exclusivamente `apps/home/views.py` y `apps/templates/home/CAMION_PATIO/patio_modal_js.html`.
La aplicación y la comprobación inversa con `git apply --check` finalizaron correctamente.
Se compararon todas las líneas añadidas y eliminadas con el artefacto: coinciden.
El diff contra la integración tiene otros números de línea e índices Git porque ya contiene los cinco merges.

Se incorpora la prueba sintética de CLIENTE que acompañó la auditoría y se completan fixtures de maestros, contacto y metadatos de serie SAP. El código funcional del parche se conserva.

## Validación

603 casos seleccionados en las baterías comercial, interfaz y Patio/pesaje.
11 fallos también se reproducen en el worktree limpio de `origin/main`, usando el mismo ejecutor y entorno.
Los 592 restantes se repitieron juntos: **592 aprobados, 0 fallos, 0 errores**.
No quedan regresiones nuevas en la selección ejecutada.

Ejecutor: `apps.home.tests.run_produccion_sincronizada`, con SQLite en memoria, configuración sintética y conexiones externas bloqueadas.
La prueba CLIENTE incluye el JavaScript real en Chrome, guardado, reapertura, asociación y ausencia de vínculos nuevos a maestros.
Los datos de prueba son sintéticos y no se consultó ni escribió SAP real.

Comprobaciones especiales aprobadas:

- Casos parciales #40149 y #40144 simulados: netos 48.329,50 y 25,76 USD, bloqueo antes de conversión con total incorrecto y conservación del DocEntry al conciliar.
- FE configurada con serie 148: objeto 13, indicador 33, unidad MT / UoMEntry 2. GD conserva configuración. Serie ausente o incompatible bloquea el POST.
- Permiso de archivo acotado a empresa 2 y usuario, rechazo GET/POST al manipular empresa, confirmación y auditoría.
- Mapa, ciclo de Calidad y ENT histórico, incluidos PDF ausente y evidencia inválida.
- Patio: salida confirmada libera plaza, conserva historial, asociados visibles, salidas temporales y movimientos comunes.
- Despacho CLIENTE sin maestro conserva RUT, nombre, transportista, patente y teléfono. Datos inválidos bloquean guardado y asociación. TERRAMAR conserva maestros obligatorios.

`manage.py check`: sin incidencias, sobre catálogos sintéticos precargados.
`makemigrations --check --dry-run --noinput`: no detecta cambios.
0151 aplicada de forma aislada sobre el estado 0150 en SQLite desechable: tabla y restricción única de usuario/empresa comprobadas.
Los formularios heredados consultan catálogos al importar, por eso el arranque directo contra SQLite vacío no sirve para ejecutar check. No se modificó ese comportamiento.

Evidencia local fuera del commit: `tmp/integracion_comercial.log`, `tmp/integracion_interfaz.log`, `tmp/integracion_patio.log`, sus tres equivalentes `integracion_baseline_*.log` y `tmp/integracion_final_tests.log`.

### Fallos preexistentes comprobados

- `test_sap_recepcion_update_marcha_blanca.SapRecepcionEstanqueSbhLoteEndpointTests`: `test_accion_generar_lote_es_rechazada_sin_generar_ni_persistir`, `test_actualizar_con_lote_utiliza_servicio_existente`, `test_actualizar_sin_lote_utiliza_servicio_existente`, `test_metadata_historica_no_rehabilita_generacion_de_lote`. Expectativas del endpoint anterior frente al cierre controlado actual.
- `test_sap_recepcion_update_marcha_blanca.SapRecepcionUpdateMarchaBlancaTests.test_bandera_habilitada_conserva_lote_con_cantidad_en_mt`: expectativa de llamada sin empresa.
- `test_reserva_lotes_despacho_sbh.DocumentoDefinitivoSapTests.test_bloque_historico_permanece_fuera_del_formulario_activo`: busca un fragmento ausente de la plantilla.
- `test_operacion_planta_terramar_etapa1.OperacionPlantaTerramarEtapa1Tests.test_pesaje_entrada_recepcion_terramar_renderiza_panel_romana`.
- `test_operaciones_terminadas.OperacionesTerminadasTests.test_recepcion_terramar_autorizar_salida_no_se_asigna_a_despacho`.
- `test_planificacion_empresa.AccesoInicialPlanificacionEmpresaTestCase.test_menu_repara_sesion_y_genera_empresa_harinas`.
- `test_control_flota.ControlFlotaIsolationTests.test_flujo_mtapia_sin_users_extension_terramar_sbh_y_logout`.
- `test_control_flota.ControlFlotaIsolationTests.test_listado_conductores_cambia_con_empresa_activa`.

No se cambiaron esas expectativas para ocultar fallos. La ejecución final excluye explícitamente esos 11 IDs después de contrastarlos con la base.

## Pendientes y exclusiones

- `feature/sal-sbh-vigencia-48h` permanece separada. No cambian las ventanas de búsqueda o asociación de ENT/SAL.
- La excepción general de SUI vacío para Estanque SBH sin apertura no está terminada. La excepción vigente se limita al muestreo en patio. No se amplía en esta integración.
- Control de lotes bloqueados en Planificación Despacho queda pendiente.

## Despliegue posterior

Esta entrega termina en Git. IIS, producción, PostgreSQL y documentos SAP no se modifican.

1. Aplicar migraciones pendientes, incluida `home.0151_archivo_citacion_usuario_empresa`.
2. Ejecutar `python manage.py collectstatic --noinput`.
3. Configurar `SAP_SBH_DESPACHO_DRAFT_SERIES_FE=148` en el ambiente productivo autorizado.
4. Asignar el permiso específico usando IDs verificados en esa base:

```powershell
python manage.py asignar_archivo_citacion_empresa --actor-id ID_ADMIN --usuario-id ID_RGONZALEZ --empresa-id 2 --dry-run
python manage.py asignar_archivo_citacion_empresa --actor-id ID_ADMIN --usuario-id ID_RGONZALEZ --empresa-id 2
```

Verificar membresía de RGONZALEZ en empresa 2 y que no tenga el permiso global por perfil si se busca restringirlo a SBH. La asignación adicional conserva permisos previos, incluidos los de ELI.
