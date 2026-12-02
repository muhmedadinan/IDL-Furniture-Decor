from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from .models import User
from .models import OTPVerification

# Register your models here.

admin.site.register(OTPVerification)

# Django Admin-il nammade custom User model manage cheyyan vendiyanu. 
@admin.register(User)
class CustomUserAdmin(UserAdmin):
    model = User

    list_display = (
        'id',
        'email',
        'username',
        'role',
        'is_blocked',
        'is_active',
    )

    list_filter = ('role', 'is_blocked', 'is_active')

    search_fields = ('email', 'username')

    ordering = ('-date_joined',)

