from django.urls import path

from . import views

urlpatterns = [
    path("catalog", views.catalog, name="catalog"),
    path("quote", views.quote, name="quote"),
]