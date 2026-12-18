from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.files.storage import FileSystemStorage, Storage
from django.utils.deconstruct import deconstructible


@deconstructible
class PrivateGalleryStorage(Storage):
    def __init__(self):
        if settings.GALLERY_STORAGE_BACKEND == "s3":
            if not all((settings.GALLERY_S3_BUCKET, settings.GALLERY_S3_ACCESS_KEY, settings.GALLERY_S3_SECRET_KEY)):
                raise ImproperlyConfigured("Configura bucket, access key y secret key para el almacenamiento S3 de galerías.")
            from storages.backends.s3 import S3Storage

            self.backend = S3Storage(
                bucket_name=settings.GALLERY_S3_BUCKET,
                region_name=settings.GALLERY_S3_REGION,
                endpoint_url=settings.GALLERY_S3_ENDPOINT_URL or None,
                access_key=settings.GALLERY_S3_ACCESS_KEY,
                secret_key=settings.GALLERY_S3_SECRET_KEY,
                location=settings.GALLERY_S3_PREFIX,
                default_acl=None,
                querystring_auth=True,
                file_overwrite=False,
            )
        elif settings.GALLERY_STORAGE_BACKEND == "filesystem":
            self.backend = FileSystemStorage(
                location=settings.GALLERY_LOCAL_ROOT,
                file_permissions_mode=0o600,
                directory_permissions_mode=0o700,
            )
        else:
            raise ImproperlyConfigured("GALLERY_STORAGE_BACKEND debe ser filesystem o s3.")

    def _open(self, name, mode="rb"):
        return self.backend.open(name, mode)

    def _save(self, name, content):
        return self.backend.save(name, content)

    def delete(self, name):
        return self.backend.delete(name)

    def exists(self, name):
        return self.backend.exists(name)

    def listdir(self, path):
        return self.backend.listdir(path)

    def size(self, name):
        return self.backend.size(name)

    def url(self, name):
        return self.backend.url(name)

    def path(self, name):
        return self.backend.path(name)