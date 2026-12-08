import json
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import RequestFactory, SimpleTestCase

from apps.home import general_postgres, views


class NotificacionesActualizacionTests(SimpleTestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.autorizado = MagicMock()
        self.autorizado.exists.return_value = True
        self.empresas = self.stack.enter_context(patch.object(views.USERS_EMPRESA.objects, 'filter', return_value=self.autorizado))
        self.stack.enter_context(patch.object(views, 'Verificar_empresa', side_effect=AssertionError('No se debe seleccionar empresa al consultar')))
        for nombre in ('cerrar_notificaciones_guardia_porteria_incorrectas',
                       'asegurar_notificaciones_asistente_recepcion_pendientes',
                       'asegurar_notificaciones_guardia_porteria_pendientes',
                       'resolver_notificaciones_operacionales_obsoletas'):
            self.stack.enter_context(patch.object(views, nombre))
        self.stack.enter_context(patch.object(views, 'usuario_es_asistente_cd', return_value=False))
        self.filas = [[1, 'Aviso', '/aviso', 'Emisor', '2026-12-07 15:00']]
        self.consulta = self.stack.enter_context(patch.object(views, 'get_notificaciones', return_value=self.filas))

    def request(self, empresa='1', method='get'):
        datos = {} if empresa is None else {'_empresa_id': empresa}
        request = getattr(RequestFactory(), method)('/check_notifications/', datos)
        request.user = SimpleNamespace(id=7)
        request.session = {'empresa_id': 2, 'otro_contexto': 'conservar'}
        return request

    def test_empresa_explicita_sin_alterar_sesion_en_ambas_empresas(self):
        for empresa in (1, 2):
            with self.subTest(empresa=empresa):
                request = self.request(str(empresa))
                original = dict(request.session)
                response = views.CHECK_NOTIFICATIONS(request)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(request.session, original)
                self.assertEqual(json.loads(response.content), {'notificaciones': self.filas, 'user_id': 7, 'empresa_id': empresa})
                self.consulta.assert_called_with(7, empresa)
                self.empresas.assert_called_with(US_NID_id=7, EP_NID_id=empresa)
                self.assertEqual(response['Cache-Control'], 'no-store')

    def test_empresa_no_autorizada_responde_403_sin_reparar_sesion(self):
        self.autorizado.exists.return_value = False
        request = self.request()
        response = views.CHECK_NOTIFICATIONS(request)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(request.session['empresa_id'], 2)
        self.assertEqual(json.loads(response.content)['user_id'], 7)
        self.assertEqual(json.loads(response.content)['empresa_id'], 1)
        self.consulta.assert_not_called()

    def test_empresa_omitida_o_invalida_no_usa_la_sesion(self):
        for empresa in (None, '', 'abc', '0', '-1', '1.5'):
            with self.subTest(empresa=empresa):
                request = self.request(empresa)
                response = views.CHECK_NOTIFICATIONS(request)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(request.session['empresa_id'], 2)
        self.consulta.assert_not_called()
        self.empresas.assert_not_called()

    def test_metodo_post_es_405(self):
        response = views.CHECK_NOTIFICATIONS(self.request(method='post'))
        self.assertEqual(response.status_code, 405)
        self.assertEqual(response['Allow'], 'GET')
        self.consulta.assert_not_called()

    def test_error_se_registra_y_devuelve_json_500_con_contexto(self):
        self.consulta.side_effect = RuntimeError('detalle interno que no debe exponerse')
        request = self.request()
        with self.assertLogs('apps.home.views', level='ERROR') as logs:
            response = views.CHECK_NOTIFICATIONS(request)
        self.assertEqual(response.status_code, 500)
        datos = json.loads(response.content)
        self.assertEqual(datos['notificaciones'], [])
        self.assertEqual((datos['user_id'], datos['empresa_id']), (7, 1))
        self.assertNotIn('detalle interno', datos['message'])
        self.assertEqual(request.session['empresa_id'], 2)
        self.assertIn('usuario 7 empresa 1', logs.output[0])

    def test_error_sql_no_se_oculta_como_lista_vacia(self):
        with patch.object(general_postgres, 'connection') as conexion:
            conexion.cursor.side_effect = RuntimeError('SQL fallo')
            with self.assertRaisesRegex(RuntimeError, 'SQL fallo'):
                general_postgres.get_notificaciones(7, 1)


class NotificacionesCicloNavegadorTests(SimpleTestCase):
    def test_ciclo_serial_recupera_errores_y_aisla_contexto_y_avisos(self):
        import os
        import re
        import subprocess
        import tempfile
        from pathlib import Path
        root=Path(__file__).resolve().parents[3]
        template=Path(os.environ.get('NOTIFICACIONES_BASE',root/'apps/templates/layouts/base.html')).read_text(encoding='utf-8')
        source='        const notificationUserId'+template.split('        const notificationUserId',1)[1].split('</script>',1)[0]
        source=re.sub(r'{{ request.user.id[^}]*}}','7',source)
        source=re.sub(r'{{ empresa_activa.id[^}]*}}','1',source)
        source=source.replace("{% url 'check_notifications' %}",'/check_notifications/')
        source=re.sub(r'{% if request.user\|es_guardia(?:_porteria)? %}true{% else %}false{% endif %}','false',source)
        setup=r"""
const realTimeout=window.setTimeout.bind(window);
let timers=new Map(), timerId=0, calls=[], passed=[];
window.setTimeout=(fn,delay)=>{const id=++timerId;timers.set(id,{fn,delay});return id;};
window.clearTimeout=id=>timers.delete(id);
localStorage.setItem('previousNotifications:7:1','JSON roto');
localStorage.setItem('previousNotifications:7:2','conservar');
$.ajax=options=>{calls.push(options);return {};};
$.notify=()=>{throw Error('Aviso emergente roto');};
"""
        checks=r"""
function check(v,label){if(!v)throw Error(label);passed.push(label);}
const flush=()=>new Promise(resolve=>realTimeout(resolve,0));
const row=id=>[id,'Aviso '+id,'/aviso/'+id,'Emisor','2026-12-07 15:00'];
const data=ids=>({user_id:7,empresa_id:1,notificaciones:ids.map(row)});
function next(){check(timers.size===1,'Un solo temporizador');const [id,t]=timers.entries().next().value;check(t.delay===10000,'Intervalo 10 s');timers.delete(id);t.fn();return calls[calls.length-1];}
check(calls.length===1,'Consulta inicial');
checkNotifications();checkNotifications();
check(calls.length===1,'No se solapan llamadas concurrentes');
check(calls[0].timeout===8000 && calls[0].data._empresa_id===1 && calls[0].dataType==='json','Timeout y empresa explicita');
calls[0].success(data([1]));await flush();
check(document.getElementById('notification-badge').textContent==='1' && document.getElementById('noti-body').textContent.includes('Aviso 1'),'Emergente roto no bloquea contador ni lista');
let req=next();req.error({status:503},'error');await flush();
req=next();checkNotifications();checkNotifications();check(calls[calls.length-1]===req,'Serial durante espera');req.error({status:0},'timeout');await flush();
req=next();req.error({status:200},'parsererror');await flush();
req=next();req.success({...data([2]),empresa_id:2});await flush();
check(!document.getElementById('noti-body').textContent.includes('Aviso 2'),'Descarta respuesta de otra empresa');
req=next();req.success({...data([2]),user_id:8});await flush();
check(!document.getElementById('noti-body').textContent.includes('Aviso 2'),'Descarta respuesta de otro usuario');
req=next();req.success({...data([2]),notificaciones:'invalido'});await flush();
req=next();const body=document.getElementById('noti-body');body.id='noti-body-ausente';req.success(data([1,2]));await flush();body.id='noti-body';
req=next();req.success(data([1,2]));await flush();
check(document.getElementById('notification-badge').textContent==='2' && body.textContent.includes('Aviso 2'),'Recupera HTTP, timeout, JSON y excepcion de procesamiento');
check(localStorage.getItem('previousNotifications:7:2')==='conservar' && JSON.parse(localStorage.getItem('previousNotifications:7:1')).length===2,'Storage separado por usuario y empresa');
req=next();req.success(data([]));await flush();
check(!document.getElementById('notification-badge') && body.textContent==='','Respuesta vacia actualiza contador y lista');
check(timers.size===1,'El ciclo sigue activo una sola vez');
document.getElementById('result').textContent=JSON.stringify(passed);
"""
        with tempfile.TemporaryDirectory(prefix='notificaciones_ciclo_') as directory:
            page=Path(directory)/'test.html'
            vendor=(root/'apps/static/assets/js/vendor-all.min.js').as_uri()
            page.write_text('<meta charset="utf-8"><div id="notification-dropdown"><i class="notification-icon"></i></div><div id="noti-body"></div><div id="noti-empty"></div><pre id="result">PENDING</pre>'
                +'<script src="'+vendor+'"></script><script>'+setup+source+'\n(async()=>{try{'+checks+'}catch(e){document.getElementById("result").textContent="FAIL "+e.stack;}})();</script>',encoding='utf-8')
            chrome=Path(os.environ.get('PROGRAMFILES','C:/Program Files'))/'Google/Chrome/Application/chrome.exe'
            result=subprocess.run([str(chrome),'--headless=new','--disable-gpu','--no-sandbox','--disable-background-networking','--no-first-run','--no-default-browser-check',
                '--allow-file-access-from-files','--virtual-time-budget=2000','--user-data-dir='+str(Path(directory)/'profile'),'--dump-dom',page.as_uri()],capture_output=True,text=True,encoding='utf-8',timeout=45)
            match=re.search(r'<pre id="result">(.*?)</pre>',result.stdout,re.S)
            self.assertIsNotNone(match,result.stderr)
            self.assertTrue(match.group(1).startswith('['),match.group(1))
            self.assertGreaterEqual(len(json.loads(match.group(1))),12)
