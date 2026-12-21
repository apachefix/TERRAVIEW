/* Captura local de apertura de lotes SBH. */
(function () {
    'use strict';
    const form = document.getElementById('apertura-form');
    let detalle = JSON.parse(document.getElementById('apertura-detalle').textContent);
    const contenedor = document.getElementById('grupos-lote');
    const unidadCaptura = document.getElementById('unidad-captura');
    const unidadFijaMt = form.dataset.unidadFijaMt === 'true';
    const suiComun = form.dataset.suiComun === 'true';
    const conservarSuiFila = form.dataset.conservarSuiFila === 'true';
    const suiMaxSap = Number(form.dataset.suiMaxSap);
    let suiConfirmado = detalle.sui_confirmado === true;
    let confirmandoSui = false;
    const camposFila = suiComun && !conservarSuiFila ? ['sernapesca', 'cantidad', 'elaboracion', 'vencimiento']
        : ['sui_reporte', 'sernapesca', 'cantidad', 'elaboracion', 'vencimiento'];
    const estado = document.getElementById('estado-guardado');
    const dialogoVolver = document.getElementById('volver-dialogo');
    let ocupado = false;
    let saliendo = false;
    let guardadoInicial = '';
    const erroresSernapesca = new Map();
    const etiquetas = {
        sui_reporte: 'N.º SUI o N.º de reporte Sernapesca',
        sernapesca: 'Producto Sernapesca (código)',
        cantidad: 'Cantidad por lote',
        elaboracion: 'Fecha de elaboración',
        vencimiento: 'Fecha de vencimiento'
    };
    const escape = valor => String(valor ?? '').replace(/[&<>"']/g, caracter => ({
        '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
    }[caracter]));

    function cantidad(valor) {
        const texto = String(valor || '').replace(',', '.');
        if (!/^\d+(\.\d{1,6})?$/.test(texto)) return 0n;
        const [entero, decimal = ''] = texto.split('.');
        return BigInt(entero) * 1000000n + BigInt(decimal.padEnd(6, '0'));
    }

    function decimal(valor) {
        const signo = valor < 0n ? '-' : '';
        valor = valor < 0n ? -valor : valor;
        const fraccion = String(valor % 1000000n).padStart(6, '0').replace(/0+$/, '');
        return signo + String(valor / 1000000n) + (fraccion ? ',' + fraccion : '');
    }

    function referencia(numero) {
        let letras = '';
        while (numero) {
            numero -= 1;
            letras = String.fromCharCode(65 + numero % 26) + letras;
            numero = Math.floor(numero / 26);
        }
        return 'Lote ' + letras;
    }

    function nuevoGrupo() {
        const siguiente = detalle.siguiente_referencia || detalle.grupos.length + 1;
        detalle.grupos.push({id: crypto.randomUUID(), referencia: referencia(siguiente), filas: [{
            id: crypto.randomUUID(), sui_reporte: suiComun && suiConfirmado ? detalle.sui_comun : '', sernapesca: '',
            cantidad: '', elaboracion: '', vencimiento: ''
        }]});
        detalle.siguiente_referencia = siguiente + 1;
    }

    function totales() {
        let total = 0n;
        detalle.grupos.forEach(grupo => {
            const subtotal = grupo.filas.reduce((suma, fila) => suma + cantidad(fila.cantidad), 0n);
            total += subtotal;
            document.getElementById('subtotal-' + grupo.id).textContent = decimal(subtotal);
        });
        document.getElementById('total-general').textContent = decimal(total);
    }

    function render() {
        if (suiComun) document.getElementById('sui-comun').value = detalle.sui_comun || '';
        contenedor.innerHTML = detalle.grupos.map(grupo => {
            const bloqueado = (grupo.lotes_sap || []).length > 0 || (unidadFijaMt && !detalle.unidad);
            return `<section class="card mb-3" data-grupo="${escape(grupo.id)}">
                <div class="card-header"><h2 class="h5 mb-0">${escape(grupo.referencia)}</h2>
                <button type="button" class="btn btn-sm btn-outline-danger" data-accion="eliminar-grupo" ${bloqueado ? 'disabled' : ''}>Eliminar lote</button></div>
                <div class="card-body"><div class="table-responsive"><table class="table"><thead><tr>
                ${suiComun && !conservarSuiFila ? '<th scope="col">SUI confirmado</th>' : `<th scope="col">${etiquetas.sui_reporte} *</th>`}<th scope="col">${etiquetas.sernapesca} *</th>
                <th scope="col">Cantidad por lote (${escape(detalle.unidad || 'Sin información')}) *</th>
                <th scope="col">Fecha de elaboración *</th><th scope="col">Fecha de vencimiento *</th><th scope="col">Acciones</th>
                </tr></thead><tbody>${grupo.filas.map(fila => `<tr data-fila="${escape(fila.id)}">
                    ${suiComun && !conservarSuiFila ? `<td><input class="form-control" data-sui-lote aria-label="SUI confirmado del lote" readonly value="${escape(suiConfirmado ? detalle.sui_comun : '')}"></td>` : ''}
                    ${camposFila.map(campo =>
                        `<td><input class="form-control" data-campo="${campo}" aria-label="${escape(etiquetas[campo])}"
                        type="${['elaboracion', 'vencimiento'].includes(campo) ? 'date' : 'text'}"
                        ${campo === 'cantidad' ? 'inputmode="decimal"' : ''}
                        ${campo === 'sernapesca' ? `aria-describedby="producto-${escape(fila.id)}"` : ''}
                        ${campo === 'sernapesca' ? 'maxlength="10"' : campo === 'sui_reporte' ? 'maxlength="50"' : ''}
                        value="${escape(fila[campo])}" ${bloqueado ? 'readonly' : 'required'}>
                        ${campo === 'sernapesca' ? `<small id="producto-${escape(fila.id)}" data-producto-sernapesca></small>` : ''}</td>`).join('')}
                    <td><button type="button" class="btn btn-sm btn-outline-danger" data-accion="eliminar-fila" ${bloqueado ? 'disabled' : ''}>Eliminar fila</button></td></tr>`).join('')}</tbody></table></div>
                <strong>Subtotal <span id="subtotal-${escape(grupo.id)}"></span> ${escape(detalle.unidad || '')}</strong></div></section>`;
        }).join('');
        document.querySelectorAll('.unidad-cantidad').forEach(nodo => { nodo.textContent = detalle.unidad || ''; });
        actualizarEstadoSui();
        mostrarProductosSernapesca();
        totales();
    }

    function mostrarProductosSernapesca() {
        const productos = detalle.productos_sernapesca || {};
        contenedor.querySelectorAll('[data-campo="sernapesca"]').forEach(campo => {
            const fila = campo.closest('[data-fila]');
            const salida = fila.querySelector('[data-producto-sernapesca]');
            const error = erroresSernapesca.get(fila.dataset.fila);
            const codigo = campo.value.trim();
            const nombre = Object.prototype.hasOwnProperty.call(productos, codigo) ? productos[codigo] : '';
            campo.classList.toggle('is-invalid', Boolean(error));
            fila.classList.toggle('table-danger', Boolean(error));
            if (error) campo.setAttribute('aria-invalid', 'true');
            else campo.removeAttribute('aria-invalid');
            salida.className = error ? 'd-block text-danger mt-1' : 'd-block text-muted mt-1';
            salida.textContent = error || nombre;
        });
    }

    function capturaEditable() {
        return JSON.stringify({numero_guia: document.getElementById('numero-guia').value, unidad: detalle.unidad,
            ...(suiComun ? {sui_comun: document.getElementById('sui-comun').value} : {}),
            grupos: detalle.grupos.map(grupo => ({id: grupo.id, filas: grupo.filas.map(fila => {
                if (!suiComun || conservarSuiFila) return fila;
                const {sui_reporte, ...editables} = fila;
                return editables;
            })}))});
    }

    function hayCambios() { return capturaEditable() !== guardadoInicial; }

    function mensaje(texto, error = false) {
        estado.textContent = texto;
        estado.className = error ? 'text-danger' : 'text-muted';
    }

    async function leerRespuesta(respuesta) {
        try {
            const resultado = await respuesta.json();
            if (!resultado || typeof resultado !== 'object' || Array.isArray(resultado)) throw new Error();
            return resultado;
        } catch (error) {
            console.error('Respuesta inválida de apertura de lotes', respuesta.status, error);
            throw new Error('El servidor no pudo completar la solicitud. Conservamos lo ingresado en pantalla. Inténtalo nuevamente.');
        }
    }

    function validarEntradaSui() {
        const entrada = document.getElementById('sui-comun');
        if (!entrada.value.trim()) {
            throw new Error('Ingrese el SUI de la recepción.');
        }
        if (entrada.value.trim().length > suiMaxSap) {
            throw new Error(`El SUI de la recepción supera el límite técnico SAP de ${suiMaxSap} caracteres. No se guardó ni se truncó.`);
        }
        return entrada.value.trim();
    }

    function actualizarEstadoSui() {
        if (!suiComun) return;
        document.getElementById('sui-comun').readOnly = suiConfirmado;
        const boton = document.getElementById('confirmar-sui');
        boton.disabled = suiConfirmado || confirmandoSui;
        boton.textContent = confirmandoSui ? 'Confirmando...' : 'Confirmar SUI';
        if (suiConfirmado) {
            document.getElementById('sui-comun').value = detalle.sui_comun;
            const salida = document.getElementById('sui-estado');
            salida.textContent = 'SUI confirmado';
            salida.className = 'text-success';
            contenedor.querySelectorAll('[data-sui-lote]').forEach(entrada => { entrada.value = detalle.sui_comun; });
        }
    }

    async function confirmarSui() {
        if (confirmandoSui || suiConfirmado || ocupado) return;
        const salida = document.getElementById('sui-estado');
        try {
            const valor = validarEntradaSui();
            confirmandoSui = true;
            actualizarEstadoSui();
            salida.textContent = 'Guardando SUI...';
            salida.className = 'text-muted';
            const respuesta = await fetch(location.href, {
                method: 'POST',
                headers: {'Content-Type': 'application/json', 'X-CSRFToken': form.querySelector('[name=csrfmiddlewaretoken]').value},
                body: JSON.stringify({accion: 'confirmar_sui', sui_comun: valor})
            });
            const resultado = await leerRespuesta(respuesta);
            if (!respuesta.ok) throw new Error(resultado.message || 'No se pudo guardar el SUI. Vuelve a intentarlo.');
            if (resultado.sui_confirmado !== true || typeof resultado.sui_comun !== 'string'
                || !resultado.sui_comun || resultado.sui_comun.length > suiMaxSap) {
                throw new Error('El servidor no confirmó el guardado del SUI. Vuelve a intentarlo.');
            }
            detalle.sui_comun = resultado.sui_comun;
            detalle.sui_confirmado = true;
            suiConfirmado = true;
            detalle.grupos.forEach(grupo => grupo.filas.forEach(fila => {
                if (!conservarSuiFila || !String(fila.sui_reporte || '').trim()) {
                    fila.sui_reporte = resultado.sui_comun;
                    const entrada = contenedor.querySelector('[data-fila="' + fila.id + '"] [data-campo="sui_reporte"]');
                    if (entrada) entrada.value = fila.sui_reporte;
                }
            }));
            // Solo este dato se guardo: el resto de la captura conserva su estado pendiente.
            const anterior = JSON.parse(guardadoInicial);
            anterior.sui_comun = resultado.sui_comun;
            guardadoInicial = JSON.stringify(anterior);
        } catch (error) {
            salida.textContent = error instanceof TypeError ? 'No fue posible comunicarse con el servidor. Inténtalo nuevamente.' : error.message;
            salida.className = 'text-danger';
        } finally {
            confirmandoSui = false;
            actualizarEstadoSui();
        }
    }
    document.getElementById('confirmar-sui')?.addEventListener('click', confirmarSui);

    function validar() {
        if (suiComun && !suiConfirmado) {
            mensaje('Confirma el SUI de la recepción antes de guardar los lotes', true);
            document.getElementById('confirmar-sui').focus();
            return false;
        }
        if (unidadFijaMt && !detalle.unidad) {
            mensaje('Las cantidades historicas no tienen unidad confirmada. Verifique su unidad de origen antes de guardar.', true);
            return false;
        }
        if (!detalle.unidad) {
            mensaje('Confirme la unidad de las cantidades por lote: kg o MT.', true);
            unidadCaptura.focus();
            return false;
        }
        const guia = document.getElementById('numero-guia');
        if (!guia.value.trim() || guia.value.trim().length > 128 || /[/\\]|\.(pdf|jpg|png)$/i.test(guia.value.trim())) {
            mensaje('Número de guía proveedor: informe un número válido.', true);
            guia.focus();
            return false;
        }
        if (!detalle.grupos.length) {
            mensaje('Agregue al menos un lote.', true);
            return false;
        }
        for (let indiceGrupo = 0; indiceGrupo < detalle.grupos.length; indiceGrupo += 1) {
            const grupo = detalle.grupos[indiceGrupo];
            const nombre = grupo.referencia || referencia(indiceGrupo + 1);
            if (!grupo.filas.length) {
                mensaje(nombre + ', fila 1: agregue una fila de lote.', true);
                return false;
            }
            for (let indiceFila = 0; indiceFila < grupo.filas.length; indiceFila += 1) {
                const fila = grupo.filas[indiceFila];
                for (const campo of camposFila) {
                    const valor = String(fila[campo] || '').trim();
                    let error = !valor;
                    if (campo === 'sui_reporte' && valor.length > 50) error = true;
                    if (campo === 'sernapesca' && valor.length > 10) error = true;
                    if (campo === 'cantidad' && !error) {
                        const normalizado = valor.replace(',', '.');
                        error = !/^\d+(\.\d{1,6})?$/.test(normalizado) || cantidad(normalizado) <= 0n ||
                            cantidad(normalizado) >= 1000000000000000000n;
                    }
                    if (campo === 'vencimiento' && !error && fila.elaboracion) {
                        error = valor < fila.elaboracion;
                    }
                    if (error) {
                        mensaje(nombre + ', fila ' + (indiceFila + 1) + ': ' + etiquetas[campo] +
                            (campo === 'cantidad' ? ' debe ser positiva y tener hasta seis decimales.' :
                                campo === 'vencimiento' && valor ? ' anterior a Fecha de elaboración.' : ' obligatorio.'), true);
                        const entrada = contenedor.querySelector('[data-fila="' + fila.id + '"] [data-campo="' + campo + '"]');
                        if (entrada) entrada.focus();
                        return false;
                    }
                }
            }
        }
        return true;
    }

    function volver() {
        saliendo = true;
        window.location.assign(form.dataset.volverUrl);
    }

    unidadCaptura?.addEventListener('change', () => {
        detalle.unidad = unidadCaptura.value;
        render();
    });

    form.addEventListener('input', event => {
        if (suiComun && event.target.id === 'sui-comun' && !suiConfirmado) {
            detalle.sui_comun = event.target.value;
            const salida = document.getElementById('sui-estado');
            salida.textContent = 'SUI pendiente de confirmación';
            salida.className = 'text-muted';
        }
        if (event.target.dataset.campo) {
            const grupo = detalle.grupos.find(g => g.id === event.target.closest('[data-grupo]').dataset.grupo);
            const fila = grupo.filas.find(f => f.id === event.target.closest('[data-fila]').dataset.fila);
            fila[event.target.dataset.campo] = event.target.value;
            if (event.target.dataset.campo === 'sernapesca') {
                erroresSernapesca.delete(fila.id);
                mostrarProductosSernapesca();
            }
            totales();
        }
        mensaje('Cambios pendientes de guardar');
    });

    document.getElementById('agregar-lote').addEventListener('click', () => {
        nuevoGrupo(); render(); mensaje('Cambios pendientes de guardar');
    });
    contenedor.addEventListener('click', event => {
        if (!event.target.dataset.accion || event.target.disabled) return;
        const grupo = detalle.grupos.find(g => g.id === event.target.closest('[data-grupo]').dataset.grupo);
        if (event.target.dataset.accion === 'eliminar-grupo') {
            detalle.grupos = detalle.grupos.filter(g => g.id !== grupo.id);
        } else if (event.target.dataset.accion === 'eliminar-fila') {
            grupo.filas = grupo.filas.filter(f => f.id !== event.target.closest('[data-fila]').dataset.fila);
        }
        render(); mensaje('Cambios pendientes de guardar');
    });

    async function guardar() {
        if (ocupado || !validar()) return false;
        ocupado = true;
        erroresSernapesca.clear();
        mostrarProductosSernapesca();
        const botones = Array.from(form.querySelectorAll('button')).filter(boton => !boton.disabled);
        botones.forEach(boton => { boton.disabled = true; });
        detalle.numero_guia = document.getElementById('numero-guia').value;
        if (suiComun) detalle.sui_comun = document.getElementById('sui-comun').value.trim();
        try {
            const respuesta = await fetch(location.href, {
                method: 'POST',
                headers: {'Content-Type': 'application/json', 'X-CSRFToken': form.querySelector('[name=csrfmiddlewaretoken]').value},
                body: JSON.stringify({...detalle, accion: 'guardar'})
            });
            const resultado = await leerRespuesta(respuesta);
            if (!respuesta.ok) {
                for (const error of (resultado.errores_sernapesca || [])) {
                    erroresSernapesca.set(error.fila_id, error.mensaje);
                }
                mostrarProductosSernapesca();
                contenedor.querySelector('[data-campo="sernapesca"].is-invalid')?.focus();
                throw new Error(Array.from(erroresSernapesca.values()).join('\n') || resultado.message || 'No fue posible guardar.');
            }
            if (!resultado.detalle || !Array.isArray(resultado.detalle.grupos)) {
                throw new Error('El servidor no confirmó el guardado. Conservamos lo ingresado en pantalla. Revisa el historial antes de reintentar.');
            }
            detalle = resultado.detalle;
            if (suiComun) suiConfirmado = detalle.sui_confirmado === true;
            render();
            guardadoInicial = capturaEditable();
            estado.className = 'text-success';
            estado.textContent = resultado.message;
            return true;
        } catch (error) {
            mensaje(error instanceof TypeError ? 'No fue posible comunicarse con el servidor. Conservamos lo ingresado en pantalla. Inténtalo nuevamente.' : error.message, true);
            return false;
        } finally {
            ocupado = false;
            botones.forEach(boton => { boton.disabled = false; });
        }
    }

    form.addEventListener('submit', event => { event.preventDefault(); guardar(); });
    document.getElementById('terminar-volver').addEventListener('click', () => {
        if (ocupado) return;
        if (hayCambios()) dialogoVolver.showModal();
        else volver();
    });
    document.getElementById('guardar-volver').addEventListener('click', async () => {
        if (ocupado) return;
        dialogoVolver.close();
        if (await guardar()) volver();
    });
    document.getElementById('descartar-volver').addEventListener('click', volver);
    document.getElementById('cancelar-volver').addEventListener('click', () => dialogoVolver.close());
    window.addEventListener('beforeunload', event => {
        if (!saliendo && hayCambios()) { event.preventDefault(); event.returnValue = ''; }
    });
    if (!detalle.grupos.length) nuevoGrupo();
    render();
    guardadoInicial = capturaEditable();
}());
