"""Pruebas P3 con entorno sintetico, SQLite en memoria y red bloqueada.

python -m apps.home.tests.run_new_jersey_p3_cierre [--browser] [etiquetas...]
--browser requiere Chrome local; las solicitudes SAP se simulan en JavaScript.
Los artefactos del navegador se generan en temporales que se eliminan al terminar.
"""
import os
import sys
from unittest.mock import patch


def main():
    from apps.home.tests.run_sap_empresa_aislamiento import main as run_isolated
    os.environ['TV_P3_RUN_BROWSER'] = '1' if '--browser' in sys.argv else '0'
    labels = [arg for arg in sys.argv[1:] if arg != '--browser']
    sys.argv[1:] = labels or [
        'apps.home.tests.test_sap_transferencia_new_jersey_p3',
        'apps.home.tests.test_new_jersey_p3_cierre_unificado',
        'apps.home.tests.test_new_jersey_p3_origen_p2',
        'apps.home.tests.test_new_jersey_p3_conciliacion',
        'apps.home.tests.test_operacion_planta_autorizar_salida_visual',
    ]
    with patch('socket.socket.connect', side_effect=AssertionError('Red real bloqueada en pruebas P3')):
        return run_isolated()


if __name__ == '__main__':
    raise SystemExit(main())
