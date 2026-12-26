from decimal import Decimal

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.auth.permissions import IsAdminUser, IsCustomerUser
from apps.cart.models import Cart
from apps.products.visibility import is_customer_visible_product
from apps.offers.services import resolve_product_unit_pricing
from apps.orders.services import (
    CommerceConfigurationUnavailable,
    get_order_shipping_amount_inclusive,
)
from common.money import CENT

from .models import Coupon
from .pagination import AdminCouponPagination
from .serializers import AdminCouponSerializer, CustomerCouponPreviewSerializer
from .services import (
    CouponInactive,
    CouponNotEligible,
    CouponNotFound,
    preview_coupon_discount,
)


class CustomerCouponPreviewAPIView(APIView):
    """Validate a coupon against the customer's current cart without mutating state."""

    permission_classes = [IsAuthenticated, IsCustomerUser]

    def post(self, request):
        serializer = CustomerCouponPreviewSerializer(data=request.data)
        if not serializer.is_valid():
            first_error = next(
                (str(messages[0]) for messages in serializer.errors.values() if messages),
                'Enter a valid coupon code.',
            )
            return Response({
                'success': False,
                'message': first_error,
                'errors': serializer.errors,
            }, status=status.HTTP_400_BAD_REQUEST)

        buy_now_item = serializer.validated_data.get('buy_now_item')
        if buy_now_item is not None:
            from apps.products.models import Product

            product = Product.objects.select_related('category').filter(
                pk=buy_now_item['product_id'],
            ).first()
            if product is None or not is_customer_visible_product(product):
                message = 'The selected product is unavailable.'
                return Response({
                    'success': False,
                    'message': message,
                    'errors': {'buy_now_item': [message]},
                }, status=status.HTTP_400_BAD_REQUEST)
            price = resolve_product_unit_pricing([product])[product.pk]
            quantity = buy_now_item['quantity']
            original_subtotal = (price.original_price * quantity).quantize(CENT)
            product_discount_total = (price.product_savings * quantity).quantize(CENT)
            offer_discount_total = (price.offer_discount_per_unit * quantity).quantize(CENT)
            discounted_subtotal = (price.final_unit_price * quantity).quantize(CENT)
        else:
            cart = Cart.objects.filter(customer=request.user).first()
            items = []
            if cart is not None:
                items = [
                    item for item in (
                        cart.items.select_related('product', 'product__category')
                        .order_by('id')
                    )
                    if is_customer_visible_product(item.product)
                ]
            if not items:
                message = 'Add items to your cart before applying a coupon.'
                return Response({
                    'success': False,
                    'message': message,
                    'errors': {'coupon_code': [message]},
                }, status=status.HTTP_400_BAD_REQUEST)

            pricing_by_product_id = resolve_product_unit_pricing(
                [item.product for item in items],
            )
            original_subtotal = Decimal('0.00')
            product_discount_total = Decimal('0.00')
            offer_discount_total = Decimal('0.00')
            discounted_subtotal = Decimal('0.00')
            for item in items:
                price = pricing_by_product_id[item.product_id]
                original_subtotal += price.original_price * item.quantity
                product_discount_total += price.product_savings * item.quantity
                offer_discount_total += price.offer_discount_per_unit * item.quantity
                discounted_subtotal += price.final_unit_price * item.quantity
            original_subtotal = original_subtotal.quantize(CENT)
            product_discount_total = product_discount_total.quantize(CENT)
            offer_discount_total = offer_discount_total.quantize(CENT)
            discounted_subtotal = discounted_subtotal.quantize(CENT)

        try:
            coupon, coupon_discount = preview_coupon_discount(
                code=serializer.validated_data['coupon_code'],
                discounted_product_subtotal=discounted_subtotal,
            )
        except CouponNotFound as exc:
            message = str(exc)
            return Response({
                'success': False,
                'message': message,
                'errors': {'coupon_code': [message]},
            }, status=status.HTTP_404_NOT_FOUND)
        except (CouponInactive, CouponNotEligible) as exc:
            message = str(exc)
            return Response({
                'success': False,
                'message': message,
                'errors': {'coupon_code': [message]},
            }, status=status.HTTP_400_BAD_REQUEST)

        try:
            shipping = get_order_shipping_amount_inclusive()
        except CommerceConfigurationUnavailable:
            return Response({
                'success': False,
                'message': 'Shipping configuration is temporarily unavailable.',
            }, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        estimated_total_before_wallet = (
            discounted_subtotal - coupon_discount + shipping
        ).quantize(CENT)

        return Response({
            'success': True,
            'message': f'Coupon {coupon.code} applied successfully.',
            'coupon': {
                'code': coupon.code,
                'discount_type': coupon.discount_type,
                'discount_value': format(coupon.discount_value, '.2f'),
                'discount_amount': format(coupon_discount, '.2f'),
            },
            'summary': {
                'original_product_subtotal': format(original_subtotal, '.2f'),
                'product_discount_total': format(product_discount_total, '.2f'),
                'offer_discount_total': format(offer_discount_total, '.2f'),
                'discounted_product_subtotal': format(discounted_subtotal, '.2f'),
                'coupon_discount': format(coupon_discount, '.2f'),
                'shipping_amount_inclusive': format(shipping, '.2f'),
                'estimated_total_before_wallet': format(estimated_total_before_wallet, '.2f'),
            },
        }, status=status.HTTP_200_OK)


class AdminCouponListCreateAPIView(APIView):
    permission_classes = [IsAuthenticated, IsAdminUser]

    def get(self, request):
        coupons = Coupon.objects.all()
        search = request.query_params.get('search', '').strip()
        if search:
            coupons = coupons.filter(Q(code__icontains=search))
        selected_status = request.query_params.get('status', '').strip().lower()
        now = timezone.now()
        if selected_status == 'active':
            coupons = coupons.filter(is_active=True).filter(
                Q(valid_from__isnull=True) | Q(valid_from__lte=now),
                Q(valid_until__isnull=True) | Q(valid_until__gt=now),
            )
        elif selected_status == 'inactive':
            coupons = coupons.filter(is_active=False)
        elif selected_status == 'scheduled':
            coupons = coupons.filter(is_active=True, valid_from__gt=now)
        elif selected_status == 'expired':
            coupons = coupons.filter(is_active=True, valid_until__lte=now)
        elif selected_status:
            return Response({
                'success': False,
                'message': 'Coupon status filter is invalid.',
                'errors': {'status': ['Choose active, inactive, scheduled, or expired.']},
            }, status=status.HTTP_400_BAD_REQUEST)
        paginator = AdminCouponPagination()
        page = paginator.paginate_queryset(coupons.order_by('code', 'id'), request, view=self)
        return paginator.get_paginated_response(AdminCouponSerializer(page, many=True).data)

    def post(self, request):
        serializer = AdminCouponSerializer(data=request.data)
        if not serializer.is_valid():
            return Response({
                'success': False, 'message': 'Coupon validation failed.', 'errors': serializer.errors,
            }, status=status.HTTP_400_BAD_REQUEST)
        try:
            with transaction.atomic():
                coupon = serializer.save()
        except IntegrityError:
            return Response({
                'success': False,
                'message': 'A coupon with this code already exists.',
                'errors': {'code': ['Coupon code must be unique.']},
            }, status=status.HTTP_400_BAD_REQUEST)
        return Response({
            'success': True, 'message': 'Coupon created successfully.',
            'coupon': AdminCouponSerializer(coupon).data,
        }, status=status.HTTP_201_CREATED)


class AdminCouponDetailAPIView(APIView):
    permission_classes = [IsAuthenticated, IsAdminUser]

    def get(self, request, coupon_id):
        coupon = Coupon.objects.filter(pk=coupon_id).first()
        if coupon is None:
            return Response({'success': False, 'message': 'Coupon not found.'}, status=status.HTTP_404_NOT_FOUND)
        return Response({'success': True, 'coupon': AdminCouponSerializer(coupon).data})

    def patch(self, request, coupon_id):
        with transaction.atomic():
            coupon = Coupon.objects.select_for_update().filter(pk=coupon_id).first()
            if coupon is None:
                return Response({'success': False, 'message': 'Coupon not found.'}, status=status.HTTP_404_NOT_FOUND)
            serializer = AdminCouponSerializer(coupon, data=request.data, partial=True)
            if not serializer.is_valid():
                return Response({
                    'success': False, 'message': 'Coupon validation failed.', 'errors': serializer.errors,
                }, status=status.HTTP_400_BAD_REQUEST)
            coupon = serializer.save()
        return Response({'success': True, 'message': 'Coupon updated successfully.', 'coupon': AdminCouponSerializer(coupon).data})

    def delete(self, request, coupon_id):
        with transaction.atomic():
            coupon = Coupon.objects.select_for_update().filter(pk=coupon_id).first()
            if coupon is None:
                return Response({'success': False, 'message': 'Coupon not found.'}, status=status.HTTP_404_NOT_FOUND)
            coupon.delete()
        return Response({'success': True, 'message': 'Coupon deleted successfully.'})
