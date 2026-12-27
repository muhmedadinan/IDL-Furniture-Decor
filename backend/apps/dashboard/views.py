from datetime import timedelta
from decimal import Decimal, ROUND_HALF_EVEN

from django.db.models import Q, Sum
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.auth.permissions import IsAdminUser
from apps.coupons.models import Coupon
from apps.offers.models import Offer
from apps.orders.models import Order
from apps.returns_refunds.models import CustomerRefundRequest
from apps.payments.models import PaymentEvent, Refund
from apps.category.models import Category
from apps.products.models import Product
from apps.wallet.models import WalletTransaction


CENT = Decimal('0.01')
CONFIRMED_ORDER_STATUSES = (
    Order.Status.CONFIRMED,
    Order.Status.PROCESSING,
    Order.Status.SHIPPED,
    Order.Status.OUT_FOR_DELIVERY,
    Order.Status.DELIVERED,
)
COUNTED_CAPTURE_STATUSES = (
    PaymentEvent.ProcessingStatus.INVENTORY_COMMITTED,
    PaymentEvent.ProcessingStatus.REFUND_PENDING,
)


def _money(value):
    return format(value.quantize(CENT, rounding=ROUND_HALF_EVEN), '.2f')


def _date_window(request):
    today = timezone.localdate()
    start_text = request.query_params.get('start_date')
    end_text = request.query_params.get('end_date')
    start = parse_date(start_text) if start_text else today - timedelta(days=29)
    end = parse_date(end_text) if end_text else today
    errors = {}
    if start is None:
        errors['start_date'] = ['Use an ISO date in YYYY-MM-DD format.']
    if end is None:
        errors['end_date'] = ['Use an ISO date in YYYY-MM-DD format.']
    if start and end and start > end:
        errors['date_range'] = ['Start date must not be after end date.']
    return start, end, errors


def _confirmed_tenders(orders):
    order_ids = [order.pk for order in orders]
    intent_ids = [order.checkout_intent_id for order in orders if order.checkout_intent_id]
    events = list(PaymentEvent.objects.filter(
        order_id__in=order_ids,
        processing_status__in=COUNTED_CAPTURE_STATUSES,
    ).order_by('pk'))
    if intent_ids:
        events.extend(PaymentEvent.objects.filter(
            checkout_intent_id__in=intent_ids,
            processing_status__in=COUNTED_CAPTURE_STATUSES,
        ).order_by('pk'))
    capture_ids = [event.pk for event in events]
    refunded_by_capture = {}
    if capture_ids:
        for row in Refund.objects.filter(
            payment_event_id__in=capture_ids,
            status=Refund.Status.SUCCEEDED,
        ).values('payment_event_id').annotate(total=Sum('amount')):
            refunded_by_capture[row['payment_event_id']] = row['total'] or Decimal('0.00')

    razorpay_by_order = {}
    for event in events:
        order_id = event.order_id
        if order_id is None and event.checkout_intent_id:
            order_id = next((order.pk for order in orders if order.checkout_intent_id == event.checkout_intent_id), None)
        if order_id is None:
            continue
        net = event.amount - refunded_by_capture.get(event.pk, Decimal('0.00'))
        razorpay_by_order[order_id] = razorpay_by_order.get(order_id, Decimal('0.00')) + max(net, Decimal('0.00'))

    wallet_debits = WalletTransaction.objects.filter(
        entry_type=WalletTransaction.EntryType.DEBIT,
        reason=WalletTransaction.Reason.CHECKOUT_WALLET_DEBIT,
    )
    debit_rows = list(wallet_debits.values('reference_type', 'reference_id', 'amount'))
    debit_by_order = {}
    intent_to_order = {str(order.checkout_intent_id): order.pk for order in orders if order.checkout_intent_id}
    for row in debit_rows:
        if row['reference_type'] == 'order':
            try:
                order_id = int(row['reference_id'])
            except (TypeError, ValueError):
                continue
        elif row['reference_type'] == 'checkout_intent':
            order_id = intent_to_order.get(row['reference_id'])
        else:
            continue
        if order_id in order_ids:
            debit_by_order[order_id] = debit_by_order.get(order_id, Decimal('0.00')) + row['amount']

    tenders = {'razorpay': Decimal('0.00'), 'cod': Decimal('0.00'), 'wallet': Decimal('0.00')}
    for order in orders:
        if order.payment_method == Order.PaymentMethod.RAZORPAY:
            tenders['razorpay'] += razorpay_by_order.get(order.pk, Decimal('0.00'))
        elif order.payment_method == Order.PaymentMethod.COD and order.cod_collected_at:
            wallet_contribution = debit_by_order.get(order.pk, Decimal('0.00'))
            tenders['cod'] += max(order.payable_total_inclusive - wallet_contribution, Decimal('0.00'))
        tenders['wallet'] += debit_by_order.get(order.pk, Decimal('0.00'))
    return tenders


class AdminDashboardAPIView(APIView):
    permission_classes = [IsAuthenticated, IsAdminUser]

    def get(self, request):
        start, end, errors = _date_window(request)
        if errors:
            return Response({
                'success': False,
                'message': 'Dashboard date range is invalid.',
                'errors': errors,
            }, status=400)

        orders = list(Order.objects.filter(
            created_at__date__gte=start,
            created_at__date__lte=end,
            status__in=CONFIRMED_ORDER_STATUSES,
        ).prefetch_related('items').order_by('-created_at', '-id'))
        tenders = _confirmed_tenders(orders)
        revenue = sum(tenders.values(), Decimal('0.00'))
        tender_total = revenue
        payment_methods = []
        for method in ('razorpay', 'cod', 'wallet'):
            amount = tenders[method]
            percentage = (amount * Decimal('100.00') / tender_total).quantize(CENT, rounding=ROUND_HALF_EVEN) if tender_total else Decimal('0.00')
            payment_methods.append({
                'method': method,
                'revenue': _money(amount),
                'percentage': _money(percentage),
            })

        available_products = Product.objects.filter(is_deleted=False).with_available_stock()
        out_of_stock = list(available_products.filter(_available_stock__lte=0).select_related('category').order_by('name')[:10])
        low_stock = list(available_products.filter(_available_stock__gt=0, _available_stock__lte=5).select_related('category').order_by('_available_stock', 'name')[:10])
        now = timezone.now()
        offers = Offer.objects.filter(is_active=True, starts_at__lte=now, ends_at__gt=now).prefetch_related(
            'eligible_products', 'eligible_categories',
        ).order_by('ends_at', 'id')[:8]
        coupons = Coupon.objects.filter(is_active=True).filter(
            Q(valid_from__isnull=True) | Q(valid_from__lte=now),
            Q(valid_until__isnull=True) | Q(valid_until__gt=now),
        ).order_by('code')[:8]
        refund_requests = CustomerRefundRequest.objects.select_related('order', 'customer').order_by('-requested_at', '-id')[:8]
        recent_orders = orders[:10]
        return Response({
            'success': True,
            'message': 'Admin dashboard data retrieved successfully.',
            'date_range': {'start_date': start.isoformat(), 'end_date': end.isoformat()},
            'summary': {
                'confirmed_revenue': _money(revenue),
                'confirmed_orders': len(orders),
                'products': Product.objects.filter(is_deleted=False).count(),
                'categories': Category.objects.filter(is_deleted=False).count(),
                'active_offers': Offer.objects.filter(is_active=True, starts_at__lte=now, ends_at__gt=now).count(),
                'active_coupons': Coupon.objects.filter(is_active=True).count(),
                'low_stock_products': available_products.filter(_available_stock__gt=0, _available_stock__lte=5).count(),
                'out_of_stock_products': available_products.filter(_available_stock__lte=0).count(),
                'open_refund_requests': CustomerRefundRequest.objects.filter(
                    status=CustomerRefundRequest.Status.PENDING_REVIEW,
                ).count(),
            },
            'payment_methods': payment_methods,
            'recent_orders': [{
                'id': order.pk,
                'order_number': str(order.order_number),
                'customer': order.customer_name_snapshot,
                'products': [item.product_name_snapshot for item in order.items.all()],
                'payment_method': order.payment_method,
                'total': _money(order.payable_total_inclusive),
                'status': order.status,
            } for order in recent_orders],
            'inventory_alerts': {
                'low_stock_threshold': 5,
                'low_stock': [{
                    'id': product.pk, 'name': product.name,
                    'category': product.category.name,
                    'available_stock': product.available_stock,
                } for product in low_stock],
                'out_of_stock': [{
                    'id': product.pk, 'name': product.name,
                    'category': product.category.name,
                    'available_stock': product.available_stock,
                } for product in out_of_stock],
            },
            'promotions': {
                'offers': [{
                    'id': offer.pk, 'name': offer.name, 'discount_type': offer.discount_type,
                    'discount_value': _money(offer.discount_value),
                    'applicable_products': [product.name for product in offer.eligible_products.all()],
                    'applicable_categories': [category.name for category in offer.eligible_categories.all()],
                    'status': 'active',
                } for offer in offers],
                'coupons': [{
                    'id': coupon.pk, 'name': coupon.code, 'discount_type': coupon.discount_type,
                    'discount_value': _money(coupon.discount_value), 'status': 'active',
                } for coupon in coupons],
            },
            'refund_requests': [{
                'id': item.pk, 'order_id': item.order_id,
                'customer': item.order.customer_name_snapshot,
                'amount': _money(item.amount), 'status': item.status,
                'wallet_status': 'not_credited_by_request_decision',
            } for item in refund_requests],
        })
