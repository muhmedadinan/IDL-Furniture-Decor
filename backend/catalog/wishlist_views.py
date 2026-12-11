from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.permissions import IsCustomerUser

from .models import Wishlist, WishlistItem
from .wishlist_serializers import (
    AddWishlistItemSerializer,
    WishlistItemReadSerializer,
    get_customer_visible_product,
    serialize_wishlist,
)


def _error(message, errors=None, http_status=status.HTTP_400_BAD_REQUEST):
    body = {'success': False, 'message': message}
    if errors is not None:
        body['errors'] = errors
    return Response(body, status=http_status)


def _locked_customer(customer):
    """Lock the customer row before locking related cart or wishlist records."""
    user_model = get_user_model()
    return user_model.objects.select_for_update().get(pk=customer.pk)


def _locked_wishlist_for_customer(locked_customer):
    wishlist, _ = Wishlist.objects.get_or_create(customer=locked_customer)
    return Wishlist.objects.select_for_update().get(pk=wishlist.pk)


def _locked_wishlist(customer):
    """Lock the customer row to serialize wishlist creation and mutations."""
    return _locked_wishlist_for_customer(_locked_customer(customer))


class CustomerWishlistAPIView(APIView):
    permission_classes = [IsAuthenticated, IsCustomerUser]

    def get(self, request):
        with transaction.atomic():
            wishlist = _locked_wishlist(request.user)
            data = serialize_wishlist(wishlist, {'request': request})
        return Response({
            'success': True,
            'message': 'Wishlist retrieved successfully.',
            'wishlist': data,
        }, status=status.HTTP_200_OK)


class CustomerWishlistItemCreateAPIView(APIView):
    permission_classes = [IsAuthenticated, IsCustomerUser]

    def post(self, request):
        serializer = AddWishlistItemSerializer(data=request.data)
        if not serializer.is_valid():
            return _error('Invalid wishlist item.', serializer.errors)

        product_id = serializer.validated_data['product_id']
        try:
            with transaction.atomic():
                locked_customer = _locked_customer(request.user)
                product, error = get_customer_visible_product(product_id)
                if error:
                    return _error('Unable to add product to wishlist.', {
                        'product_id': [error],
                    })
                wishlist = _locked_wishlist_for_customer(locked_customer)

                item = WishlistItem.objects.select_for_update().filter(
                    wishlist=wishlist,
                    product=product,
                ).first()
                if item is not None:
                    created = False
                else:
                    item = WishlistItem.objects.create(
                        wishlist=wishlist,
                        product=product,
                    )
                    created = True
        except IntegrityError:
            # The unique constraint is authoritative if concurrent requests race.
            item = WishlistItem.objects.select_related(
                'product', 'product__category',
            ).filter(
                wishlist__customer=request.user,
                product_id=product_id,
            ).first()
            if item is None:
                return _error(
                    'The wishlist changed concurrently. Please retry the request.',
                    http_status=status.HTTP_409_CONFLICT,
                )
            created = False

        item = WishlistItem.objects.select_related(
            'product', 'product__category',
        ).prefetch_related('product__images').get(pk=item.pk)
        return Response({
            'success': True,
            'message': (
                'Product added to wishlist successfully.'
                if created else 'Product is already in your wishlist.'
            ),
            'item': WishlistItemReadSerializer(
                item,
                context={'request': request},
            ).data,
        }, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)


class CustomerWishlistItemDetailAPIView(APIView):
    permission_classes = [IsAuthenticated, IsCustomerUser]

    def delete(self, request, item_id):
        with transaction.atomic():
            item = WishlistItem.objects.select_for_update().filter(
                pk=item_id,
                wishlist__customer=request.user,
            ).first()
            if item is None:
                return _error(
                    'Wishlist item not found.',
                    http_status=status.HTTP_404_NOT_FOUND,
                )
            item.delete()

        return Response({
            'success': True,
            'message': 'Wishlist item removed successfully.',
        }, status=status.HTTP_200_OK)
