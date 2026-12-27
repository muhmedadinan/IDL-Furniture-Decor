from decimal import Decimal

from django.db.models import DecimalField, Q, Sum, Value
from django.db.models.functions import Coalesce
from rest_framework import status
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.auth.permissions import IsCustomerUser
from apps.wallet.models import Wallet, WalletHold, WalletTransaction
from apps.wallet.serializers import (
    CustomerWalletSummarySerializer,
    CustomerWalletTransactionSerializer,
)


class CustomerWalletSummaryAPIView(APIView):
    permission_classes = [IsAuthenticated, IsCustomerUser]

    def get(self, request):
        wallet = Wallet.objects.filter(customer_id=request.user.pk).annotate(
            held_amount=Coalesce(
                Sum('holds__amount', filter=Q(holds__status=WalletHold.Status.ACTIVE)),
                Value(Decimal('0.00')),
                output_field=DecimalField(max_digits=16, decimal_places=2),
            ),
        ).values('balance', 'held_amount').first()
        balance = wallet['balance'] if wallet is not None else Decimal('0.00')
        held_amount = wallet['held_amount'] if wallet is not None else Decimal('0.00')

        summary = CustomerWalletSummarySerializer({
            'balance': balance,
            'available_balance': max(balance - held_amount, Decimal('0.00')),
            'currency': 'INR',
        }).data

        return Response({
            'success': True,
            'message': 'Wallet retrieved successfully.',
            'wallet': summary,
        }, status=status.HTTP_200_OK)


class CustomerWalletTransactionPagination(PageNumberPagination):
    page_size = 20
    page_size_query_param = 'page_size'
    max_page_size = 100

    def get_paginated_response(self, data):
        return Response({
            'success': True,
            'message': 'Wallet transactions retrieved successfully.',
            'count': self.page.paginator.count,
            'page': self.page.number,
            'page_size': self.get_page_size(self.request),
            'total_pages': self.page.paginator.num_pages,
            'next': self.get_next_link(),
            'previous': self.get_previous_link(),
            'transactions': data,
        }, status=status.HTTP_200_OK)


class CustomerWalletTransactionListAPIView(APIView):
    permission_classes = [IsAuthenticated, IsCustomerUser]

    def get(self, request):
        transactions = WalletTransaction.objects.filter(
            wallet__customer_id=request.user.pk,
        ).order_by('-created_at', '-pk')
        paginator = CustomerWalletTransactionPagination()
        page = paginator.paginate_queryset(transactions, request, view=self)
        return paginator.get_paginated_response(
            CustomerWalletTransactionSerializer(page, many=True).data,
        )
