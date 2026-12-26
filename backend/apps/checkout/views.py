from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.auth.permissions import IsCustomerUser
from apps.checkout.models import CheckoutIntent
from apps.checkout.serializers import (
    CheckoutIntentSerializer,
    CustomerOrderCheckoutSerializer,
)
from apps.checkout.services import (
    CheckoutIntentReplayConflict,
    CheckoutRequestReplayConflict,
    CheckoutWalletBalanceInsufficient,
    cancel_checkout_intent,
    confirmed_checkout_intent_wallet_credit_amount,
    create_order_from_cart,
    lookup_checkout_attempt_status,
)
from apps.orders.serializers import CustomerOrderSerializer
from apps.orders.views import (
    CustomerOrderListAPIView,
    _order_error,
    _validation_errors,
)
from apps.payments.models import PaymentEvent
from apps.products.services import CommerceConfigurationUnavailable


class CustomerOrderListCreateAPIView(CustomerOrderListAPIView):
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
                coupon_code=serializer.validated_data['coupon_code'],
                wallet_amount_inclusive=serializer.validated_data['wallet_amount_inclusive'],
                idempotency_key=serializer.validated_data.get('idempotency_key'),
                cart_snapshot=serializer.validated_data.get('cart_snapshot'),
                buy_now_item=serializer.validated_data.get('buy_now_item'),
            )
        except CommerceConfigurationUnavailable:
            return _order_error(
                'Checkout is temporarily unavailable because shipping configuration is missing.',
                http_status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        except CheckoutIntentReplayConflict as exc:
            response = _order_error(
                'The active checkout no longer matches your address or cart. Explicitly cancel it before starting a new attempt.',
                _validation_errors(exc),
                status.HTTP_409_CONFLICT,
            )
            if exc.intent.customer_id == request.user.pk:
                response.data['conflicting_intent'] = {
                    'id': exc.intent.pk,
                    'status': exc.intent.status,
                }
            return response
        except CheckoutWalletBalanceInsufficient:
            return Response({
                'success': False,
                'code': 'insufficient_wallet_balance',
                'message': (
                    'Your available Wallet balance is insufficient for this checkout. '
                    'Refresh your Wallet balance, reduce your contribution, or choose another payment method.'
                ),
                'errors': {
                    'wallet_amount_inclusive': [
                        'Available Wallet balance is insufficient for this checkout.'
                    ],
                },
            }, status=status.HTTP_400_BAD_REQUEST)
        except CheckoutRequestReplayConflict as exc:
            return Response({
                'success': False,
                'code': 'checkout_request_conflict',
                'message': 'This checkout key was already used for a different checkout request.',
                'errors': _validation_errors(exc),
            }, status=status.HTTP_409_CONFLICT)
        except DjangoValidationError as exc:
            return _order_error('Unable to place the order.', _validation_errors(exc))
        except IntegrityError:
            return _order_error(
                'The checkout changed concurrently. Please review your cart and retry.',
                http_status=status.HTTP_409_CONFLICT,
            )

        if isinstance(order, CheckoutIntent):
            if order.status == CheckoutIntent.Status.FULFILLED:
                final_order = order.order
                return Response({
                    'success': True,
                    'message': 'Checkout completed successfully.',
                    'order': CustomerOrderSerializer(final_order).data,
                }, status=status.HTTP_201_CREATED)
            if order.status in {CheckoutIntent.Status.WALLET_CREDITED, CheckoutIntent.Status.EXPIRED}:
                credited_amount = confirmed_checkout_intent_wallet_credit_amount(
                    intent_id=order.pk,
                    customer=request.user,
                )
                if credited_amount is not None:
                    return Response({
                        'success': True,
                        'message': (
                            'Your verified captured payment was credited to your Wallet. '
                            'No Order was created.'
                        ),
                        'disposition': 'wallet_credited',
                        'credited_amount_inclusive': str(credited_amount),
                        'intent': CheckoutIntentSerializer(order).data,
                    }, status=status.HTTP_200_OK)

                has_payment_evidence = PaymentEvent.objects.filter(checkout_intent=order).exists()
                if order.status == CheckoutIntent.Status.WALLET_CREDITED or has_payment_evidence:
                    return Response({
                        'success': False,
                        'message': (
                            'This payment requires reconciliation. No Order was created, and no new payment '
                            'was started. Please contact support before retrying.'
                        ),
                        'disposition': 'reconciliation_required',
                        'intent': CheckoutIntentSerializer(order).data,
                    }, status=status.HTTP_409_CONFLICT)

                return _order_error(
                    'This checkout was explicitly cancelled. No Order was created, and another payment was not started.',
                    http_status=status.HTTP_409_CONFLICT,
                )
            if order.status == CheckoutIntent.Status.STOCK_UNAVAILABLE:
                return _order_error(
                    'Stock was unavailable before payment completed. No Order was created.',
                    http_status=status.HTTP_409_CONFLICT,
                )
            return Response({
                'success': True,
                'message': 'Checkout intent created. Payment is pending.',
                'intent': CheckoutIntentSerializer(order).data,
            }, status=status.HTTP_201_CREATED)
        return Response({
            'success': True,
            'message': 'Order placed successfully.',
            'order': CustomerOrderSerializer(order).data,
        }, status=status.HTTP_201_CREATED)


class CustomerCheckoutAttemptStatusAPIView(APIView):
    permission_classes = [IsAuthenticated, IsCustomerUser]

    def get(self, request, idempotency_key):
        result = lookup_checkout_attempt_status(
            idempotency_key=idempotency_key,
            customer=request.user,
        )
        state = result['state']
        intent = result['intent']
        order = result['order']
        credited_amount = result['credited_amount_inclusive']

        payload = {
            'success': True,
            'state': state,
        }
        if state == 'not_found':
            payload['message'] = (
                'No checkout intent, order, or payment record was found for this attempt.'
            )
        elif state == 'order_created':
            payload['message'] = 'Checkout completed successfully.'
            payload['order'] = CustomerOrderSerializer(order).data
            if intent is not None:
                payload['intent'] = CheckoutIntentSerializer(intent).data
        elif state == 'active_intent':
            payload['message'] = 'Checkout intent is active. Payment is pending.'
            payload['intent'] = CheckoutIntentSerializer(intent).data
        elif state == 'wallet_credited':
            payload['message'] = (
                'Your verified captured payment was credited to your Wallet. '
                'No Order was created.'
            )
            payload['disposition'] = 'wallet_credited'
            payload['credited_amount_inclusive'] = str(credited_amount)
            payload['intent'] = CheckoutIntentSerializer(intent).data
        elif state == 'expired':
            payload['message'] = (
                'This checkout was explicitly cancelled. No Order was created, '
                'and another payment was not started.'
            )
            payload['intent'] = CheckoutIntentSerializer(intent).data
        elif state == 'stock_unavailable':
            payload['message'] = (
                'Stock was unavailable before payment completed. No Order was created.'
            )
            payload['intent'] = CheckoutIntentSerializer(intent).data
        else:
            payload['message'] = (
                'This payment requires reconciliation. No Order was created, and no new '
                'payment was started. Please contact support before retrying.'
            )
            payload['disposition'] = 'reconciliation_required'
            if intent is not None:
                payload['intent'] = CheckoutIntentSerializer(intent).data
        return Response(payload, status=status.HTTP_200_OK)


class CustomerCheckoutIntentCancelAPIView(APIView):
    permission_classes = [IsAuthenticated, IsCustomerUser]

    def post(self, request, intent_id):
        if request.data:
            return _order_error('This endpoint does not accept request fields.')
        try:
            intent = cancel_checkout_intent(intent_id=intent_id, customer=request.user)
        except CheckoutIntent.DoesNotExist:
            return _order_error('Checkout intent not found.', http_status=status.HTTP_404_NOT_FOUND)
        except DjangoValidationError as exc:
            return _order_error(
                'Checkout intent could not be expired.',
                _validation_errors(exc),
                status.HTTP_409_CONFLICT,
            )
        return Response({
            'success': True,
            'message': 'Checkout intent expired. Any pending provider capture will still be reconciled.',
            'intent': CheckoutIntentSerializer(intent).data,
        }, status=status.HTTP_200_OK)
