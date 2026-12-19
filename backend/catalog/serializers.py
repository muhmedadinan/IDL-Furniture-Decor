from decimal import Decimal

from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils.text import slugify
from rest_framework import serializers

from .constants import MAX_CART_ITEM_QUANTITY, MAX_PRODUCT_IMAGES
from .image_processing import validate_product_image
from .models import Category, Product, ProductImage


class ProductPriceOutputMixin:
    def get_selling_price(self, obj):
        return format(obj.calculated_price.selling_price, '.2f')

    def get_savings_per_unit(self, obj):
        return format(obj.calculated_price.savings, '.2f')


class CategorySerializer(serializers.ModelSerializer):
    name = serializers.CharField(max_length=120, trim_whitespace=True)
    slug = serializers.SlugField(
        max_length=140,
        required=False,
        allow_blank=True,
        validators=[],
    )

    class Meta:
        model = Category
        fields = [
            'id',
            'name',
            'slug',
            'description',
            'is_active',
            'is_deleted',
            'created_at',
            'updated_at',
        ]
        read_only_fields = ('id', 'is_deleted', 'created_at', 'updated_at')

    def validate_name(self, value):
        normalized_name = value.strip()
        if not normalized_name:
            raise serializers.ValidationError('Category name cannot be blank.')

        categories = Category.objects.filter(
            name__iexact=normalized_name,
            is_deleted=False,
        )
        if self.instance:
            categories = categories.exclude(pk=self.instance.pk)
        if categories.exists():
            raise serializers.ValidationError(
                'A non-deleted category with this name already exists.'
            )

        return normalized_name

    def validate_slug(self, value):
        normalized_slug = slugify(value)
        if not normalized_slug:
            return ''

        categories = Category.objects.filter(slug__iexact=normalized_slug)
        if self.instance:
            categories = categories.exclude(pk=self.instance.pk)
        if categories.exists():
            raise serializers.ValidationError(
                'A category with this slug already exists.'
            )

        return normalized_slug

    def validate(self, attrs):
        protected_fields = {'id', 'is_deleted', 'created_at', 'updated_at'}
        attempted_fields = protected_fields.intersection(self.initial_data)
        if attempted_fields:
            errors = {
                field: ['This field is read-only.']
                for field in sorted(attempted_fields)
            }
            raise serializers.ValidationError(errors)

        return attrs


class ProductSerializer(ProductPriceOutputMixin, serializers.ModelSerializer):
    name = serializers.CharField(max_length=200, trim_whitespace=True)
    slug = serializers.CharField(read_only=True)
    price = serializers.DecimalField(
        max_digits=12, decimal_places=2, min_value=Decimal('0.01'),
    )
    discount_percentage = serializers.DecimalField(
        max_digits=5,
        decimal_places=2,
        min_value=Decimal('0.00'),
        max_value=Decimal('99.00'),
        required=False,
    )
    selling_price = serializers.SerializerMethodField()
    savings_per_unit = serializers.SerializerMethodField()
    category = serializers.PrimaryKeyRelatedField(
        queryset=Category.objects.filter(is_active=True, is_deleted=False),
        error_messages={'does_not_exist': 'Select an active, non-deleted category.'},
    )
    maximum_quantity_per_customer = serializers.IntegerField(
        min_value=1,
        max_value=MAX_CART_ITEM_QUANTITY,
        required=False,
    )

    class Meta:
        model = Product
        fields = (
            'id', 'name', 'slug', 'description', 'price', 'discount_percentage',
            'selling_price', 'savings_per_unit', 'category',
            'stock_quantity', 'maximum_quantity_per_customer', 'is_published',
            'created_at', 'updated_at',
        )
        read_only_fields = ('id', 'slug', 'created_at', 'updated_at')
        extra_kwargs = {
            'description': {'required': False, 'allow_blank': True},
            'stock_quantity': {'min_value': 0},
        }

    def validate_name(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError('Product name cannot be blank.')
        if not any(character.isalpha() for character in value):
            raise serializers.ValidationError(
                'Product name must contain at least one alphabetic character.'
            )
        products = Product.objects.filter(name__iexact=value, is_deleted=False)
        if self.instance:
            products = products.exclude(pk=self.instance.pk)
        if products.exists():
            raise serializers.ValidationError(
                'A non-deleted product with this name already exists.'
            )
        return value

    def validate(self, attrs):
        protected = {'id', 'slug', 'is_deleted', 'created_at', 'updated_at'}
        attempted = protected.intersection(self.initial_data)
        if attempted:
            raise serializers.ValidationError({
                field: ['This field is read-only.'] for field in sorted(attempted)
            })
        return attrs

    def create(self, validated_data):
        actor = validated_data.pop('inventory_actor', None)
        product = Product(**validated_data)
        product._inventory_actor = actor
        product.save()
        return product

    def update(self, instance, validated_data):
        actor = validated_data.pop('inventory_actor', None)
        for field, value in validated_data.items():
            setattr(instance, field, value)
        instance._inventory_actor = actor
        instance.save()
        return instance


class ProductImageSerializer(serializers.ModelSerializer):
    product = serializers.PrimaryKeyRelatedField(
        queryset=Product.objects.filter(is_deleted=False),
    )
    image = serializers.ImageField()
    alt_text = serializers.CharField(required=False, allow_blank=True, max_length=255)
    sort_order = serializers.IntegerField(required=False, min_value=0)
    is_primary = serializers.BooleanField(required=False)

    class Meta:
        model = ProductImage
        validators = []
        fields = (
            'id', 'product', 'image', 'alt_text', 'sort_order', 'is_primary',
            'created_at', 'updated_at',
        )
        read_only_fields = ('id', 'created_at', 'updated_at')

    def validate_image(self, value):
        try:
            validate_product_image(value)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.messages) from exc
        finally:
            value.seek(0)
        return value

    def validate(self, attrs):
        product = attrs.get('product') or (
            self.instance.product if self.instance else None
        )
        if product is None:
            return attrs

        changing_product = self.instance is None or product.pk != self.instance.product_id
        if changing_product and product.images.count() >= MAX_PRODUCT_IMAGES:
            raise serializers.ValidationError({
                'product': [f'A product cannot have more than {MAX_PRODUCT_IMAGES} images.'],
            })

        is_primary = attrs.get(
            'is_primary', self.instance.is_primary if self.instance else False,
        )
        primary_images = product.images.filter(is_primary=True)
        if self.instance:
            primary_images = primary_images.exclude(pk=self.instance.pk)
        if is_primary and primary_images.exists():
            raise serializers.ValidationError({
                'is_primary': ['This product already has a primary image.'],
            })
        return attrs


class ProductImageUploadMetadataSerializer(serializers.Serializer):
    alt_text = serializers.CharField(required=False, allow_blank=True, max_length=255)
    sort_order = serializers.IntegerField(required=False, min_value=0, max_value=32767)
    is_primary = serializers.BooleanField(required=False)


class ProductImageMetadataUpdateSerializer(serializers.Serializer):
    alt_text = serializers.CharField(required=False, allow_blank=True, max_length=255)
    sort_order = serializers.IntegerField(required=False, min_value=0, max_value=32767)
    is_primary = serializers.BooleanField(required=False)

    def validate(self, attrs):
        allowed_fields = {'alt_text', 'sort_order', 'is_primary'}
        supplied_fields = set(self.initial_data)
        unknown_fields = supplied_fields - allowed_fields
        errors = {
            field: ['This field is not allowed.']
            for field in sorted(unknown_fields)
        }
        if not supplied_fields:
            errors['non_field_errors'] = ['Provide at least one image field to update.']
        if errors:
            raise serializers.ValidationError(errors)
        return attrs

    def update(self, instance, validated_data):
        for field, value in validated_data.items():
            setattr(instance, field, value)
        instance.save()
        return instance


class ProductCategoryListSerializer(serializers.ModelSerializer):
    class Meta:
        model = Category
        fields = ('id', 'name', 'slug', 'is_active')


class ProductImageListSerializer(serializers.ModelSerializer):
    image = serializers.ImageField(read_only=True)

    class Meta:
        model = ProductImage
        fields = ('id', 'image', 'alt_text', 'sort_order', 'is_primary')


class AdminProductListSerializer(ProductPriceOutputMixin, serializers.ModelSerializer):
    category = ProductCategoryListSerializer(read_only=True)
    images = ProductImageListSerializer(many=True, read_only=True)
    discount_percentage = serializers.DecimalField(max_digits=5, decimal_places=2, read_only=True)
    selling_price = serializers.SerializerMethodField()
    savings_per_unit = serializers.SerializerMethodField()

    class Meta:
        model = Product
        fields = (
            'id', 'name', 'slug', 'description', 'price', 'discount_percentage',
            'selling_price', 'savings_per_unit', 'category',
            'stock_quantity', 'maximum_quantity_per_customer', 'is_published',
            'images', 'created_at', 'updated_at',
        )


class AdminProductListQuerySerializer(serializers.Serializer):
    search = serializers.CharField(required=False, allow_blank=True, trim_whitespace=True)
    category = serializers.IntegerField(required=False, min_value=1)
    is_published = serializers.ChoiceField(
        choices=('true', 'false'), required=False,
    )
    stock_status = serializers.ChoiceField(
        choices=('in_stock', 'out_of_stock'), required=False,
    )
    page = serializers.IntegerField(required=False, min_value=1)
    page_size = serializers.IntegerField(required=False, min_value=1)

    def validate_is_published(self, value):
        return value == 'true'


class CustomerProductListQuerySerializer(serializers.Serializer):
    search = serializers.CharField(required=False, allow_blank=True, trim_whitespace=True)
    category = serializers.IntegerField(required=False, min_value=1)
    sort = serializers.ChoiceField(
        choices=(
            'newest',
            'price_low_to_high',
            'price_high_to_low',
            'price_asc',
            'price_desc',
            'name_asc',
            'name_desc',
        ),
        required=False,
    )
    min_price = serializers.DecimalField(
        max_digits=12,
        decimal_places=2,
        min_value=Decimal('0.00'),
        required=False,
    )
    max_price = serializers.DecimalField(
        max_digits=12,
        decimal_places=2,
        min_value=Decimal('0.00'),
        required=False,
    )
    page = serializers.IntegerField(required=False, min_value=1)
    page_size = serializers.IntegerField(required=False, min_value=1)

    def validate_category(self, value):
        if not Category.objects.filter(
            pk=value,
            is_active=True,
            is_deleted=False,
        ).exists():
            raise serializers.ValidationError('Select an active category.')
        return value

    def validate(self, attrs):
        min_price = attrs.get('min_price')
        max_price = attrs.get('max_price')
        if min_price is not None and max_price is not None and min_price > max_price:
            raise serializers.ValidationError({
                'min_price': 'Minimum price must not exceed maximum price.',
            })
        return attrs


class CustomerProductCategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = Category
        fields = ('id', 'name', 'slug')


class CustomerProductListSerializer(ProductPriceOutputMixin, serializers.ModelSerializer):
    category = CustomerProductCategorySerializer(read_only=True)
    images = ProductImageListSerializer(many=True, read_only=True)
    stock_quantity = serializers.ReadOnlyField(source='available_stock')
    availability = serializers.SerializerMethodField()
    discount_percentage = serializers.DecimalField(max_digits=5, decimal_places=2, read_only=True)
    selling_price = serializers.SerializerMethodField()
    savings_per_unit = serializers.SerializerMethodField()

    class Meta:
        model = Product
        fields = (
            'id', 'name', 'slug', 'description', 'price', 'discount_percentage',
            'selling_price', 'savings_per_unit', 'category',
            'stock_quantity', 'availability', 'images', 'created_at',
        )

    def get_availability(self, obj):
        return 'in_stock' if obj.available_stock > 0 else 'out_of_stock'

class CustomerRelatedProductSerializer(ProductPriceOutputMixin, serializers.ModelSerializer):
    category = CustomerProductCategorySerializer(read_only=True)
    images = ProductImageListSerializer(many=True, read_only=True)
    availability = serializers.SerializerMethodField()
    discount_percentage = serializers.DecimalField(max_digits=5, decimal_places=2, read_only=True)
    selling_price = serializers.SerializerMethodField()
    savings_per_unit = serializers.SerializerMethodField()

    class Meta:
        model = Product
        fields = (
            'id', 'name', 'slug', 'price', 'discount_percentage', 'selling_price',
            'savings_per_unit', 'category', 'availability', 'images',
        )

    def get_availability(self, obj):
        return 'in_stock' if obj.available_stock > 0 else 'out_of_stock'
