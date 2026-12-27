from decimal import Decimal

from django.utils import timezone
from rest_framework import serializers

from apps.category.models import Category
from apps.products.models import Product

from .models import Offer


class OfferSerializer(serializers.ModelSerializer):
    eligible_product_ids = serializers.PrimaryKeyRelatedField(
        source='eligible_products', many=True, required=False,
        queryset=Product.objects.filter(is_deleted=False),
    )
    eligible_category_ids = serializers.PrimaryKeyRelatedField(
        source='eligible_categories', many=True, required=False,
        queryset=Category.objects.filter(is_deleted=False),
    )
    eligible_products = serializers.SerializerMethodField()
    eligible_categories = serializers.SerializerMethodField()
    status = serializers.SerializerMethodField()

    class Meta:
        model = Offer
        fields = (
            'id', 'name', 'description', 'discount_type', 'discount_value',
            'eligible_product_ids', 'eligible_category_ids', 'eligible_products',
            'eligible_categories', 'starts_at', 'ends_at', 'is_active', 'status',
            'created_at', 'updated_at',
        )
        read_only_fields = ('id', 'eligible_products', 'eligible_categories', 'status', 'created_at', 'updated_at')

    def get_eligible_products(self, obj):
        return [{'id': product.pk, 'name': product.name} for product in obj.eligible_products.all()]

    def get_eligible_categories(self, obj):
        return [{'id': category.pk, 'name': category.name} for category in obj.eligible_categories.all()]

    def get_status(self, obj):
        now = timezone.now()
        if not obj.is_active:
            return 'inactive'
        if now < obj.starts_at:
            return 'scheduled'
        if now >= obj.ends_at:
            return 'expired'
        return 'active'

    def validate_name(self, value):
        normalized = value.strip()
        if not normalized:
            raise serializers.ValidationError('Offer name is required.')
        return normalized

    def validate_discount_value(self, value):
        if value <= Decimal('0.00'):
            raise serializers.ValidationError('Discount value must be greater than zero.')
        discount_type = self.initial_data.get('discount_type')
        if discount_type == Offer.DiscountType.PERCENTAGE and value > Decimal('99.00'):
            raise serializers.ValidationError('Percentage discount must be 99% or less.')
        return value

    def validate(self, attrs):
        attrs = super().validate(attrs)
        discount_type = attrs.get('discount_type', getattr(self.instance, 'discount_type', None))
        discount_value = attrs.get('discount_value', getattr(self.instance, 'discount_value', None))
        if discount_type == Offer.DiscountType.PERCENTAGE and discount_value is not None and discount_value > Decimal('99.00'):
            raise serializers.ValidationError({'discount_value': 'Percentage discount must be 99% or less.'})
        starts_at = attrs.get('starts_at', getattr(self.instance, 'starts_at', None))
        ends_at = attrs.get('ends_at', getattr(self.instance, 'ends_at', None))
        if starts_at and ends_at and ends_at <= starts_at:
            raise serializers.ValidationError({'ends_at': 'Offer end must be later than its start.'})
        for field in ('eligible_products', 'eligible_categories'):
            related = attrs.get(field)
            if related is None and self.instance is not None:
                related = getattr(self.instance, field).all()
            if related is not None and any(not item.is_active for item in related if isinstance(item, Category)):
                raise serializers.ValidationError({field: 'Offers can target only active categories.'})
        products = attrs.get('eligible_products')
        categories = attrs.get('eligible_categories')
        if self.instance is not None:
            if products is None:
                products = list(self.instance.eligible_products.all())
            if categories is None:
                categories = list(self.instance.eligible_categories.all())
        if not products and not categories:
            raise serializers.ValidationError({
                'eligible_product_ids': 'Choose at least one product or category for this offer.',
            })
        return attrs

