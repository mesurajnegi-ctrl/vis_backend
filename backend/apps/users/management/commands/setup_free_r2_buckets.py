import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Create the free-tier R2 buckets required by room media and private KYC storage."

    def handle(self, *args, **options):
        token = getattr(settings, "CLOUDFLARE_API_TOKEN", "")
        account_id = getattr(settings, "CLOUDFLARE_ACCOUNT_ID", "")
        if not token or not account_id:
            raise CommandError(
                "Set CLOUDFLARE_API_TOKEN and CLOUDFLARE_ACCOUNT_ID in backend/.env."
            )

        for bucket_name in ("room-media", "kyc-private"):
            self._create_bucket(account_id, token, bucket_name)

    def _create_bucket(self, account_id, token, bucket_name):
        request = Request(
            f"https://api.cloudflare.com/client/v4/accounts/{account_id}/r2/buckets",
            data=json.dumps({"name": bucket_name, "location": "wnam"}).encode(),
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urlopen(request, timeout=30) as response:
                payload = json.loads(response.read().decode())
        except HTTPError as error:
            body = error.read().decode(errors="replace")
            if error.code == 409 or "already exists" in body.lower():
                self.stdout.write(f"R2 bucket already exists: {bucket_name}")
                return
            raise CommandError(f"Cloudflare rejected {bucket_name}: HTTP {error.code}") from error
        except URLError as error:
            raise CommandError(f"Cloudflare API is unreachable: {error.reason}") from error

        if not payload.get("success"):
            raise CommandError(f"Cloudflare could not create bucket: {bucket_name}")
        self.stdout.write(self.style.SUCCESS(f"Created free R2 bucket: {bucket_name}"))