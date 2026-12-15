from django.conf import settings
from django.core.mail import send_mail


def send_owner_charge_invoice_email(invoice):
    lines = [
        f"- {item.property_name}, room {item.room_number} ({item.renter_name}): "
        f"INR {item.amount} [{item.image_plan} plan]"
        for item in invoice.line_items.all()
    ]
    subject = f"Rooista owner charges · {invoice.billing_month:%B %Y} · {invoice.invoice_number}"
    message = (
        f"Hello {invoice.owner.name or invoice.owner.email},\n\n"
        f"Your image-plan charges for {invoice.billing_month:%B %Y} are "
        f"INR {invoice.total_amount}.\n\n"
        "The charge is calculated once per platform-booked renter and room "
        "for offline rent collection. Online rent payments are charged "
        "automatically from the settlement instead.\n\n"
        "Invoice details:\n"
        f"{chr(10).join(lines)}\n\n"
        f"Invoice number: {invoice.invoice_number}\n"
        "Please pay through your agreed Rooista payment method and include "
        "the invoice number as the payment reference.\n"
    )
    delivered = send_mail(
        subject,
        message,
        settings.DEFAULT_FROM_EMAIL,
        [invoice.owner.email],
        fail_silently=False,
    )
    if delivered != 1:
        raise RuntimeError("Email backend did not accept the owner charge invoice.")
