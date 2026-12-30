"""Vínculo de contenedores con POR1 para nuevas recepciones de Estanque SBH."""
from apps.home import sap_di_api
from apps.home.services import saldo_peso_guia

CAMPO = 'PLAN_CONTENEDOR_SBH'
PENDIENTE = 'PENDIENTE'
UNICA = 'LINEA_UNICA'


def normalizar(valor):
    return str(valor or '').strip().upper()


def lineas_articulo(empresa, pedido, docentry, codigo):
    datos = sap_di_api.consultar_detalle_pedido_sap(
        str(pedido), empresa_id=empresa, contenedores_estanque=True,
    )
    filas = [fila for fila in datos.get('lineas', [])
             if str(fila['docentry']) == str(docentry) and fila['itemcode'] == codigo]
    if not filas:
        raise ValueError('No se encontró el pedido y artículo seleccionados en SAP.')
    return filas


def resolver(filas, contenedor, linea=None):
    """La identidad se resuelve antes de mirar el saldo. Ningún empate se rompe por posición."""
    numero = normalizar(contenedor)
    if numero:
        candidatas = [fila for fila in filas if numero in (
            normalizar(fila['contenedor']), normalizar(fila['contenedor_alternativo']))]
        if not candidatas:
            raise ValueError('El contenedor no pertenece al pedido y artículo seleccionados.')
        if len(candidatas) > 1:
            # Solo una línea explícita de este pedido, artículo y contenedor resuelve el empate.
            candidatas = [f for f in candidatas if str(f['line_num']) == str(linea)]
            if len(candidatas) != 1:
                raise ValueError('El contenedor coincide con varias líneas. Seleccione la línea SAP.')
        fila, = candidatas
        if fila['conflicto_contenedor']:
            raise ValueError('U_NXContenedor y U_CONTAINER difieren en SAP. Revise la línea.')
    elif len(filas) > 1 or filas[0]['conflicto_contenedor']:
        if not any(f['disponible'] for f in filas):
            raise ValueError('El artículo no tiene líneas disponibles en el pedido.')
        return None
    else:
        fila, = filas
    if linea not in (None, '') and str(linea) != str(fila['line_num']):
        raise ValueError('La línea SAP indicada no corresponde al contenedor.')
    if not fila['disponible']:
        raise ValueError('La línea del contenedor está cerrada o sin saldo.')
    return fila


def validar_planificacion(item, empresa, pedido, docentry, codigo, linea):
    if not docentry or not pedido.isdigit() or not codigo:
        raise ValueError('Identifique el pedido SAP y el artículo antes de planificar.')
    if item.get('docentry') and str(item['docentry']).strip() != docentry:
        raise ValueError('El DocEntry no coincide con el pedido seleccionado.')
    filas = lineas_articulo(empresa, pedido, docentry, codigo)
    numero = normalizar(item.get('contenedor'))
    if numero and linea in (None, ''):
        raise ValueError('Seleccione la línea SAP del contenedor.')
    fila = resolver(filas, numero, linea)
    item.update(docentry=docentry, sap_opor_id=docentry, pedido=pedido, contenedor=numero)
    if fila is None:
        item.update(line_num='', cantidad_disponible='')
        item.pop('linenum', None)
        for campo in ('contrato_sap', 'bl', 'fecha_produccion', 'fecha_vencimiento',
                      'cda', 'di', 'sui', 'nave_naviera', 'booking'):
            item[campo] = ''
        return None
    item['contenedor'] = fila['contenedor'] if numero else ''
    return fila['line_num']


def registrar(citacion, usuario, estado):
    from apps.home import views
    views.guardar_dato_operacion_codigo(
        citacion, CAMPO, estado, usuario, etiqueta='Vínculo del contenedor de Estanque SBH',
    )


def estado_actual(citacion):
    from apps.home import views
    if not getattr(citacion, 'pk', None) or not views.es_flujo_recepcion_estanque_sbh(citacion):
        return ''
    # No evaluar ni reconstruir detalles de citaciones históricas.
    estado = saldo_peso_guia.sap._dato_valor(citacion, CAMPO)
    if not estado:
        return ''
    detalle = views.obtener_detalle_operacional_citacion(citacion)
    if getattr(detalle, 'CDO_CTIPO_RECEPCION', '') not in ('NACIONAL', 'IMPORTACION'):
        return ''
    return estado


def contenedor_planificado(citacion):
    """Devuelve None fuera de Estanque y una cadena vacía cuando falta el número."""
    from apps.home import views
    if not views.es_flujo_recepcion_estanque_sbh(citacion):
        return None
    detalle = views._detalle_operacional_citacion(citacion)
    if getattr(detalle, 'CDO_CTIPO_RECEPCION', '') not in ('NACIONAL', 'IMPORTACION'):
        return None
    return (detalle.CDO_CBL_CONTENEDOR or '').strip()


def confirmar_guia(citacion, camion, usuario, informado=''):
    plan = contenedor_planificado(citacion)
    if plan is None:
        return
    guia = normalizar(camion.CPA_CLOTE_CONTENEDOR)
    if plan and not guia:
        raise ValueError('Falta el contenedor registrado en Patio. Regístrelo antes de asociar.')
    if plan and normalizar(plan) != guia:
        raise ValueError('El contenedor registrado en Patio difiere del planificado.')
    if informado and normalizar(informado) != guia:
        raise ValueError('El contenedor indicado difiere del registrado en la guía del camión.')

    estado = estado_actual(citacion)
    if not estado:
        return
    detalle = citacion.detalle_operacional
    if not guia:
        if estado == PENDIENTE:
            raise ValueError('Registre el contenedor en Patio para confirmar la línea SAP.')
        return
    if estado not in (PENDIENTE, UNICA) and estado != 'OK:' + guia:
        raise ValueError('El contenedor de la guía difiere del planificado. Revise la citación.')
    try:
        filas = lineas_articulo(citacion.EP_NID_id, detalle.CDO_CPEDIDO_SAP,
                                detalle.CDO_CDOCENTRY, detalle.CDO_CCODIGO_SAP)
    except sap_di_api.SapDiApiError as exc:
        raise ValueError('No se pudo verificar el contenedor en SAP. Vuelva a intentar.') from exc
    planificada = None
    if estado != PENDIENTE:
        planificada = saldo_peso_guia.linea_guardada(
            citacion, detalle.CDO_CDOCENTRY, detalle.CDO_CCODIGO_SAP,
        )
    fila = resolver(filas, guia, planificada)
    if fila is None:
        raise ValueError('Indique el contenedor de la guía.')

    if estado != PENDIENTE and planificada != fila['line_num']:
        raise ValueError('La guía no corresponde a la línea SAP planificada.')
    detalle.CDO_CBL_CONTENEDOR = fila['contenedor']
    detalle.CDO_NCANTIDAD_DISPONIBLE = fila['openqty']
    detalle.CDO_BREQUIERE_APERTURA_LOTE = fila['requiere_apertura_lote']
    campos = ['CDO_CBL_CONTENEDOR', 'CDO_NCANTIDAD_DISPONIBLE', 'CDO_BREQUIERE_APERTURA_LOTE']
    if estado == PENDIENTE:
        for clave, campo in (
            ('bl', 'CDO_CBL'),
            ('fecha_produccion', 'CDO_CFECHA_PRODUCCION'), ('fecha_vencimiento', 'CDO_CFECHA_VENCIMIENTO'),
            ('cda', 'CDO_CCDA'), ('di', 'CDO_CDI'), ('sui', 'CDO_CSUI'),
            ('nave_naviera', 'CDO_CNAVE_NAVIERA'), ('booking', 'CDO_CBOOKING'),
        ):
            if fila.get(clave) and not getattr(detalle, campo):
                setattr(detalle, campo, fila[clave])
                campos.append(campo)
    detalle.save(update_fields=campos)
    saldo_peso_guia.guardar_identidad(citacion, usuario, detalle.CDO_CDOCENTRY,
                                      detalle.CDO_CCODIGO_SAP, fila['line_num'])
    registrar(citacion, usuario, 'OK:' + guia)
