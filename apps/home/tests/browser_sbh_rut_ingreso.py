"""Interacciones del formulario real, en Chrome local sin servidor ni SAP."""
import json, os, re, subprocess, tempfile
from pathlib import Path

ROOT=Path(__file__).resolve().parents[3]
source=(ROOT/'apps/templates/home/CAMION_PATIO/registrar.html').read_text(encoding='utf8')
names=['esDespachoPatio','esTransferenciaPatio','esRecepcionSbhPatio','esSbhPatio','esTransporteTerramarPatio',
       'resolverRutTransportistaPatio','actualizarEmpresaTransporteClientePatio','actualizarTransporteCargoPatio',
       'limpiarTransporteTerramarPatio','initPatioSelect2']
functions='\n'.join(re.search(r'    function '+name+r'\([^\n]*\) \{.*?\n    \}',source,re.S).group() for name in names)
manual=re.search(r"        \$\('#patio_empresa_transporte_cliente'\)\s*\.on\('invalid'.*?\n            \}\);",source,re.S).group()
checks=r'''
var PATIO_EMPRESA_ID='2';
function limpiarConductorPatio() {}
function actualizarModoConductorPatio() {}
$.fn.select2=function(){return this;};
const passed=[];
function check(ok,label){if(!ok)throw Error(label);passed.push(label);}
initPatioSelect2();
actualizarTransporteCargoPatio(false);
check($('#patio_rut_transportista').val()==='76000000-0' && $('#patio_rut_transportista').prop('readonly'), 'Precarga maestro en Terramar');
check($('#patio_rut_transportista').prop('required') && !$('#patio_rut_transportista').prop('disabled'), 'Obligatorio y enviado en Terramar');
$('#patio_transportista').val('b').trigger({type:'select2:select',params:{data:{socionegocio_id:2,rut:null}}});
check($('#patio_rut_transportista').val()==='' && !$('#patio_rut_transportista').prop('readonly'), 'Maestro sin RUT limpia y permite captura');
$('#patio_rut_transportista').val('76000000-0');
check($('#form').serializeArray().some(x=>x.name==='rut_transportista' && x.value==='76000000-0'), 'Captura manual viaja en el formulario');
$('#patio_transporte_a_cargo').val('CLIENTE');actualizarTransporteCargoPatio(true);
check($('#patio_rut_transportista').val()==='' && !$('#patio_rut_transportista').prop('readonly') && $('#patio_rut_transportista').prop('required'), 'Cliente exige RUT nuevo sin arrastre');
$('#patio_rut_transportista').val('76000000-0');$('#patio_empresa_transporte_cliente').val('Nuevo transportista').trigger('input');
check($('#patio_rut_transportista').val()==='', 'Cambiar nombre manual limpia RUT');
$('#patio_rut_transportista').val('76000000-0');$('#patio_transporte_a_cargo').val('TERRAMAR');actualizarTransporteCargoPatio(true);
check($('#patio_rut_transportista').val()==='', 'Volver a Terramar no conserva RUT manual');
$('#patio_transportista').val('a').trigger({type:'select2:select',params:{data:{socionegocio_id:1,rut:'76000000-0'}}});
check($('#patio_rut_transportista').val()==='76000000-0' && $('#patio_rut_transportista').prop('readonly'), 'Nueva selección vuelve a resolver desde maestro');
$('#patio_transportista').val(null).trigger('select2:clear');
check($('#patio_rut_transportista').val()==='' && !$('#patio_rut_transportista').prop('readonly'), 'Limpiar selección limpia RUT');
$('#patio_transporte_a_cargo').val('CLIENTE');actualizarTransporteCargoPatio(true);
$('#patio_transportista').val('a').trigger({type:'select2:select',params:{data:{socionegocio_id:1,rut:'76000000-0',nombre:'Maestro cliente'}}});
check($('#patio_rut_transportista').val()==='76000000-0' && $('#patio_rut_transportista').prop('readonly') && $('#patio_empresa_transporte_cliente').val()==='Maestro cliente', 'Cliente también precarga desde maestro seleccionado');
$('#patio_transportista').val('b').trigger({type:'select2:select',params:{data:{socionegocio_id:2,rut:null,nombre:'Sin RUT'}}});
check($('#patio_rut_transportista').val()==='' && !$('#patio_rut_transportista').prop('readonly'), 'Cliente con maestro sin RUT exige captura nueva');
PATIO_EMPRESA_ID='1';actualizarEmpresaTransporteClientePatio();
check($('#patio_rut_transportista').prop('disabled') && !$('#patio_rut_transportista').prop('required'), 'Validación limitada a recepción SBH');
document.getElementById('result').textContent=JSON.stringify({passed});
'''
with tempfile.TemporaryDirectory(prefix='sbh_rut_form_') as directory:
    page=Path(directory)/'test.html'
    markup='<form id="form"><input id="patio_es_despacho" value="0"><select id="patio_transporte_a_cargo"><option>TERRAMAR</option><option>CLIENTE</option></select><select id="patio_transportista"><option value="a" data-rut="76000000-0">Maestro con RUT</option><option value="b">Maestro sin RUT</option></select><input id="patio_transportista_id"><input id="patio_rut_transportista" name="rut_transportista"><input id="patio_empresa_transporte_cliente"><select id="patio_conductor"></select></form><div id="result">PENDING</div>'
    vendor=(ROOT/'apps/static/assets/js/vendor-all.min.js').as_uri()
    page.write_text('<meta charset="utf-8">'+markup+'<script src="'+vendor+'"></script><script>'+functions+'\ntry {\n'+manual+checks+'} catch(e){document.getElementById("result").textContent="FAIL "+e.stack;}</script>',encoding='utf8')
    chrome=Path(os.environ.get('PROGRAMFILES','C:/Program Files'))/'Google/Chrome/Application/chrome.exe'
    result=subprocess.run([str(chrome),'--headless=new','--disable-gpu','--no-sandbox','--disable-background-networking','--no-first-run','--no-default-browser-check','--allow-file-access-from-files','--user-data-dir='+str(Path(directory)/'profile'),'--dump-dom',page.as_uri()],capture_output=True,text=True,encoding='utf8',timeout=45)
    match=re.search(r'<div id="result">(.*?)</div>',result.stdout,re.S)
    assert match,result.stderr[-500:]
    assert match.group(1).startswith('{"passed":'),match.group(1)
    print(json.dumps(json.loads(match.group(1)),ensure_ascii=False,indent=2))
