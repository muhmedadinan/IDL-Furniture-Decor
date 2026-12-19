from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError
from rest_framework import status
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.permissions import IsAdminUser, IsCustomerUser
from catalog.services import CommerceConfigurationUnavailable
from orders.models import CustomerRefundRequest, Order, OrderStatusHistory
from orders.serializers import (
    AdminCustomerRefundRequestSerializer,
    AdminCustomerRefundRejectionSerializer,
    CustomerOrderCancellationSerializer,
    CustomerOrderCheckoutSerializer,
    CustomerOrderSerializer,
    CustomerOrderStatusHistorySerializer,
)
from orders.services import create_order_from_cart, decide_customer_refund_request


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

        return Response({
            'success': True,
            'message': 'Order cancelled successfully.',
            'order': CustomerOrderSerializer(order).data,
        }, status=status.HTTP_200_OK)


class AdminCustomerRefundRequestPagination(PageNumberPagination):
    page_size = 20
    page_size_query_param = 'page_size'
    max_page_size = 100


class AdminCustomerRefundRequestListAPIView(APIView):
    permission_classes = [IsAuthenticated, IsAdminUser]

    def get(self, request):
        requests = CustomerRefundRequest.objects.select_related(
            'order', 'customer', 'decided_by',
        ).order_by('-requested_at', '-id')
        paginator = AdminCustomerRefundRequestPagination()
        page = paginator.paginate_queryset(requests, request, view=self)
        return Response({
            'success': True,
            'message': 'Customer refund requests retrieved successfully.',
            'count': paginator.page.paginator.count,
            'page': paginator.page.number,
            'page_size': paginator.get_page_size(request),
            'total_pages': paginator.page.paginator.num_pages,
            'next': paginator.get_next_link(),
            'previous': paginator.get_previous_link(),
            'refund_requests': AdminCustomerRefundRequestSerializer(page, many=True).data,
        }, status=status.HTTP_200_OK)


class AdminCustomerRefundRequestDecisionAPIView(APIView):
    permission_classes = [IsAuthenticated, IsAdminUser]
    decision = None

    def post(self, request, request_id):
        rejection_reason = ''
        if self.decision == CustomerRefundRequest.Status.REJECTED:
            serializer = AdminCustomerRefundRejectionSerializer(data=request.data)
            if not serializer.is_valid():
                return _order_error('A rejection reason is required.', serializer.errors)
            rejection_reason = serializer.validated_data['rejection_reason']
        elif request.data:
            return _order_error(
                'Approval requests do not accept client-supplied refund data.',
                http_status=status.HTTP_400_BAD_REQUEST,
            )

        if not CustomerRefundRequest.objects.filter(pk=request_id).exists():
            return _order_error('Refund request not found.', http_status=status.HTTP_404_NOT_FOUND)
        try:
            refund_request = decide_customer_refund_request(
                request_id=request_id,
                actor=request.user,
                decision=self.decision,
                rejection_reason=rejection_reason,
            )
        except DjangoValidationError as exc:
            return _order_error(
                'The refund request could not be decided.',
                _validation_errors(exc),
                status.HTTP_409_CONFLICT,
            )
        except IntegrityError:
            return _order_error(
                'The refund request changed concurrently. Please retry.',
                http_status=status.HTTP_409_CONFLICT,
            )
        return Response({
            'success': True,
            'message': (
                'Refund request approved. Wallet credit is not part of this operation.'
                if self.decision == CustomerRefundRequest.Status.APPROVED
                else 'Refund request rejected.'
            ),
            'refund_request': AdminCustomerRefundRequestSerializer(refund_request).data,
        }, status=status.HTTP_200_OK)


class AdminApproveCustomerRefundRequestAPIView(AdminCustomerRefundRequestDecisionAPIView):
    decision = CustomerRefundRequest.Status.APPROVED


class AdminRejectCustomerRefundRequestAPIView(AdminCustomerRefundRequestDecisionAPIView):
    decision = CustomerRefundRequest.Status.REJECTED
