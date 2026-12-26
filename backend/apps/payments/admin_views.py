from uuid import UUID

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import CharField, Q
from django.db.models.functions import Cast
from rest_framework import serializers, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.auth.permissions import IsAdminUser
from apps.cart.serializers import reject_unknown_fields
from apps.payments.models import (
    PaymentAttempt,
    PaymentEvent,
    PaymentProviderOperation,
    RazorpayWebhookEvent,
    Refund,
)
from apps.orders.models import Order
from apps.payments.pagination import AdminPaymentPagination
from apps.payments.razorpay_serializers import (
    AdminPaymentOrderDetailSerializer,
    AdminPaymentOrderListSerializer,
)


SUPPORTED_PAYMENT_METHODS = (
    Order.PaymentMethod.RAZORPAY,
    Order.PaymentMethod.COD,
    Order.PaymentMethod.WALLET,
)

STATUS_FIELDS = {
    'payment': ('payment_status', set(Order.PaymentStatus.values)),
    'attempt': ('payment_attempts__status', set(PaymentAttempt.Status.values)),
    'capture': ('payment_events__processing_status', set(PaymentEvent.ProcessingStatus.values)),
    'refund': ('refunds__status', set(Refund.Status.values)),
    'operation': ('provider_operation_status', set(PaymentProviderOperation.Status.values)),
    'webhook': ('razorpay_webhook_events__status', set(RazorpayWebhookEvent.Status.values)),
}


class AdminCODCollectionSerializer(serializers.Serializer):
    idempotency_key = serializers.UUIDField()

    def validate(self, attrs):
        reject_unknown_fields(self.initial_data, {'idempotency_key'})
        return attrs


class AdminPaymentOrderListAPIView(APIView):
    permission_classes = [IsAuthenticated, IsAdminUser]

    def get(self, request):
        orders = Order.objects.filter(
            payment_method__in=SUPPORTED_PAYMENT_METHODS,
        ).select_related(
            'cod_collected_by',
        ).prefetch_related(
            'payment_attempts',
            'payment_attempts__provider_operations',
            'payment_events',
            'refunds',
            'refunds__provider_operations',
            'razorpay_webhook_events',
        ).order_by('-created_at', '-id')

        payment_method = request.query_params.get('payment_method', '').strip().lower()
        if payment_method:
            if payment_method not in SUPPORTED_PAYMENT_METHODS:
                return Response({
                    'success': False,
                    'message': 'Select a valid payment method.',
                    'errors': {'payment_method': ['Use razorpay, cod, or wallet.']},
                }, status=status.HTTP_400_BAD_REQUEST)
            orders = orders.filter(payment_method=payment_method)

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

        search = request.query_params.get('search', '').strip()
        if search:
            orders = orders.annotate(
                order_number_text=Cast('order_number', output_field=CharField()),
                order_id_text=Cast('id', output_field=CharField()),
            ).filter(
                Q(order_number_text__icontains=search)
                | Q(order_id_text__icontains=search)
                | Q(customer_name_snapshot__icontains=search)
                | Q(payment_attempts__provider_order_id__icontains=search)
                | Q(payment_events__provider_capture_id__icontains=search)
            )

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
            payment_method__in=SUPPORTED_PAYMENT_METHODS,
        ).select_related(
            'cod_collected_by',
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


class AdminCODCollectionAPIView(APIView):
    permission_classes = [IsAuthenticated, IsAdminUser]

    def post(self, request, order_id):
        serializer = AdminCODCollectionSerializer(data=request.data)
        if not serializer.is_valid():
            return Response({
                'success': False,
                'message': 'Invalid COD collection request.',
                'errors': serializer.errors,
            }, status=status.HTTP_400_BAD_REQUEST)

        order = Order.objects.filter(pk=order_id).first()
        if order is None:
            return Response({
                'success': False,
                'message': 'Order not found.',
            }, status=status.HTTP_404_NOT_FOUND)

        try:
            updated = order.record_cod_collection(
                actor=request.user,
                idempotency_key=serializer.validated_data['idempotency_key'],
            )
        except DjangoValidationError as exc:
            errors = exc.message_dict if getattr(exc, 'message_dict', None) else {'payment': exc.messages}
            first_message = next(
                (str(messages[0]) for messages in errors.values() if messages),
                'COD collection could not be recorded.',
            )
            return Response({
                'success': False,
                'message': first_message,
                'errors': errors,
            }, status=status.HTTP_409_CONFLICT)

        refreshed = AdminPaymentOrderDetailAPIView.get_order(updated.pk)
        return Response({
            'success': True,
            'message': 'COD collection verified and recorded.',
            'payment': AdminPaymentOrderDetailSerializer(refreshed).data,
        }, status=status.HTTP_200_OK)
