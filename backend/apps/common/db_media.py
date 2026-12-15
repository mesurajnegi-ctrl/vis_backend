from django.core.files.uploadedfile import UploadedFile


def read_uploaded_file(upload: UploadedFile) -> bytes:
    if not upload:
        raise ValueError("An uploaded file is required")
    if hasattr(upload, "seek"):
        upload.seek(0)
    content = upload.read()
    if hasattr(upload, "seek"):
        upload.seek(0)
    if not content:
        raise ValueError("Uploaded file is empty")
    return content


def database_media_marker(model_name: str, object_id: int, field_name: str) -> str:
    return f"database://{model_name}/{object_id}/{field_name}"
