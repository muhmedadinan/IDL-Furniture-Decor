from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.db.models import Q
from rest_framework import serializers
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.auth.permissions import IsAdminUser
from apps.products.models import Product
from apps.orders.models import Order


class AdminInventoryPagination(PageNumberPagination):
    page_size = 10
    page_size_query_param = 'page_size'
    max_page_size = 100


class AdminStockAdjustmentSerializer(serializers.Serializer):
    product_id = serializers.IntegerField(min_value=1)
    delta = serializers.IntegerField()
    reason = serializers.CharField(max_length=500, trim_whitespace=True)

    def validate(self, attrs):
        errors = {}
        if attrs['delta'] == 0:
            errors['delta'] = 'Enter a non-zero stock change.'
        if not attrs['reason']:
            errors['reason'] = 'A reason is required.'
        if errors:
            raise serializers.ValidationError(errors)
        return attrs


class AdminInventoryListAPIView(APIView):
    permission_classes = [IsAuthenticated, IsAdminUser]

    def get(self, request):
        products = Product.objects.filter(is_deleted=False).with_available_stock().select_related('category')
        search = request.query_params.get('search', '').strip()
        if search:
            products = products.filter(Q(name__icontains=search) | Q(slug__icontains=search) | Q(category__name__icontains=search))
        stock_filter = request.query_params.get('status', '').strip()
        if stock_filter == 'out_of_stock':
            products = products.filter(_available_stock__lte=0)
        elif stock_filter == 'low_stock':
            products = products.filter(_available_stock__gt=0, _available_stock__lte=5)
        paginator = AdminInventoryPagination()
        page = paginator.paginate_queryset(products.order_by('name', 'id'), request, view=self)
        return Response({
            'success': True,
            'count': paginator.page.paginator.count,
            'page': paginator.page.number,
            'page_size': paginator.get_page_size(request),
            'total_pages': paginator.page.paginator.num_pages,
            'next': paginator.get_next_link(),
            'previous': paginator.get_previous_link(),
            'items': [{
            'id': product.pk,
            'name': product.name,
            'sku': product.slug,
            'category': product.category.name,
            'stock_quantity': product.stock_quantity,
            'available_stock': product.available_stock,
            'quarantined_quantity': product.quarantined_quantity,
            'non_saleable_quantity': product.non_saleable_quantity,
            'status': 'out_of_stock' if product.available_stock <= 0 else ('low_stock' if product.available_stock <= 5 else 'in_stock'),
            } for product in page],
        })

    def post(self, request):
        serializer = AdminStockAdjustmentSerializer(data=request.data)
        if not serializer.is_valid():
            return Response({'success': False, 'message': 'Stock adjustment is invalid.', 'errors': serializer.errors}, status=400)
        values = serializer.validated_data
        if values['delta'] == 0 or not values['reason']:
            return Response({'success': False, 'message': 'Stock adjustment is invalid.', 'errors': {'delta': ['Enter a non-zero stock change.'], 'reason': ['A reason is required.']}}, status=400)
        with transaction.atomic():
            product = Product.objects.select_for_update().filter(pk=values['product_id'], is_deleted=False).first()
            if product is None:
                return Response({'success': False, 'message': 'Product not found.'}, status=404)
            product.stock_quantity += values['delta']
            product._inventory_actor = request.user
            try:
                product.save(update_fields={'stock_quantity', 'updated_at'})
            except DjangoValidationError as exc:
                return Response({'success': False, 'message': 'Stock adjustment was rejected.', 'errors': getattr(exc, 'message_dict', {'stock_quantity': exc.messages})}, status=400)
        return Response({'success': True, 'message': 'Stock updated.', 'item': {'id': product.pk, 'stock_quantity': product.stock_quantity, 'available_stock': product.available_stock}})
