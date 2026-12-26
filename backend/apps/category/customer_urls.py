from django.urls import path

from .views import CustomerCategoryListAPIView


urlpatterns = [
    path('categories/', CustomerCategoryListAPIView.as_view(), name='customer-category-list'),
]
