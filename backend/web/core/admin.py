
from django.contrib import admin
from .models import Complaint, EmergencyContact, LiveLocation


@admin.register(Complaint)
class ComplaintAdmin(admin.ModelAdmin):

    list_display = (
        'title',
        'name',
        'category',
        'status',
        'created_at',
    )

    list_filter = (
        'status',
        'category',
        'created_at',
    )

    search_fields = (
        'title',
        'name',
        'email',
        'tracking_id',
    )

    readonly_fields = (
        'tracking_id',
        'created_at',
    )

    list_editable = ('status',)

    ordering = ('-created_at',)
@admin.register(EmergencyContact)
class EmergencyContactAdmin(admin.ModelAdmin):

    list_display = (
        'contact_name',
        'phone_number',
        'relationship',
        'user',
        'created_at',
    )

    search_fields = (
        'contact_name',
        'phone_number',
        'user__username',
    )

    list_filter = (
        'relationship',
        'created_at',
    )

    readonly_fields = ('created_at',)


@admin.register(LiveLocation)
class LiveLocationAdmin(admin.ModelAdmin):

    list_display = (
        'user',
        'latitude',
        'longitude',
        'is_active',
        'created_at',
        'updated_at',
    )

    list_filter = (
        'is_active',
        'created_at',
    )

    search_fields = (
        'user__username',
        'share_token',
    )

    readonly_fields = (
        'share_token',
        'created_at',
        'updated_at',
    )