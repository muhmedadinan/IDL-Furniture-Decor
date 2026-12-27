from django.urls import path

from .views import AdminCategoryDetailAPIView, AdminCategoryListCreateAPIView


urlpatterns = [
    path('categories/', AdminCategoryListCreateAPIView.as_view(), name='admin-category-list-create'),
    path('categories/<int:category_id>/', AdminCategoryDetailAPIView.as_view(), name='admin-category-detail'),
]
