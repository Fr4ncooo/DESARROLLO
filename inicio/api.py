"""Servicio web REST (v1) del módulo de Recursos Humanos.

Controles aplicados (OWASP API Security Top 10):
- API1/API5 autorización por objeto y por rol: solo el rol administrador ve el RUT completo.
- API2 autenticación: token Bearer de corta duración (30 min), guardado como huella SHA-256,
  revocable, con bloqueo temporal ante intentos fallidos de inicio de sesión.
- API3 exposición excesiva de datos: lista blanca de campos; nunca se entregan sueldos ni
  diagnósticos; RUT enmascarado para quien no es administrador.
- API4 consumo de recursos: límite de 60 peticiones por minuto por token, paginación máxima de 50
  y cuerpo de petición de hasta 4 KB.
- API8 configuración: solo HTTPS en producción, sin CORS abierto, cabeceras de seguridad y errores
  genéricos en JSON.
- API9 inventario: versión en la ruta (/api/v1/) y descripción de endpoints en la raíz.
"""
import hashlib
import json
import re
import secrets
from datetime import timedelta
from functools import wraps

from django.contrib.auth import authenticate
from django.core.cache import cache
from django.http import HttpResponse, JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from .models import Empleado, Licencia, TokenAPI, Vacacion
from .utilidades import enmascarar_rut

TOKEN_MINUTOS = 30
LIMITE_PETICIONES_MINUTO = 60
MAX_POR_PAGINA = 50
MAX_CUERPO_BYTES = 4096
MAX_INTENTOS_LOGIN = 5
BLOQUEO_SEGUNDOS = 15 * 60
FOLIO_RE = re.compile(r'[A-Z]{2}-[0-9]{3,8}')


def _json(datos, status=200):
    return JsonResponse(datos, status=status, json_dumps_params={'ensure_ascii': False})


def _error(status, mensaje, **cabeceras):
    respuesta = _json({'error': mensaje}, status)
    for nombre, valor in cabeceras.items():
        respuesta[nombre.replace('_', '-')] = valor
    return respuesta


def _contar(clave, expira_segundos):
    """Incrementa un contador en la caché y devuelve su valor."""
    cache.add(clave, 0, expira_segundos)
    try:
        return cache.incr(clave)
    except ValueError:
        cache.set(clave, 1, expira_segundos)
        return 1


def requiere_token(vista):
    @wraps(vista)
    def envoltura(request, *args, **kwargs):
        partes = request.headers.get('Authorization', '').split(' ')
        if len(partes) != 2 or partes[0].lower() != 'bearer' or not partes[1]:
            return _error(401, 'Token requerido', WWW_Authenticate='Bearer')
        huella = hashlib.sha256(partes[1].encode()).hexdigest()
        token = (TokenAPI.objects.select_related('usuario')
                 .filter(huella=huella, revocado=False, expira__gt=timezone.now(),
                         usuario__is_active=True).first())
        if token is None:
            return _error(401, 'Token inválido o vencido', WWW_Authenticate='Bearer')
        ventana = int(timezone.now().timestamp() // 60)
        if _contar(f'api_rate:{token.pk}:{ventana}', 90) > LIMITE_PETICIONES_MINUTO:
            return _error(429, 'Demasiadas peticiones', Retry_After='60')
        request.token_api = token
        request.user = token.usuario
        return vista(request, *args, **kwargs)
    return envoltura


# Las vistas de solo lectura se eximen del CSRF de Django: la API se autentica con el token de la
# cabecera Authorization (nunca con cookies), así que no existe riesgo de CSRF. Con esto un método
# no permitido responde 405 en vez del rechazo CSRF (403) en HTML.

# ---- Raíz e inventario ----
@csrf_exempt
@require_http_methods(['GET'])
def raiz(request):
    return _json({
        'servicio': 'ERP Seguridad LTDA - Recursos Humanos',
        'version': 'v1',
        'endpoints': [
            'POST /api/v1/auth/token/',
            'POST /api/v1/auth/revocar/',
            'GET /api/v1/empleados/',
            'GET /api/v1/empleados/{id}/',
            'GET /api/v1/licencias/?folio=LM-12345',
            'GET /api/v1/vacaciones/?empleado={id}&estado=Pendiente|Aprobada|Rechazada',
        ],
    })


# ---- Autenticación ----
@csrf_exempt
@require_http_methods(['POST'])
def token_crear(request):
    if request.content_type != 'application/json':
        return _error(415, 'El contenido debe ser application/json')
    if len(request.body) > MAX_CUERPO_BYTES:
        return _error(413, 'Petición demasiado grande')
    try:
        datos = json.loads(request.body)
    except (ValueError, UnicodeDecodeError):
        return _error(400, 'JSON inválido')
    usuario = datos.get('username') if isinstance(datos, dict) else None
    clave = datos.get('password') if isinstance(datos, dict) else None
    if not (isinstance(usuario, str) and isinstance(clave, str)
            and 0 < len(usuario) <= 150 and 0 < len(clave) <= 128):
        return _error(400, 'Se requieren username y password')

    contador = f'api_login:{usuario.strip().lower()}'
    if cache.get(contador, 0) >= MAX_INTENTOS_LOGIN:
        return _error(429, 'Demasiados intentos fallidos. Intente más tarde.', Retry_After=str(BLOQUEO_SEGUNDOS))
    persona = authenticate(request, username=usuario, password=clave)
    if persona is None:
        _contar(contador, BLOQUEO_SEGUNDOS)
        return _error(401, 'Credenciales inválidas')
    cache.delete(contador)

    valor = secrets.token_urlsafe(32)
    TokenAPI.objects.create(
        usuario=persona,
        huella=hashlib.sha256(valor.encode()).hexdigest(),
        expira=timezone.now() + timedelta(minutes=TOKEN_MINUTOS))
    return _json({'access_token': valor, 'token_type': 'Bearer', 'expires_in': TOKEN_MINUTOS * 60})


@csrf_exempt
@require_http_methods(['POST'])
@requiere_token
def token_revocar(request):
    request.token_api.revocado = True
    request.token_api.save(update_fields=['revocado'])
    return HttpResponse(status=204)


# ---- Recursos ----
def _empleado_publico(empleado, es_admin):
    """Lista blanca de campos: nunca se incluyen sueldo, AFP ni salud."""
    return {
        'id': empleado.pk,
        'rut': empleado.rut if es_admin else enmascarar_rut(empleado.rut),
        'nombre': empleado.nombre,
        'cargo': empleado.cargo,
        'centro_costo': empleado.centro_costo,
    }


@csrf_exempt
@require_http_methods(['GET'])
@requiere_token
def empleados(request):
    try:
        limite = int(request.GET.get('limite', 20))
        pagina = int(request.GET.get('pagina', 1))
    except ValueError:
        return _error(400, 'Parámetros limite y pagina deben ser números')
    if not (1 <= limite <= MAX_POR_PAGINA) or pagina < 1:
        return _error(400, f'limite debe estar entre 1 y {MAX_POR_PAGINA} y pagina debe ser 1 o mayor')
    consulta = Empleado.objects.all()
    q = request.GET.get('q', '')[:100]
    if q:
        consulta = consulta.filter(nombre__icontains=q)
    total = consulta.count()
    desde = (pagina - 1) * limite
    es_admin = request.user.is_staff
    return _json({
        'total': total, 'pagina': pagina, 'limite': limite,
        'resultados': [_empleado_publico(e, es_admin) for e in consulta[desde:desde + limite]],
    })


@csrf_exempt
@require_http_methods(['GET'])
@requiere_token
def empleado_detalle(request, pk):
    empleado = Empleado.objects.filter(pk=pk).first()
    if empleado is None:
        return _error(404, 'No encontrado')
    return _json(_empleado_publico(empleado, request.user.is_staff))


@csrf_exempt
@require_http_methods(['GET'])
@requiere_token
def licencia_estado(request):
    folio = request.GET.get('folio', '').strip().upper()
    if not FOLIO_RE.fullmatch(folio):
        return _error(400, 'Folio inválido. Ejemplo: LM-12345')
    licencia = Licencia.objects.filter(folio=folio).first()
    if licencia is None:
        return _error(404, 'No encontrado')
    # No se entrega la observación (diagnóstico) ni el nombre del trabajador
    return _json({
        'folio': licencia.folio, 'tipo': licencia.tipo, 'empleado_id': licencia.empleado_id,
        'desde': licencia.desde.isoformat(), 'hasta': licencia.hasta.isoformat(),
        'dias_habiles': licencia.dias_habiles,
    })


ESTADOS_VACACION = {codigo for codigo, _ in Vacacion.ESTADOS}


@csrf_exempt
@require_http_methods(['GET'])
@requiere_token
def vacaciones(request):
    """Estado de las solicitudes de vacaciones (Sprint 3).

    Filtros opcionales: empleado (id numérico) y estado. Paginado como /empleados/.
    No entrega el motivo (texto libre que puede contener datos personales) ni quién la registró.
    """
    try:
        limite = int(request.GET.get('limite', 20))
        pagina = int(request.GET.get('pagina', 1))
        empleado = request.GET.get('empleado')
        empleado = int(empleado) if empleado is not None else None
    except ValueError:
        return _error(400, 'Los parámetros empleado, limite y pagina deben ser números')
    if not (1 <= limite <= MAX_POR_PAGINA) or pagina < 1 or (empleado is not None and empleado < 1):
        return _error(400, f'limite debe estar entre 1 y {MAX_POR_PAGINA}; pagina y empleado deben ser 1 o mayor')
    estado = request.GET.get('estado')
    if estado is not None and estado not in ESTADOS_VACACION:
        return _error(400, 'estado debe ser Pendiente, Aprobada o Rechazada')

    consulta = Vacacion.objects.all()
    if empleado is not None:
        consulta = consulta.filter(empleado_id=empleado)
    if estado is not None:
        consulta = consulta.filter(estado=estado)
    total = consulta.count()
    desde = (pagina - 1) * limite
    return _json({
        'total': total, 'pagina': pagina, 'limite': limite,
        'resultados': [{
            'id': v.pk, 'empleado_id': v.empleado_id, 'desde': v.desde.isoformat(),
            'hasta': v.hasta.isoformat(), 'dias_habiles': v.dias_habiles, 'estado': v.estado,
        } for v in consulta[desde:desde + limite]],
    })


@csrf_exempt
def no_encontrado(request, *args, **kwargs):
    return _error(404, 'No encontrado')
