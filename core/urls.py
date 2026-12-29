from django.urls import path

from . import public_views


urlpatterns = [
    path("", public_views.home, name="home"),
    path("services/", public_views.services, name="services"),
]
