$(document).ready(function() {
    setTimeout(function() {

        // [ HTML5 Export Buttons ]
        var basicBtnOptions = {
            dom: 'Bfrtip',
            buttons: ['copy', 'csv', 'excel',  'print'],
            // buttons: ['copy', 'csv', 'excel', 'pdf', 'print'],
            aaSorting: [],
        };
        if ($('#basic-btn').hasClass('despacho-sbh-citations')) {
            basicBtnOptions.columnDefs = [{
                targets: 0,
                width: '220px'
            }];
        }
        $('#basic-btn').DataTable(basicBtnOptions);
        var basicBtn1Options = {
            dom: 'Bfrtip',
            buttons: ['copy', 'csv', 'excel',  'print'],
            // buttons: ['copy', 'csv', 'excel', 'pdf', 'print'],
            aaSorting: [],
        };
        if ($('#basic-btn1').hasClass('asistente-cd-sbh-summary')) {
            var columnasResumenAsistenteCd = [1, 2, 3, 4, 5, 6, 7];
            var formatoExportacionResumenAsistenteCd = {
                body: function(data, row, column, node) {
                    var valorExportacion = $(node).attr('data-export');
                    var valor = valorExportacion || $('<div>').html(data).text();
                    return valor.replace(/\s+/g, ' ').trim();
                }
            };
            basicBtn1Options.buttons = [
                {extend: 'copyHtml5', exportOptions: {columns: columnasResumenAsistenteCd, format: formatoExportacionResumenAsistenteCd}},
                {extend: 'csvHtml5', exportOptions: {columns: columnasResumenAsistenteCd, format: formatoExportacionResumenAsistenteCd}},
                {extend: 'excelHtml5', exportOptions: {columns: columnasResumenAsistenteCd, format: formatoExportacionResumenAsistenteCd}},
                {extend: 'print', exportOptions: {columns: columnasResumenAsistenteCd, format: formatoExportacionResumenAsistenteCd}}
            ];
            basicBtn1Options.columnDefs = [
                {
                    targets: 0,
                    orderable: false,
                    searchable: false,
                    width: '60px',
                    className: 'text-center'
                },
                {
                    targets: columnasResumenAsistenteCd,
                    orderable: true,
                    searchable: true
                }
            ];
        }
        $('#basic-btn1').DataTable(basicBtn1Options);
        $('#basic-btn2').DataTable({
            dom: 'Bfrtip',
            buttons: ['copy', 'csv', 'excel',  'print'],
            // buttons: ['copy', 'csv', 'excel', 'pdf', 'print'],
            aaSorting: [],
        });
        $('#basic-btn3').DataTable({
            dom: 'Bfrtip',
            buttons: [],
            // buttons: ['copy', 'csv', 'excel', 'pdf', 'print'],
            aaSorting: [],
        });
        $('#basic-btn4').DataTable({
            dom: 'Bfrtip',
            buttons: [],
            // buttons: ['copy', 'csv', 'excel', 'pdf', 'print'],
            aaSorting: [],
        });

        // [ Column Selectors ]
        $('#cbtn-selectors').DataTable({
            dom: 'Bfrtip',
            buttons: [{
                extend: 'copyHtml5',
                exportOptions: {
                    columns: [0, ':visible']
                }
            }, {
                extend: 'excelHtml5',
                exportOptions: {
                    columns: ':visible'
                }
            }, 
            // {
            //     extend: 'pdfHtml5',
            //     exportOptions: {
            //         columns: [0, 1, 2, 5]
            //     }
            // }
            , 'colvis']
        });

        // [ Excel - Cell Background ]
        $('#excel-bg').DataTable({
            dom: 'Bfrtip',
            buttons: [{
                extend: 'excelHtml5',
                customize: function(xlsx) {
                    var sheet = xlsx.xl.worksheets['sheet1.xml'];
                    $('row c[r^="F"]', sheet).each(function() {
                        if ($('is t', this).text().replace(/[^\d]/g, '') * 1 >= 500000) {
                            $(this).attr('s', '20');
                        }
                    });
                }
            }]
        });

        // [ Custom File (JSON) ] 
        // $('#pdf-json').DataTable({
        //     dom: 'Bfrtip',
        //     buttons: [{
        //         text: 'JSON',
        //         action: function(e, dt, button, config) {
        //             var data = dt.buttons.exportData();
        //             $.fn.dataTable.fileSave(new Blob([JSON.stringify(data)]), 'Export.json');
        //         }
        //     }]
        // });

    }, 350);
});
