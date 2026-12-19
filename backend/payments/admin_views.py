from uuid import UUID

from django.db.models import Q
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.permissions import IsAdminUser
from payments.models import (
    PaymentAttempt,
    PaymentEvent,
    PaymentProviderOperation,
    RazorpayWebhookEvent,
    Refund,
)
from orders.models import Order
from payments.pagination import AdminPaymentPagination
from payments.razorpay_serializers import (
    AdminPaymentOrderDetailSerializer,
    AdminPaymentOrderListSerializer,
)


STATUS_FIELDS = {
    'payment': ('payment_status', set(Order.PaymentStatus.values)),
    'attempt': ('payment_attempts__status', set(PaymentAttempt.Status.values)),
    'capture': ('payment_events__processing_status', set(PaymentEvent.ProcessingStatus.values)),
    'refund': ('refunds__status', set(Refund.Status.values)),
    'operation': ('provider_operation_status', set(PaymentProviderOperation.Status.values)),
    'webhook': ('razorpay_webhook_events__status', set(RazorpayWebhookEvent.Status.values)),
}


class AdminPaymentOrderListAPIView(APIView):
    permission_classes = [IsAuthenticated, IsAdminUser]

    def get(self, request):
        orders = Order.objects.filter(
            payment_method=Order.PaymentMethod.RAZORPAY,
        ).prefetch_related(
            'payment_attempts',
            'payment_attempts__provider_operations',
            'payment_events',
            'refunds',
            'refunds__provider_operations',
            'razorpay_webhook_events',
        ).order_by('-created_at', '-id')

        order_number = request.query_params.get('order_number', '').strip()
        if order_number:
            try:
                order_number = UUID(order_number)
            except (ValueError, TypeError, AttributeError):
                return Response({
                    'success': False,
                    'message': 'Enter a valid order number.',
                    'errors': {'order_number': ['Enter a valid order number.']},
                }, status=status.HTTP_400_BAD_REQUEST)
            orders = orders.filter(order_number=order_number)

        status_type = request.query_params.get('status_type', '').strip()
        status_value = request.query_params.get('status', '').strip()
        if bool(status_type) != bool(status_value):
            return self._invalid_status()
        if status_type:
            if status_type not in STATUS_FIELDS:
                return self._invalid_status()
            field, allowed_values = STATUS_FIELDS[status_type]
            if status_value not in allowed_values:
                return self._invalid_status()
            if status_type == 'operation':
                orders = orders.filter(
                    Q(payment_attempts__provider_operations__status=status_value)
                    | Q(refunds__provider_operations__status=status_value)
                )
            else:
                orders = orders.filter(**{field: status_value})

        reconciliation = request.query_params.get('requires_reconciliation', '').strip().lower()
        if reconciliation in {'true', '1'}:
            orders = orders.filter(
                Q(payment_events__processing_status=PaymentEvent.ProcessingStatus.RECONCILIATION_REQUIRED)
                | Q(payment_attempts__provider_operations__status__in=[
                    PaymentProviderOperation.Status.UNKNOWN,
                    PaymentProviderOperation.Status.RECONCILIATION_REQUIRED,
                ])
                | Q(refunds__provider_operations__status__in=[
                    PaymentProviderOperation.Status.UNKNOWN,
                    PaymentProviderOperation.Status.RECONCILIATION_REQUIRED,
                ])
                | Q(razorpay_webhook_events__status=RazorpayWebhookEvent.Status.RECONCILIATION_REQUIRED)
            )
        elif reconciliation in {'false', '0'}:
            orders = orders.exclude(
                Q(payment_events__processing_status=PaymentEvent.ProcessingStatus.RECONCILIATION_REQUIRED)
                | Q(payment_attempts__provider_operations__status__in=[
                    PaymentProviderOperation.Status.UNKNOWN,
                    PaymentProviderOperation.Status.RECONCILIATION_REQUIRED,
                ])
                | Q(refunds__provider_operations__status__in=[
                    PaymentProviderOperation.Status.UNKNOWN,
                    PaymentProviderOperation.Status.RECONCILIATION_REQUIRED,
                ])
                | Q(razorpay_webhook_events__status=RazorpayWebhookEvent.Status.RECONCILIATION_REQUIRED)
            )
        elif reconciliation:
            return Response({
                'success': False,
                'message': 'Use true or false for requires_reconciliation.',
                'errors': {'requires_reconciliation': ['Use true or false.']},
            }, status=status.HTTP_400_BAD_REQUEST)

        paginator = AdminPaymentPagination()
        page = paginator.paginate_queryset(orders.distinct(), request, view=self)
        data = AdminPaymentOrderListSerializer(page, many=True).data
        return paginator.get_paginated_response(data)

    @staticmethod
    def _invalid_status():
        return Response({
            'success': False,
            'message': 'The requested payment status filter is invalid.',
            'errors': {'status': ['Provide a valid status_type and matching status value.']},
        }, status=status.HTTP_400_BAD_REQUEST)


class AdminPaymentOrderDetailAPIView(APIView):
    permission_classes = [IsAuthenticated, IsAdminUser]

    @staticmethod
    def get_order(order_id):
        return Order.objects.filter(
            pk=order_id,
            payment_method=Order.PaymentMethod.RAZORPAY,
        ).prefetch_related(
            'payment_attempts',
            'payment_attempts__provider_operations',
            'payment_events',
            'refunds',
            'refunds__provider_operations',
            'razorpay_webhook_events',
        ).first()

    def get(self, request, order_id):
        order = self.get_order(order_id)
        if order is None:
            return Response({
                'success': False,
                'message': 'Payment record not found.',
            }, status=status.HTTP_404_NOT_FOUND)
        return Response({
            'success': True,
            'message': 'Payment record retrieved successfully.',
            'payment': AdminPaymentOrderDetailSerializer(order).data,
        }, status=status.HTTP_200_OK)
