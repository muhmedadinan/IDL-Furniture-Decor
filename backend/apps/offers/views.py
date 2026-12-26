from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.auth.permissions import IsAdminUser

from .models import Offer
from .pagination import AdminOfferPagination
from .serializers import OfferSerializer


class AdminOfferListCreateAPIView(APIView):
    permission_classes = [IsAuthenticated, IsAdminUser]

    def get(self, request):
        offers = Offer.objects.prefetch_related('eligible_products', 'eligible_categories').all()
        search = request.query_params.get('search', '').strip()
        if search:
            offers = offers.filter(
                Q(name__icontains=search)
                | Q(description__icontains=search)
                | Q(eligible_products__name__icontains=search)
                | Q(eligible_categories__name__icontains=search)
            ).distinct()
        selected_status = request.query_params.get('status', '').strip().lower()
        now = timezone.now()
        if selected_status == 'active':
            offers = offers.filter(is_active=True, starts_at__lte=now, ends_at__gt=now)
        elif selected_status == 'inactive':
            offers = offers.filter(is_active=False)
        elif selected_status == 'scheduled':
            offers = offers.filter(is_active=True, starts_at__gt=now)
        elif selected_status == 'expired':
            offers = offers.filter(is_active=True, ends_at__lte=now)
        elif selected_status:
            return Response({
                'success': False,
                'message': 'Offer status filter is invalid.',
                'errors': {'status': ['Choose active, inactive, scheduled, or expired.']},
            }, status=status.HTTP_400_BAD_REQUEST)
        paginator = AdminOfferPagination()
        page = paginator.paginate_queryset(offers.order_by('-starts_at', '-id'), request, view=self)
        return paginator.get_paginated_response(OfferSerializer(page, many=True).data)

    def post(self, request):
        serializer = OfferSerializer(data=request.data)
        if not serializer.is_valid():
            return Response({
                'success': False,
                'message': 'Offer validation failed.',
                'errors': serializer.errors,
            }, status=status.HTTP_400_BAD_REQUEST)
        try:
            with transaction.atomic():
                offer = serializer.save()
        except IntegrityError:
            return Response({
                'success': False,
                'message': 'The offer could not be saved.',
                'errors': {'non_field_errors': ['Check the offer details and try again.']},
            }, status=status.HTTP_400_BAD_REQUEST)
        return Response({
            'success': True,
            'message': 'Offer created successfully.',
            'offer': OfferSerializer(offer).data,
        }, status=status.HTTP_201_CREATED)


class AdminOfferDetailAPIView(APIView):
    permission_classes = [IsAuthenticated, IsAdminUser]

    @staticmethod
    def get_offer(offer_id, *, lock=False):
        queryset = Offer.objects.prefetch_related('eligible_products', 'eligible_categories')
        if lock:
            queryset = queryset.select_for_update()
        return queryset.filter(pk=offer_id).first()

    def get(self, request, offer_id):
        offer = self.get_offer(offer_id)
        if offer is None:
            return Response({'success': False, 'message': 'Offer not found.'}, status=status.HTTP_404_NOT_FOUND)
        return Response({'success': True, 'offer': OfferSerializer(offer).data})

    def patch(self, request, offer_id):
        with transaction.atomic():
            offer = self.get_offer(offer_id, lock=True)
            if offer is None:
                return Response({'success': False, 'message': 'Offer not found.'}, status=status.HTTP_404_NOT_FOUND)
            serializer = OfferSerializer(offer, data=request.data, partial=True)
            if not serializer.is_valid():
                return Response({
                    'success': False,
                    'message': 'Offer validation failed.',
                    'errors': serializer.errors,
                }, status=status.HTTP_400_BAD_REQUEST)
            offer = serializer.save()
        return Response({'success': True, 'message': 'Offer updated successfully.', 'offer': OfferSerializer(offer).data})

    def delete(self, request, offer_id):
        with transaction.atomic():
            offer = Offer.objects.select_for_update().filter(pk=offer_id).first()
            if offer is None:
                return Response({'success': False, 'message': 'Offer not found.'}, status=status.HTTP_404_NOT_FOUND)
            offer.delete()
        return Response({'success': True, 'message': 'Offer deleted successfully.'})
