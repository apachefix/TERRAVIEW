import re


class RutChilenoInvalido(ValueError):
    pass


class DocumentoConductorInvalido(ValueError):
    pass


DOCUMENTOS_CONDUCTOR_BLOQUEADOS = frozenset({
    '12345', '123456', '1234567', '12345678', '123456789', '1234567890',
})
DOCUMENTO_CONDUCTOR_LONGITUD_MINIMA = 5
DOCUMENTO_CONDUCTOR_LONGITUD_MAXIMA = 32  # CAMION_PATIO.CPA_CRUT_CONDUCTOR


def normalizar_documento_para_validacion(valor):
    """Quita separadores solo para comparaciones; no altera lo persistido."""
    return re.sub(r'[^A-Z0-9]', '', str(valor or '').strip().upper())


def validar_documento_conductor(valor):
    """Valida presencia, tamaño, caracteres y valores evidentes; sin checksum."""
    documento = str(valor or '').strip()
    if not documento:
        raise DocumentoConductorInvalido('Debe ingresar el documento del conductor.')
    if (
        len(documento) > DOCUMENTO_CONDUCTOR_LONGITUD_MAXIMA
        or not re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9./\- ]*[A-Za-z0-9])?', documento)
    ):
        raise DocumentoConductorInvalido('Documento del conductor inválido.')

    normalizado = normalizar_documento_para_validacion(documento)
    if len(normalizado) < DOCUMENTO_CONDUCTOR_LONGITUD_MINIMA:
        raise DocumentoConductorInvalido('Documento del conductor inválido.')
    digitos = [caracter for caracter in normalizado if caracter.isdigit()]
    if (
        normalizado in DOCUMENTOS_CONDUCTOR_BLOQUEADOS
        or (len(digitos) >= DOCUMENTO_CONDUCTOR_LONGITUD_MINIMA and len(set(digitos)) == 1)
    ):
        raise DocumentoConductorInvalido('Documento del conductor no permitido.')
    return documento


def normalizar_rut_chileno(valor):
    """Normaliza un RUT chileno a 12345678-K y valida su DV módulo 11."""
    texto = str(valor or '').strip().upper()
    if not texto:
        return ''

    limpio = re.sub(r'[.\s-]', '', texto)
    if not re.fullmatch(r'\d{7,8}[0-9K]', limpio):
        raise RutChilenoInvalido('RUT inválido. Revise el número ingresado.')

    cuerpo_texto, dv_informado = limpio[:-1], limpio[-1]
    cuerpo = int(cuerpo_texto)
    suma = 0
    factor = 2
    for digito in reversed(str(cuerpo)):
        suma += int(digito) * factor
        factor = 2 if factor == 7 else factor + 1
    resultado = 11 - (suma % 11)
    dv_esperado = '0' if resultado == 11 else ('K' if resultado == 10 else str(resultado))
    if dv_informado != dv_esperado:
        raise RutChilenoInvalido('RUT inválido. Revise el número ingresado.')
    return f'{cuerpo}-{dv_esperado}'


def normalizar_documento_conductor(valor, codigo_pais):
    """Compatibilidad para formularios existentes; el país solo corresponde al teléfono."""
    return validar_documento_conductor(valor)
