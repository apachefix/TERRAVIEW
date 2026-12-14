import os
import pathlib,json,re,subprocess,tempfile,html,sys
b=pathlib.Path.cwd();e=pathlib.Path(os.environ['TV_P3_BROWSER_DIR']);chrome=pathlib.Path(r'C:\Program Files\Google\Chrome\Application\chrome.exe')
handlers=(e/'handlers.js').read_text(encoding='utf-8');prep=json.loads((e/'preparacion-p3.json').read_text())
def local(rel):return (b/rel).resolve().as_uri()
def clean(s):
 s=re.sub(r'<script\b[^>]*>.*?</script>','',s,flags=re.S|re.I)
 s=re.sub(r'<link\b[^>]*>','',s,flags=re.I)
 return re.sub(r'\bsrc="(?:https?:)?//[^\"]*"','src=""',s,flags=re.I)
results=[]
scenarios=['exito','rechazo','timeout','incierto','sin_autorizacion_local','cancelar']
for flow in ['p3','estanque','conciliacion']:
 for scenario in (scenarios if flow!='conciliacion' else ['exito','incierto','cancelar']):
  config={'flow':flow,'scenario':scenario,'prep':prep}
  setup='''
Swal=Swal.mixin({showClass:{popup:'',backdrop:''},hideClass:{popup:'',backdrop:''}});
const CONFIG=__CONFIG__,OPERACION_PLANTA_EMPRESA_ID=2,calls=[];let completed=false;
function getCookie(){return 'csrf-sintetico'}
function escapeHtml(value){const node=document.createElement('span');node.textContent=String(value);return node.innerHTML}
window.onerror=function(message){document.getElementById('result').textContent=JSON.stringify({ok:false,error:String(message),calls:calls})};
$.ajax=function(o){
 calls.push({url:o.url,data:o.data});
 if(o.data.accion==='preparar_cierre'){setTimeout(()=>o.success(CONFIG.prep),20);return}
 const isReconcile=o.url.includes('transferencia-sap-conciliar');
 if(isReconcile!==(CONFIG.flow==='conciliacion'))throw Error('Endpoint inesperado: '+o.url);
 if(o.beforeSend)o.beforeSend();
 setTimeout(function(){
  if(CONFIG.scenario==='timeout')o.error({status:0},'timeout');
  else if(CONFIG.scenario==='rechazo')o.error({status:409,responseJSON:{success:false,failure_stage:'SAP_RECHAZO',message:'Motivo exacto de rechazo SAP simulado'}},'error');
  else if(CONFIG.scenario==='incierto')o.error({status:409,responseJSON:{success:false,pending_reconciliation:true,message:'Resultado SAP incierto simulado; no reenviar.'}},'error');
  else if(CONFIG.scenario==='sin_autorizacion_local')o.success({success:true,docentry:8103,sap_confirmado:true,salida_autorizada:false});
  else o.success(isReconcile?{success:true,docentry:8103,salida_autorizada:false,message:'Transferencia conciliada. Salida pendiente.'}:{success:true,docentry:8103,sap_confirmado:true,salida_autorizada:true,message:'SAP confirmado y autorización guardada.'});
  if(o.complete)o.complete();completed=true;
 },1200);
};
'''.replace('__CONFIG__',json.dumps(config))
  driver='''
(async function(){
 const pause=ms=>new Promise(resolve=>setTimeout(resolve,ms));
 async function until(fn){for(let i=0;i<120;i++){if(fn())return;await pause(20)}throw Error('Agotada espera de condicion')}
 try{
  const authButtons=Array.from(document.querySelectorAll('button')).filter(x=>x.textContent.trim()==='Autorizar salida');
  if(authButtons.length!==1)throw Error('Pagina completa tiene '+authButtons.length+' botones Autorizar salida');
  if(document.querySelector('.btn-preview-transferencia-sap-new-jersey-p3'))throw Error('Queda preview independiente');
  const control=CONFIG.flow==='conciliacion'?document.querySelector('.btn-conciliar-transferencia-new-jersey-p3'):authButtons[0];
  if(!control)throw Error('No existe control');
  if(CONFIG.flow!=='conciliacion'&&!control.querySelector('i.fas.fa-check-circle'))throw Error('No es el icono original');
  const box=CONFIG.flow==='estanque'?document.querySelector('.operacion-autorizar-salida-box[data-sap-estanque-sbh="true"]'):document.querySelector('.operacion-transferencia-sap-new-jersey-p3-box').closest('.operacion-autorizar-salida-box');
  $(box).find('.op-ticket-salida-validado').prop('checked',true);
  if(CONFIG.flow==='estanque'&&CONFIG.scenario==='rechazo'){box.setAttribute('data-sbh-weight-dirty','true');box.setAttribute('data-sap-recepcion-updated','false');$(box).append('<div class="operacion-sap-recepcion-update-box"></div>');}
  $(control).trigger('click');$(control).trigger('click');
  await until(()=>Swal.isVisible()&&Swal.getCancelButton());
  if(document.querySelector('.op-sap-authorization-progress'))throw Error('Indicador antes de confirmar');
  const writes=()=>calls.filter(c=>c.data.accion!=='preparar_cierre');
  if(writes().length)throw Error('Solicitud final antes de confirmar');
  if(CONFIG.scenario==='cancelar'){
   Swal.clickCancel();await pause(250);
   if(writes().length||document.querySelector('.op-sap-authorization-progress')||control.disabled)throw Error('Cancelacion envio o dejo bloqueo');
   document.getElementById('result').textContent=JSON.stringify({ok:true,flow:CONFIG.flow,scenario:CONFIG.scenario,botones_autorizar:authButtons.length,solicitudes_finales:0,indicador_antes_de_confirmar:false});return;
  }
  Swal.clickConfirm();await until(()=>document.querySelector('.op-sap-authorization-progress'));
  await until(()=>!Swal.isVisible());
  const indicator=document.querySelector('.op-sap-authorization-progress');
  indicator.scrollIntoView({block:'center'});
  const during={visible:indicator.getClientRects().length>0&&getComputedStyle(indicator).display!=='none',text:indicator.textContent.trim(),button_disabled:control.disabled,dialog_closed:!Swal.isVisible(),requests:writes().length};
  if(!during.visible||!during.button_disabled||!during.dialog_closed||during.requests!==1||!during.text.includes('Procesando en SAP. Esto puede tomar unos segundos.'))throw Error('Espera incorrecta: '+JSON.stringify(during));
  document.getElementById('loadingResult').textContent=JSON.stringify(during);
  $(control).trigger('click');if(writes().length!==1)throw Error('Doble clic duplico envio');
  await until(()=>completed);await pause(250);
  if(document.querySelector('.op-sap-authorization-progress')||control.disabled)throw Error('No se limpio indicador/boton');
  if(writes().length!==1)throw Error('Se reenviaron solicitudes automaticamente');
  const title=Swal.getTitle().textContent;
  const expected=CONFIG.scenario==='exito'?(CONFIG.flow==='conciliacion'?'Transferencia conciliada':'Salida autorizada'):CONFIG.scenario==='rechazo'?'SAP rechazó la operación':'Pendiente de conciliación';
  if(title!==expected)throw Error('Resultado falso: '+title+'; esperado: '+expected);
  if(CONFIG.scenario==='rechazo'&&!Swal.getHtmlContainer().textContent.includes('Motivo exacto de rechazo SAP simulado'))throw Error('Se perdio motivo SAP');
  document.getElementById('result').textContent=JSON.stringify({ok:true,flow:CONFIG.flow,scenario:CONFIG.scenario,botones_autorizar:authButtons.length,during:during,solicitudes_finales:writes().length,indicador_final:0,titulo:title,autorizacion_requests:calls.filter(c=>c.url.includes('autorizar-salida')&&c.data.accion!=='preparar_cierre').length});
 }catch(error){document.getElementById('result').textContent=JSON.stringify({ok:false,flow:CONFIG.flow,scenario:CONFIG.scenario,error:String(error),stack:error.stack,calls:calls})}
})();
'''
  base=(e/('p3-incierto.html' if flow=='conciliacion' else flow+'.html')).read_text(encoding='utf-8')
  page=e/(flow+'-'+scenario+'-chrome.html')
  full='<!doctype html><html><head><meta charset="utf-8"><link rel="stylesheet" href="'+local('apps/static/assets/css/style.css')+'"><link rel="stylesheet" href="'+local('apps/static/assets/sweetalert2/dist/sweetalert2.min.css')+'"></head><body>'+clean(base)+'<pre id="loadingResult"></pre><pre id="result">PENDING</pre><script src="'+local('apps/static/assets/js/vendor-all.min.js')+'"></script><script src="'+local('apps/static/assets/sweetalert2/dist/sweetalert2.all.min.js')+'"></script><script>'+setup+'</script><script>'+handlers+'</script><script>'+driver+'</script></body></html>'
  page.write_bytes(full.encode('utf-8'))
  with tempfile.TemporaryDirectory(prefix='tv-chrome-concil-',ignore_cleanup_errors=True) as profile:
   assert pathlib.Path(profile).resolve().is_relative_to(pathlib.Path(tempfile.gettempdir()).resolve())
   flags=[str(chrome),'--headless=new','--disable-gpu','--disable-background-networking','--no-first-run','--no-default-browser-check','--disable-extensions','--proxy-server=http://127.0.0.1:9','--user-data-dir='+profile,'--window-size=1500,1400','--virtual-time-budget=3500','--dump-dom',page.resolve().as_uri()]
   proc=subprocess.run(flags,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=50)
  dom=proc.stdout.decode('utf-8',errors='replace');(e/(flow+'-'+scenario+'-dom.html')).write_bytes(dom.encode('utf-8'))
  match=re.search(r'<pre id="result"[^>]*>(.*?)</pre>',dom,re.S)
  if not match:raise AssertionError(proc.stderr.decode(errors='replace')[-500:])
  data=json.loads(html.unescape(match.group(1)));results.append(data);print(json.dumps(data,ensure_ascii=True),flush=True)
  (e/'chrome-results.json').write_text(json.dumps(results,indent=2),encoding='utf-8')
  assert data.get('ok'),data
  if scenario=='exito' and flow in ('p3','estanque'):
   with tempfile.TemporaryDirectory(prefix='tv-loading-shot-',ignore_cleanup_errors=True) as profile:
    assert pathlib.Path(profile).resolve().is_relative_to(pathlib.Path(tempfile.gettempdir()).resolve())
    shot=e/(flow+'-procesando.png')
    proc=subprocess.run([str(chrome),'--headless=new','--disable-gpu','--disable-background-networking','--no-first-run','--proxy-server=http://127.0.0.1:9','--user-data-dir='+profile,'--window-size=1500,1400','--virtual-time-budget=650','--screenshot='+str(shot),'--dump-dom',page.resolve().as_uri()],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=50)
   match=re.search(r'<pre id="loadingResult"[^>]*>(.*?)</pre>',proc.stdout.decode('utf-8',errors='replace'),re.S)
   assert match and html.unescape(match.group(1)).strip(),'No se capturo el estado de espera'
   loading=json.loads(html.unescape(match.group(1)));assert loading['visible'] and loading['dialog_closed']
print('CHROME_OK '+str(len(results))+' escenarios, dialogs SweetAlert reales y paginas completas.')
