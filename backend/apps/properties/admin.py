from django.contrib import admin
from .models import Property, PropertyLocation, PropertyContact, PaymentDetail, Room, RoomImage, Review


@admin.register(Property)
class PropertyAdmin(admin.ModelAdmin):
    list_display = ("house_name", "house_number", "owner", "created_at")
    list_filter = ("created_at", "owner")
    search_fields = ("house_name", "house_number")
    readonly_fields = ("created_at", "updated_at")


@admin.register(PropertyLocation)
class PropertyLocationAdmin(admin.ModelAdmin):
    list_display = ("property", "city", "state")
    list_filter = ("city", "state")
    search_fields = ("address", "city", "state")


@admin.register(PropertyContact)
class PropertyContactAdmin(admin.ModelAdmin):
    list_display = ("property", "phone")
    search_fields = ("phone", "alternate_phone")


@admin.register(PaymentDetail)
class PaymentDetailAdmin(admin.ModelAdmin):
    list_display = ("property", "bank_name", "is_verified")
    list_filter = ("is_verified", "bank_name")
    search_fields = ("bank_name", "account_holder")


@admin.register(Room)
class RoomAdmin(admin.ModelAdmin):
    list_display = ("property", "room_type", "capacity", "monthly_rent")
    list_filter = ("room_type", "property")
    search_fields = ("property__house_name", "room_type")


@admin.register(RoomImage)
class RoomImageAdmin(admin.ModelAdmin):
    list_display = ("room", "order", "created_at")
    list_filter = ("created_at", "room__property")
    search_fields = ("room__property__house_name",)
    readonly_fields = ("created_at",)


@admin.register(Review)
class ReviewAdmin(admin.ModelAdmin):
    list_display = ("room", "reviewer", "rating", "created_at")
    list_filter = ("rating", "created_at", "room__property")
    search_fields = ("reviewer__name", "room__property__house_name", "title", "comment")
    readonly_fields = ("created_at", "updated_at")
    fieldsets = (
        ("Review Info", {"fields": ("room", "reviewer", "rating")}),
        ("Content", {"fields": ("title", "comment")}),
        ("Timestamps", {"fields": ("created_at", "updated_at"), "classes": ("collapse",)}),
    )
