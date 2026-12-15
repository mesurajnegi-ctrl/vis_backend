from typing import Any

from django.conf import settings
from apps.properties.services.r2_upload import R2_Uploader

MAX_KYC_FILE_SIZE = 50 * 1024


def normalize_kyc_key(key: str) -> str:
    """Keep bucket name out of object keys; the bucket is already kyc-private."""
    normalized = str(key or "").lstrip("/")
    while normalized.startswith("kyc-private/"):
        normalized = normalized[len("kyc-private/"):]
    return normalized


def _kyc_client() -> Any:
    return R2_Uploader.get_client("kyc")


def generate_kyc_upload(
    file_name: str,
    content_type: str,
    user_id: int,
    kyc_type: str,
    field_name: str,
) -> tuple[str, dict[str, str]]:
    allowed = {
        "aadhaar_file": {"application/pdf"},
        "pan_file": {"application/pdf", "image/*"},
        "selfie_file": {"image/*"},
    }
    if field_name not in allowed:
        raise ValueError("Invalid KYC document field")
    if kyc_type not in {"owner", "user"}:
        raise ValueError("Invalid KYC type")
    is_image = content_type.startswith("image/")
    if content_type not in allowed[field_name] and not ("image/*" in allowed[field_name] and is_image):
        raise ValueError("Invalid file type for this KYC document")

    prefix = "owners" if kyc_type == "owner" else "users"
    key = f"{prefix}/{user_id}/{field_name}"
    response = _kyc_client().generate_presigned_post(
        Bucket=settings.CLOUDFLARE_R2_KYC_BUCKET_NAME,
        Key=key,
        Fields={"Content-Type": content_type},
        Conditions=[
            {"Content-Type": content_type},
            ["content-length-range", 1, MAX_KYC_FILE_SIZE],
        ],
        ExpiresIn=900,
    )
    return response["url"], {**response["fields"], "key": key}


def validate_kyc_object(
    key: str,
    user_id: int,
    kyc_type: str,
    field_name: str,
    content_type: str,
) -> str:
    prefix = "owners" if kyc_type == "owner" else "users"
    expected_key = f"{prefix}/{user_id}/{field_name}"
    key = normalize_kyc_key(key)
    if key != expected_key and not key.startswith(f"{expected_key}/"):
        raise ValueError("The uploaded document path is not owned by this account")
    metadata = _kyc_client().head_object(
        Bucket=settings.CLOUDFLARE_R2_KYC_BUCKET_NAME,
        Key=key,
    )
    if metadata.get("ContentLength", 0) > MAX_KYC_FILE_SIZE:
        raise ValueError("KYC documents must be 50 KB or smaller")
    if metadata.get("ContentType") != content_type:
        raise ValueError("Uploaded document content type does not match the request")
    return key


def upload_user_kyc(file: Any, user_id: int, field_name: str, subject: str = "user") -> str:
    """Upload an owner or user KYC document to the private R2 bucket."""
    prefix = "owners" if subject == "owner" else "users"
    key = normalize_kyc_key(f"{prefix}/{user_id}/{field_name}")
    return R2_Uploader.save_private(key, file)


def user_kyc_url(public_id: str, content_type: str = "application/octet-stream", expires_at: Any = None) -> str | None:
    """Return a short-lived signed URL for a private R2 KYC asset."""
    if not public_id:
        return None
    return R2_Uploader.private_url(normalize_kyc_key(public_id))


def delete_user_kyc(public_id: str, content_type: str = "application/octet-stream") -> None:
    """Delete a user KYC asset from private R2 when replacing or removing it."""
    if not public_id:
        return

    R2_Uploader.get_client("kyc").delete_object(
        Bucket=settings.CLOUDFLARE_R2_KYC_BUCKET_NAME,
        Key=normalize_kyc_key(public_id),
    )