"""Selección de transporte para nuevos despachos SBH de planificación."""

import unicodedata

from django.db.models import QuerySet

from .models import COMUNA, RUTA, TARIFA_GLOBAL


EMPRESA_ACEITES_SBH_ID = 2
ORIGEN_DESPACHO_SBH = 'Coronel'
# En Etapa 0 SBH, Puerto Montt usa dos rutas del catálogo con término en Calbuco.
CODIGOS_RUTA_PUERTO_MONTT = ('12', '600')
TARIFAS_EXCLUIDAS_SELECTOR_DESPACHO_SBH = frozenset({1080, 1112, 1134})

# Las claves son códigos de dirección CRD1.Address normalizados. El alias se
# usa sólo después de filtrar por las FK geográficas de RUTA.
DESTINOS_SAP_CONTROLADOS = {
    'OSORNO': {'comuna': 'Osorno', 'alias_ruta': ''},
    'CORONEL': {'comuna': 'Coronel', 'alias_ruta': ''},
    'PARGUA': {'comuna': 'Calbuco', 'alias_ruta': 'PARGUA'},
}

PREFIJOS_DIRECCION_SAP = ('DESTINO', 'DIRECCION', 'DIR')


def normalizar_texto_geografico(valor):
    texto = unicodedata.normalize('NFKD', str(valor or '').strip())
    return ' '.join(
        ''.join(caracter for caracter in texto if not unicodedata.combining(caracter))
        .upper()
        .split()
    )


def normalizar_comuna_desde_direccion(direccion_codigo):
    clave_direccion = normalizar_texto_geografico(direccion_codigo)
    for prefijo in PREFIJOS_DIRECCION_SAP:
        if clave_direccion == prefijo:
            return ''
        if clave_direccion.startswith(f'{prefijo} '):
            return clave_direccion[len(prefijo):].strip()
    return clave_direccion


def resolver_destino_despacho_sap(direccion_sap):
    """Resuelve una dirección SAP validada hacia COMUNA y contexto de ruta."""
    direccion_codigo = str(direccion_sap.get('direccion_codigo') or '').strip()
    comuna_sap = str(
        direccion_sap.get('comuna_sap') or direccion_sap.get('County') or ''
    ).strip()
    ciudad = str(direccion_sap.get('ciudad') or '').strip()
    clave_direccion = normalizar_texto_geografico(direccion_codigo)
    configuracion = DESTINOS_SAP_CONTROLADOS.get(clave_direccion)
    comunas_por_clave = {}
    for comuna in COMUNA.objects.all().order_by('id'):
        comunas_por_clave.setdefault(
            normalizar_texto_geografico(comuna.COM_CNOMBRE), []
        ).append(comuna)

    if normalizar_texto_geografico(comuna_sap) == 'PUERTO MONTT':
        # Una dirección de esta comuna puede compartir código con un alias SAP.
        claves_candidatas = ['PUERTO MONTT']
        alias_ruta = ''
    elif configuracion:
        claves_candidatas = [
            normalizar_texto_geografico(configuracion['comuna'])
        ]
        alias_ruta = configuracion['alias_ruta']
    else:
        # County representa la comuna SAP. Address y City son fallbacks exactos;
        # nunca se buscan rutas ni comunas mediante coincidencias parciales.
        claves_candidatas = [
            normalizar_texto_geografico(comuna_sap),
            normalizar_comuna_desde_direccion(direccion_codigo),
            normalizar_texto_geografico(ciudad),
        ]
        alias_ruta = ''

    claves_candidatas = list(dict.fromkeys(
        clave for clave in claves_candidatas if clave
    ))
    if not claves_candidatas:
        raise ValueError(
            f'La dirección SAP {direccion_codigo or "seleccionada"} no tiene un destino TERRAVIEW configurado.'
        )

    comuna_resuelta = None
    for clave_comuna in claves_candidatas:
        comunas = comunas_por_clave.get(clave_comuna, [])
        if len(comunas) == 1:
            comuna_resuelta = comunas[0]
            break

    if comuna_resuelta is None:
        raise ValueError(
            f'No fue posible resolver de forma unívoca la dirección SAP {direccion_codigo or ciudad}.'
        )

    return {
        'comuna': comuna_resuelta,
        'comuna_id': comuna_resuelta.id,
        'comuna_nombre': comuna_resuelta.COM_CNOMBRE,
        'direccion_codigo': direccion_codigo,
        'alias_ruta': alias_ruta,
    }


def rutas_despacho_sbh(destino_resuelto):
    # La condición de entrega determina quién contrata el flete. El catálogo
    # de planificación sigue siendo el de SBH con salida desde Coronel.
    rutas = RUTA.objects.filter(
        EP_NID_id=EMPRESA_ACEITES_SBH_ID,
        COM_NID_INICIO__COM_CNOMBRE__iexact=ORIGEN_DESPACHO_SBH,
    )
    if normalizar_texto_geografico(destino_resuelto['comuna_nombre']) == 'PUERTO MONTT':
        return rutas.filter(RUT_CCODIGO__in=CODIGOS_RUTA_PUERTO_MONTT)

    rutas = rutas.filter(COM_NID_TERMINO_id=destino_resuelto['comuna_id'])
    if destino_resuelto.get('alias_ruta'):
        rutas = rutas.filter(RUT_CNOMBRE__icontains=destino_resuelto['alias_ruta'])
    return rutas


def mensaje_sin_alternativas_sbh(destino):
    trayecto = f"{ORIGEN_DESPACHO_SBH} a {destino['comuna_nombre']}"
    if destino.get('alias_ruta'):
        trayecto += f" ({destino['alias_ruta']})"
    rutas = rutas_despacho_sbh(destino)
    if not rutas.exists():
        return f'Falta registrar la ruta de {trayecto} en el catálogo de SBH (empresa 2).'
    if not rutas.filter(RUT_BHABILITADO=True).exists():
        return f'La ruta de {trayecto} está deshabilitada en SBH (empresa 2). Solicite su habilitación.'
    return f'La ruta de {trayecto} requiere una tarifa vigente con un transportista habilitado en SBH (empresa 2).'


def queryset_alternativas_transporte_sbh(destino_resuelto) -> QuerySet:
    """Mismos requisitos para mostrar una alternativa y para guardar su tarifa."""
    tarifas = TARIFA_GLOBAL.objects.filter(
        EP_NID_id=EMPRESA_ACEITES_SBH_ID,
        TAR_BHABILITADO=True,
        RUT_NID__in=rutas_despacho_sbh(destino_resuelto).filter(RUT_BHABILITADO=True),
        SN_NID__EP_NID_id=EMPRESA_ACEITES_SBH_ID,
        SN_NID__SN_CTIPO='S',
        SN_NID__SN_BHABILITADO=True,
    ).exclude(id__in=TARIFAS_EXCLUIDAS_SELECTOR_DESPACHO_SBH)
    return tarifas.select_related(
        'SN_NID', 'RUT_NID', 'RUT_NID__COM_NID_INICIO',
    ).order_by(
        'TAR_CDIVISA', 'TAR_NVALOR', 'SN_NID__SN_CRAZONSOCIAL',
        'RUT_NID__RUT_CNOMBRE', 'id',
    )


def serializar_alternativa_transporte_sbh(tarifa, destino_resuelto):
    ruta = tarifa.RUT_NID
    transportista = tarifa.SN_NID
    return {
        'transportista_id': transportista.id,
        'transportista_nombre': transportista.SN_CRAZONSOCIAL,
        'transportista_rut': transportista.SN_CRUT,
        'ruta_id': ruta.id,
        'ruta_codigo': ruta.RUT_CCODIGO,
        'ruta_nombre': ruta.RUT_CNOMBRE,
        'origen': ruta.COM_NID_INICIO.COM_CNOMBRE,
        'destino': destino_resuelto['comuna_nombre'],
        'tarifa_id': tarifa.id,
        'tarifa_valor': str(tarifa.TAR_NVALOR),
        'tarifa_moneda': tarifa.TAR_CDIVISA,
    }


def obtener_alternativas_transporte_sbh(destino_resuelto):
    return [
        serializar_alternativa_transporte_sbh(tarifa, destino_resuelto)
        for tarifa in queryset_alternativas_transporte_sbh(destino_resuelto)
    ]


def validar_alternativa_transporte_sbh(
    *, destino_resuelto, transportista_id, ruta_id, tarifa_id,
):
    """Revalida la unidad tarifa+ruta+transportista enviada por el navegador."""
    ids = {
        'transportista': str(transportista_id or '').strip(),
        'ruta': str(ruta_id or '').strip(),
        'tarifa': str(tarifa_id or '').strip(),
    }
    if not all(valor.isdigit() for valor in ids.values()):
        return None, 'Debe seleccionar una alternativa de Transporte / Ruta / Tarifa válida.'

    tarifa = queryset_alternativas_transporte_sbh(destino_resuelto).filter(
        pk=ids['tarifa'],
        RUT_NID_id=ids['ruta'],
        SN_NID_id=ids['transportista'],
    ).first()
    if not tarifa:
        return None, (
            'La alternativa de Transporte / Ruta / Tarifa no corresponde a la '
            'dirección SAP seleccionada o ya no está habilitada.'
        )
    return tarifa, ''
