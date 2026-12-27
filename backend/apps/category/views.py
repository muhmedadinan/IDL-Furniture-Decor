from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from django.db.models import Exists, OuterRef
from django.db.models.functions import Lower
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.auth.permissions import IsAdminUser
from apps.products.models import Product

from .models import Category
from .pagination import AdminCategoryPagination
from .serializers import CategorySerializer, CustomerProductCategorySerializer


class CustomerCategoryListAPIView(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        customer_visible_products = Product.objects.available_for_sale().filter(
            category_id=OuterRef('pk'),
            is_deleted=False,
            is_published=True,
        )
        categories = Category.objects.filter(
            is_active=True,
            is_deleted=False,
        ).annotate(
            has_customer_visible_products=Exists(customer_visible_products),
        ).filter(
            has_customer_visible_products=True,
        ).order_by(
            Lower('name'), 'id',
        )
        serializer = CustomerProductCategorySerializer(categories, many=True)
        return Response({
            'success': True,
            'message': 'Categories retrieved successfully.',
            'categories': serializer.data,
        }, status=status.HTTP_200_OK)


class AdminCategoryListCreateAPIView(APIView):
    permission_classes = [IsAdminUser]

    def get(self, request):
        categories = Category.objects.filter(is_deleted=False)
        search = request.query_params.get('search', '').strip()
        if search:
            categories = categories.filter(name__icontains=search)

        categories = categories.order_by('-created_at', '-id')
        paginator = AdminCategoryPagination()
        page = paginator.paginate_queryset(categories, request, view=self)
        serializer = CategorySerializer(page, many=True)
        return paginator.get_paginated_response(serializer.data)

    def post(self, request):
        serializer = CategorySerializer(data=request.data)
        if not serializer.is_valid():
            return Response({
                'success': False,
                'message': 'Validation failed.',
                'errors': serializer.errors,
            }, status=status.HTTP_400_BAD_REQUEST)

        try:
            with transaction.atomic():
                category = serializer.save()
        except IntegrityError:
            return self.constraint_conflict_response()

        return Response({
            'success': True,
            'message': 'Category created successfully.',
            'category': CategorySerializer(category).data,
        }, status=status.HTTP_201_CREATED)

    @staticmethod
    def constraint_conflict_response():
        return Response({
            'success': False,
            'message': 'A category with this name or slug already exists.',
            'errors': {
                'non_field_errors': [
                    'A category with this name or slug already exists.'
                ],
            },
        }, status=status.HTTP_400_BAD_REQUEST)


class AdminCategoryDetailAPIView(APIView):
    permission_classes = [IsAdminUser]

    @staticmethod
    def get_category(category_id):
        return Category.objects.filter(
            id=category_id,
            is_deleted=False,
        ).first()

    def get(self, request, category_id):
        category = self.get_category(category_id)
        if category is None:
            return Response({
                'success': False,
                'message': 'Category not found.',
            }, status=status.HTTP_404_NOT_FOUND)

        return Response({
            'success': True,
            'message': 'Category retrieved successfully.',
            'category': CategorySerializer(category).data,
        }, status=status.HTTP_200_OK)

    def patch(self, request, category_id):
        try:
            with transaction.atomic():
                category = Category.objects.select_for_update().filter(
                    id=category_id,
                    is_deleted=False,
                ).first()
                if category is None:
                    return Response({
                        'success': False,
                        'message': 'Category not found.',
                    }, status=status.HTTP_404_NOT_FOUND)

                serializer = CategorySerializer(
                    category,
                    data=request.data,
                    partial=True,
                )
                if not serializer.is_valid():
                    return Response({
                        'success': False,
                        'message': 'Validation failed.',
                        'errors': serializer.errors,
                    }, status=status.HTTP_400_BAD_REQUEST)

                category = serializer.save()
        except IntegrityError:
            return AdminCategoryListCreateAPIView.constraint_conflict_response()

        return Response({
            'success': True,
            'message': 'Category updated successfully.',
            'category': CategorySerializer(category).data,
        }, status=status.HTTP_200_OK)

    def delete(self, request, category_id):
        category = self.get_category(category_id)
        if category is None:
            return Response({
                'success': False,
                'message': 'Category not found.',
            }, status=status.HTTP_404_NOT_FOUND)

        try:
            category.delete()
        except DjangoValidationError as exc:
            errors = getattr(exc, 'message_dict', None) or {'category': exc.messages}
            return Response({
                'success': False,
                'message': exc.messages[0],
                'errors': errors,
            }, status=status.HTTP_400_BAD_REQUEST)

        return Response({
            'success': True,
            'message': 'Category deleted successfully.',
            'category': {
                'id': category.id,
                'is_active': category.is_active,
                'is_deleted': category.is_deleted,
            },
        }, status=status.HTTP_200_OK)
