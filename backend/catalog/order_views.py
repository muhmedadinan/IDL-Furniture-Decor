from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.permissions import IsAdminUser, IsCustomerUser

from .models import CommerceConfiguration, Order, OrderStatusHistory, Refund
from .order_serializers import (
    AdminCommerceConfigurationSerializer,
    CustomerOrderCancellationSerializer,
    CustomerOrderCheckoutSerializer,
    CustomerOrderSerializer,
    CustomerOrderStatusHistorySerializer,
)
from .services import CommerceConfigurationUnavailable, create_order_from_cart
from .razorpay_services import (
    RazorpayConflict,
    RazorpayRejected,
    RazorpayUnavailable,
    submit_razorpay_refund,
)
from .razorpay_provider import RazorpayConfigurationError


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
    return Order.objects.filter(customer=customer).prefetch_related('items')


class CustomerOrderListCreateAPIView(APIView):
    permission_classes = [IsAuthenticated, IsCustomerUser]

    def get(self, request):
        orders = _customer_orders(request.user)
        return Response({
            'success': True,
            'message': 'Orders retrieved successfully.',
            'orders': CustomerOrderSerializer(orders, many=True).data,
        }, status=status.HTTP_200_OK)

    def post(self, request):
        serializer = CustomerOrderCheckoutSerializer(data=request.data)
        if not serializer.is_valid():
            return _order_error('Invalid checkout request.', serializer.errors)

        try:
            order = create_order_from_cart(
                customer=request.user,
                delivery_address=serializer.validated_data['delivery_address_id'],
                payment_method=serializer.validated_data['payment_method'],
                shipping_amount_inclusive=None,
            )
        except CommerceConfigurationUnavailable:
            return _order_error(
                'Checkout is temporarily unavailable because shipping configuration is missing.',
                http_status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        except DjangoValidationError as exc:
            return _order_error('Unable to place the order.', _validation_errors(exc))
        except IntegrityError:
            return _order_error(
                'The checkout changed concurrently. Please review your cart and retry.',
                http_status=status.HTTP_409_CONFLICT,
            )

        message = (
            'Order placed successfully.'
            if order.payment_method == Order.PaymentMethod.COD
            else 'Order created. Payment is pending.'
        )
        return Response({
            'success': True,
            'message': message,
            'order': CustomerOrderSerializer(order).data,
        }, status=status.HTTP_201_CREATED)


class CustomerOrderDetailAPIView(APIView):
    permission_classes = [IsAuthenticated, IsCustomerUser]

    def get(self, request, order_id):
        order = _customer_orders(request.user).filter(pk=order_id).first()
        if order is None:
            return _order_error('Order not found.', http_status=status.HTTP_404_NOT_FOUND)
        return Response({
            'success': True,
            'message': 'Order retrieved successfully.',
            'order': CustomerOrderSerializer(order).data,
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
        except DjangoValidationError as exc:
            return _order_error('Unable to cancel the order.', _validation_errors(exc))
        except IntegrityError:
            return _order_error(
                'The cancellation changed concurrently. Please retry.',
                http_status=status.HTTP_409_CONFLICT,
            )

        # Cancellation and refund requests are committed before any provider call.
        for refund_id in Refund.objects.filter(
            order=order, status__in=(Refund.Status.REQUESTED, Refund.Status.PROCESSING),
        ).values_list('id', flat=True):
            try:
                submit_razorpay_refund(refund_id=refund_id)
            except (RazorpayConfigurationError, RazorpayConflict, RazorpayRejected, RazorpayUnavailable):
                continue

        return Response({
            'success': True,
            'message': 'Order cancelled successfully.',
            'order': CustomerOrderSerializer(order).data,
        }, status=status.HTTP_200_OK)


class AdminCommerceConfigurationAPIView(APIView):
    permission_classes = [IsAuthenticated, IsAdminUser]

    @staticmethod
    def _get_configuration():
        return CommerceConfiguration.objects.filter(
            pk=CommerceConfiguration.SINGLETON_PK,
        ).first()

    def get(self, request):
        configuration = self._get_configuration()
        if configuration is None:
            return _order_error(
                'Commerce configuration is not initialized.',
                http_status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        return Response({
            'success': True,
            'message': 'Commerce configuration retrieved successfully.',
            'configuration': AdminCommerceConfigurationSerializer(configuration).data,
        }, status=status.HTTP_200_OK)

    def patch(self, request):
        serializer = AdminCommerceConfigurationSerializer(
            data=request.data,
            partial=True,
        )
        if not serializer.is_valid():
            return _order_error('Invalid commerce configuration.', serializer.errors)

        try:
            with transaction.atomic():
                configuration = CommerceConfiguration.objects.select_for_update().filter(
                    pk=CommerceConfiguration.SINGLETON_PK,
                ).first()
                if configuration is None:
                    return _order_error(
                        'Commerce configuration is not initialized.',
                        http_status=status.HTTP_503_SERVICE_UNAVAILABLE,
                    )
                configuration = serializer.update(configuration, serializer.validated_data)
        except DjangoValidationError as exc:
            return _order_error('Invalid commerce configuration.', _validation_errors(exc))
        except IntegrityError:
            return _order_error(
                'The shipping amount could not be saved. Please retry.',
                http_status=status.HTTP_409_CONFLICT,
            )

        return Response({
            'success': True,
            'message': 'Shipping amount updated successfully.',
            'configuration': AdminCommerceConfigurationSerializer(configuration).data,
        }, status=status.HTTP_200_OK)


class CustomerShippingConfigurationAPIView(APIView):
    permission_classes = [IsAuthenticated, IsCustomerUser]

    def get(self, request):
        configuration = CommerceConfiguration.objects.filter(
            pk=CommerceConfiguration.SINGLETON_PK,
        ).only('shipping_amount_inclusive').first()
        if configuration is None:
            return _order_error(
                'Shipping configuration is not initialized.',
                http_status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        return Response({
            'success': True,
            'message': 'Shipping charge retrieved successfully.',
            'shipping_charge': format(configuration.shipping_amount_inclusive, '.2f'),
        }, status=status.HTTP_200_OK)
