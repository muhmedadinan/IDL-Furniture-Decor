from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.auth.permissions import IsCustomerUser
from apps.orders.models import Order, OrderStatusHistory
from apps.orders.serializers import (
    CustomerOrderCancellationSerializer,
    CustomerOrderSerializer,
    CustomerOrderStatusHistorySerializer,
)
from apps.orders.services import CancellationRefundConflict


def _order_error(message, errors=None, http_status=status.HTTP_400_BAD_REQUEST):
    body = {'success': False, 'message': message}
    if errors is not None:
        body['errors'] = errors
    return Response(body, status=http_status)


def _validation_errors(exc):
    if getattr(exc, 'message_dict', None):
        return exc.message_dict
    return {'order': exc.messages}


def _customer_orders(customer):
    return (
        Order.objects.filter(customer=customer)
        .select_related('return_request')
        .prefetch_related('items__product__images')
    )


class CustomerOrderListAPIView(APIView):
    permission_classes = [IsAuthenticated, IsCustomerUser]

    def get(self, request):
        orders = _customer_orders(request.user)
        return Response({
            'success': True,
            'message': 'Orders retrieved successfully.',
            'orders': CustomerOrderSerializer(
                orders, many=True, context={'request': request},
            ).data,
        }, status=status.HTTP_200_OK)


class CustomerOrderDetailAPIView(APIView):
    permission_classes = [IsAuthenticated, IsCustomerUser]

    def get(self, request, order_id):
        order = _customer_orders(request.user).filter(pk=order_id).first()
        if order is None:
            return _order_error('Order not found.', http_status=status.HTTP_404_NOT_FOUND)
        return Response({
            'success': True,
            'message': 'Order retrieved successfully.',
            'order': CustomerOrderSerializer(order, context={'request': request}).data,
        }, status=status.HTTP_200_OK)


class CustomerOrderHistoryAPIView(APIView):
    permission_classes = [IsAuthenticated, IsCustomerUser]

    def get(self, request, order_id):
        owns_order = Order.objects.filter(pk=order_id, customer=request.user).exists()
        if not owns_order:
            return _order_error('Order not found.', http_status=status.HTTP_404_NOT_FOUND)
        history = OrderStatusHistory.objects.filter(order_id=order_id).order_by(
            'created_at', 'id',
        )
        return Response({
            'success': True,
            'message': 'Order status history retrieved successfully.',
            'history': CustomerOrderStatusHistorySerializer(history, many=True).data,
        }, status=status.HTTP_200_OK)


class CustomerOrderCancellationAPIView(APIView):
    permission_classes = [IsAuthenticated, IsCustomerUser]

    def post(self, request, order_id):
        serializer = CustomerOrderCancellationSerializer(data=request.data)
        if not serializer.is_valid():
            return _order_error('Invalid cancellation request.', serializer.errors)

        order = Order.objects.filter(customer=request.user, pk=order_id).first()
        if order is None:
            return _order_error('Order not found.', http_status=status.HTTP_404_NOT_FOUND)

        data = serializer.validated_data
        reason = data['reason']
        if data['explanation']:
            reason = f"{reason}\nExplanation: {data['explanation']}"
        try:
            order = order.transition_to(
                Order.Status.CANCELLED,
                actor=request.user,
                reason=reason,
                idempotency_key=data['idempotency_key'],
                source=OrderStatusHistory.ActorType.CUSTOMER,
            )
        except CancellationRefundConflict as exc:
            return _order_error(
                'The cancellation refund is blocked pending provider reconciliation. Please retry afterward.',
                _validation_errors(exc),
                http_status=status.HTTP_409_CONFLICT,
            )
        except DjangoValidationError as exc:
            return _order_error('Unable to cancel the order.', _validation_errors(exc))
        except IntegrityError:
            return _order_error(
                'The cancellation changed concurrently. Please retry.',
                http_status=status.HTTP_409_CONFLICT,
            )

        return Response({
            'success': True,
            'message': 'Order cancelled successfully.',
            'order': CustomerOrderSerializer(order).data,
        }, status=status.HTTP_200_OK)
