# Archivo de citaciones por usuario y empresa

La autorizaci?n comprueba usuario activo y membres?a en la empresa real de la citaci?n. Acepta el permiso de perfil vigente o una asignaci?n habilitada en ARCHIVO_CITACION_USUARIO_EMPRESA para ese usuario y esa empresa. Los permisos heredados por perfil conservan su alcance actual.

El filtro de las plantillas, el GET de confirmaci?n, el POST y el servicio transaccional comparten usuario_puede_archivar_citacion(). El par?metro _empresa_id no determina la empresa de la autorizaci?n.

## Administraci?n

El administrador de Django permite buscar por usuario, filtrar por empresa y habilitar o deshabilitar la asignaci?n en Permisos de archivo por usuario y empresa. Registra al administrador que guarda, las fechas y el historial del administrador. Deshabilitar una asignaci?n espec?fica conserva cualquier permiso heredado por perfil.

El comando asignar_archivo_citacion_empresa exige un actor superusuario activo y la membres?a del usuario destino. Es idempotente y registra los cambios en SYSLOGGER con m?dulo SEGURIDAD y operaci?n PERMISO_ARCHIVO_EMPRESA. --dry-run revierte todos sus cambios. --revocar deshabilita exclusivamente la asignaci?n espec?fica.

## Aplicaci?n posterior en producci?n

Despu?s de integrar y desplegar el c?digo, ejecutar con el entorno de producci?n y sus IDs verificados.

```powershell
python manage.py migrate home 0151
python manage.py asignar_archivo_citacion_empresa --actor-id ID_ADMIN --usuario-id ID_RGONZALEZ --empresa-id 2 --dry-run
python manage.py asignar_archivo_citacion_empresa --actor-id ID_ADMIN --usuario-id ID_RGONZALEZ --empresa-id 2
```

Sustituir ID_ADMIN por un superusuario activo e ID_RGONZALEZ por el ID de RGONZALEZ de esa base. Verificar previamente que sus perfiles carezcan del permiso global ARCHIVAR_CITACION_FORZADA. Una asignaci?n espec?fica concede acceso adicional y conserva las autorizaciones de perfil.

Entrar como el usuario y abrir /cit_listall_recepciones/?contexto=operacion_planta&_empresa_id=2. En una fila elegible aparece Archivar citaci?n junto a Operaci?n. Con empresa 1 permanece oculto. Consultar directamente /citaciones/ID_TERRAMAR/archivo-forzado/?_empresa_id=2 devuelve 403. Verificar el POST con CSRF v?lido sin archivar citaciones reales.

## Validaci?n local

Base TERRAVIEW_DB en 127.0.0.1:5432. Migraci?n 0151 aplicada. Asignaci?n usuario 1900, empresa 2, actor administrador 1. RGONZALEZ tiene acceso a archivo solo en SBH. ELI conserva su acceso de perfil en ambas empresas. Los perfiles compartidos de RGONZALEZ permanecen iguales.

Chrome con sesi?n de RGONZALEZ confirm? el bot?n en SBH, su ausencia en Terramar y GET/POST 403 de la citaci?n sint?tica Terramar 40177, incluso con _empresa_id=2 y CSRF v?lido. La citaci?n sint?tica SBH 40178 se archiv? con una sola auditor?a. Planificaciones sint?ticas 1480 y 1481. Se conservaron los registros operativos existentes.
