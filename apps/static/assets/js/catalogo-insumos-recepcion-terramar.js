/* Catálogo compartido por alta, agregar citaciones y edición Terramar. */
(function (global, $) {
    'use strict';
    global.inicializarCatalogoInsumosTerramar = function (selector, modal) {
        const control = $(selector);
        if (!control.length || control.data('select2')) return;
        const aviso = $('<small class="text-warning d-block" role="status"></small>');
        control.after(aviso);
        control.select2({
            width: '100%', dropdownParent: $(modal),
            placeholder: 'Busque por código o nombre', allowClear: true,
            ajax: {
                url: control.attr('data-catalogo-url'), dataType: 'json', delay: 300,
                data: p => ({q: p.term || '', _empresa_id: 1}),
                processResults: data => {
                    aviso.text(data.aviso || '');
                    return {results: data.results || []};
                },
                transport: function (params, success, failure) {
                    const request = $.ajax(params);
                    request.done(success).fail(function () {
                        aviso.text('No se pudo consultar el catálogo. Intente nuevamente.');
                        failure.apply(this, arguments);
                    });
                    return request;
                }
            }
        }).on('select2:select.catalogo', function (event) {
            const dato = event.params.data;
            $(this).find('option:selected').attr('data-codigo', dato.codigo)
                .attr('data-nombre', dato.nombre).data('codigo', dato.codigo).data('nombre', dato.nombre);
        });
    };
})(window, jQuery);
