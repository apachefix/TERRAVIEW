"""Verifica los controles reales del modal en Chrome, sin servidor ni SAP."""
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[3]
source = (ROOT / 'apps/templates/home/PLANIFICACION/pla_listone.html').read_text(encoding='utf8')
nombres = ('validarSaldoPesoGuiaCampo', 'validarSaldoGuiaEstanque', 'renderIngresoPatio')
function = '\n'.join(re.search(rf'    function {nombre}\(.*?\n    \}}', source, re.S).group() for nombre in nombres)
ids = ['btn_guardar_estanque', 'btn_patio_preview', 'btn_patio_ingreso', 'btn_enviar_estanque']
buttons = ''.join(re.search(r'<button\b[^>]*id="' + name + r'"[^>]*>.*?</button>',source,re.S).group() for name in ids)
checks = r'''
const passed=[];
function check(value,label) {if(!value) throw new Error(label); passed.push(label);}
function disabled(id) {return document.getElementById(id).disabled;}
function visible(id) {return getComputedStyle(document.getElementById(id)).display!=='none';}
function escapeHtml(value) {let d=document.createElement('div');d.textContent=String(value ?? '');return d.innerHTML;}
var estanqueCamionPuedeEditar=true, estanqueCamionPuedeRenovarDocumental=false, ingresoPatioOcupado=false;
var ingresoPatio={aplica:true,confirmado_estanque:false,confirmacion_documental_vigente:false,requiere_apertura:true,preview_enabled:true,revision_enabled:true,estado:'NUEVO',candidatos:[]};
renderIngresoPatio();
check(disabled('btn_patio_preview') && disabled('btn_patio_ingreso') && disabled('btn_enviar_estanque'), 'Confirmar es el primer paso');
check(!disabled('btn_guardar_estanque'), 'Confirmar disponible con documentos revisados');
ingresoPatio.confirmado_estanque=true; ingresoPatio.confirmacion_documental_vigente=true; renderIngresoPatio();
ingresoPatio.rut_transportista='76000000-0'; renderIngresoPatio();
check($('#ingreso_patio_panel').text().includes('76000000-0') && !$('#ingreso_patio_panel input').length && !$('#ingreso_patio_panel').text().includes('Guardar RUT'), 'RUT se presenta solo como texto sin editor');
check(!disabled('btn_patio_preview') && disabled('btn_patio_ingreso'), 'Previsualizar borrador después de confirmar');
ingresoPatio.candidatos=[{BatchNumber:'QA-1',Quantity:3,U_SUI:'SUI-A',U_ItemSerna:'P1',ManufacturingDate:'2026-01-01',ExpiryDate:'2027-01-01'}]; renderIngresoPatio();
check(!disabled('btn_patio_preview') && disabled('btn_patio_ingreso'), 'Sin vista previa no se genera borrador');
ingresoPatio.preview_token='revisado'; ingresoPatio.preview_json={DocumentLines:[{Quantity:3}]}; renderIngresoPatio();
check(!disabled('btn_patio_ingreso') && disabled('btn_enviar_estanque'), 'Preview habilita Generar borrador, sin llamar');
check(document.getElementById('ingreso_patio_panel').textContent.includes('DocumentLines'), 'JSON revisado visible');
ingresoPatioOcupado=true; renderIngresoPatio();
check(disabled('btn_patio_ingreso'), 'Doble clic bloqueado mientras se procesa');
ingresoPatioOcupado=false; ingresoPatio.estado='INCIERTO'; renderIngresoPatio();
check(document.getElementById('btn_patio_ingreso').textContent.includes('borrador') && disabled('btn_enviar_estanque'), 'Borrador incierto no permite llamar');
ingresoPatio.estado='CONFIRMADO'; ingresoPatio.docentry=99; renderIngresoPatio();
check(!disabled('btn_enviar_estanque') && disabled('btn_patio_ingreso'), 'Solo el confirmado permite llamar');
check(document.getElementById('ingreso_patio_panel').textContent.includes('DocEntry 99'), 'DocEntry visible');
ingresoPatio={aplica:true,confirmado_estanque:true,confirmacion_documental_vigente:true,requiere_apertura:false,preview_enabled:true,revision_enabled:true,estado:'NUEVO',candidatos:[]};renderIngresoPatio();
check(!disabled('btn_patio_preview'), 'Sin apertura permite el mismo borrador');
ingresoPatio.preview_enabled=false; ingresoPatio.revision_enabled=false; renderIngresoPatio();
check(!visible('btn_patio_preview') && disabled('btn_patio_ingreso'), 'Flag QA respetado');
estanqueCamionPuedeEditar=false; estanqueCamionPuedeRenovarDocumental=true;
ingresoPatio.confirmacion_documental_vigente=false; ingresoPatio.borrador_tras_calidad=true;
$('#recepcion_documentos_revisados').prop('checked',false); renderIngresoPatio();
check(disabled('btn_guardar_estanque'),'Renovación exige revisar documentos');
$('#recepcion_documentos_revisados').prop('checked',true); renderIngresoPatio();
check(!disabled('btn_guardar_estanque') && disabled('btn_enviar_estanque'),'Renovación habilitada sin reabrir avance');
const documentos=$('#recepcion_documentos_revisados').attr('name','documentos_revisados').prop('disabled',true);
check(documentos.is(':checked') && documentos.prop('disabled'), 'ConfirmaciÃ³n visible queda deshabilitada');
check($('<form>').append(documentos).serialize()==='', 'La casilla deshabilitada se omite al serializar');
document.getElementById('result').textContent=JSON.stringify({passed});
'''
with tempfile.TemporaryDirectory(prefix='sbh_ingreso_modal_') as directory:
    page = Path(directory) / 'test.html'
    vendor = (ROOT / 'apps/static/assets/js/vendor-all.min.js').as_uri()
    page.write_text('<meta charset="utf-8"><input id="recepcion_documentos_revisados" type="checkbox" checked><select id="estanque_operacional"><option>TK</option></select><div id="ingreso_patio_panel"></div>' + buttons
                    + '<pre id="result">PENDING</pre><script src="' + vendor + '"></script><script>' + function
                    + '\ntry {' + checks + '} catch(e){document.getElementById("result").textContent="FAIL "+e.stack;}</script>',encoding='utf8')
    chrome = Path(os.environ.get('PROGRAMFILES','C:/Program Files')) / 'Google/Chrome/Application/chrome.exe'
    result = subprocess.run([str(chrome),'--headless=new','--disable-gpu','--no-sandbox','--disable-background-networking',
        '--no-first-run','--no-default-browser-check','--allow-file-access-from-files','--user-data-dir='+str(Path(directory)/'profile'),
        '--dump-dom',page.as_uri()],capture_output=True,text=True,encoding='utf8',timeout=45)
    match = re.search(r'<pre id="result">(.*?)</pre>',result.stdout,re.S)
    assert match, result.stderr[-1000:]
    assert match.group(1).startswith('{"passed":'), match.group(1)
    print(json.dumps(json.loads(match.group(1)),ensure_ascii=False,indent=2))
