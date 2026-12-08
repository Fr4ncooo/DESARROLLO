"""
URL configuration for DESARROLLO project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.1/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.http import JsonResponse
from django.urls import include, path

from inicio.autenticacion import LoginSeguroView


def health(request):
    """Chequeo de salud para la nube; no revela información interna."""
    return JsonResponse({'status': 'ok'})

urlpatterns = [
    path('health/', health),
    path('api/v1/', include('inicio.api_urls')),
    path('admin/', admin.site.urls),
    path('accounts/login/', LoginSeguroView.as_view(), name='login'),
    path('accounts/', include('django.contrib.auth.urls')),
    path('', include('inicio.urls')),
]

