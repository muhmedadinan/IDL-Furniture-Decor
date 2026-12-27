from decimal import Decimal, ROUND_HALF_EVEN

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError
from rest_framework import status
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.auth.permissions import IsAdminUser
from apps.orders.views import _order_error, _validation_errors
from apps.returns_refunds.models import CustomerRefundRequest
from apps.returns_refunds.serializers import (
    AdminCustomerRefundRequestSerializer,
    AdminCustomerRefundRejectionSerializer,
)
from apps.returns_refunds.services import decide_customer_refund_request


CENT = Decimal('0.01')


def _money(value):
    return format(value.quantize(CENT, rounding=ROUND_HALF_EVEN), '.2f')


class AdminRefundListAPIView(APIView):
    permission_classes = [IsAuthenticated, IsAdminUser]

    def get(self, request):
        refund_requests = CustomerRefundRequest.objects.select_related('order').order_by(
            '-requested_at', '-id'
        )[:100]
        return Response({
            'success': True,
            'message': 'Refund requests retrieved successfully.',
            'count': len(refund_requests),
            'refund_requests': [{
                'id': item.pk,
                'order_id': item.order_id,
                'customer': item.order.customer_name_snapshot,
                'amount': _money(item.amount),
                'status': item.status,
                'wallet_status': 'not_credited_by_request_decision',
            } for item in refund_requests],
        })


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
