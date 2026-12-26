from rest_framework import serializers

from apps.cart.serializers import reject_unknown_fields
from apps.payments.models import (
    PaymentAttempt,
    PaymentEvent,
    PaymentProviderOperation,
    RazorpayWebhookEvent,
    Refund,
)
from apps.orders.models import Order


def build_reconciliation_reasons(order):
    reasons = []
    if any(event.processing_status == PaymentEvent.ProcessingStatus.RECONCILIATION_REQUIRED
           for event in order.payment_events.all()):
        reasons.append('A captured payment requires manual reconciliation.')
    if any(operation.status in {
        PaymentProviderOperation.Status.UNKNOWN,
        PaymentProviderOperation.Status.RECONCILIATION_REQUIRED,
    } for attempt in order.payment_attempts.all()
            for operation in attempt.provider_operations.all()):
        reasons.append('A provider operation has an unknown or reconciliation-required outcome.')
    if any(operation.status in {
        PaymentProviderOperation.Status.UNKNOWN,
        PaymentProviderOperation.Status.RECONCILIATION_REQUIRED,
    } for refund in order.refunds.all()
            for operation in refund.provider_operations.all()):
        reasons.append('A refund provider operation has an unknown or reconciliation-required outcome.')
    if any(event.status == RazorpayWebhookEvent.Status.RECONCILIATION_REQUIRED
           for event in order.razorpay_webhook_events.all()):
        reasons.append('A webhook event requires manual reconciliation.')
    return reasons


class RazorpayPaymentVerificationSerializer(serializers.Serializer):
    razorpay_order_id = serializers.CharField(max_length=128, trim_whitespace=True)
    razorpay_payment_id = serializers.CharField(max_length=128, trim_whitespace=True)
    razorpay_signature = serializers.RegexField(r'^[0-9a-fA-F]{64}$', max_length=64)

    def validate(self, attrs):
        reject_unknown_fields(self.initial_data, {
            'razorpay_order_id', 'razorpay_payment_id', 'razorpay_signature',
        })
        return attrs


class AdminPaymentOrderListSerializer(serializers.ModelSerializer):
    requires_reconciliation = serializers.SerializerMethodField()
    reconciliation_reasons = serializers.SerializerMethodField()
    customer_name = serializers.CharField(source='customer_name_snapshot', read_only=True)
    provider_order_id = serializers.SerializerMethodField()
    provider_capture_id = serializers.SerializerMethodField()
    cod_collected_by_name = serializers.SerializerMethodField()
    pending_refund_id = serializers.SerializerMethodField()
    can_mark_cod_collected = serializers.SerializerMethodField()

    class Meta:
        model = Order
        fields = (
            'id', 'order_number', 'created_at', 'customer_name',
            'payment_method', 'payment_status',
            'status', 'currency', 'payable_total_inclusive',
            'provider_order_id', 'provider_capture_id',
            'cod_collected_at', 'cod_collected_by_name',
            'pending_refund_id', 'can_mark_cod_collected',
            'requires_reconciliation', 'reconciliation_reasons',
        )

    def get_reconciliation_reasons(self, order):
        return build_reconciliation_reasons(order)

    def get_requires_reconciliation(self, order):
        return bool(build_reconciliation_reasons(order))

    def get_provider_order_id(self, order):
        attempts = list(order.payment_attempts.all())
        for attempt in reversed(attempts):
            if attempt.provider_order_id:
                return attempt.provider_order_id
        return ''

    def get_provider_capture_id(self, order):
        events = list(order.payment_events.all())
        for event in reversed(events):
            if event.provider_capture_id:
                return event.provider_capture_id
        return ''

    def get_cod_collected_by_name(self, order):
        collector = order.cod_collected_by
        if collector is None:
            return ''
        full_name = getattr(collector, 'get_full_name', lambda: '')()
        return (full_name or getattr(collector, 'username', '') or '').strip()

    def get_pending_refund_id(self, order):
        if order.payment_method != Order.PaymentMethod.RAZORPAY:
            return None
        for refund in order.refunds.all():
            if (
                refund.provider == 'razorpay'
                and refund.status in {Refund.Status.REQUESTED, Refund.Status.PROCESSING}
            ):
                return refund.pk
        return None

    def get_can_mark_cod_collected(self, order):
        return (
            order.payment_method == Order.PaymentMethod.COD
            and order.payment_status == Order.PaymentStatus.PENDING
            and order.status in {Order.Status.OUT_FOR_DELIVERY, Order.Status.DELIVERED}
        )


class AdminPaymentAttemptSerializer(serializers.ModelSerializer):
    class Meta:
        model = PaymentAttempt
        fields = ('id', 'provider', 'attempt_number', 'provider_order_id', 'amount', 'currency', 'status', 'created_at', 'updated_at')


class AdminPaymentEventSerializer(serializers.ModelSerializer):
    attempt_id = serializers.IntegerField(read_only=True)

    class Meta:
        model = PaymentEvent
        fields = ('id', 'provider', 'provider_event_id', 'provider_capture_id', 'amount', 'currency', 'captured_at', 'processing_status', 'received_at', 'attempt_id')


class AdminRefundSerializer(serializers.ModelSerializer):
    payment_event_id = serializers.IntegerField(read_only=True)

    class Meta:
        model = Refund
        fields = ('id', 'provider', 'provider_refund_id', 'amount', 'currency', 'status', 'reason_code', 'created_at', 'updated_at', 'completed_at', 'payment_event_id')


class AdminProviderOperationSerializer(serializers.ModelSerializer):
    payment_attempt_id = serializers.IntegerField(read_only=True)
    refund_id = serializers.IntegerField(read_only=True)

    class Meta:
        model = PaymentProviderOperation
        fields = ('id', 'operation_type', 'status', 'provider_reference_id', 'attempt_count', 'safe_error_code', 'created_at', 'updated_at', 'payment_attempt_id', 'refund_id')


class AdminWebhookEventSerializer(serializers.ModelSerializer):
    attempt_id = serializers.IntegerField(read_only=True)
    payment_event_id = serializers.IntegerField(read_only=True)
    refund_id = serializers.IntegerField(read_only=True)

    class Meta:
        model = RazorpayWebhookEvent
        fields = ('id', 'provider_event_id', 'event_type', 'provider_payment_id', 'provider_order_id', 'provider_refund_id', 'amount_paise', 'currency', 'occurred_at', 'status', 'processing_attempt_count', 'safe_error_code', 'received_at', 'processed_at', 'attempt_id', 'payment_event_id', 'refund_id')


class AdminPaymentOrderDetailSerializer(AdminPaymentOrderListSerializer):
    payment_attempts = AdminPaymentAttemptSerializer(many=True, read_only=True)
    payment_events = AdminPaymentEventSerializer(many=True, read_only=True)
    refunds = AdminRefundSerializer(many=True, read_only=True)
    provider_operations = serializers.SerializerMethodField()
    webhook_events = AdminWebhookEventSerializer(source='razorpay_webhook_events', many=True, read_only=True)

    class Meta(AdminPaymentOrderListSerializer.Meta):
        fields = AdminPaymentOrderListSerializer.Meta.fields + (
            'payment_attempts', 'payment_events', 'refunds', 'provider_operations', 'webhook_events',
        )

    def get_provider_operations(self, order):
        operations = [
            operation
            for attempt in order.payment_attempts.all()
            for operation in attempt.provider_operations.all()
        ]
        operations.extend(
            operation
            for refund in order.refunds.all()
            for operation in refund.provider_operations.all()
        )
        return AdminProviderOperationSerializer(operations, many=True).data
