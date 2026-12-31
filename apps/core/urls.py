from django.urls import path

from . import views

urlpatterns = [
    path("", views.index, name="home"),
    path("portafolio/", views.portfolio, name="portfolio"),
    path("experiencia/", views.experience, name="experience"),
    path("reservar/", views.booking, name="booking"),
    path("gestion/", views.admin_dashboard, name="admin_dashboard"),
    path("gestion/resumen/", views.admin_summary, name="admin-summary"),
    path("gestion/pagos/", views.admin_payments, name="admin-payments"),
    path("gestion/agenda/", views.admin_agenda, name="admin-agenda"),
    path("gestion/albumes/", views.admin_albums, name="admin-albums"),
    path("gestion/notificaciones/", views.admin_notifications_page, name="admin-notifications"),
    path("gestion/experiencia/", views.admin_experience, name="admin-experience"),
    path("gestion/ajustes/", views.admin_settings, name="admin-settings"),
    path("gestion/portafolio/", views.admin_portfolio, name="admin-portfolio"),
    path("gestion/presupuesto/", views.admin_pricing, name="admin-pricing"),
    path("mi-cuenta/perfil/", views.client_profile, name="client-profile"),
    path("mi-cuenta/", views.client_account, name="client_account"),
    path("instagram/connect/", views.instagram_connect, name="instagram-connect"),
    path("instagram/callback/", views.instagram_oauth_callback, name="instagram-oauth-callback"),
    path("instagram/media/<int:media_id>/<int:item_index>/", views.instagram_media_proxy, name="instagram-media-proxy"),
    path("api/v1/health", views.health, name="health"),
    path("api/v1/readiness", views.readiness, name="readiness"),
    path("api/tasks/sync-instagram/", views.sync_instagram_task, name="sync-instagram-task"),
    path("api/tasks/notifications/", views.dispatch_notifications_task, name="dispatch-notifications-task"),
    path("api/tasks/sync-bcv/", views.sync_bcv_task, name="sync-bcv-task"),
    path("api/admin/bcv-status", views.bcv_status, name="bcv-status"),
    path("api/v1/site-season", views.public_season, name="public-season"),
    path("api/v1/notifications/whatsapp", views.whatsapp_link, name="whatsapp-link"),
]