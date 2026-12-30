"""Recuperación puntual de dos borradores SBH. Este módulo solo efectúa lecturas en SAP."""
from copy import deepcopy
from decimal import Decimal
import json

from django.db import transaction
from django.utils import timezone
from apps.home import models as m, sap_di_api
from apps.home.services import ingreso_sap_sbh as servicio
from apps.home.services import sbh_transporte

CASOS = {
    # intento, borrador, BaseLine anterior y actual, contenedor, guía, plan, apertura, SAL, kg, lote
    40395: (106, 3642, 4, 2, 'MSMU3969288', 60259, 313384, 314985, '356286', 21000, 'LOTE-MP-800099-27-01-01'),
    40397: (108, 3646, 1, 0, 'MSBU1428233', 60257, 313400, 314992, '356290', 21490, 'LOTE-MP-800099-28-01-01'),
}
MARCA = 'recuperacion_sbh_importacion_v1'


def exigir(condicion, causa):
    if not condicion:
        raise ValueError('Recuperación detenida. ' + causa)


def linea(doc):
    filas = doc.get('DocumentLines') or []
    exigir(len(filas) == 1, 'Se necesita una sola línea.')
    return filas[0]


def validar_base(l, base):
    exigir((l['BaseType'], l['BaseEntry'], l['BaseLine'], l['ItemCode'], l['WarehouseCode'])
           == (22, 7657, base, '800099', 'TK01'), 'Difiere pedido, artículo, línea o bodega.')


def vigente(registro):
    # Proyección para el lector del saldo y el constructor. Nunca se modifica el POST inicial.
    original = registro.preparacion['borrador_payload']
    if MARCA not in registro.preparacion:
        return original
    ci = registro.CI_NID_id
    intento, draft, antes, objetivo, *_ = CASOS[ci]
    a = registro.preparacion[MARCA]
    exigir(registro.pk == intento and a['borrador'] == draft == int(registro.preparacion['borrador_docentry'])
           and a['empresa'] == 2 and registro.CI_NID.EP_NID_id==2 and a['objetivo'] == objetivo and a['cita'] == ci
           and a['creacion'] == servicio.huella(original), 'Cambió el caso o el JSON de creación.')
    copia = deepcopy(original)
    validar_base(linea(copia), antes)
    exigir(a['sap']['linea'] == 1 and a['sap']['base'] == objetivo, 'Cambió la identidad verificada.')
    linea(copia).update(BaseLine=objetivo, LineNum=a['sap']['linea'])
    return copia


def transporte_previo(registro, draft, esperado):
    """Proyecta los campos que debe contener el GET previo. No modifica el JSON del PATCH."""
    campo = 'U_NXNombreTransporte'
    if registro.CI_NID_id != 40397 or MARCA not in registro.preparacion:
        return esperado

    # vigente verifica el intento 108, la empresa, el vínculo conciliado y la huella del POST.
    inicial = vigente(registro)
    exigir(draft.get('DocEntry') == CASOS[40397][1], 'El transporte no corresponde al borrador 3646.')
    actual = sbh_transporte.cabecera(registro.CI_NID)
    nombre = 'LOGISTICA & TRANSPORTE PASCAL LTDA'
    exigir(inicial.get(campo) == actual.get(campo) == esperado.get(campo) == nombre,
           'El transportista no coincide con el POST inicial y la cabecera vigente.')

    # El GET histórico devuelve null explícito. Un nombre presente se compara sin excepciones.
    if campo in draft and draft[campo] is None:
        return {clave: valor for clave, valor in esperado.items() if clave != campo}
    return esperado


def contenedor(l):
    codigos = {str(l[k]).strip().upper() for k in ('U_NXContenedor', 'U_CONTAINER') if l.get(k)}
    exigir(len(codigos) == 1, 'Contenedor SAP ausente o contradictorio.')
    return codigos.pop()


def _validar_historico_40397(registro, doc, l):
    # La cantidad previa corresponde al borrador abierto. El peso de cierre se valida tras el PATCH.
    exigir('Reference2' in doc
           and doc['Reference2'] in (None, '') and registro.CI_NID.EP_NID_id == 2
           and registro.payload.get('Reference2') == 'TV40397' and registro.docentry is None,
           'Referencia ajena o ausente.')
    exigir(doc['CardCode'] == 'PE0105' and isinstance(doc.get('Comments'), str)
           and doc['Comments'].strip()
           and Decimal(str(l.get('Quantity') or 0)) == Decimal('21.61') and l['UoMCode'] == 'MT',
           'No coincide la lectura histórica del borrador 3646.')


def validar_draft(registro, doc, *, posterior=False, cliente=None):
    ci = registro.CI_NID_id
    intento, key, anterior, base, codigo, guia, _, _, sal, kg, lote = CASOS[ci]
    original = registro.preparacion['borrador_payload']
    exigir(registro.id == intento and int(registro.preparacion['borrador_docentry']) == key
           and doc['DocEntry'] == key and doc['DocumentStatus'] == 'bost_Open'
           and str(doc['DocObjectCode']) in ('20', 'oPurchaseDeliveryNotes')
           and str(doc.get('Cancelled','tNO')) in ('tNO','N'), 'Borrador cerrado, anulado o ajeno.')
    exigir(doc['CardCode'] == original['CardCode'] and doc['FolioPrefixString'] == 'GD'
           and int(doc['FolioNumber']) == guia, 'Guía o proveedor diferente.')
    ref = 'TV' + str(ci)
    l = linea(doc)
    validar_base(l, base)
    exigir(l['LineNum'] == 1 and contenedor(l) == codigo, 'LineNum o contenedor diferente.')
    if ci == 40397:
        referencia = doc.get('Reference2')
        if referencia != ref:
            exigir(not posterior and cliente is not None, 'Referencia ajena o ausente.')
            _validar_historico_40397(registro, doc, l)
        evidencia = registro.preparacion.get(MARCA, {}).get('sap', {})
        if 'comentario' in evidencia:
            exigir(servicio.huella(doc.get('Comments')) == evidencia['comentario'],
                   'Cambió el comentario comercial del pedido.')
        if MARCA in registro.preparacion:
            # Un UDF no enviado (p. ej. semirremolque) tampoco debe aparecer con otro valor en SAP.
            exigir(not any(doc.get(k) for k in sbh_transporte.CAMPOS_SAP if k not in registro.payload),
                   'SAP tiene datos de transporte no declarados en el cierre.')
    else:
        exigir(doc.get('Reference2') == ref or (not posterior and not doc.get('Reference2')
               and original.get('Comments') and doc.get('Comments') == original.get('Comments')),
               'Referencia ajena o ausente.')
    if posterior:
        destino = linea(registro.payload)
        exigir(l.get('U_SUI') == destino.get('U_SUI') and l.get('U_SUI'), 'El SUI del cierre cambió.')
        for campo in ('UnitPrice', 'DiscountPercent', 'Currency', 'UoMEntry'):
            exigir(l.get(campo) == destino.get(campo), 'Cambió la condición comercial ' + campo)
        validar_base(destino, base)
        exigir(destino['LineNum'] == l['LineNum'] and registro.payload['Reference2'] == ref,
               'Se perdió la referencia del cierre.')
        exigir(str(l['U_NXTicket']) == str(destino['U_NXTicket']) == sal
               and Decimal(str(l['Quantity'])) * 1000 == kg and l['UoMCode'] == 'MT',
               'Cambió el SAL, la cantidad o la unidad.')
        declarado = registro.preparacion['lotes_cierre']['batch_numbers']
        lotes = l.get('BatchNumbers') or []
        exigir(destino['BatchNumbers'] == declarado and len(lotes) == len(declarado) == 1
               and lotes[0]['BatchNumber'] == lote, 'Lote inesperado en el borrador.')
        for k, valor in declarado[0].items():
            leido = lotes[0].get(k)
            if k.endswith('Date'):
                leido = str(leido)[:10]
            exigir(leido == valor, 'Cambió el atributo de lote ' + k)
    else:
        exigir(not l.get('BatchNumbers') and not l.get('U_NXTicket'), 'Hay un cierre anterior en SAP.')
        if cliente is not None:
            sin_ingreso(registro, cliente)
    return l['LineNum']


def validar_pedido(po, ci, proveedor):
    _, _, _, base, codigo, *_ = CASOS[ci]
    bodega_pedido = 'Z_DESCAR' if ci == 40397 else 'TK01'
    exigir((po['DocEntry'], po['DocNum'], po['CardCode']) == (7657, 10001241, proveedor),
           'Pedido o proveedor distinto.')
    filas = [l for l in po['DocumentLines'] if codigo in {
        str(l.get(k) or '').strip().upper() for k in ('U_NXContenedor','U_CONTAINER')}]
    exigir(len(filas) == 1 and contenedor(filas[0]) == codigo and filas[0]['LineNum'] == base
           and filas[0]['ItemCode'] == '800099' and filas[0]['WarehouseCode'] == bodega_pedido
           and filas[0]['LineStatus'] == 'bost_Open', 'POR1 no acredita la línea única esperada.')


def sin_ingreso(registro, cliente):
    ci = registro.CI_NID_id
    _, draft, _, _, _, guia, *_ = CASOS[ci]
    proveedor = registro.preparacion['borrador_payload']['CardCode']
    filas = sap_di_api._rows(
        'SELECT "DocEntry", "draftKey" FROM "OPDN" WHERE "draftKey" = ? OR "Ref2" = ? '
        'OR "Comments" IN (?, ?) OR ("CardCode" = ? AND "FolioPref" = ? AND "FolioNum" = ?)',
        [draft, 'TV'+str(ci), 'TerraView SBH ingreso '+str(registro.clave),
         'TerraView SBH borrador '+str(registro.clave), proveedor, 'GD', guia], empresa_id=2)
    exigir(filas == [], 'Existe ingreso o búsqueda incompleta. Conciliar por DocEntry.')
    validar_pedido(cliente.get_json('PurchaseOrders(7657)', 'Vínculo SBH por contenedor'), ci, proveedor)


def previo(registro, cliente):
    draft = registro.preparacion['borrador_docentry']
    actual = cliente.get_json(f'Drafts({int(draft)})', 'Lectura previa a recuperación SBH')
    validar_draft(registro, actual, cliente=cliente)
    return actual


def propuesta(c, usuario, motivo, *, confirmar=False, huella_previa=None):
    from apps.home import views
    exigir(c.pk in CASOS and c.EP_NID_id == 2 and usuario.is_active and usuario.is_superuser
           and views._usuario_tiene_acceso_empresa(usuario, 2), 'Citación o administrador inválido.')
    exigir(type(confirmar) is bool, 'Modo de ejecución incorrecto.')
    exigir(len(motivo.strip()) >= 15, 'Falta motivo y evidencia de conciliación.')
    ci = c.pk
    intento, draft, anterior, objetivo, codigo, guia, plan_id, apertura_id, sal, kg, lote = CASOS[ci]
    with transaction.atomic():
        m.EMPRESA.objects.select_for_update().get(pk=2)
        c = m.CITACION.objects.select_for_update().get(pk=ci, EP_NID_id=2,
            SC_NID__SE_CCODIGO='RECEPCION_ESTANQUE_SBH', CI_CTIPO='RECEPCION',
            CI_BHABILITADO=True, CI_BARCHIVADO=False, CI_FFECHATERMINO__isnull=True)
        m.CITACION_DETALLE_OPERACIONAL.objects.select_for_update().get(
            CI_NID=c, EP_NID_id=2, CDO_CTIPO_RECEPCION='IMPORTACION', CDO_CBL_CONTENEDOR=codigo,
            CDO_CPEDIDO_SAP='10001241', CDO_CSAP_OPOR_ID='7657', CDO_CCODIGO_SAP='800099')
        exigir(c.CI_CNUMERODOCUMENTO == str(guia) and servicio.aplica_cierre(c), 'Guía o circuito distinto.')
        m.CAMION_PATIO.objects.select_for_update().get(CI_NID=c, EP_NID_id=2,
            CPA_CNUMERO_GUIA=str(guia), CPA_CLOTE_CONTENEDOR=codigo)
        r = m.INGRESO_SAP_SBH.objects.select_for_update().get(CI_NID=c)
        p = r.preparacion
        exigir(r.pk == intento and r.estado == 'INCIERTO' and r.docentry is None
               and int(p['borrador_docentry']) == draft and p['borrador_estado']=='CONFIRMADO'
               and MARCA not in p, 'Estado distinto. No rearmar ni repetir.')
        exigir(not m.OPERACION_PLANTA_LOG.objects.filter(CI_NID=c,EP_NID_id=2,OPL_CPASO='Autorizar Salida',
               OPL_CESTADO=m.OPERACION_PLANTA_LOG.ESTADO_COMPLETADO).exists(), 'Salida ya autorizada.')
        exigir(m.CITACION.objects.filter(pk=ci,SC_NID_id=56).exists(),'Secuencia distinta.')
        servicio.validar_cierre(c)
        servicio._validar_destino_registro(c, r)
        exigir(p['historial_cierre'][-1]['fase']=='conciliacion' and
               p['historial_cierre'][-1]['payload']==r.payload, 'El intento cambió desde la investigación.')
        def dato(nombre):
            return m.DATO_OPERACION.objects.select_for_update().get(
                CI_NID=c, EP_NID_id=2, CAMP_NID__CA_CCODIGO=nombre)
        plan = dato('PLAN_LINEA_PEDIDO_SAP')
        apertura = dato('SBH_APERTURA_LOTE')
        ticket = dato('OP_TICKET_PESAJE_SAL')
        exigir((plan.pk, apertura.pk) == (plan_id, apertura_id)
               and dato('ING_LOTE_CONTENEDOR').DO_CVALOR == codigo, 'Referencias distintas.')
        clave = json.loads(plan.DO_CVALOR)
        detalle_lote = json.loads(apertura.DO_CVALOR)
        pedido = detalle_lote['pedido_sap']
        for obj in (clave, pedido):
            exigir(str(obj['docentry'])=='7657' and obj['item_code']=='800099'
                   and obj['line_num']==anterior, 'Línea previa alterada.')
        exigir(str(detalle_lote['numero_guia']) == str(guia), 'Guía de apertura distinta.')
        inicial = p['borrador_payload']
        validar_base(linea(inicial), anterior)
        l = linea(r.payload)
        validar_base(l, anterior)
        exigir(linea(p['borrador_respuesta'])['BaseLine']==anterior
               and int(p['borrador_respuesta']['DocEntry'])==draft and
               int(p['borrador_respuesta']['FolioNumber'])==guia, 'Cambió la respuesta local inicial.')
        exigir(r.payload.get('Reference2') == 'TV'+str(ci)
               and p['historial_cierre'][-1].get('docentry') is None
               and p['historial_cierre'][-1].get('patch_http') is None
               and int(p['historial_cierre'][-1]['borrador_docentry']) == draft
               and str(p['borrador_payload']['FolioNumber'])==str(guia)
               and p['borrador_payload']['CardCode']==r.payload['CardCode']
               and not r.respuesta, 'Cambió la identidad o hay respuesta pendiente de conciliar.')
        preparado = p['lotes_cierre']
        exigir(r.preparacion.get('confirmado') and l['LineNum']==0 and l['BatchNumbers']==preparado['batch_numbers']
               and len(l['BatchNumbers'])==1 and l['BatchNumbers'][0]['BatchNumber']==lote
               and str(l['U_NXTicket'])==sal==p['sal_confirmado']['folio']
               and ticket.pk==p['sal_confirmado']['dato_id'] and int(p['sal_confirmado']['peso_kg'])==kg
               and Decimal(str(l['Quantity']))*1000==kg and Decimal(str(l['BatchNumbers'][0]['Quantity']))*1000==kg
               and preparado['confirmacion_peso'] and servicio.peso_efectivo_kg(c,r)==kg,
               'Diferencia de ticket, neto, peso confirmado o lote.')
        exigir(preparado['fuentes']==servicio._fuentes_cierre(c,r) and preparado['token']==servicio.huella(
            {'fuentes':preparado['fuentes'],'ajuste':preparado['ajuste']}), 'Las fuentes originales cambiaron.')
        cliente = servicio.SapServiceLayerClient(servicio.load_config(2))
        try:
            cliente.login()
            evidencia = previo(r, cliente)
        finally:
            cliente.logout()
        auditoria = dict(cita=ci, empresa=2, intento=r.pk, borrador=draft, contenedor=codigo,
            objetivo=objetivo, usuario_id=usuario.pk, fecha=timezone.now().isoformat(), motivo=motivo,
            anterior=anterior, estado=r.estado, error=r.error, plan_id=plan.pk, apertura_id=apertura.pk,
            plan=plan.DO_CVALOR, apertura=apertura.DO_CVALOR, cierre=deepcopy(r.payload),
            lotes_cierre=deepcopy(preparado), creacion=servicio.huella(inicial),
            sap={'docentry':evidencia['DocEntry'],'linea':linea(evidencia)['LineNum'],'base':objetivo,
                 'huella':servicio.huella(evidencia),'ingresos':[]})
        if ci == 40397:
            auditoria['sap']['comentario'] = servicio.huella(evidencia.get('Comments'))
        firma = servicio.huella({
            'cita':ci,'intento':r.pk,'operador':usuario.pk,'motivo':motivo,'actualizado':r.actualizado.isoformat(),
            'plan':plan.DO_CVALOR,'apertura':apertura.DO_CVALOR,'payload':r.payload,
            'preparacion':p,'lectura_sap':auditoria['sap']})
        exigir(not confirmar or huella_previa==firma, 'Previsualización vencida o distinta. Repita el control.')
        auditoria['huella_previa']=firma
        p[MARCA]=auditoria
        clave['line_num']=pedido['line_num']=objetivo
        for campo, valor in ((plan,clave),(apertura,detalle_lote)):
            campo.DO_CVALOR=json.dumps(valor,ensure_ascii=False)
            campo.save(update_fields=['DO_CVALOR'])
        l.update(BaseLine=objetivo,LineNum=auditoria['sap']['linea'])
        r.save(update_fields=['preparacion','payload','actualizado'])
        servicio.habilitar_reintento_cierre_conciliado(c, usuario, motivo)
        r.refresh_from_db()
        # La confirmación ya existía. Revalidar exactamente el ajuste y los códigos, sin numerar otro lote.
        actual = r.preparacion['lotes_cierre']
        datos = servicio.apertura.detalle_con_sui_comun(c, servicio.apertura.cargar(c), obligatorio=True)
        cantidad, unidad = servicio._cantidad_validada(c, servicio.peso_efectivo_kg(c,r), r)
        ajuste = servicio._ajuste_lotes_cierre(c,r,datos,cantidad,unidad)
        exigir(not ajuste['pendiente'] and ajuste == preparado['ajuste'], 'Cambió la distribución confirmada.')
        actual['fuentes'] = servicio._fuentes_cierre(c,r)
        actual['token'] = servicio.huella({'fuentes':actual['fuentes'],'ajuste':ajuste})
        r.save(update_fields=['preparacion','actualizado'])
        r.refresh_from_db()
        exigir(r.estado=='ERROR' and r.docentry is None and r.preparacion['borrador_payload']==inicial
               and r.preparacion['lotes_cierre']['batch_numbers']==preparado['batch_numbers']
               and r.preparacion['sal_confirmado']==p['sal_confirmado']
               and linea(r.payload)['BaseLine']==objetivo and linea(r.payload)['LineNum']==1
               and r.preparacion[MARCA]==auditoria, 'Las condiciones de cierre cambiaron.')
        resumen = dict(citacion=ci, huella_previa=firma, intento=r.pk, borrador=draft, anterior=anterior,
            BaseLine=objetivo, LineNum=1, ticket=sal, kg=kg, lote=lote, estado=r.estado,
            creacion=auditoria['creacion'], cierre=servicio.huella(r.payload), confirmado=confirmar)
        for dato_id, codigo_campo, original_texto in ((plan.pk,'PLAN_LINEA_PEDIDO_SAP',auditoria['plan']),
                (apertura.pk,'SBH_APERTURA_LOTE',auditoria['apertura'])):
            esperado=json.loads(original_texto)
            esperado.get('pedido_sap',esperado)['line_num']=objetivo
            despues=dato(codigo_campo)
            exigir(despues.pk==dato_id and json.loads(despues.DO_CVALOR)==esperado,
                   'No coincide el valor persistido. Se revierte la preparación.')
        exigir(r.preparacion['historial_cierre'][-1]['resultado']=='REINTENTO_HABILITADO'
               and r.preparacion['historial_cierre'][-2]['payload']==auditoria['cierre']
               and r.preparacion['borrador_respuesta']==p['borrador_respuesta']
               and r.preparacion['historial_confirmacion_peso']==p['historial_confirmacion_peso']
               and r.preparacion['lotes_cierre']['fuentes']==servicio._fuentes_cierre(c,r),
               'Auditoría o fuentes inválidas al efectuar la lectura de control.')
        proyectado=deepcopy(auditoria['cierre'])
        linea(proyectado).update(BaseLine=objetivo, LineNum=1)
        exigir(proyectado==r.payload, 'Cambió más de una referencia en el cierre.')
        if not confirmar:
            transaction.set_rollback(True)
        return resumen


def operar(citacion_id, usuario_id, motivo, huella_previa=None):
    """Entrada desde el shell autenticado del proyecto. La vista previa revierte sus cambios."""
    from django.contrib.auth import get_user_model
    exigir(citacion_id in CASOS, 'Fuera de las dos citaciones permitidas.')
    exigir(not transaction.get_connection().in_atomic_block, 'Ejecute en una sesión independiente.')
    usuario = get_user_model().objects.get(pk=usuario_id)
    c = m.CITACION.objects.get(pk=citacion_id, EP_NID_id=2)
    return propuesta(c, usuario, motivo, confirmar=huella_previa is not None, huella_previa=huella_previa)
