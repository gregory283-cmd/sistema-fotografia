from django.urls import path

from . import views

urlpatterns = [
    path("admin/galleries/create", views.create_gallery, name="create-gallery"),
    path("admin/galleries/manual", views.create_manual_gallery, name="create-manual-gallery"),
    path("admin/galleries", views.admin_galleries, name="admin-galleries"),
    path("admin/galleries/<uuid:gallery_id>", views.delete_gallery, name="admin-gallery-delete"),
    path("admin/galleries/<uuid:gallery_id>/images", views.add_gallery_images, name="admin-gallery-add-images"),
    path("admin/galleries/<uuid:gallery_id>/images/<uuid:image_id>/replace", views.replace_gallery_image, name="admin-gallery-replace-image"),
    path("admin/galleries/<uuid:gallery_id>/images/<uuid:image_id>", views.delete_gallery_image, name="admin-gallery-delete-image"),
    path("admin/appointments/<uuid:appointment_id>/gallery", views.create_gallery_with_uploads, name="create-gallery-with-uploads"),
    path("gallery/access", views.gallery_access, name="gallery-access"),
    path("gallery/photo/<uuid:gallery_id>/<uuid:image_id>", views.gallery_photo, name="gallery-photo"),
]