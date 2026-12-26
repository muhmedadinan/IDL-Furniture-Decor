from django.urls import path

from .views import AdminOfferDetailAPIView, AdminOfferListCreateAPIView


urlpatterns = [
    path('offers/', AdminOfferListCreateAPIView.as_view(), name='admin-offer-list-create'),
    path('offers/<int:offer_id>/', AdminOfferDetailAPIView.as_view(), name='admin-offer-detail'),
]
