from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from .models import User, EmailOTP


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    list_display = (
        'id', 'email', 'full_name', 'is_active',
        'is_email_verified', 'is_staff', 'date_joined'
    )
    list_filter = ('is_active', 'is_email_verified', 'is_staff', 'date_joined')
    search_fields = ('email', 'full_name')
    ordering = ('-date_joined',)
    fieldsets = (
        (None, {'fields': ('email', 'password')}),
        ('Personal Info', {'fields': ('full_name',)}),
        ('Email Verification', {'fields': ('is_email_verified', 'email_verified_at')}),
        ('Permissions', {'fields': ('is_active', 'is_staff', 'is_superuser', 'groups', 'user_permissions')}),
        ('Important dates', {'fields': ('date_joined', 'last_login')}),
    )
    add_fieldsets = (
        (None, {
            'classes': ('wide',),
            'fields': ('email', 'full_name', 'password1', 'password2'),
        }),
    )


@admin.register(EmailOTP)
class EmailOTPAdmin(admin.ModelAdmin):
    list_display = (
        'id', 'user', 'email', 'purpose', 'attempt_count',
        'max_attempts', 'resend_count', 'is_used', 'expires_at', 'created_at'
    )
    list_filter = ('purpose', 'is_used', 'created_at')
    search_fields = ('email', 'user__email')
    readonly_fields = (
        'user', 'email', 'purpose', 'otp_hash', 'reset_token_hash',
        'created_at', 'expires_at', 'verified_at', 'requested_ip'
    )
    ordering = ('-created_at',)
