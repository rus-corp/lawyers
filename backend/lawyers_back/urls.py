"""
URL configuration for lawyers_back project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.2/topics/http/urls/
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
from django.conf import settings
from django.conf.urls.static import static
from rest_framework.routers import DefaultRouter
from apps.meta.views import MeatTagsView, RedirectsView, SiteSettingsView

from django.conf.urls import handler404
from django.shortcuts import render




router = DefaultRouter()

router.register('meta', MeatTagsView)


urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/categories/', include('apps.categories.urls', namespace='categories')),
    path('api/static-components/', include('apps.static_components.urls', namespace='static_components')),
    path('api/backup/', include('apps.backup.urls', namespace='backup')),
    path('api/news/', include('apps.news.urls', namespace='news')),
    path('api/orders/', include('apps.orders.urls', namespace='orders')),
    path('api/settings/', SiteSettingsView.as_view(), name='site_settings'),
    path('api/redirects/', RedirectsView.as_view(), name='redirects'),
    path('api/', include(router.urls)),
]


if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)




def custom_page_not_found(request, exception):
    return render(request, "404.html", status=404)

handler404 = custom_page_not_found
