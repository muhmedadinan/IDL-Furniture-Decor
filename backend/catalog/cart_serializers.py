from decimal import Decimal

from rest_framework import serializers

from .constants import MAX_CART_ITEM_QUANTITY
from .models import CartItem, Product
from .serializers import (
    CustomerProductCategorySerializer,
    ProductImageListSerializer,
)


class CartProductSerializer(serializers.ModelSerializer):
    category = CustomerProductCategorySerializer(read_only=True)
    images = ProductImageListSerializer(many=True, read_only=True)
    availability = serializers.SerializerMethodField()

    class Meta:
        model = Product
        fields = (
            'id', 'name', 'slug', 'description', 'price', 'category',
            'availability', 'maximum_quantity_per_customer', 'images',
        )

    def get_availability(self, obj):
        return 'in_stock' if obj.stock_quantity > 0 else 'out_of_stock'


class CartItemReadSerializer(serializers.ModelSerializer):
    product = CartProductSerializer(read_only=True)
    unit_price = serializers.DecimalField(
        source='product.price', max_digits=12, decimal_places=2, read_only=True,
    )
    item_subtotal = serializers.SerializerMethodField()

    class Meta:
        model = CartItem
        fields = ('id', 'product', 'unit_price', 'quantity', 'item_subtotal')

    def get_item_subtotal(self, obj):
        return format(obj.product.price * obj.quantity, '.2f')


class AddCartItemSerializer(serializers.Serializer):
    product_id = serializers.IntegerField(min_value=1)
    quantity = serializers.IntegerField(min_value=1, max_value=MAX_CART_ITEM_QUANTITY)

    def validate(self, attrs):
        reject_unknown_fields(self.initial_data, {'product_id', 'quantity'})
        return attrs


class UpdateCartItemSerializer(serializers.Serializer):
    quantity = serializers.IntegerField(min_value=1, max_value=MAX_CART_ITEM_QUANTITY)

    def validate(self, attrs):
        reject_unknown_fields(self.initial_data, {'quantity'})
        return attrs


def reject_unknown_fields(data, allowed_fields):
    if hasattr(data, 'keys'):
        unknown_fields = set(data.keys()) - allowed_fields
        if unknown_fields:
            raise serializers.ValidationError({
                field: ['Unknown or unsupported field.']
                for field in sorted(unknown_fields)
            })


def serialize_cart(cart, context=None):
    items = list(
        cart.items.select_related('product', 'product__category')
        .prefetch_related('product__images')
        .order_by('id')
    )
    item_data = CartItemReadSerializer(items, many=True, context=context or {}).data
    total = sum(
        (item.product.price * item.quantity for item in items),
        start=Decimal('0.00'),
    )
    return {'id': cart.id, 'items': item_data, 'total': format(total, '.2f')}
