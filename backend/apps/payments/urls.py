from django.urls import path

from .views.admin_views import (
    admin_monthly_owner_bonus_excel,
    admin_monthly_owner_bonuses,
    admin_owner_charge_invoices,
    admin_owner_pay_status,
    admin_payment_generation_control,
    admin_pending_payment_orders,
)
from .views.owner_views import (
    generate_payment_requests,
    owner_charge_invoice_list,
    owner_monthly_bonus,
    payment_generation_options,
)
from .views.user_views import (
    cashfree_webhook,
    create_cashfree_order,
    payment_health,
    payment_order_status,
)

urlpatterns = [
    path("", payment_health, name="payment-health"),
    path("checkout/", create_cashfree_order, name="cashfree-checkout"),
    path("orders/<str:order_id>/", payment_order_status, name="cashfree-order-status"),
    path("webhook/", cashfree_webhook, name="cashfree-webhook"),
    path("generation/options/", payment_generation_options, name="payment-generation-options"),
    path("generation/", generate_payment_requests, name="generate-payment-requests"),
    path("admin/generation-control/", admin_payment_generation_control, name="admin-payment-generation-control"),
    path("admin/pending-orders/", admin_pending_payment_orders, name="admin-pending-payment-orders"),
    path("owner-charges/", owner_charge_invoice_list, name="owner-charge-invoices"),
    path("admin/owner-charges/", admin_owner_charge_invoices, name="admin-owner-charge-invoices"),
    path("admin/owner-charges/<int:invoice_id>/", admin_owner_charge_invoices, name="admin-owner-charge-invoice-detail"),
    path("owner-bonuses/", owner_monthly_bonus, name="owner-monthly-bonus"),
    path("admin/owner-bonuses/", admin_monthly_owner_bonuses, name="admin-monthly-owner-bonuses"),
    path("admin/owner-bonuses/<int:owner_id>/", admin_monthly_owner_bonuses, name="admin-monthly-owner-bonus-detail"),
    path("admin/owner-bonuses/export/", admin_monthly_owner_bonus_excel, name="admin-monthly-owner-bonus-excel"),
    path("admin/owner-pay-status/", admin_owner_pay_status, name="admin-owner-pay-status-list"),
    path("admin/owner-pay-status/<int:settlement_id>/", admin_owner_pay_status, name="admin-owner-pay-status-detail"),
] 
