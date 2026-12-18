from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", include("apps.core.urls")),
    path("api/v1/", include("apps.accounts.urls")),
    path("api/v1/", include("apps.bookings.urls")),
    path("api/v1/", include("apps.catalog.urls")),
    path("api/v1/", include("apps.dashboard.urls")),
    path("api/v1/", include("apps.galleries.urls")),
]