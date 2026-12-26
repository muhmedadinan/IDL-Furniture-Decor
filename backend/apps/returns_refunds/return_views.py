from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError
from rest_framework import status
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.auth.permissions import IsAdminUser, IsCustomerUser
from apps.orders.models import Order
from apps.orders.views import _order_error, _validation_errors
from apps.returns_refunds.models import ReturnRequest
from apps.returns_refunds.return_serializers import (
    AdminApproveReturnRequestSerializer,
    AdminRejectReturnRequestSerializer,
    CustomerReturnRequestCreateSerializer,
    ReturnRequestSerializer,
)
from apps.returns_refunds.return_services import (
    ReturnRequestConflictError,
    approve_return_request,
    create_return_request,
    get_order_return_eligibility,
    reject_return_request,
)
from apps.wallet.services import WalletOperationError


class CustomerOrderReturnAPIView(APIView):
    permission_classes = [IsAuthenticated, IsCustomerUser]

    def get(self, request, order_id):
        order = (
            Order.objects.filter(pk=order_id, customer=request.user)
            .select_related('return_request')
            .prefetch_related('return_request__items__order_item')
            .first()
        )
        if order is None:
            return _order_error('Order not found.', http_status=status.HTTP_404_NOT_FOUND)

        existing = getattr(order, 'return_request', None)
        eligibility = get_order_return_eligibility(order, existing_request=existing)
        return Response({
            'success': True,
            'message': 'Return details retrieved successfully.',
            'eligibility': eligibility,
            'return_request': ReturnRequestSerializer(existing).data if existing else None,
        }, status=status.HTTP_200_OK)

    def post(self, request, order_id):
        serializer = CustomerReturnRequestCreateSerializer(data=request.data)
        if not serializer.is_valid():
            return _order_error('Invalid return request.', serializer.errors)

        data = serializer.validated_data
        try:
            return_request = create_return_request(
                order_id=order_id,
                customer=request.user,
                items=data['items'],
                idempotency_key=data['idempotency_key'],
            )
        except ReturnRequestConflictError as exc:
            return _order_error(
                'Unable to submit return request due to a conflict.',
                _validation_errors(exc),
                http_status=status.HTTP_409_CONFLICT,
            )
        except DjangoValidationError as exc:
            return _order_error('Unable to submit return request.', _validation_errors(exc))
        except IntegrityError:
            return _order_error(
                'A return request already exists for this order.',
                http_status=status.HTTP_409_CONFLICT,
            )

        if return_request is None:
            return _order_error('Order not found.', http_status=status.HTTP_404_NOT_FOUND)

        is_replay = bool(getattr(return_request, '_idempotent_replay', False))
        return Response({
            'success': True,
            'message': (
                'Return request already submitted.'
                if is_replay
                else 'Return request submitted successfully.'
            ),
            'return_request': ReturnRequestSerializer(return_request).data,
        }, status=status.HTTP_200_OK if is_replay else status.HTTP_201_CREATED)


class AdminReturnRequestPagination(PageNumberPagination):
    page_size = 20
    page_size_query_param = 'page_size'
    max_page_size = 100


class AdminReturnRequestListAPIView(APIView):
    permission_classes = [IsAuthenticated, IsAdminUser]

    def get(self, request):
        queryset = (
            ReturnRequest.objects.select_related('order', 'customer', 'decided_by')
            .prefetch_related('items__order_item')
            .order_by('-requested_at', '-id')
        )
        status_filter = (request.query_params.get('status') or '').strip()
        if status_filter:
            allowed_statuses = {choice for choice, _ in ReturnRequest.Status.choices}
            if status_filter not in allowed_statuses:
                return _order_error('Invalid return status filter.')
            queryset = queryset.filter(status=status_filter)

        paginator = AdminReturnRequestPagination()
        page = paginator.paginate_queryset(queryset, request, view=self)
        return Response({
            'success': True,
            'message': 'Return requests retrieved successfully.',
            'count': paginator.page.paginator.count,
            'page': paginator.page.number,
            'page_size': paginator.get_page_size(request),
            'total_pages': paginator.page.paginator.num_pages,
            'next': paginator.get_next_link(),
            'previous': paginator.get_previous_link(),
            'return_requests': ReturnRequestSerializer(page, many=True).data,
        }, status=status.HTTP_200_OK)


class AdminApproveReturnRequestAPIView(APIView):
    permission_classes = [IsAuthenticated, IsAdminUser]

    def post(self, request, return_id):
        serializer = AdminApproveReturnRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return _order_error('Invalid approval details.', serializer.errors)

        try:
            return_request = approve_return_request(
                return_id=return_id,
                actor=request.user,
                item_decisions=serializer.validated_data['items'],
                inspection_notes=serializer.validated_data.get('inspection_notes', ''),
            )
        except DjangoValidationError as exc:
            return _order_error(
                'The return request could not be approved.',
                _validation_errors(exc),
                http_status=status.HTTP_409_CONFLICT,
            )
        except WalletOperationError:
            return _order_error(
                'The wallet refund could not be processed. Please reconcile and retry.',
                http_status=status.HTTP_409_CONFLICT,
            )
        except IntegrityError:
            return _order_error(
                'The return request changed concurrently. Please retry.',
                http_status=status.HTTP_409_CONFLICT,
            )

        if return_request is None:
            return _order_error('Return request not found.', http_status=status.HTTP_404_NOT_FOUND)

        return Response({
            'success': True,
            'message': 'Return request approved. Eligible wallet refund and saleable stock restoration processed.',
            'return_request': ReturnRequestSerializer(return_request).data,
        }, status=status.HTTP_200_OK)


class AdminRejectReturnRequestAPIView(APIView):
    permission_classes = [IsAuthenticated, IsAdminUser]

    def post(self, request, return_id):
        serializer = AdminRejectReturnRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return _order_error('A rejection reason is required.', serializer.errors)

        try:
            return_request = reject_return_request(
                return_id=return_id,
                actor=request.user,
                rejection_reason=serializer.validated_data['rejection_reason'],
                inspection_notes=serializer.validated_data.get('inspection_notes', ''),
            )
        except DjangoValidationError as exc:
            return _order_error(
                'The return request could not be rejected.',
                _validation_errors(exc),
                http_status=status.HTTP_409_CONFLICT,
            )
        except IntegrityError:
            return _order_error(
                'The return request changed concurrently. Please retry.',
                http_status=status.HTTP_409_CONFLICT,
            )

        if return_request is None:
            return _order_error('Return request not found.', http_status=status.HTTP_404_NOT_FOUND)

        return Response({
            'success': True,
            'message': 'Return request rejected.',
            'return_request': ReturnRequestSerializer(return_request).data,
        }, status=status.HTTP_200_OK)
