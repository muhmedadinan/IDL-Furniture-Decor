from rest_framework import serializers

from apps.category.serializers import CustomerProductCategorySerializer
from apps.products.models import Product
from apps.products.pricing import calculate_product_price
from apps.products.serializers import ProductImageListSerializer

from .models import WishlistItem


class WishlistProductReadSerializer(serializers.ModelSerializer):
    category = CustomerProductCategorySerializer(read_only=True)
    images = ProductImageListSerializer(many=True, read_only=True)
    availability = serializers.SerializerMethodField()
    discount_percentage = serializers.DecimalField(max_digits=5, decimal_places=2, read_only=True)
    selling_price = serializers.SerializerMethodField()
    savings_per_unit = serializers.SerializerMethodField()

    class Meta:
        model = Product
        fields = (
            'id', 'name', 'slug', 'description', 'price', 'discount_percentage',
            'selling_price', 'savings_per_unit', 'category',
            'availability', 'images', 'created_at',
        )

    def get_availability(self, obj):
        return 'in_stock' if obj.available_stock > 0 else 'out_of_stock'

    def get_selling_price(self, obj):
        return format(
            calculate_product_price(obj.price, obj.discount_percentage).selling_price,
            '.2f',
        )

    def get_savings_per_unit(self, obj):
        return format(
            calculate_product_price(obj.price, obj.discount_percentage).savings,
            '.2f',
        )


class AddWishlistItemSerializer(serializers.Serializer):
    product_id = serializers.IntegerField(min_value=1)

    def validate(self, attrs):
        unknown_fields = set(self.initial_data.keys()) - {'product_id'}
        if unknown_fields:
            raise serializers.ValidationError({
                field: ['Unknown or unsupported field.']
                for field in sorted(unknown_fields)
            })
        return attrs


class WishlistItemReadSerializer(serializers.ModelSerializer):
    product_id = serializers.IntegerField(read_only=True)
    availability = serializers.SerializerMethodField()
    product = serializers.SerializerMethodField()

    class Meta:
        model = WishlistItem
        fields = ('id', 'product_id', 'created_at', 'availability', 'product')

    @staticmethod
    def product_is_customer_visible(product):
        return bool(
            product.is_published
            and not product.is_deleted
            and product.category.is_active
            and not product.category.is_deleted
        )

    def get_availability(self, obj):
        if not self.product_is_customer_visible(obj.product):
            return 'unavailable'
        if obj.product.available_stock <= 0:
            return 'out_of_stock'
        return 'in_stock'

    def get_product(self, obj):
        if not self.product_is_customer_visible(obj.product):
            return None
        return WishlistProductReadSerializer(
            obj.product,
            context=self.context,
        ).data


def serialize_wishlist(wishlist, context=None):
    items = wishlist.items.select_related(
        'product', 'product__category',
    ).prefetch_related(
        'product__images',
    ).order_by(
        '-created_at', '-id',
    )
    return {
        'id': wishlist.id,
        'items': WishlistItemReadSerializer(
            items,
            many=True,
            context=context or {},
        ).data,
    }


def get_customer_visible_product(product_id):
    product = Product.objects.select_for_update().select_related('category').filter(
        pk=product_id,
    ).first()
    if product is None:
        return None, 'The selected product does not exist.'
    if not WishlistItemReadSerializer.product_is_customer_visible(product):
        return None, 'The selected product is not available to add to a wishlist.'
    return product, None
