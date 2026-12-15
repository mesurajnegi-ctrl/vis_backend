from storages.backends.s3boto3 import S3Boto3Storage
from django.conf import settings


class R2Storage(S3Boto3Storage):
    """
    Custom storage backend for Cloudflare R2
    """
    bucket_name = settings.AWS_STORAGE_BUCKET_NAME
    region_name = 'auto'
    endpoint_url = settings.AWS_S3_ENDPOINT_URL
    custom_domain = getattr(settings, 'AWS_S3_CUSTOM_DOMAIN', None)
    file_overwrite = getattr(settings, 'AWS_S3_FILE_OVERWRITE', False)
    default_acl = getattr(settings, 'AWS_DEFAULT_ACL', 'public-read')
    querystring_auth = getattr(settings, 'AWS_QUERYSTRING_AUTH', False)

    def url(self, name, parameters=None, expire=None, http_method=None):
        """
        Generate URL for the file. Use custom domain if available.
        """
        url = super().url(name, parameters, expire, http_method)

        # Replace the endpoint URL with custom domain if configured
        if self.custom_domain:
            url = url.replace(
                f"https://{self.bucket_name}.{self.endpoint_url.replace('https://', '')}",
                f"https://{self.custom_domain}"
            )

        return url