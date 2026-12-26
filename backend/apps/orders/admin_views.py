from decimal import Decimal, ROUND_HALF_EVEN
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError
from django.db.models import CharField, Q
from django.db.models.functions import Cast
from rest_framework import serializers, status
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.auth.permissions import IsAdminUser
from apps.cart.serializers import reject_unknown_fields
from apps.orders.models import Order, OrderStatusHistory


CENT = Decimal('0.01')
ADMIN_FULFILLMENT_TARGETS = (
    Order.Status.PROCESSING,
    Order.Status.SHIPPED,
    Order.Status.OUT_FOR_DELIVERY,
    Order.Status.DELIVERED,
)


def _money(value):
    return format(value.quantize(CENT, rounding=ROUND_HALF_EVEN), '.2f')


def _allowed_admin_fulfillment_transitions(order):
    allowed = Order.TRANSITIONS.get(order.status, set())
    return [
        target.value
        for target in ADMIN_FULFILLMENT_TARGETS
        if target in allowed
    ]


def _serialize_admin_order(order, *, include_detail=False, request=None):
    items = list(order.items.all())
    original_subtotal = sum(
        (item.original_unit_price_inclusive * item.quantity for item in items),
        Decimal('0.00'),
    )
    product_discount = max(original_subtotal - order.items_subtotal_inclusive, Decimal('0.00'))
    final_order_amount = max(
        order.items_subtotal_inclusive
        + order.shipping_amount_inclusive
        - order.coupon_discount_inclusive,
        Decimal('0.00'),
    )
    def _item_image(item):
        product = getattr(item, 'product', None)
        if product is None:
            return ''
        images = list(product.images.all())
        image = next((img for img in images if img.is_primary), images[0] if images else None)
        if not image or not image.image:
            return ''
        try:
            url = image.image.url
        except ValueError:
            return ''
        return request.build_absolute_uri(url) if request else url

    data = {
        'id': order.pk,
        'order_number': str(order.order_number),
        'customer': order.customer_name_snapshot,
        'item_count': sum(item.quantity for item in items),
        'items': [{
            'id': item.pk,
            'product': item.product_name_snapshot,
            'product_image': _item_image(item),
            'quantity': item.quantity,
            'original_unit_price_inclusive': _money(item.original_unit_price_inclusive),
            'discount_percentage_snapshot': _money(item.discount_percentage_snapshot),
            'unit_price_inclusive': _money(item.unit_price_inclusive),
            'line_total_inclusive': _money(item.line_total_inclusive),
        } for item in items],
        'total': _money(order.payable_total_inclusive),
        'wallet_contribution': _money(order.wallet_amount_inclusive),
        'payment_method': order.payment_method,
        'payment_status': order.payment_status,
        'status': order.status,
        'allowed_transitions': _allowed_admin_fulfillment_transitions(order),
        'created_at': order.created_at.isoformat(),
    }
    if include_detail:
        history = OrderStatusHistory.objects.filter(order=order).order_by('created_at', 'id')
        data.update({
            'customer_mobile': order.customer_mobile_snapshot,
            'delivery_address_line_1': order.delivery_address_line_1_snapshot,
            'delivery_address_line_2': order.delivery_address_line_2_snapshot,
            'delivery_city': order.delivery_city_snapshot,
            'delivery_state': order.delivery_state_snapshot,
            'delivery_postal_code': order.delivery_postal_code_snapshot,
            'delivery_country': order.delivery_country_snapshot,
            'currency': order.currency,
            'original_items_subtotal_inclusive': _money(original_subtotal),
            'product_discount_inclusive': _money(product_discount),
            'items_subtotal_inclusive': _money(order.items_subtotal_inclusive),
            'coupon_code': order.coupon_code_snapshot,
            'coupon_discount_inclusive': _money(order.coupon_discount_inclusive),
            'shipping_amount_inclusive': _money(order.shipping_amount_inclusive),
            'final_order_amount_inclusive': _money(final_order_amount),
            'wallet_amount_inclusive': _money(order.wallet_amount_inclusive),
            'payable_total_inclusive': _money(order.payable_total_inclusive),
            'cancellation_reason': order.cancellation_reason,
            'status_history': [{
                'id': entry.pk,
                'previous_status': entry.previous_status,
                'new_status': entry.new_status,
                'actor_type': entry.actor_type,
                'reason': entry.reason,
                'created_at': entry.created_at.isoformat(),
            } for entry in history],
        })
    return data


class AdminOrderStatusTransitionSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=[(s.value, s.label) for s in ADMIN_FULFILLMENT_TARGETS])
    idempotency_key = serializers.UUIDField()
    reason = serializers.CharField(
        required=False,
        allow_blank=True,
        max_length=500,
        trim_whitespace=True,
    )

    def validate(self, attrs):
        reject_unknown_fields(self.initial_data, {'status', 'idempotency_key', 'reason'})
        attrs['reason'] = attrs.get('reason', '').strip()
        return attrs


class AdminOrderPagination(PageNumberPagination):
    page_size = 10
    page_size_query_param = 'page_size'
    max_page_size = 100


class AdminOrderListAPIView(APIView):
    permission_classes = [IsAuthenticated, IsAdminUser]

    def get(self, request):
        orders = Order.objects.prefetch_related('items__product__images').select_related('customer').annotate(
            order_number_text=Cast('order_number', output_field=CharField()),
        )
        search = request.query_params.get('search', '').strip()
        if search:
            orders = orders.filter(
                Q(order_number_text__icontains=search)
                | Q(customer_name_snapshot__icontains=search)
                | Q(items__product_name_snapshot__icontains=search)
            ).distinct()
        selected_status = request.query_params.get('status', '').strip()
        if selected_status:
            orders = orders.filter(status=selected_status)
        paginator = AdminOrderPagination()
        page = paginator.paginate_queryset(orders.order_by('-created_at', '-id'), request, view=self)
        data = [_serialize_admin_order(order, request=request) for order in page]
        return Response({
            'success': True,
            'count': paginator.page.paginator.count,
            'page': paginator.page.number,
            'page_size': paginator.get_page_size(request),
            'total_pages': paginator.page.paginator.num_pages,
            'next': paginator.get_next_link(),
            'previous': paginator.get_previous_link(),
            'orders': data,
        })


class AdminOrderDetailAPIView(APIView):
    permission_classes = [IsAuthenticated, IsAdminUser]

    def get(self, request, order_id):
        order = Order.objects.prefetch_related('items__product__images').select_related('customer').filter(
            pk=order_id,
        ).first()
        if order is None:
            return Response(
                {'success': False, 'message': 'Order not found.'},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response({
            'success': True,
            'order': _serialize_admin_order(order, include_detail=True, request=request),
        }, status=status.HTTP_200_OK)


class AdminOrderStatusTransitionAPIView(APIView):
    permission_classes = [IsAuthenticated, IsAdminUser]

    def post(self, request, order_id):
        serializer = AdminOrderStatusTransitionSerializer(data=request.data)
        if not serializer.is_valid():
            return Response({
                'success': False,
                'message': 'Invalid status transition request.',
                'errors': serializer.errors,
            }, status=status.HTTP_400_BAD_REQUEST)

        order = Order.objects.filter(pk=order_id).first()
        if order is None:
            return Response(
                {'success': False, 'message': 'Order not found.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        try:
            updated = order.transition_to(
                serializer.validated_data['status'],
                actor=request.user,
                reason=serializer.validated_data['reason'],
                idempotency_key=serializer.validated_data['idempotency_key'],
            )
        except DjangoValidationError as exc:
            errors = exc.message_dict if getattr(exc, 'message_dict', None) else {'status': exc.messages}
            message = next(
                (str(msgs[0]) for msgs in errors.values() if msgs),
                'Order status could not be updated.',
            )
            return Response({
                'success': False,
                'message': message,
                'errors': errors,
            }, status=status.HTTP_400_BAD_REQUEST)
        except IntegrityError:
            return Response({
                'success': False,
                'message': 'The order changed concurrently. Please retry.',
            }, status=status.HTTP_409_CONFLICT)

        updated = Order.objects.prefetch_related('items__product__images').select_related('customer').get(pk=updated.pk)
        return Response({
            'success': True,
            'message': f'Order marked as {updated.get_status_display()}.',
            'order': _serialize_admin_order(updated, include_detail=True, request=request),
        }, status=status.HTTP_200_OK)
