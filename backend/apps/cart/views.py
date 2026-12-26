from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.auth.permissions import IsCustomerUser

from .serializers import (
    AddCartItemSerializer,
    UpdateCartItemSerializer,
    serialize_cart,
)
from apps.products.constants import MAX_CART_ITEM_QUANTITY
from .models import Cart, CartItem
from apps.products.models import Product
from apps.wishlist.models import WishlistItem


def _error(message, errors=None, http_status=status.HTTP_400_BAD_REQUEST):
    body = {'success': False, 'message': message}
    if errors is not None:
        body['errors'] = errors
    return Response(body, status=http_status)


def _locked_cart(customer):
    """Serialize cart mutations per customer and safely create their cart."""
    user_model = get_user_model()
    locked_customer = user_model.objects.select_for_update().get(pk=customer.pk)
    cart, _ = Cart.objects.get_or_create(customer=locked_customer)
    return Cart.objects.select_for_update().get(pk=cart.pk)


def _active_product(product_id):
    product = Product.objects.select_related('category').select_for_update().filter(
        pk=product_id,
    ).first()
    if product is None or product.is_deleted:
        return None, 'The selected product is unavailable.'
    if not product.is_published:
        return None, 'The selected product is not available for purchase.'
    if product.category.is_deleted or not product.category.is_active:
        return None, 'The selected product is not available for purchase.'
    return product, None


def _validate_stock(product, quantity):
    if product.available_stock <= 0:
        return 'The selected product is out of stock.'
    if quantity > product.maximum_quantity_per_customer:
        return (
            'This product has a limit of '
            f'{product.maximum_quantity_per_customer} per customer.'
        )
    if quantity > MAX_CART_ITEM_QUANTITY:
        return f'Quantity cannot exceed {MAX_CART_ITEM_QUANTITY} per product.'
    if quantity > product.available_stock:
        return 'Requested quantity exceeds available stock.'
    return None


class CustomerCartAPIView(APIView):
    permission_classes = [IsAuthenticated, IsCustomerUser]

    def get(self, request):
        with transaction.atomic():
            cart = _locked_cart(request.user)
        return Response({
            'success': True,
            'message': 'Cart retrieved successfully.',
            'cart': serialize_cart(cart, {'request': request}),
        }, status=status.HTTP_200_OK)

    def delete(self, request):
        with transaction.atomic():
            cart = _locked_cart(request.user)
            cart.items.all().delete()
        return Response({
            'success': True,
            'message': 'Cart cleared successfully.',
            'cart': serialize_cart(cart, {'request': request}),
        }, status=status.HTTP_200_OK)


class CustomerCartItemCreateAPIView(APIView):
    permission_classes = [IsAuthenticated, IsCustomerUser]

    def post(self, request):
        serializer = AddCartItemSerializer(data=request.data)
        if not serializer.is_valid():
            return _error('Invalid cart item.', serializer.errors)

        try:
            with transaction.atomic():
                cart = _locked_cart(request.user)
                product, error = _active_product(serializer.validated_data['product_id'])
                if error:
                    return _error('Unable to add product to cart.', {'product_id': [error]})

                existing_item = CartItem.objects.select_for_update().filter(
                    cart=cart,
                    product=product,
                ).first()
                requested_quantity = serializer.validated_data['quantity']
                final_quantity = requested_quantity + (existing_item.quantity if existing_item else 0)
                quantity_error = _validate_stock(product, final_quantity)
                if quantity_error:
                    return _error('Unable to add product to cart.', {'quantity': [quantity_error]})

                if existing_item:
                    existing_item.quantity = final_quantity
                    existing_item.save(update_fields=('quantity', 'updated_at'))
                    item = existing_item
                else:
                    item = CartItem.objects.create(
                        cart=cart,
                        product=product,
                        quantity=final_quantity,
                    )

                WishlistItem.objects.filter(
                    wishlist__customer=request.user,
                    product=product,
                ).delete()
        except IntegrityError:
            return _error(
                'The cart changed concurrently. Please retry the request.',
                http_status=status.HTTP_409_CONFLICT,
            )

        cart.refresh_from_db()
        cart_data = serialize_cart(cart, {'request': request})
        item_data = next(data for data in cart_data['items'] if data['id'] == item.id)
        return Response({
            'success': True,
            'message': 'Product added to cart successfully.',
            'item': item_data,
            'cart': cart_data,
        }, status=status.HTTP_200_OK)


class CustomerCartItemDetailAPIView(APIView):
    permission_classes = [IsAuthenticated, IsCustomerUser]

    def patch(self, request, item_id):
        serializer = UpdateCartItemSerializer(data=request.data)
        if not serializer.is_valid():
            return _error('Invalid cart item.', serializer.errors)

        try:
            with transaction.atomic():
                cart = _locked_cart(request.user)
                item = CartItem.objects.select_for_update().select_related(
                    'product', 'product__category',
                ).filter(
                    pk=item_id,
                    cart=cart,
                ).first()
                if item is None:
                    return _error(
                        'Cart item not found.',
                        http_status=status.HTTP_404_NOT_FOUND,
                    )
                product, error = _active_product(item.product_id)
                if error:
                    return _error('Unable to update cart item.', {'product': [error]})
                quantity = serializer.validated_data['quantity']
                quantity_error = _validate_stock(product, quantity)
                if quantity_error:
                    return _error('Unable to update cart item.', {'quantity': [quantity_error]})
                item.quantity = quantity
                item.save(update_fields=('quantity', 'updated_at'))
        except IntegrityError:
            return _error(
                'The cart changed concurrently. Please retry the request.',
                http_status=status.HTTP_409_CONFLICT,
            )

        cart.refresh_from_db()
        cart_data = serialize_cart(cart, {'request': request})
        item_data = next(data for data in cart_data['items'] if data['id'] == item_id)
        return Response({
            'success': True,
            'message': 'Cart item updated successfully.',
            'item': item_data,
            'cart': cart_data,
        }, status=status.HTTP_200_OK)

    def delete(self, request, item_id):
        with transaction.atomic():
            cart = _locked_cart(request.user)
            item = CartItem.objects.select_for_update().filter(
                pk=item_id,
                cart=cart,
            ).first()
            if item is None:
                return _error(
                    'Cart item not found.',
                    http_status=status.HTTP_404_NOT_FOUND,
                )
            item.delete()
        return Response({
            'success': True,
            'message': 'Cart item removed successfully.',
            'cart': serialize_cart(cart, {'request': request}),
        }, status=status.HTTP_200_OK)


