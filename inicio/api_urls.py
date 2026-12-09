from django.urls import path, re_path

from . import api

urlpatterns = [
    path('', api.raiz),
    path('auth/token/', api.token_crear),
    path('auth/revocar/', api.token_revocar),
    path('empleados/', api.empleados),
    path('empleados/<int:pk>/', api.empleado_detalle),
    path('licencias/', api.licencia_estado),
    path('vacaciones/', api.vacaciones),
    re_path(r'^.*$', api.no_encontrado),
]
