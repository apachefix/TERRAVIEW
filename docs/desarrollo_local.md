# Desarrollo local de TerraView

## Clonar y preparar Windows

```powershell
git clone https://github.com/apachefix/TERRAVIEW.git
cd TERRAVIEW
py -3.12 -m venv venv
venv\Scripts\python.exe -m pip install -r requirements.txt
```

Se requiere Windows para las dependencias existentes `pywin32`, COM/DI API y `wfastcgi`. WeasyPrint requiere GTK/Pango instalado aparte: colocar sus DLL en `gtk/bin` o definir `GTK_DLL_DIRECTORY` con la carpeta instalada. No copiar respaldos, credenciales ni datos del servidor al repositorio.

`core/settings.py` y `.env` son privados y no están versionados. Se incluye `core.settings_development`, sin secretos, con SQLite local y banderas QA desactivadas. Los ejecutores de pruebas lo seleccionan expresamente y sustituyen SQLite por una base desechable en memoria. IIS, `manage.py` y WSGI conservan su selección anterior; este archivo no cambia el arranque productivo.

La aplicación operacional utiliza SQL PostgreSQL específico. Para desarrollar su flujo completo, preparar una base **local** PostgreSQL y un `core/settings.py` privado a partir de `settings_development.py`, cambiando `DATABASES` y la configuración local necesaria. Preparar también migraciones/datos maestros del entorno de desarrollo; no se incluyen dumps ni registros operacionales. SQLite permite las pruebas aisladas, pero no reemplaza PostgreSQL para todo el sistema.

`.env.example` documenta nombres y sociedades SAP, con servidores `.invalid` y marcadores de credenciales. Es una referencia, no una configuración productiva lista para usar. Las conexiones reales necesitan configuración privada independiente por empresa. No habilitar SAP para ejecutar las pruebas aisladas.

## Pruebas aisladas

```powershell
venv\Scripts\python.exe -m apps.home.tests.run_ronda_qa
# O por suites:
venv\Scripts\python.exe -m apps.home.tests.run_sap_empresa_aislamiento
venv\Scripts\python.exe -m apps.home.tests.run_apertura_new_jersey
venv\Scripts\python.exe -m apps.home.tests.run_catalogo_terramar
```

Para cierres y tickets de esta ronda:

```powershell
venv\Scripts\python.exe -m apps.home.tests.run_sap_empresa_aislamiento apps.home.tests.test_sbh_cierre_sin_sui apps.home.tests.test_sbh_cierre_produccion_sin_apertura apps.home.tests.test_sap_recepcion_estanque_sbh_udf apps.home.tests.test_ticket_pesaje_qa_sbh apps.home.tests.test_ticket_pesaje_empresas apps.home.tests.test_ticket_pesaje_ventana_operacional apps.home.tests.test_ticket_pesaje_lectura_sin_recursion apps.home.tests.test_ticket_entrada_servicio apps.home.tests.test_patio_asociacion_destino apps.home.tests.test_limpieza_notificaciones_guardia apps.home.tests.test_tarjeta_guardia_despacho_terramar
```

Los ejecutores seleccionan `tests/entorno_sintetico.py`: no leen `.env`, sustituyen las variables SAP heredadas por identidades sintéticas con hosts `.invalid` y bloquean servicios externos. Esta configuración solo se importa desde ejecutores de pruebas. Los documentos de prueba son sintéticos. Las tres comprobaciones de SQL PostgreSQL de campana/recuperación se omiten expresamente bajo SQLite; deben validarse en PostgreSQL de desarrollo antes de cambiar esas consultas. Los scripts de `docs/sql` son material de diagnóstico/revisión, no migraciones ni tareas automáticas; esta entrega no los ejecuta sobre datos operacionales.

## Navegador de New Jersey

Instalar Chrome y un ChromeDriver compatible fuera del repositorio:

```powershell
$env:CHROMEDRIVER = 'C:\herramientas\chromedriver.exe'
# Opcional si Chrome no está en su ubicación habitual:
# $env:CHROME_BINARY = 'C:\ruta\chrome.exe'
venv\Scripts\python.exe -m apps.home.tests.browser_apertura_new_jersey_sui_mt
```

Solo utiliza Django local, SQLite desechable y datos sintéticos. Genera capturas y una traza en `reportes/new_jersey_sui_mt_qa`, excluidos de Git. `TERRAVIEW_QA_EVIDENCIA` permite elegir otra carpeta. No contabiliza en SAP.

## Excepción QA de tickets SBH

La selección sin ventana operacional requiere simultáneamente empresa SBH (2), `QA_PESAJE_SBH=True` y destino SAP efectivo QA validado. Una sociedad PROD, una combinación sociedad/ambiente incorrecta o parámetros del navegador no la habilitan. En PROD tampoco se permite usar esa bandera para aceptar tickets históricos. Se mantienen identidad de patente dentro del PDF, tipo ENT/SAL, fechas futuras, integridad del documento y rechazo de tickets ya asociados a otra citación.
