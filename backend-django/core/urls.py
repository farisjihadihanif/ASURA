"""
URL configuration for core project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.0/topics/http/urls/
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
from django.urls import path, include
from django.http import JsonResponse
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView, SpectacularRedocView

def health(request):
    return JsonResponse({'name': 'ASURA AutoSurat API', 'status': 'ok', 'api': '/api/'})


urlpatterns = [
    path('', health, name='health'),
    path('admin/', admin.site.urls),
    path('surat/', include('surat.urls')),
    path('accounts/', include('accounts.urls')),  
    path('api/surat/', include('surat.urls')),
    path('api/accounts/', include('accounts.urls')),

]

# Dokumentasi API hanya aktif bila ENABLE_API_DOCS=true (default: hanya saat DEBUG).
from django.conf import settings as _settings
if getattr(_settings, 'ENABLE_API_DOCS', False):
    urlpatterns += [
        path('api/schema/', SpectacularAPIView.as_view(), name='schema'),
        path('api/docs/', SpectacularSwaggerView.as_view(url_name='schema'), name='swagger-ui'),
        path('api/redoc/', SpectacularRedocView.as_view(url_name='schema'), name='redoc'),
    ]
