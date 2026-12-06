from django.contrib import admin

from .models import BookingRequest, Payment


@admin.register(BookingRequest)
class BookingRequestAdmin(admin.ModelAdmin):
    list_display = ["created_at", "name", "phone", "service", "preferred_date", "status", "notified"]
    list_filter = ["status", "org"]
    list_editable = ["status"]
    search_fields = ["name", "phone"]


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = ["created_at", "patient", "amount", "status", "paid_at"]
    list_filter = ["status"]
    readonly_fields = ["reference", "provider_order_id", "provider_transaction_id", "checkout_url", "paid_at"]
    filter_horizontal = ["charges"]
