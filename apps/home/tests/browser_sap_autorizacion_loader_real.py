import os
"""Chrome aislado por CDP local, con reloj real y dialogos/animaciones reales."""
import pathlib,subprocess,tempfile,time,json,urllib.request,socket,base64,os,struct,html,re,sys
b=pathlib.Path.cwd();e=pathlib.Path(os.environ['TV_P3_BROWSER_DIR']);chrome=r'C:\Program Files\Google\Chrome\Application\chrome.exe'
class CDP:
 def __init__(self,url):
  from urllib.parse import urlsplit
  p=urlsplit(url);self.sock=socket.create_connection((p.hostname,p.port),timeout=12);self.n=0
  key=base64.b64encode(os.urandom(16)).decode();req=f'GET {p.path} HTTP/1.1\r\nHost: {p.hostname}:{p.port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n'
  self.sock.sendall(req.encode());header=b''
  while not header.endswith(b'\r\n\r\n'):header+=self.sock.recv(1)
  assert b' 101 ' in header,header
 def read(self,n):
  data=b''
  while len(data)<n:
   piece=self.sock.recv(n-len(data))
   if not piece:raise EOFError('CDP cerrado')
   data+=piece
  return data
 def send(self,data,opcode=1):
  raw=data.encode() if isinstance(data,str) else data;mask=os.urandom(4);length=len(raw)
  header=bytes([0x80|opcode,0x80|length]) if length<126 else bytes([0x80|opcode,0xfe])+struct.pack('!H',length) if length<65536 else bytes([0x80|opcode,0xff])+struct.pack('!Q',length)
  self.sock.sendall(header+mask+bytes(v^mask[i%4] for i,v in enumerate(raw)))
 def receive(self):
  raw=b''
  while True:
   a,c=self.read(2);size=c&127
   if size==126:size=struct.unpack('!H',self.read(2))[0]
   elif size==127:size=struct.unpack('!Q',self.read(8))[0]
   mask=self.read(4) if c&128 else None;data=self.read(size)
   if mask:data=bytes(v^mask[i%4] for i,v in enumerate(data))
   if a&15==8:raise EOFError('CDP cerrado')
   if a&15==9:self.send(data,10);continue
   raw+=data
   if a&128:return json.loads(raw)
 def call(self,method,params=None):
  self.n+=1;n=self.n;self.send(json.dumps({'id':n,'method':method,'params':params or {}}))
  while True:
   value=self.receive()
   if value.get('id')==n:
    if 'error' in value:raise RuntimeError(value['error'])
    return value.get('result',{})
 def evaluate(self,expression):
  r=self.call('Runtime.evaluate',{'expression':expression,'returnByValue':True})
  if r.get('exceptionDetails'):raise RuntimeError(str(r['exceptionDetails']))
  return r.get('result',{}).get('value')
results=[]
with tempfile.TemporaryDirectory(prefix='tv-chrome-real-',ignore_cleanup_errors=True) as profile:
 assert pathlib.Path(profile).resolve().is_relative_to(pathlib.Path(tempfile.gettempdir()).resolve())
 log=(e/'chrome-real-stderr.log').open('wb')
 proc=subprocess.Popen([chrome,'--headless=new','--disable-gpu','--disable-background-networking','--no-first-run','--no-default-browser-check','--disable-extensions','--proxy-server=http://127.0.0.1:9','--remote-debugging-address=127.0.0.1','--remote-debugging-port=0','--user-data-dir='+profile,'--window-size=1500,1400','about:blank'],stdout=subprocess.DEVNULL,stderr=log,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
 cdp=None
 try:
  portfile=pathlib.Path(profile)/'DevToolsActivePort'
  for _ in range(100):
   if portfile.exists():break
   time.sleep(.05)
  port=int(portfile.read_text().splitlines()[0]);targets=json.load(urllib.request.urlopen(f'http://127.0.0.1:{port}/json/list'))
  cdp=CDP(next(x['webSocketDebuggerUrl'] for x in targets if x['type']=='page'));cdp.call('Page.enable')
  for flow in (['p3','estanque'] if '--solo-capturas' in sys.argv else ['p3','estanque','conciliacion']):
   scenarios=['exito','rechazo','timeout','incierto','sin_autorizacion_local','cancelar'] if flow!='conciliacion' else ['exito','incierto','cancelar']
   if '--solo-capturas' in sys.argv:scenarios=['exito']
   for scenario in scenarios:
    original=e/(flow+'-'+scenario+'-chrome.html');page=e/(flow+'-'+scenario+'-chrome-real.html');source=original.read_text(encoding='utf-8')
    source=source.replace("Swal=Swal.mixin({showClass:{popup:'',backdrop:''},hideClass:{popup:'',backdrop:''}});",'')
    source=source.replace('},1200);','},2000);').replace('i<120;i++','i<350;i++')
    page.write_bytes(source.encode('utf-8'));url=page.resolve().as_uri();cdp.call('Page.navigate',{'url':url});shot=False;deadline=time.monotonic()+15
    while time.monotonic()<deadline:
     try:
      state=cdp.evaluate("JSON.stringify({url:location.href,result:document.getElementById('result')?.textContent,loading:document.getElementById('loadingResult')?.textContent})")
      state=json.loads(state) if state else {}
      if state.get('url')!=url:time.sleep(.05);continue
      if state.get('loading') and not shot and scenario=='exito' and flow in ('p3','estanque'):
       time.sleep(.35)
       geometry=cdp.evaluate("(()=>{const i=document.querySelector('.op-sap-authorization-progress'); if(!i)return null; i.scrollIntoView({block:'center'});const r=i.getBoundingClientRect();let opacity=1;for(let p=i;p;p=p.parentElement)opacity*=Number(getComputedStyle(p).opacity);return {x:r.x,y:r.y,width:r.width,height:r.height,opacity:opacity,viewport:innerHeight,dialogVisible:Swal.isVisible()}})()")
       assert geometry and geometry['opacity']>.9 and geometry['height']>10 and geometry['y']>=0 and geometry['y']<geometry['viewport'] and not geometry['dialogVisible'],geometry
       time.sleep(.1);png=cdp.call('Page.captureScreenshot',{'format':'png','captureBeyondViewport':False})['data'];(e/(flow+'-procesando.png')).write_bytes(base64.b64decode(png));(e/(flow+'-geometria.json')).write_text(json.dumps(geometry,indent=2),encoding='utf-8');shot=True
      if state.get('result') and state['result']!='PENDING':
       data=json.loads(state['result']);assert data.get('ok'),data
       data['real_clock']=True;data['real_sweetalert_animations']=True;results.append(data);print(json.dumps(data,ensure_ascii=True),flush=True)
       (e/(flow+'-'+scenario+'-real-dom.html')).write_bytes(cdp.evaluate('document.documentElement.outerHTML').encode('utf-8'));break
     except RuntimeError as exc:
      if 'context' not in str(exc).lower():raise
     time.sleep(.05)
    else:raise AssertionError('Chrome real no termino '+flow+'/'+scenario)
    if scenario=='exito' and flow in ('p3','estanque'):assert shot,'Falta captura visible'
    (e/('chrome-real-capturas.json' if '--solo-capturas' in sys.argv else 'chrome-real-results.json')).write_text(json.dumps(results,indent=2),encoding='utf-8')
 finally:
  if cdp:
   try:cdp.call('Browser.close')
   except Exception:pass
   cdp.sock.close()
  try:proc.wait(timeout=8)
  except subprocess.TimeoutExpired:proc.terminate();proc.wait(timeout=8)
  log.close()
print('CHROME_REAL_OK '+str(len(results))+' escenarios, reloj real, dialogos reales y capturas de espera visibles.')
