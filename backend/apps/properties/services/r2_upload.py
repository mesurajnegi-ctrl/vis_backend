import boto3
import uuid
import time
import logging
from io import BytesIO
from typing import Any
from django.conf import settings
from botocore.client import Config

logger = logging.getLogger(__name__)


class R2_Uploader:
    MAX_RETRIES = 3
    RETRY_DELAY = 2  # seconds, will exponentially backoff
    ROOM_IMAGE_EXTENSIONS = {
        "image/jpeg": "jpg",
        "image/png": "png",
        "image/gif": "gif",
        "image/webp": "webp",
    }
    MAX_PRESIGNED_UPLOAD_SECONDS = 900

    @staticmethod
    def room_public_url():
        public_url = str(
            getattr(settings, "CLOUDFLARE_R2_PUBLIC_URL", None)
            or getattr(settings, "CLOUDFLARE_R2_ROOM_PUBLIC_URL", None)
            or getattr(settings, "AWS_S3_CUSTOM_DOMAIN", None)
            or ""
        ).strip()
        if public_url and not public_url.startswith(("http://", "https://")):
            public_url = f"https://{public_url.lstrip('/')}"
        return public_url.rstrip("/")
    
    @classmethod
    def _validate_config(cls, purpose="room"):
        prefix = "CLOUDFLARE_R2_KYC" if purpose == "kyc" else "CLOUDFLARE_R2_ROOM"
        missing = []
        for key in [
            f"{prefix}_ENDPOINT",
            f"{prefix}_ACCESS_KEY",
            f"{prefix}_SECRET_KEY",
            f"{prefix}_BUCKET_NAME",
        ]:
            if not getattr(settings, key, None):
                missing.append(key)

        if missing:
            raise ValueError(
                "Cloudflare R2 configuration is incomplete. "
                f"Missing variables: {', '.join(missing)}"
            )

    @classmethod
    def _get_client(cls, purpose="room"):
        cls._validate_config(purpose)
        prefix = "CLOUDFLARE_R2_KYC" if purpose == "kyc" else "CLOUDFLARE_R2_ROOM"
        # Increased timeouts for slow internet connections
        return boto3.client(
            "s3",
            endpoint_url=getattr(settings, f"{prefix}_ENDPOINT"),
            aws_access_key_id=getattr(settings, f"{prefix}_ACCESS_KEY"),
            aws_secret_access_key=getattr(settings, f"{prefix}_SECRET_KEY"),
            region_name="auto",
            config=Config(
                signature_version="s3v4",
                connect_timeout=30,      # Increased from default 60s
                read_timeout=120,        # Increased from default 60s
                retries={'max_attempts': 0},  # We handle retries ourselves
            ),
        )

    @classmethod
    def get_client(cls, purpose="room") -> Any:
        return cls._get_client(purpose)

    @staticmethod
    def _get_content_type(file):
        return getattr(file, "content_type", "application/octet-stream") or "application/octet-stream"

    @classmethod
    def save(cls, key, file):
        """Save file to R2 with retry logic for slow connections"""
        # First, read content in case fallback is needed
        file_content = None
        try:
            if hasattr(file, 'read'):
                file_content = file.read()
                if hasattr(file, 'seek'):
                    file.seek(0)
        except Exception as e:
            logger.error(f"Failed to read file content: {str(e)}")
            raise

        content_type = cls._get_content_type(file)
        
        # Try uploading to R2 with retry logic
        last_error = None
        for attempt in range(1, cls.MAX_RETRIES + 1):
            try:
                logger.info(f"Uploading to R2 (attempt {attempt}/{cls.MAX_RETRIES}): {key}")
                
                client = cls._get_client("room")
                bucket = settings.CLOUDFLARE_R2_ROOM_BUCKET_NAME

                # Reset file pointer before each attempt
                if hasattr(file, 'seek'):
                    file.seek(0)

                client.upload_fileobj(
                    file,
                    bucket,
                    key,
                    ExtraArgs={"ContentType": content_type},
                )

                logger.info(f"✅ Successfully uploaded to R2: {key}")
                return key
                
            except Exception as e:
                last_error = e
                error_str = str(e).lower()
                
                # Check if this is a permission/credential error (don't retry these)
                if any(err in error_str for err in ["403", "forbidden", "accessdenied", "invalidsignature"]):
                    logger.error(f"Permission denied on R2: {str(e)[:100]}")
                    break  # Don't retry permission errors
                
                # Log retry info for network errors
                logger.warning(f"R2 upload attempt {attempt} failed: {str(e)[:100]}")
                
                if attempt < cls.MAX_RETRIES:
                    # Exponential backoff: 2s, 4s, 8s
                    wait_time = cls.RETRY_DELAY * (2 ** (attempt - 1))
                    logger.info(f"Retrying in {wait_time}s...")
                    time.sleep(wait_time)

        # If we get here, R2 upload failed (either permission error or max retries exceeded)
        logger.warning(f"R2 upload failed after {cls.MAX_RETRIES} attempts. Final error: {str(last_error)[:100]}")
        
        # Check if we should use fallback
        error_str = str(last_error).lower()
        is_permission_error = any(err in error_str for err in ["403", "forbidden", "accessdenied"])
        
        if is_permission_error:
            logger.warning("Using local storage fallback due to R2 permission error")
        elif attempt >= cls.MAX_RETRIES:
            logger.warning("Using local storage fallback after max retries exceeded")
            # For slow connections, still try to save locally as fallback
        
        # Use local storage fallback
        if file_content:
            from pathlib import Path
            local_storage_path = Path(settings.MEDIA_ROOT) / key
            local_storage_path.parent.mkdir(parents=True, exist_ok=True)
            
            try:
                with open(local_storage_path, 'wb') as f:
                    f.write(file_content if isinstance(file_content, bytes) else file_content.encode())
                logger.info(f"✅ Saved to local storage: {key}")
                return key
            except Exception as e:
                logger.error(f"Failed to save to local storage: {str(e)}")
                raise ValueError(f"Failed to save image: R2 failed and local storage failed")

    @classmethod
    def upload_room_image(cls, file_content: bytes, content_type: str):
        """Upload a room image to R2 and return its public URL; never fall back locally."""
        cls._validate_config("room")
        public_url = cls.room_public_url()
        if not public_url:
            raise ValueError("Set CLOUDFLARE_R2_ROOM_PUBLIC_URL to your public R2 bucket URL or custom domain.")

        if not file_content:
            raise ValueError("Uploaded room image is empty.")
        extensions = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}
        extension = extensions.get(content_type)
        if not extension:
            raise ValueError("Room images must be JPEG, PNG, or WebP files")

        key = f"room-images/{uuid.uuid4().hex}.{extension}"
        try:
            cls._get_client("room").upload_fileobj(
                BytesIO(file_content),
                settings.CLOUDFLARE_R2_ROOM_BUCKET_NAME,
                key,
                ExtraArgs={"ContentType": content_type},
            )
        except Exception as error:
            logger.exception("Cloudflare R2 room image upload failed")
            raise ValueError("Room image upload to Cloudflare failed. Please try again.") from error

        return f"{public_url}/{key}"

    @classmethod
    def delete_room_image(cls, public_url):
        base_url = cls.room_public_url()
        prefix = f"{base_url}/"
        if not base_url or not isinstance(public_url, str) or not public_url.startswith(prefix):
            raise ValueError("Cannot delete an image outside the configured Cloudflare R2 public URL.")
        cls._get_client("room").delete_object(
            Bucket=settings.CLOUDFLARE_R2_ROOM_BUCKET_NAME,
            Key=public_url[len(prefix):],
        )
        
    @classmethod
    def generate_presigned_url(cls, file_name, file_type, expires_in=900):
        """
        Generate a presigned URL for direct upload to R2
        Returns: (upload_url, public_url)
        """
        if file_type not in cls.ROOM_IMAGE_EXTENSIONS:
            raise ValueError("Unsupported room image content type.")
        if (
            not isinstance(file_name, str)
            or not file_name.strip()
            or len(file_name) > 255
        ):
            raise ValueError(
                "Image file name must be a non-empty string of at most 255 characters."
            )
        if (
            isinstance(expires_in, bool)
            or not isinstance(expires_in, int)
            or not 1 <= expires_in <= cls.MAX_PRESIGNED_UPLOAD_SECONDS
        ):
            raise ValueError(
                "Presigned upload expiration must be between 1 and 900 seconds."
            )

        cls._validate_config("room")

        extension = cls.ROOM_IMAGE_EXTENSIONS[file_type]
        key = f"room-images/{uuid.uuid4().hex}.{extension}"
        
        client = cls._get_client()
        bucket = settings.CLOUDFLARE_R2_ROOM_BUCKET_NAME
        
        try:
            # Generate presigned URL for PUT operation
            upload_url = client.generate_presigned_url(
                'put_object',
                Params={
                    'Bucket': bucket,
                    'Key': key,
                    'ContentType': file_type,
                },
                ExpiresIn=expires_in
            )
            
            # Generate public URL for accessing the uploaded file
            public_url = f"{cls.room_public_url()}/{key.lstrip('/')}"
            
            return upload_url, public_url
            
        except Exception as e:
            logger.error(f"Failed to generate presigned URL: {str(e)}")
            raise ValueError(f"Failed to generate upload URL: {str(e)}")

    @classmethod
    def url(cls, key):
        """Generate URL for file (R2 or local fallback)"""
        cls._validate_config("room")
        
        # Check if file exists in local fallback
        from pathlib import Path
        local_path = Path(settings.MEDIA_ROOT) / key
        if local_path.exists():
            return f"{settings.MEDIA_URL.rstrip('/')}/{key.lstrip('/')}"
        
        public_url = cls.room_public_url()
        return f"{public_url}/{key.lstrip('/')}"

    @classmethod
    def save_private(cls, key: str, file: Any) -> str:
        """Store a sensitive document in the dedicated private bucket."""
        bucket = getattr(settings, "CLOUDFLARE_R2_KYC_BUCKET_NAME", "")
        if not bucket:
            raise ValueError("CLOUDFLARE_R2_KYC_BUCKET_NAME is not configured")

        cls._validate_config("kyc")
        client = cls._get_client("kyc")
        client.upload_fileobj(
            file,
            bucket,
            key,
            ExtraArgs={"ContentType": cls._get_content_type(file)},
        )
        return key

    @classmethod
    def private_url(cls, key: str, expires_in=300) -> str:
        """Create a short-lived download URL for an admin-only document."""
        bucket = getattr(settings, "CLOUDFLARE_R2_KYC_BUCKET_NAME", "")
        if not bucket:
            raise ValueError("CLOUDFLARE_R2_KYC_BUCKET_NAME is not configured")

        cls._validate_config("kyc")
        return cls._get_client("kyc").generate_presigned_url(
            "get_object",
            Params={"Bucket": bucket, "Key": key},
            ExpiresIn=expires_in,
        )

    def __init__(self):
        self._validate_config()
        self.client = boto3.client(
            "s3",
            endpoint_url=settings.CLOUDFLARE_R2_ENDPOINT,
            aws_access_key_id=settings.CLOUDFLARE_R2_ACCESS_KEY,
            aws_secret_access_key=settings.CLOUDFLARE_R2_SECRET_KEY,
            region_name="auto",
            config=Config(signature_version="s3v4"),
        )
        self.bucket = settings.CLOUDFLARE_R2_BUCKET_NAME
        self.public_url = settings.CLOUDFLARE_R2_PUBLIC_URL

    def upload(self, file, folder):
        if not file or not getattr(file, "name", None):
            raise ValueError("Invalid file for upload")

        ext = file.name.split(".")[-1] if "." in file.name else "bin"
        key = f"{folder}/{uuid.uuid4()}.{ext}"

        try:
            self.client.upload_fileobj(
                file,
                self.bucket,
                key,
                ExtraArgs={"ContentType": self._get_content_type(file)},
            )
            return f"{self.public_url}/{key}"
        except Exception as e:
            error_str = str(e)
            if "403" in error_str or "Forbidden" in error_str or "SignatureDoesNotMatch" in error_str:
                result_key = self._save_local(key, file)
                return f"{settings.MEDIA_URL}{result_key}"
            raise