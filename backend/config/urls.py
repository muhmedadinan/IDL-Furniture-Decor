"""
URL configuration for config project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.1/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""

from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
from apps.auth.views import (
    AdminLoginAPIView,
    CurrentUserTokenRefreshView,
    RoleSpecificTokenObtainPairView,
)
from apps.products.commerce_views import CustomerShippingConfigurationAPIView
from apps.payments.razorpay_views import RazorpayWebhookAPIView


urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/accounts/', include('apps.auth.urls')),
    path('api/accounts/', include('apps.profile.urls')),
    path('api/accounts/', include('apps.addresses.urls')),
    path('api/products/', include('apps.category.customer_urls')),
    path('api/products/', include('apps.products.customer_urls')),
    path('api/cart/', include('apps.cart.urls')),
    path('api/wishlist/', include('apps.wishlist.urls')),
    path('api/orders/', include('apps.checkout.urls')),
    path('api/orders/', include('apps.orders.urls')),
    path('api/orders/', include('apps.returns_refunds.customer_urls')),
    path('api/orders/', include('apps.invoices.urls')),
    path('api/orders/', include('apps.payments.razorpay_urls')),
    path('api/wallet/', include('apps.wallet.urls')),
    path('api/coupons/', include('apps.coupons.customer_urls')),
    path('api/commerce/shipping/', CustomerShippingConfigurationAPIView.as_view(), name='customer-shipping-configuration'),
    path('api/payments/razorpay/webhook/', RazorpayWebhookAPIView.as_view(), name='razorpay-webhook'),
    path('api/admin/auth/login/', AdminLoginAPIView.as_view(), name='admin-login'),
    path('api/admin/', include('apps.profile.admin_urls')),
    path('api/admin/', include('apps.category.urls')),
    path('api/admin/', include('apps.products.urls')),
    path('api/admin/', include('apps.offers.urls')),
    path('api/admin/', include('apps.coupons.urls')),
    path('api/admin/', include('apps.dashboard.urls')),
    path('api/admin/', include('apps.settings.urls')),
    path('api/admin/', include('apps.orders.admin_urls')),
    path('api/admin/', include('apps.returns_refunds.urls')),
    path('api/admin/', include('apps.inventory.urls')),
    path(
        'api/token/',
        RoleSpecificTokenObtainPairView.as_view(),
        name='token_obtain_pair',
    ),
    path(
        'api/token/refresh/',
        CurrentUserTokenRefreshView.as_view(),
        name='token_refresh',
    ),
]

if settings.DEBUG:
    urlpatterns += static(
        settings.MEDIA_URL,
        document_root=settings.MEDIA_ROOT
    )

