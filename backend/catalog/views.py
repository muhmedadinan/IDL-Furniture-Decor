import json
import logging

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from django.db.models import Exists, OuterRef, Prefetch, Q, Sum
from django.db.models.functions import Lower
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.permissions import IsAdminUser

from .constants import MAX_PRODUCT_IMAGES
from .models import Category, Product, ProductImage
from .pricing import discounted_price_expression
from .pagination import AdminCategoryPagination, AdminProductPagination
from .serializers import (
    AdminProductListQuerySerializer,
    AdminProductListSerializer,
    CustomerProductListQuerySerializer,
    CustomerProductListSerializer,
    CustomerProductCategorySerializer,
    CustomerRelatedProductSerializer,
    ProductSerializer,
    ProductImageSerializer,
    ProductImageMetadataUpdateSerializer,
    ProductImageUploadMetadataSerializer,
    CategorySerializer,
)

logger = logging.getLogger(__name__)


class _ProductCreationValidationError(Exception):
    def __init__(self, errors):
        self.errors = errors
        super().__init__('Product creation validation failed.')


class AdminProductListAPIView(APIView):
    permission_classes = [IsAdminUser]
    parser_classes = [JSONParser, FormParser, MultiPartParser]

    def get(self, request):
        query_serializer = AdminProductListQuerySerializer(data=request.query_params)
        if not query_serializer.is_valid():
            return Response({
                'success': False,
                'message': 'Invalid product list filters.',
                'errors': query_serializer.errors,
            }, status=status.HTTP_400_BAD_REQUEST)

        filters = query_serializer.validated_data
        products = Product.objects.filter(is_deleted=False).select_related(
            'category',
        ).prefetch_related(
            Prefetch('images', queryset=ProductImage.objects.order_by('sort_order', 'id')),
        )

        search = filters.get('search', '')
        if search:
            products = products.filter(
                Q(name__icontains=search) | Q(slug__icontains=search),
            )

        if 'category' in filters:
            products = products.filter(category_id=filters['category'])
        if 'is_published' in filters:
            products = products.filter(is_published=filters['is_published'])
        stock_status = filters.get('stock_status')
        if stock_status == 'in_stock':
            products = products.filter(stock_quantity__gt=0)
        elif stock_status == 'out_of_stock':
            products = products.filter(stock_quantity=0)

        products = products.order_by('-created_at', '-id')
        paginator = AdminProductPagination()
        page = paginator.paginate_queryset(products, request, view=self)
        serializer = AdminProductListSerializer(
            page,
            many=True,
            context={'request': request},
        )
        response = paginator.get_paginated_response(serializer.data)
        response.data['total_stock'] = Product.objects.filter(
            is_deleted=False,
        ).aggregate(total_stock=Sum('stock_quantity'))['total_stock'] or 0
        return response

    def post(self, request):
        uploaded_files = request.FILES.getlist('images')
        if not uploaded_files:
            return Response({
                'success': False,
                'message': 'Validation failed.',
                'errors': {'images': ['Upload at least one product image.']},
            }, status=status.HTTP_400_BAD_REQUEST)

        product_data = request.data.copy()
        product_data.pop('images', None)
        metadata_value = request.data.get('metadata')
        product_data.pop('metadata', None)
        serializer = ProductSerializer(data=product_data, context={'request': request})
        if not serializer.is_valid():
            return Response({
                'success': False,
                'message': 'Validation failed.',
                'errors': serializer.errors,
            }, status=status.HTTP_400_BAD_REQUEST)

        if len(uploaded_files) > MAX_PRODUCT_IMAGES:
            return Response({
                'success': False,
                'message': 'Validation failed.',
                'errors': {
                    'images': [f'A product cannot have more than {MAX_PRODUCT_IMAGES} images.'],
                },
            }, status=status.HTTP_400_BAD_REQUEST)

        if metadata_value is None:
            metadata_items = [{} for _ in uploaded_files]
        else:
            try:
                metadata_items = json.loads(metadata_value)
            except (TypeError, json.JSONDecodeError):
                return Response({
                    'success': False,
                    'message': 'Validation failed.',
                    'errors': {'metadata': ['Provide metadata as a valid JSON array.']},
                }, status=status.HTTP_400_BAD_REQUEST)

            if not isinstance(metadata_items, list) or len(metadata_items) != len(uploaded_files):
                return Response({
                    'success': False,
                    'message': 'Validation failed.',
                    'errors': {
                        'metadata': [
                            'Provide one metadata object per uploaded image, in the same order.'
                        ],
                    },
                }, status=status.HTTP_400_BAD_REQUEST)

        validated_metadata = []
        metadata_errors = {}
        allowed_metadata_fields = {'alt_text', 'sort_order', 'is_primary'}
        for index, metadata in enumerate(metadata_items):
            if not isinstance(metadata, dict):
                metadata_errors[str(index)] = ['Each metadata entry must be an object.']
                continue
            unknown_fields = set(metadata) - allowed_metadata_fields
            if unknown_fields:
                metadata_errors[str(index)] = {
                    field: ['This metadata field is not supported.']
                    for field in sorted(unknown_fields)
                }
                continue

            metadata_serializer = ProductImageUploadMetadataSerializer(data=metadata)
            if not metadata_serializer.is_valid():
                metadata_errors[str(index)] = metadata_serializer.errors
            else:
                validated_metadata.append(metadata_serializer.validated_data)

        primary_count = sum(
            1 for metadata in validated_metadata if metadata.get('is_primary', False)
        )
        if primary_count > 1:
            metadata_errors['primary'] = ['Only one primary image is allowed per product.']
        if metadata_errors:
            return Response({
                'success': False,
                'message': 'Validation failed.',
                'errors': {'metadata': metadata_errors},
            }, status=status.HTTP_400_BAD_REQUEST)

        created_files = []
        created_images = []
        saving_images = False
        try:
            with transaction.atomic():
                category = Category.objects.select_for_update().get(
                    pk=serializer.validated_data['category'].pk,
                )
                if category.is_deleted or not category.is_active:
                    return Response({
                        'success': False,
                        'message': 'Validation failed.',
                        'errors': {
                            'category': [
                                'Select an active, non-deleted category.'
                            ],
                        },
                    }, status=status.HTTP_400_BAD_REQUEST)
                product = serializer.save(inventory_actor=request.user)
                saving_images = True

                image_serializers = []
                image_errors = {}
                for index, (uploaded_file, metadata) in enumerate(
                    zip(uploaded_files, validated_metadata),
                ):
                    image_serializer = ProductImageSerializer(data={
                        'product': product.pk,
                        'image': uploaded_file,
                        **metadata,
                    })
                    if not image_serializer.is_valid():
                        image_errors[str(index)] = image_serializer.errors
                    else:
                        image_serializers.append(image_serializer)
                if image_errors:
                    raise _ProductCreationValidationError({'images': image_errors})

                for image_serializer in image_serializers:
                    image = ProductImage(**image_serializer.validated_data)
                    uploaded_file = image.image.file
                    image.image.save(uploaded_file.name, uploaded_file, save=False)
                    created_files.append((image.image.storage, image.image.name))
                    image.save(force_insert=True)
                    created_images.append(image)
        except Category.DoesNotExist:
            self._cleanup_created_files(created_files)
            return Response({
                'success': False,
                'message': 'Validation failed.',
                'errors': {'category': ['The selected category does not exist.']},
            }, status=status.HTTP_400_BAD_REQUEST)
        except _ProductCreationValidationError as exc:
            self._cleanup_created_files(created_files)
            return Response({
                'success': False,
                'message': 'Validation failed.',
                'errors': exc.errors,
            }, status=status.HTTP_400_BAD_REQUEST)
        except DjangoValidationError as exc:
            self._cleanup_created_files(created_files)
            errors = getattr(exc, 'message_dict', None) or {
                'images': exc.messages,
            }
            return Response({
                'success': False,
                'message': 'Validation failed.',
                'errors': errors,
            }, status=status.HTTP_400_BAD_REQUEST)
        except IntegrityError:
            self._cleanup_created_files(created_files)
            if not saving_images:
                return Response({
                    'success': False,
                    'message': 'A product with this name or generated slug already exists.',
                    'errors': {
                        'non_field_errors': [
                            'A product with this name or generated slug already exists.'
                        ],
                    },
                }, status=status.HTTP_400_BAD_REQUEST)
            return Response({
                'success': False,
                'message': 'Product creation could not be completed.',
                'errors': {
                    'non_field_errors': ['The product or image data conflicts with existing data.'],
                },
            }, status=status.HTTP_400_BAD_REQUEST)
        except Exception:
            self._cleanup_created_files(created_files)
            logger.exception('Admin product creation failed while saving product images.')
            return Response({
                'success': False,
                'message': 'Product creation could not be completed.',
                'errors': {'images': ['The product and image batch could not be saved.']},
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

        created_images.sort(key=lambda image: (image.sort_order, image.pk))
        product.refresh_from_db()

        return Response({
            'success': True,
            'message': 'Product created successfully.',
            'product': AdminProductListSerializer(
                product,
                context={'request': request},
            ).data,
        }, status=status.HTTP_201_CREATED)

    @staticmethod
    def _cleanup_created_files(created_files):
        for storage, name in created_files:
            try:
                storage.delete(name)
            except Exception as exc:
                logger.warning(
                    'Product image cleanup failed after a rolled-back create '
                    '(exception=%s).',
                    type(exc).__name__,
                )


class CustomerProductListAPIView(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        query_serializer = CustomerProductListQuerySerializer(data=request.query_params)
        if not query_serializer.is_valid():
            return Response({
                'success': False,
                'message': 'Invalid product list filters.',
                'errors': query_serializer.errors,
            }, status=status.HTTP_400_BAD_REQUEST)

        filters = query_serializer.validated_data
        ordering = filters.get('sort', 'newest')
        products = Product.objects.available_for_sale().filter(
            is_deleted=False,
            is_published=True,
            category__is_deleted=False,
            category__is_active=True,
        ).select_related(
            'category',
        ).prefetch_related(
            Prefetch('images', queryset=ProductImage.objects.order_by('sort_order', 'id')),
        )

        search = filters.get('search', '')
        if search:
            products = products.filter(
                Q(name__icontains=search)
                | Q(slug__icontains=search)
                | Q(description__icontains=search),
            )

        if 'category' in filters:
            products = products.filter(category_id=filters['category'])

        if (
            'min_price' in filters
            or 'max_price' in filters
            or ordering in {
                'price_low_to_high', 'price_asc',
                'price_high_to_low', 'price_desc',
            }
        ):
            products = products.annotate(
                _selling_price=discounted_price_expression(),
            )

        if 'min_price' in filters:
            products = products.filter(_selling_price__gte=filters['min_price'])
        if 'max_price' in filters:
            products = products.filter(_selling_price__lte=filters['max_price'])

        if ordering in {'price_low_to_high', 'price_asc'}:
            products = products.order_by('_selling_price', '-created_at', '-id')
        elif ordering in {'price_high_to_low', 'price_desc'}:
            products = products.order_by('-_selling_price', '-created_at', '-id')
        elif ordering == 'name_asc':
            products = products.order_by(Lower('name'), '-created_at', '-id')
        elif ordering == 'name_desc':
            products = products.order_by(Lower('name').desc(), '-created_at', '-id')
        else:
            products = products.order_by('-created_at', '-id')

        paginator = AdminProductPagination()
        page = paginator.paginate_queryset(products, request, view=self)
        serializer = CustomerProductListSerializer(
            page,
            many=True,
            context={'request': request},
        )
        return paginator.get_paginated_response(serializer.data)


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


class CustomerProductDetailAPIView(APIView):
    permission_classes = [AllowAny]

    def get(self, request, slug):
        product = Product.objects.with_available_stock().filter(
            slug=slug,
            is_deleted=False,
            is_published=True,
            category__is_active=True,
            category__is_deleted=False,
        ).select_related(
            'category',
        ).prefetch_related(
            Prefetch('images', queryset=ProductImage.objects.order_by('sort_order', 'id')),
        ).first()

        if product is None:
            return Response({
                'success': False,
                'message': 'Product not found.',
            }, status=status.HTTP_404_NOT_FOUND)

        related_products = Product.objects.available_for_sale().filter(
            category_id=product.category_id,
            is_deleted=False,
            is_published=True,
            category__is_active=True,
            category__is_deleted=False,
        ).exclude(
            pk=product.pk,
        ).select_related(
            'category',
        ).prefetch_related(
            Prefetch('images', queryset=ProductImage.objects.order_by('sort_order', 'id')),
        ).order_by(
            '-created_at', '-id',
        )[:4]

        return Response({
            'success': True,
            'message': 'Product retrieved successfully.',
            'product': CustomerProductListSerializer(
                product,
                context={'request': request},
            ).data,
            'related_products': CustomerRelatedProductSerializer(
                related_products,
                many=True,
                context={'request': request},
            ).data,
        }, status=status.HTTP_200_OK)


class AdminProductDetailAPIView(APIView):
    permission_classes = [IsAdminUser]

    @staticmethod
    def get_product(product_id, using='default', lock=False):
        queryset = Product.objects.using(using).filter(is_deleted=False).select_related(
            'category',
        ).prefetch_related(
            Prefetch('images', queryset=ProductImage.objects.using(using).order_by('sort_order', 'id')),
        )
        if lock:
            queryset = queryset.select_for_update()
        return queryset.filter(pk=product_id).first()

    def get(self, request, product_id):
        product = self.get_product(product_id)
        if product is None:
            return Response({
                'success': False,
                'message': 'Product not found.',
            }, status=status.HTTP_404_NOT_FOUND)

        return Response({
            'success': True,
            'message': 'Product retrieved successfully.',
            'product': AdminProductListSerializer(
                product,
                context={'request': request},
            ).data,
        }, status=status.HTTP_200_OK)


    def patch(self, request, product_id):
        try:
            with transaction.atomic():
                product = self.get_product(product_id, lock=True)
                if product is None:
                    return Response({
                        'success': False,
                        'message': 'Product not found.',
                    }, status=status.HTTP_404_NOT_FOUND)

                serializer = ProductSerializer(
                    product,
                    data=request.data,
                    partial=True,
                    context={'request': request},
                )
                if not serializer.is_valid():
                    return Response({
                        'success': False,
                        'message': 'Validation failed.',
                        'errors': serializer.errors,
                    }, status=status.HTTP_400_BAD_REQUEST)

                if 'category' in serializer.validated_data:
                    category = Category.objects.select_for_update().filter(
                        pk=serializer.validated_data['category'].pk,
                    ).first()
                    if category is None or category.is_deleted or not category.is_active:
                        return Response({
                            'success': False,
                            'message': 'Validation failed.',
                            'errors': {
                                'category': [
                                    'Select an active, non-deleted category.'
                                ],
                            },
                        }, status=status.HTTP_400_BAD_REQUEST)

                product = serializer.save(inventory_actor=request.user)
        except DjangoValidationError as exc:
            errors = getattr(exc, 'message_dict', None) or {
                'non_field_errors': exc.messages,
            }
            return Response({
                'success': False,
                'message': 'Validation failed.',
                'errors': errors,
            }, status=status.HTTP_400_BAD_REQUEST)
        except IntegrityError:
            return Response({
                'success': False,
                'message': 'A product with this name or generated slug already exists.',
                'errors': {
                    'non_field_errors': [
                        'A product with this name or generated slug already exists.'
                    ],
                },
            }, status=status.HTTP_400_BAD_REQUEST)

        return Response({
            'success': True,
            'message': 'Product updated successfully.',
            'product': AdminProductListSerializer(
                product,
                context={'request': request},
            ).data,
        }, status=status.HTTP_200_OK)

    def delete(self, request, product_id):
        with transaction.atomic():
            product = Product.objects.select_for_update().filter(
                pk=product_id,
                is_deleted=False,
            ).first()
            if product is None:
                return Response({
                    'success': False,
                    'message': 'Product not found.',
                }, status=status.HTTP_404_NOT_FOUND)

            product.delete()

        return Response({
            'success': True,
            'message': 'Product deleted successfully.',
            'product': {
                'id': product.pk,
                'slug': product.slug,
                'is_deleted': product.is_deleted,
                'is_published': product.is_published,
                'updated_at': product.updated_at,
            },
        }, status=status.HTTP_200_OK)


class AdminProductImageListAPIView(APIView):
    permission_classes = [IsAdminUser]
    parser_classes = [MultiPartParser, FormParser]

    def get(self, request, product_id):
        product_exists = Product.objects.filter(
            pk=product_id,
            is_deleted=False,
        ).exists()
        if not product_exists:
            return Response({
                'success': False,
                'message': 'Product not found.',
            }, status=status.HTTP_404_NOT_FOUND)

        images = ProductImage.objects.filter(
            product_id=product_id,
        ).select_related('product').order_by('sort_order', 'id')
        serializer = ProductImageSerializer(
            images,
            many=True,
            context={'request': request},
        )
        return Response({
            'success': True,
            'message': 'Product images retrieved successfully.',
            'images': serializer.data,
        }, status=status.HTTP_200_OK)

    def post(self, request, product_id):
        created_files = []

        try:
            with transaction.atomic():
                product = Product.objects.select_for_update().filter(
                    pk=product_id,
                    is_deleted=False,
                ).first()
                if product is None:
                    return Response({
                        'success': False,
                        'message': 'Product not found.',
                    }, status=status.HTTP_404_NOT_FOUND)

                unsupported_fields = set(request.data.keys()) - {'images', 'metadata'}
                if unsupported_fields:
                    return Response({
                        'success': False,
                        'message': 'Invalid image upload fields.',
                        'errors': {
                            field: ['This field is not supported.']
                            for field in sorted(unsupported_fields)
                        },
                    }, status=status.HTTP_400_BAD_REQUEST)

                uploaded_files = request.FILES.getlist('images')
                if not uploaded_files:
                    return Response({
                        'success': False,
                        'message': 'Validation failed.',
                        'errors': {'images': ['Upload at least one image.']},
                    }, status=status.HTTP_400_BAD_REQUEST)

                metadata_value = request.data.get('metadata')
                if metadata_value is None:
                    metadata_items = [{} for _ in uploaded_files]
                else:
                    try:
                        metadata_items = json.loads(metadata_value)
                    except (TypeError, json.JSONDecodeError):
                        return Response({
                            'success': False,
                            'message': 'Validation failed.',
                            'errors': {'metadata': ['Provide metadata as a valid JSON array.']},
                        }, status=status.HTTP_400_BAD_REQUEST)

                    if not isinstance(metadata_items, list):
                        return Response({
                            'success': False,
                            'message': 'Validation failed.',
                            'errors': {'metadata': ['Metadata must be a JSON array.']},
                        }, status=status.HTTP_400_BAD_REQUEST)
                    if len(metadata_items) != len(uploaded_files):
                        return Response({
                            'success': False,
                            'message': 'Validation failed.',
                            'errors': {
                                'metadata': [
                                    'Provide one metadata object per uploaded image, in the same order.'
                                ],
                            },
                        }, status=status.HTTP_400_BAD_REQUEST)

                existing_count = ProductImage.objects.filter(product=product).count()
                if existing_count + len(uploaded_files) > MAX_PRODUCT_IMAGES:
                    return Response({
                        'success': False,
                        'message': 'Validation failed.',
                        'errors': {
                            'images': [
                                f'A product cannot have more than {MAX_PRODUCT_IMAGES} images.'
                            ],
                        },
                    }, status=status.HTTP_400_BAD_REQUEST)

                validated_metadata = []
                metadata_errors = {}
                allowed_metadata_fields = {'alt_text', 'sort_order', 'is_primary'}
                for index, metadata in enumerate(metadata_items):
                    if not isinstance(metadata, dict):
                        metadata_errors[str(index)] = ['Each metadata entry must be an object.']
                        continue
                    unknown_fields = set(metadata) - allowed_metadata_fields
                    if unknown_fields:
                        metadata_errors[str(index)] = {
                            field: ['This metadata field is not supported.']
                            for field in sorted(unknown_fields)
                        }
                        continue

                    metadata_serializer = ProductImageUploadMetadataSerializer(data=metadata)
                    if not metadata_serializer.is_valid():
                        metadata_errors[str(index)] = metadata_serializer.errors
                    else:
                        validated_metadata.append(metadata_serializer.validated_data)

                if metadata_errors:
                    return Response({
                        'success': False,
                        'message': 'Validation failed.',
                        'errors': {'metadata': metadata_errors},
                    }, status=status.HTTP_400_BAD_REQUEST)

                primary_count = sum(
                    1 for metadata in validated_metadata
                    if metadata.get('is_primary', False)
                )
                existing_primary = ProductImage.objects.filter(
                    product=product,
                    is_primary=True,
                ).exists()
                if primary_count > 1 or (existing_primary and primary_count):
                    return Response({
                        'success': False,
                        'message': 'Validation failed.',
                        'errors': {
                            'metadata': [
                                'Only one primary image is allowed per product.'
                            ],
                        },
                    }, status=status.HTTP_400_BAD_REQUEST)

                upload_serializers = []
                upload_errors = {}
                for index, (uploaded_file, metadata) in enumerate(
                    zip(uploaded_files, validated_metadata),
                ):
                    serializer = ProductImageSerializer(data={
                        'product': product.pk,
                        'image': uploaded_file,
                        **metadata,
                    })
                    if not serializer.is_valid():
                        upload_errors[str(index)] = serializer.errors
                    else:
                        upload_serializers.append(serializer)

                if upload_errors:
                    return Response({
                        'success': False,
                        'message': 'Validation failed.',
                        'errors': {'images': upload_errors},
                    }, status=status.HTTP_400_BAD_REQUEST)

                created_images = []
                for serializer in upload_serializers:
                    image = serializer.save()
                    created_images.append(image)
                    created_files.append((image.image.storage, image.image.name))

        except DjangoValidationError as exc:
            for storage, name in created_files:
                storage.delete(name)
            errors = getattr(exc, 'message_dict', None) or {'images': exc.messages}
            return Response({
                'success': False,
                'message': 'Validation failed.',
                'errors': errors,
            }, status=status.HTTP_400_BAD_REQUEST)
        except IntegrityError:
            for storage, name in created_files:
                storage.delete(name)
            return Response({
                'success': False,
                'message': 'Image upload could not be completed.',
                'errors': {'images': ['The image batch conflicts with existing product images.']},
            }, status=status.HTTP_400_BAD_REQUEST)
        except Exception:
            for storage, name in created_files:
                storage.delete(name)
            return Response({
                'success': False,
                'message': 'Image upload could not be completed.',
                'errors': {'images': ['The image batch could not be saved.']},
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

        created_images.sort(key=lambda image: (image.sort_order, image.pk))
        return Response({
            'success': True,
            'message': 'Product images uploaded successfully.',
            'images': ProductImageSerializer(
                created_images,
                many=True,
                context={'request': request},
            ).data,
        }, status=status.HTTP_201_CREATED)


class AdminProductImageDetailAPIView(APIView):
    permission_classes = [IsAdminUser]

    def patch(self, request, product_id, image_id):
        try:
            with transaction.atomic():
                product = Product.objects.select_for_update().filter(
                    pk=product_id,
                    is_deleted=False,
                ).first()
                if product is None:
                    return Response({
                        'success': False,
                        'message': 'Product not found.',
                    }, status=status.HTTP_404_NOT_FOUND)

                image = ProductImage.objects.select_for_update().filter(
                    pk=image_id,
                    product=product,
                ).first()
                if image is None:
                    return Response({
                        'success': False,
                        'message': 'Product image not found.',
                    }, status=status.HTTP_404_NOT_FOUND)

                serializer = ProductImageMetadataUpdateSerializer(
                    image,
                    data=request.data,
                    partial=True,
                )
                if not serializer.is_valid():
                    return Response({
                        'success': False,
                        'message': 'Validation failed.',
                        'errors': serializer.errors,
                    }, status=status.HTTP_400_BAD_REQUEST)

                requested_primary = serializer.validated_data.get('is_primary')
                if requested_primary is True:
                    ProductImage.objects.filter(
                        product=product,
                        is_primary=True,
                    ).exclude(pk=image.pk).update(
                        is_primary=False,
                        updated_at=timezone.now(),
                    )
                elif requested_primary is False:
                    other_images = ProductImage.objects.select_for_update().filter(
                        product=product,
                    ).exclude(pk=image.pk).order_by('sort_order', 'id')
                    other_primary_exists = other_images.filter(is_primary=True).exists()
                    fallback = other_images.first()

                    if image.is_primary:
                        ProductImage.objects.filter(pk=image.pk).update(
                            is_primary=False,
                            updated_at=timezone.now(),
                        )
                        image.is_primary = False

                    if not other_primary_exists and fallback is not None:
                        ProductImage.objects.filter(pk=fallback.pk).update(
                            is_primary=True,
                            updated_at=timezone.now(),
                        )

                image = serializer.save()
        except DjangoValidationError as exc:
            errors = getattr(exc, 'message_dict', None) or {'image': exc.messages}
            return Response({
                'success': False,
                'message': 'Validation failed.',
                'errors': errors,
            }, status=status.HTTP_400_BAD_REQUEST)
        except IntegrityError:
            return Response({
                'success': False,
                'message': 'The product image update conflicts with existing image data.',
                'errors': {
                    'non_field_errors': [
                        'The product image update could not be completed.'
                    ],
                },
            }, status=status.HTTP_400_BAD_REQUEST)

        return Response({
            'success': True,
            'message': 'Product image updated successfully.',
            'image': ProductImageSerializer(
                image,
                context={'request': request},
            ).data,
        }, status=status.HTTP_200_OK)

    def delete(self, request, product_id, image_id):
        try:
            with transaction.atomic():
                product = Product.objects.select_for_update().filter(
                    pk=product_id,
                    is_deleted=False,
                ).first()
                if product is None:
                    return Response({
                        'success': False,
                        'message': 'Product not found.',
                    }, status=status.HTTP_404_NOT_FOUND)

                image = ProductImage.objects.select_for_update().filter(
                    pk=image_id,
                    product=product,
                ).first()
                if image is None:
                    return Response({
                        'success': False,
                        'message': 'Product image not found.',
                    }, status=status.HTTP_404_NOT_FOUND)

                if ProductImage.objects.filter(product=product).count() <= 1:
                    return Response({
                        'success': False,
                        'message': 'A product must keep at least one image.',
                        'errors': {
                            'image': [
                                'Upload a replacement image before deleting the last product image.'
                            ],
                        },
                    }, status=status.HTTP_400_BAD_REQUEST)

                storage = image.image.storage
                stored_name = image.image.name
                was_primary = image.is_primary
                using = product._state.db or 'default'
                image.delete(using=using)

                promoted_image = None
                if was_primary:
                    promoted_image = ProductImage.objects.using(using).select_for_update().filter(
                        product_id=product.pk,
                    ).order_by('sort_order', 'id').first()
                    if promoted_image is not None:
                        ProductImage.objects.using(using).filter(
                            pk=promoted_image.pk,
                        ).update(
                            is_primary=True,
                            updated_at=timezone.now(),
                        )

                if stored_name:
                    def delete_unreferenced_file():
                        if ProductImage.objects.using(using).filter(image=stored_name).exists():
                            return
                        try:
                            storage.delete(stored_name)
                        except OSError as exc:
                            # Cleanup happens after commit; report failures without
                            # exposing storage response details or undoing the deletion.
                            logger.warning(
                                "Product image storage cleanup failed after database deletion "
                                "(exception=%s).",
                                type(exc).__name__,
                            )
                            return

                    transaction.on_commit(delete_unreferenced_file, using=using)

        except IntegrityError:
            return Response({
                'success': False,
                'message': 'Product image deletion could not be completed.',
                'errors': {
                    'non_field_errors': [
                        'The product image state could not be updated.'
                    ],
                },
            }, status=status.HTTP_400_BAD_REQUEST)

        return Response({
            'success': True,
            'message': 'Product image deleted successfully.',
            'image': {
                'id': image_id,
                'product_id': product_id,
                'deleted': True,
                'promoted_primary_image_id': promoted_image.pk if promoted_image else None,
            },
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
