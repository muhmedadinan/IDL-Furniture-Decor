import json

from django.core.exceptions import ValidationError as DjangoValidationError
from django.http import JsonResponse
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.auth.permissions import IsAdminUser, IsCustomerUser
from apps.payments.models import RazorpayWebhookEvent, Refund
from apps.orders.serializers import CustomerOrderSerializer
from apps.checkout.models import CheckoutIntent
from apps.orders.models import Order
from apps.payments.razorpay_provider import RazorpayConfigurationError
from apps.payments.razorpay_serializers import RazorpayPaymentVerificationSerializer
from apps.payments.razorpay_services import (
    RazorpayConflict,
    RazorpayRejected,
    RazorpayUnavailable,
    create_razorpay_order,
    create_razorpay_order_for_intent,
    receive_razorpay_webhook,
    reconcile_razorpay_refund,
    submit_razorpay_refund,
    verify_razorpay_payment,
    verify_razorpay_intent_payment,
    verify_webhook_signature,
)


def _failure(message, errors=None, code=status.HTTP_400_BAD_REQUEST):
    data = {'success': False, 'message': message}
    if errors is not None:
        data['errors'] = errors
    return Response(data, status=code)


def _errors(exc):
    return exc.message_dict if getattr(exc, 'message_dict', None) else {'payment': exc.messages}


class CustomerRazorpayOrderAPIView(APIView):
    permission_classes = [IsAuthenticated, IsCustomerUser]
    throttle_scope = 'razorpay_order_create'

    def post(self, request, order_id):
        if request.data:
            return _failure('This endpoint does not accept request fields.')
        try:
            checkout = create_razorpay_order(order_id=order_id, customer=request.user)
        except Order.DoesNotExist:
            return _failure('Order not found.', code=status.HTTP_404_NOT_FOUND)
        except RazorpayConfigurationError:
            return _failure('Online payments are temporarily unavailable.', code=status.HTTP_503_SERVICE_UNAVAILABLE)
        except DjangoValidationError as exc:
            return _failure('This order is not eligible for payment.', _errors(exc), status.HTTP_409_CONFLICT)
        except RazorpayConflict:
            return _failure('Payment setup requires reconciliation.', code=status.HTTP_409_CONFLICT)
        except RazorpayUnavailable:
            return _failure('Payment setup is being reconciled. Please retry shortly.', code=status.HTTP_503_SERVICE_UNAVAILABLE)
        except RazorpayRejected:
            return _failure('The provider could not create checkout.', code=status.HTTP_502_BAD_GATEWAY)
        return Response({'success': True, 'message': 'Payment checkout is ready.', 'checkout': checkout})


class CustomerRazorpayPaymentVerificationAPIView(APIView):
    permission_classes = [IsAuthenticated, IsCustomerUser]
    throttle_scope = 'razorpay_payment_verify'

    def post(self, request, order_id):
        serializer = RazorpayPaymentVerificationSerializer(data=request.data)
        if not serializer.is_valid():
            return _failure('Invalid payment verification request.', serializer.errors)
        try:
            result = verify_razorpay_payment(
                order_id=order_id,
                customer=request.user,
                provider_order_id=serializer.validated_data['razorpay_order_id'],
                payment_id=serializer.validated_data['razorpay_payment_id'],
                signature=serializer.validated_data['razorpay_signature'],
            )
        except Order.DoesNotExist:
            return _failure('Order not found.', code=status.HTTP_404_NOT_FOUND)
        except RazorpayConfigurationError:
            return _failure('Online payments are temporarily unavailable.', code=status.HTTP_503_SERVICE_UNAVAILABLE)
        except DjangoValidationError as exc:
            return _failure('The payment could not be verified.', _errors(exc))
        except RazorpayUnavailable:
            return _failure('Provider status is temporarily unavailable.', code=status.HTTP_503_SERVICE_UNAVAILABLE)
        except RazorpayConflict:
            return _failure('The payment requires reconciliation.', code=status.HTTP_409_CONFLICT)
        except RazorpayRejected:
            return _failure('The compensation request could not be submitted.', code=status.HTTP_502_BAD_GATEWAY)
        return Response({
            'success': True,
            'message': 'Payment status verified.',
            'disposition': result.disposition,
            'order': CustomerOrderSerializer(result.order).data,
        })


class CustomerRazorpayIntentOrderAPIView(APIView):
    permission_classes = [IsAuthenticated, IsCustomerUser]
    throttle_scope = 'razorpay_order_create'

    def post(self, request, intent_id):
        if request.data:
            return _failure('This endpoint does not accept request fields.')
        try:
            checkout = create_razorpay_order_for_intent(intent_id=intent_id, customer=request.user)
        except CheckoutIntent.DoesNotExist:
            return _failure('Checkout intent not found.', code=status.HTTP_404_NOT_FOUND)
        except RazorpayConfigurationError:
            return _failure('Online payments are temporarily unavailable.', code=status.HTTP_503_SERVICE_UNAVAILABLE)
        except DjangoValidationError as exc:
            return _failure('This checkout intent is not eligible for payment.', _errors(exc), status.HTTP_409_CONFLICT)
        except RazorpayConflict:
            return _failure('Payment setup requires reconciliation.', code=status.HTTP_409_CONFLICT)
        except RazorpayUnavailable:
            return _failure('Payment setup is being reconciled. Please retry shortly.', code=status.HTTP_503_SERVICE_UNAVAILABLE)
        except RazorpayRejected:
            return _failure('The provider could not create checkout.', code=status.HTTP_502_BAD_GATEWAY)
        return Response({'success': True, 'message': 'Payment checkout is ready.', 'checkout': checkout})


class CustomerRazorpayIntentVerificationAPIView(APIView):
    permission_classes = [IsAuthenticated, IsCustomerUser]
    throttle_scope = 'razorpay_payment_verify'

    def post(self, request, intent_id):
        serializer = RazorpayPaymentVerificationSerializer(data=request.data)
        if not serializer.is_valid():
            return _failure('Invalid payment verification request.', serializer.errors)
        try:
            order = verify_razorpay_intent_payment(
                intent_id=intent_id,
                customer=request.user,
                provider_order_id=serializer.validated_data['razorpay_order_id'],
                payment_id=serializer.validated_data['razorpay_payment_id'],
                signature=serializer.validated_data['razorpay_signature'],
            )
        except CheckoutIntent.DoesNotExist:
            return _failure('Checkout intent not found.', code=status.HTTP_404_NOT_FOUND)
        except RazorpayConfigurationError:
            return _failure('Online payments are temporarily unavailable.', code=status.HTTP_503_SERVICE_UNAVAILABLE)
        except DjangoValidationError as exc:
            return _failure('The payment could not be verified.', _errors(exc))
        except RazorpayUnavailable:
            return _failure('Provider status is temporarily unavailable.', code=status.HTTP_503_SERVICE_UNAVAILABLE)
        except RazorpayConflict:
            return _failure('The payment requires reconciliation.', code=status.HTTP_409_CONFLICT)
        from apps.payments.models import PaymentEvent

        event = PaymentEvent.objects.filter(
            checkout_intent_id=intent_id,
            provider_capture_id=serializer.validated_data['razorpay_payment_id'],
        ).first()
        return Response({
            'success': True,
            'message': 'Payment was verified and reconciled.',
            'disposition': event.processing_status if event else 'reconciliation_required',
            'order': CustomerOrderSerializer(order).data if order else None,
        })


class RazorpayWebhookAPIView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        raw = request.body
        if len(raw) > 1_048_576:
            return JsonResponse({'success': False, 'message': 'Webhook payload is too large.'}, status=413)
        signature = request.META.get('HTTP_X_RAZORPAY_SIGNATURE', '')
        event_id = request.META.get('HTTP_X_RAZORPAY_EVENT_ID', '').strip()
        try:
            valid = verify_webhook_signature(raw, signature)
        except RazorpayConfigurationError:
            return JsonResponse({'success': False, 'message': 'Webhook processing is unavailable.'}, status=503)
        if not valid:
            return JsonResponse({'success': False, 'message': 'Invalid webhook signature.'}, status=400)
        if not event_id or len(event_id) > 128:
            return JsonResponse({'success': False, 'message': 'A valid event ID is required.'}, status=400)
        try:
            payload = json.loads(raw.decode('utf-8'))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return JsonResponse({'success': False, 'message': 'Invalid webhook payload.'}, status=400)
        if not isinstance(payload, dict):
            return JsonResponse({'success': False, 'message': 'Invalid webhook payload.'}, status=400)
        try:
            result = receive_razorpay_webhook(
                provider_event_id=event_id, raw_body=raw, payload=payload,
            )
        except DjangoValidationError:
            return JsonResponse({'success': False, 'message': 'Webhook event could not be accepted.'}, status=400)
        except Exception:
            return JsonResponse({'success': False, 'message': 'Webhook processing failed.'}, status=503)
        if result['status'] == RazorpayWebhookEvent.Status.FAILED:
            return JsonResponse({'success': False, 'message': 'Webhook processing will be retried.'}, status=503)
        for refund_id in result.get('refund_ids', []):
            try:
                submit_razorpay_refund(refund_id=refund_id)
            except (RazorpayConfigurationError, RazorpayConflict, RazorpayRejected, RazorpayUnavailable):
                continue
        return JsonResponse({
            'success': True, 'duplicate': result['duplicate'], 'status': result['status'],
        })


class AdminRazorpayRefundAPIView(APIView):
    permission_classes = [IsAuthenticated, IsAdminUser]
    throttle_scope = 'razorpay_refund_submit'

    def post(self, request, refund_id):
        if request.data:
            return _failure('This endpoint does not accept request fields.')
        try:
            refund = submit_razorpay_refund(refund_id=refund_id)
        except Refund.DoesNotExist:
            return _failure('Refund request not found.', code=status.HTTP_404_NOT_FOUND)
        except RazorpayConfigurationError:
            return _failure('Online refunds are temporarily unavailable.', code=status.HTTP_503_SERVICE_UNAVAILABLE)
        except DjangoValidationError as exc:
            return _failure('This refund cannot be submitted.', _errors(exc), status.HTTP_409_CONFLICT)
        except RazorpayConflict:
            return _failure('Refund operation requires reconciliation.', code=status.HTTP_409_CONFLICT)
        except RazorpayUnavailable:
            return _failure(
                'Refund result is uncertain; manual reconciliation is required.',
                code=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        except RazorpayRejected:
            return _failure('The provider rejected the refund request.', code=status.HTTP_502_BAD_GATEWAY)
        refund_data = {
            'id': refund.pk,
            'status': refund.status,
            'provider_refund_id': refund.provider_refund_id,
        }
        if refund.status == Refund.Status.SUCCEEDED:
            return Response({
                'success': True,
                'message': 'The refund has been completed.',
                'refund': refund_data,
            })
        if refund.status == Refund.Status.FAILED:
            return Response({
                'success': False,
                'message': 'The provider confirmed that the refund failed.',
                'refund': refund_data,
            }, status=status.HTTP_502_BAD_GATEWAY)
        if refund.status in {Refund.Status.REQUESTED, Refund.Status.PROCESSING}:
            return Response({
                'success': True,
                'message': 'Refund submitted; provider confirmation is pending.',
                'refund': refund_data,
            })
        return _failure(
            'Refund state requires manual reconciliation.',
            {'refund': refund_data},
            status.HTTP_409_CONFLICT,
        )


class AdminRazorpayRefundReconciliationAPIView(APIView):
    permission_classes = [IsAuthenticated, IsAdminUser]
    throttle_scope = 'razorpay_refund_submit'

    def post(self, request, refund_id):
        if request.data:
            return _failure('This endpoint does not accept request fields.')
        try:
            refund, event = reconcile_razorpay_refund(refund_id=refund_id)
        except Refund.DoesNotExist:
            return _failure('Refund request not found.', code=status.HTTP_404_NOT_FOUND)
        except RazorpayConfigurationError:
            return _failure('Online refund verification is temporarily unavailable.',
                            code=status.HTTP_503_SERVICE_UNAVAILABLE)
        except RazorpayUnavailable:
            return _failure('The provider refund could not be verified; manual reconciliation is required.',
                            code=status.HTTP_503_SERVICE_UNAVAILABLE)
        except (DjangoValidationError, RazorpayConflict):
            return _failure('The refund could not be reconciled; manual review is required.',
                            code=status.HTTP_409_CONFLICT)

        return Response({
            'success': True,
            'message': 'The existing refund and webhook event were reconciled.',
            'refund': {'id': refund.pk, 'status': refund.status},
            'webhook_event': {
                'id': event.pk,
                'status': event.status,
            },
        })


