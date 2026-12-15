import logging
import smtplib
from datetime import date

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from apps.payments.models import OwnerChargeInvoice
from apps.payments.ownerChargesCalculator import generate_owner_charge_invoices
from apps.payments.ownerChargesEmails import send_owner_charge_invoice_email
from apps.payments.ownerBonusReport import snapshot_monthly_owner_bonuses


logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Generate and email the previous month's offline owner charge invoices."

    def add_arguments(self, parser):
        parser.add_argument(
            "--month",
            help="Billing month in YYYY-MM form (defaults to the previous local month).",
        )

    def handle(self, *args, **options):
        month_option = options.get("month")
        if month_option:
            try:
                year, month = (int(part) for part in month_option.split("-", maxsplit=1))
                billing_month = date(year, month, 1)
            except (TypeError, ValueError):
                raise CommandError("--month must be a valid YYYY-MM value.")
        else:
            today = timezone.localdate()
            billing_month = date(today.year, today.month, 1)
            if billing_month.month == 1:
                billing_month = date(billing_month.year - 1, 12, 1)
            else:
                billing_month = date(billing_month.year, billing_month.month - 1, 1)

        generate_owner_charge_invoices(billing_month)
        bonus_records = snapshot_monthly_owner_bonuses(billing_month)
        unsent = OwnerChargeInvoice.objects.filter(
            billing_month=billing_month,
            email_sent_at__isnull=True,
        ).select_related("owner").prefetch_related("line_items")

        sent = 0
        failed = 0
        for invoice in unsent.iterator():
            invoice.email_attempt_count += 1
            try:
                send_owner_charge_invoice_email(invoice)
            except (OSError, RuntimeError, smtplib.SMTPException, ValueError) as error:
                invoice.email_last_error = type(error).__name__
                invoice.save(update_fields=["email_attempt_count", "email_last_error", "updated_at"])
                logger.error(
                    "Could not email owner charge invoice %s to owner %s (%s).",
                    invoice.invoice_number,
                    invoice.owner_id,
                    type(error).__name__,
                )
                failed += 1
                continue

            invoice.email_sent_at = timezone.now()
            invoice.email_last_error = ""
            invoice.save(
                update_fields=[
                    "email_attempt_count",
                    "email_sent_at",
                    "email_last_error",
                    "updated_at",
                ]
            )
            sent += 1

        self.stdout.write(
            self.style.SUCCESS(
                f"Processed {billing_month:%B %Y} owner charges: "
                f"{sent} email(s) sent, {failed} email(s) failed; "
                f"{bonus_records} monthly bonus record(s) initialized."
            )
        )
