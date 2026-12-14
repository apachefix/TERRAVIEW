"""Ronda de diciembre de 2026: SQLite desechable, entorno sintético, sin SAP real."""
import sys

from apps.home.tests.run_sap_empresa_aislamiento import main


if __name__ == '__main__':
    if len(sys.argv) == 1:
        modulos = '''
            test_sap_empresa_aislamiento
            test_sap_centralization_final
            test_sap_di_proforma_central_config
            test_sap_di_proforma
            test_sap_config_read_write_separation
            test_sbh_borrador_calidad_planta.BorradorCalidadPlantaTests
            test_sbh_ruta_calidad_planta.RutaPatioPlantaTests
            test_sbh_cierre_borrador
            test_apertura_new_jersey
            test_sap_recepcion_new_jersey_p1
            test_sap_transferencia_new_jersey_p3
            test_apertura_lote_registro.AperturaLoteRegistroTests
            test_apertura_estanque_mt
            test_catalogo_insumos_recepcion_terramar
            test_sbh_cierre_sin_sui
            test_sbh_cierre_produccion_sin_apertura
            test_sap_recepcion_estanque_sbh_udf
            test_ticket_pesaje_qa_sbh
            test_ticket_pesaje_empresas
            test_ticket_pesaje_ventana_operacional
            test_ticket_pesaje_lectura_sin_recursion
            test_ticket_entrada_servicio
            test_patio_asociacion_destino
            test_despacho_transportista_contractual
            test_limpieza_notificaciones_guardia
            test_tarjeta_guardia_despacho_terramar
        '''.split()
        sys.argv.extend('apps.home.tests.' + modulo for modulo in modulos)
    raise SystemExit(main())
