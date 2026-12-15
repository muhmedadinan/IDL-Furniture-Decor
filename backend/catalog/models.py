from decimal import Decimal, InvalidOperation
from pathlib import PurePosixPath
from uuid import uuid4

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import ExpressionWrapper, F, IntegerField, Q
from django.db.models.functions import Lower
from django.core.validators import MaxValueValidator, MinValueValidator
from django.utils import timezone
from django.utils.text import slugify

from .constants import (
    MAX_CART_ITEM_QUANTITY,
    MAX_COD_ORDER_TOTAL,
    MAX_PRODUCT_IMAGES,
)
from .image_processing import process_product_image


class CommerceConfiguration(models.Model):
    SINGLETON_PK = 1

    id = models.PositiveSmallIntegerField(
        primary_key=True,
        default=SINGLETON_PK,
        editable=False,
    )
    shipping_amount_inclusive = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal('50.00'),
        validators=[MinValueValidator(Decimal('0.00'))],
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(id=1),
                name='catalog_commerce_config_one',
            ),
            models.CheckConstraint(
                condition=Q(shipping_amount_inclusive__gte=Decimal('0.00')),
                name='catalog_commerce_ship_nonneg',
            ),
        ]

    def clean(self):
        super().clean()
        if self.shipping_amount_inclusive is not None:
            try:
                amount = Decimal(str(self.shipping_amount_inclusive))
            except (InvalidOperation, TypeError, ValueError) as exc:
                raise ValidationError({
                    'shipping_amount_inclusive': 'Enter a valid shipping amount.',
                }) from exc
            if not amount.is_finite() or amount < 0 or amount.as_tuple().exponent < -2:
                raise ValidationError({
                    'shipping_amount_inclusive': (
                        'Shipping must be nonnegative with no more than two decimal places.'
                    ),
                })

    def save(self, *args, **kwargs):
        self.pk = self.SINGLETON_PK
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError('The commerce configuration cannot be deleted.')

    def __str__(self):
        return 'Commerce configuration'


class CategoryQuerySet(models.QuerySet):
    def _soft_delete(self, updates=None):
        using = self.db
        target_ids = list(
            self.filter(is_deleted=False).values_list('pk', flat=True)
        )
        if not target_ids:
            return 0

        with transaction.atomic(using=using):
            categories = list(
                self.model._base_manager.using(using)
                .select_for_update()
                .filter(pk__in=target_ids, is_deleted=False)
                .order_by('pk')
            )
            category_ids = [category.pk for category in categories]
            if not category_ids:
                return 0

            has_products = Product._base_manager.using(using).filter(
                category_id__in=category_ids,
                is_deleted=False,
            ).exists()
            if has_products:
                raise ValidationError(
                    'A category cannot be deleted while non-deleted products depend on it.'
                )

            update_values = dict(updates or {})
            update_values['is_deleted'] = True
            update_values['is_active'] = False
            update_values.setdefault('updated_at', timezone.now())
            return self.model._base_manager.using(using).filter(
                pk__in=category_ids,
                is_deleted=False,
            ).update(**update_values)

    def update(self, **kwargs):
        if kwargs.get('is_deleted'):
            return self._soft_delete(kwargs)

        if 'is_deleted' in kwargs and not kwargs['is_deleted']:
            if self.filter(is_deleted=True).exists():
                raise ValidationError('Soft-deleted categories cannot be restored.')

        if kwargs.get('is_active'):
            if self.filter(is_deleted=True).exists():
                raise ValidationError('Soft-deleted categories cannot be activated.')

        return super().update(**kwargs)

    def delete(self):
        count = self._soft_delete()
        return count, {self.model._meta.label: count}


class Category(models.Model):
    name = models.CharField(max_length=120)
    slug = models.SlugField(max_length=140, unique=True, blank=True)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    is_deleted = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = CategoryQuerySet.as_manager()

    class Meta:
        ordering = ('-created_at', '-id')
        constraints = [
            models.UniqueConstraint(
                Lower('name'),
                condition=Q(is_deleted=False),
                name='catalog_category_live_name_ci_uniq',
            ),
        ]
        verbose_name_plural = 'categories'

    def __str__(self):
        return self.name

    def _generate_unique_slug(self):
        base_slug = slugify(self.name) or 'category'
        max_length = self._meta.get_field('slug').max_length
        candidate = base_slug[:max_length]
        suffix_number = 2

        while type(self).objects.filter(slug=candidate).exclude(pk=self.pk).exists():
            suffix = f'-{suffix_number}'
            slug_limit = max_length - len(suffix)
            candidate = f'{base_slug[:slug_limit]}{suffix}'
            suffix_number += 1

        return candidate

    def save(self, *args, **kwargs):
        self.name = self.name.strip()
        stored_category = None

        if self.pk:
            stored_category = type(self)._base_manager.filter(pk=self.pk).values(
                'is_deleted',
                'name',
                'slug',
            ).first()
            stored_is_deleted = stored_category['is_deleted'] if stored_category else False
            if stored_is_deleted and not self.is_deleted:
                raise ValidationError('Soft-deleted categories cannot be restored.')
            if stored_is_deleted and self.is_active:
                raise ValidationError('Soft-deleted categories cannot be activated.')
            if not stored_is_deleted and self.is_deleted:
                using = kwargs.get('using') or self._state.db
                count, _ = type(self).objects.using(using).filter(pk=self.pk).delete()
                if count:
                    self.is_deleted = True
                    self.is_active = False
                    self.updated_at = timezone.now()
                return None

        if self.is_deleted:
            self.is_active = False

        provided_slug = slugify(self.slug) if self.slug else ''
        name_changed = stored_category is not None and stored_category['name'] != self.name
        slug_unchanged = (
            stored_category is not None
            and provided_slug == slugify(stored_category['slug'])
        )
        if name_changed and slug_unchanged:
            self.slug = self._generate_unique_slug()
        else:
            self.slug = provided_slug or self._generate_unique_slug()

        update_fields = kwargs.get('update_fields')
        if update_fields is not None:
            required_fields = {'slug'}
            if self.is_deleted:
                required_fields.update({'is_active', 'updated_at'})
            kwargs['update_fields'] = set(update_fields) | required_fields

        return super().save(*args, **kwargs)

    def delete(self, using=None, keep_parents=False):
        if not self.pk or self.is_deleted:
            return 0, {}

        queryset = type(self).objects.using(using or self._state.db).filter(pk=self.pk)
        count, deleted_objects = queryset.delete()
        if count:
            self.is_deleted = True
            self.is_active = False
            self.updated_at = timezone.now()

        return count, deleted_objects


class ProductQuerySet(models.QuerySet):
    def with_available_stock(self):
        """Annotate the same sellable-stock calculation exposed by Product."""
        return self.annotate(
            _available_stock=ExpressionWrapper(
                F('stock_quantity')
                - F('reserved_quantity')
                - F('quarantined_quantity')
                - F('non_saleable_quantity'),
                output_field=IntegerField(),
            ),
        )

    def available_for_sale(self):
        return self.with_available_stock().filter(_available_stock__gt=0)

    def update(self, **kwargs):
        inventory_fields = {
            'stock_quantity', 'reserved_quantity', 'quarantined_quantity',
            'non_saleable_quantity',
        }
        if inventory_fields.intersection(kwargs):
            raise ValidationError('Inventory quantities must be changed through inventory services.')
        if 'category' in kwargs or 'category_id' in kwargs:
            raise ValidationError(
                'Product categories must be changed through an instance save.'
            )

        if 'is_deleted' in kwargs and not kwargs['is_deleted']:
            if self.filter(is_deleted=True).exists():
                raise ValidationError('Soft-deleted products cannot be restored.')

        if kwargs.get('is_published'):
            if self.filter(is_deleted=True).exists():
                raise ValidationError('Soft-deleted products cannot be published.')

        if kwargs.get('is_deleted'):
            kwargs.setdefault('is_published', False)
            kwargs.setdefault('updated_at', timezone.now())

        return super().update(**kwargs)

    def delete(self):
        products = self.filter(is_deleted=False)
        count = products.update(
            is_deleted=True,
            is_published=False,
            updated_at=timezone.now(),
        )
        return count, {self.model._meta.label: count}


class Product(models.Model):
    name = models.CharField(max_length=200)
    slug = models.SlugField(max_length=220, unique=True, blank=True)
    description = models.TextField(blank=True)
    price = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(Decimal('0.01'))],
    )
    category = models.ForeignKey(
        Category,
        on_delete=models.PROTECT,
        related_name='products',
    )
    stock_quantity = models.PositiveIntegerField(
        default=0,
        validators=[MinValueValidator(0)],
    )
    reserved_quantity = models.PositiveIntegerField(default=0)
    quarantined_quantity = models.PositiveIntegerField(default=0)
    non_saleable_quantity = models.PositiveIntegerField(default=0)
    maximum_quantity_per_customer = models.PositiveSmallIntegerField(
        default=MAX_CART_ITEM_QUANTITY,
        validators=[
            MinValueValidator(1),
            MaxValueValidator(MAX_CART_ITEM_QUANTITY),
        ],
    )
    is_published = models.BooleanField(default=False)
    is_deleted = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = ProductQuerySet.as_manager()

    class Meta:
        ordering = ('-created_at', '-id')
        constraints = [
            models.UniqueConstraint(
                Lower('name'),
                condition=Q(is_deleted=False),
                name='catalog_product_live_name_ci_uniq',
            ),
            models.CheckConstraint(
                condition=~Q(name=''),
                name='catalog_product_name_nonempty',
            ),
            models.CheckConstraint(
                condition=Q(price__gt=Decimal('0.00')),
                name='catalog_product_price_positive',
            ),
            models.CheckConstraint(
                condition=Q(stock_quantity__gte=0),
                name='catalog_product_stock_nonnegative',
            ),
            models.CheckConstraint(
                condition=Q(reserved_quantity__gte=0),
                name='catalog_product_reserved_nonnegative',
            ),
            models.CheckConstraint(
                condition=Q(quarantined_quantity__gte=0),
                name='catalog_product_quarantine_nonnegative',
            ),
            models.CheckConstraint(
                condition=Q(non_saleable_quantity__gte=0),
                name='catalog_product_nonsaleable_nonnegative',
            ),
            models.CheckConstraint(
                condition=~Q(
                    stock_quantity__lt=(
                        models.F('reserved_quantity')
                        + models.F('quarantined_quantity')
                        + models.F('non_saleable_quantity')
                    ),
                ),
                name='catalog_product_inventory_buckets_fit',
            ),
            models.CheckConstraint(
                condition=(
                    Q(maximum_quantity_per_customer__gte=1)
                    & Q(maximum_quantity_per_customer__lte=MAX_CART_ITEM_QUANTITY)
                ),
                name='catalog_product_customer_quantity_limit_range',
            ),
        ]

    def __str__(self):
        return self.name

    @property
    def available_stock(self):
        return (
            self.stock_quantity
            - self.reserved_quantity
            - self.quarantined_quantity
            - self.non_saleable_quantity
        )

    def _generate_unique_slug(self):
        base_slug = slugify(self.name) or 'product'
        max_length = self._meta.get_field('slug').max_length
        candidate = base_slug[:max_length]
        suffix_number = 2

        while type(self).objects.filter(slug=candidate).exclude(pk=self.pk).exists():
            suffix = f'-{suffix_number}'
            candidate = f'{base_slug[:max_length - len(suffix)]}{suffix}'
            suffix_number += 1

        return candidate

    def save(self, *args, **kwargs):
        self.name = self.name.strip()
        if not self.name:
            raise ValidationError({'name': 'Product name cannot be blank.'})

        stored_product = None
        if self.pk:
            stored_product = type(self)._base_manager.filter(pk=self.pk).values(
                'is_deleted',
                'name',
                'slug',
                'category_id',
                'stock_quantity',
                'reserved_quantity',
                'quarantined_quantity',
                'non_saleable_quantity',
            ).first()
            stored_is_deleted = stored_product['is_deleted'] if stored_product else False
            if stored_is_deleted and not self.is_deleted:
                raise ValidationError('Soft-deleted products cannot be restored.')
            if stored_is_deleted and self.is_published:
                raise ValidationError('Soft-deleted products cannot be published.')

        if self.is_deleted:
            self.is_published = False

        provided_slug = slugify(self.slug) if self.slug else ''
        name_changed = stored_product is not None and stored_product['name'] != self.name
        slug_unchanged = (
            stored_product is not None
            and provided_slug == slugify(stored_product['slug'])
        )
        if name_changed and slug_unchanged:
            self.slug = self._generate_unique_slug()
        else:
            self.slug = provided_slug or self._generate_unique_slug()

        update_fields = kwargs.get('update_fields')
        if update_fields is not None:
            required_fields = {'slug'}
            if self.is_deleted:
                required_fields.update({'is_published', 'updated_at'})
            kwargs['update_fields'] = set(update_fields) | required_fields

        using = kwargs.get('using') or self._state.db or 'default'
        old_stock = stored_product['stock_quantity'] if stored_product else 0
        old_buckets = (
            stored_product['reserved_quantity'],
            stored_product['quarantined_quantity'],
            stored_product['non_saleable_quantity'],
        ) if stored_product else (0, 0, 0)
        if (
            stored_product
            and update_fields is not None
            and 'stock_quantity' not in update_fields
        ):
            self.stock_quantity = old_stock
        if stored_product and self.stock_quantity < sum(old_buckets):
            raise ValidationError({
                'stock_quantity': (
                    'Physical stock cannot be reduced below reserved, quarantined, '
                    'and non-saleable quantities.'
                ),
            })
        if stored_product and not getattr(self, '_inventory_service_authorized', False):
            bucket_fields = {
                'reserved_quantity', 'quarantined_quantity', 'non_saleable_quantity',
            }
            if update_fields is not None and bucket_fields.intersection(update_fields):
                raise ValidationError('Reserved and restricted stock buckets must use inventory services.')
            # A stale instance must not overwrite stock reservations or
            # restrictions created while its other fields were being edited.
            self.reserved_quantity, self.quarantined_quantity, self.non_saleable_quantity = old_buckets
        category_changed = (
            stored_product is None
            or stored_product['category_id'] != self.category_id
        )
        if not category_changed:
            with transaction.atomic(using=using):
                result = super().save(*args, **kwargs)
                stock_delta = self.stock_quantity - old_stock
                if update_fields is not None and 'stock_quantity' not in update_fields:
                    stock_delta = 0
                if stock_delta:
                    from .services import record_product_stock_adjustment

                    record_product_stock_adjustment(
                        product=self,
                        quantity=abs(stock_delta),
                        delta=stock_delta,
                        actor=getattr(self, '_inventory_actor', None),
                        reason_code='initial_stock' if stored_product is None else 'admin_stock_adjustment',
                    )
                return result

        if not self.category_id:
            raise ValidationError({'category': 'A category is required.'})

        with transaction.atomic(using=using):
            category = Category._base_manager.using(using).select_for_update().filter(
                pk=self.category_id,
            ).first()
            if category is None:
                raise ValidationError({'category': 'The selected category does not exist.'})
            if category.is_deleted or not category.is_active:
                raise ValidationError({
                    'category': 'Only active, non-deleted categories can be assigned to products.'
                })

            result = super().save(*args, **kwargs)
            stock_delta = self.stock_quantity - old_stock
            if update_fields is not None and 'stock_quantity' not in update_fields:
                stock_delta = 0
            if stock_delta:
                from .services import record_product_stock_adjustment

                record_product_stock_adjustment(
                    product=self,
                    quantity=abs(stock_delta),
                    delta=stock_delta,
                    actor=getattr(self, '_inventory_actor', None),
                    reason_code='initial_stock' if stored_product is None else 'admin_stock_adjustment',
                )
            return result

    def delete(self, using=None, keep_parents=False):
        if not self.pk or self.is_deleted:
            return 0, {}

        now = timezone.now()
        count = type(self).objects.filter(pk=self.pk, is_deleted=False).update(
            is_deleted=True,
            is_published=False,
            updated_at=now,
        )
        if count:
            self.is_deleted = True
            self.is_published = False
            self.updated_at = now

        return count, {self._meta.label: count}


class Cart(models.Model):
    customer = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='cart',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f'Cart {self.pk}'


class CartItem(models.Model):
    cart = models.ForeignKey(
        Cart,
        on_delete=models.CASCADE,
        related_name='items',
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name='cart_items',
    )
    quantity = models.PositiveIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=('cart', 'product'),
                name='catalog_cartitem_cart_product_uniq',
            ),
            models.CheckConstraint(
                condition=Q(quantity__gt=0),
                name='catalog_cartitem_quantity_positive',
            ),
        ]

    def __str__(self):
        return f'{self.quantity} x {self.product}'


class OrderQuerySet(models.QuerySet):
    SNAPSHOT_FIELDS = {
        'customer',
        'customer_name_snapshot',
        'customer_mobile_snapshot',
        'delivery_address_line_1_snapshot',
        'delivery_address_line_2_snapshot',
        'delivery_city_snapshot',
        'delivery_state_snapshot',
        'delivery_postal_code_snapshot',
        'delivery_country_snapshot',
        'payment_method',
        'currency',
        'items_subtotal_inclusive',
        'shipping_amount_inclusive',
        'payable_total_inclusive',
        'order_number',
    }
    CONTROLLED_FIELDS = SNAPSHOT_FIELDS | {
        'status',
        'payment_status',
        'cancellation_reason',
        'confirmed_at',
        'shipped_at',
        'out_for_delivery_at',
        'delivered_at',
        'cancelled_at',
        'expired_at',
        'cod_collected_at',
        'cod_collected_by',
        'cod_collected_by_id',
        'cod_collection_idempotency_key',
        'payment_verification_reference',
        'payment_verified_at',
    }

    def update(self, **kwargs):
        if self.CONTROLLED_FIELDS.intersection(kwargs) or (
            kwargs.get('delivery_address') is not None
            or kwargs.get('delivery_address_id') is not None
        ):
            raise ValidationError(
                'Order snapshots and status must be changed through the order transition flow.'
            )
        return super().update(**kwargs)

    def delete(self):
        raise ValidationError('Orders are retained as historical records and cannot be deleted.')

    def bulk_create(self, objs, **kwargs):
        raise ValidationError('Orders must be created individually so initial history is recorded.')

    def create_cod_order_with_items(self, *, items, **order_fields):
        """Compatibility entry point routed through the inventory service."""
        from .services import create_cod_order_with_items

        return create_cod_order_with_items(items=items, **order_fields)


class Order(models.Model):
    class Status(models.TextChoices):
        PENDING_PAYMENT = 'pending_payment', 'Pending payment'
        CONFIRMED = 'confirmed', 'Confirmed'
        PROCESSING = 'processing', 'Processing'
        SHIPPED = 'shipped', 'Shipped'
        OUT_FOR_DELIVERY = 'out_for_delivery', 'Out for delivery'
        DELIVERED = 'delivered', 'Delivered'
        CANCELLED = 'cancelled', 'Cancelled'
        EXPIRED = 'expired', 'Expired'

    class PaymentMethod(models.TextChoices):
        RAZORPAY = 'razorpay', 'Razorpay'
        COD = 'cod', 'Cash on delivery'

    class PaymentStatus(models.TextChoices):
        PENDING = 'pending', 'Pending'
        AUTHORIZED = 'authorized', 'Authorized'
        PAID = 'paid', 'Paid'
        FAILED = 'failed', 'Failed'
        REFUND_PENDING = 'refund_pending', 'Refund pending'
        PARTIALLY_REFUNDED = 'partially_refunded', 'Partially refunded'
        REFUNDED = 'refunded', 'Refunded'

    TRANSITIONS = {
        Status.PENDING_PAYMENT: {Status.CONFIRMED, Status.CANCELLED, Status.EXPIRED},
        Status.CONFIRMED: {Status.PROCESSING, Status.CANCELLED},
        Status.PROCESSING: {Status.SHIPPED, Status.CANCELLED},
        Status.SHIPPED: {Status.OUT_FOR_DELIVERY},
        Status.OUT_FOR_DELIVERY: {Status.DELIVERED},
        Status.DELIVERED: set(),
        Status.CANCELLED: set(),
        Status.EXPIRED: set(),
    }

    order_number = models.UUIDField(default=uuid4, unique=True, editable=False)
    customer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='orders',
    )
    delivery_address = models.ForeignKey(
        'accounts.Address',
        on_delete=models.SET_NULL,
        related_name='orders',
        null=True,
        blank=True,
    )
    customer_name_snapshot = models.CharField(max_length=150)
    customer_mobile_snapshot = models.CharField(max_length=20)
    delivery_address_line_1_snapshot = models.CharField(max_length=255)
    delivery_address_line_2_snapshot = models.CharField(max_length=255, blank=True)
    delivery_city_snapshot = models.CharField(max_length=100)
    delivery_state_snapshot = models.CharField(max_length=100)
    delivery_postal_code_snapshot = models.CharField(max_length=20)
    delivery_country_snapshot = models.CharField(max_length=100)
    status = models.CharField(
        max_length=32,
        choices=Status.choices,
        default=Status.PENDING_PAYMENT,
    )
    payment_method = models.CharField(max_length=12, choices=PaymentMethod.choices)
    payment_status = models.CharField(max_length=24, choices=PaymentStatus.choices)
    currency = models.CharField(max_length=3, default='INR')
    items_subtotal_inclusive = models.DecimalField(max_digits=16, decimal_places=2)
    shipping_amount_inclusive = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        default=Decimal('0.00'),
    )
    payable_total_inclusive = models.DecimalField(max_digits=16, decimal_places=2)
    cancellation_reason = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    shipped_at = models.DateTimeField(null=True, blank=True)
    out_for_delivery_at = models.DateTimeField(null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    expired_at = models.DateTimeField(null=True, blank=True)
    cod_collected_at = models.DateTimeField(null=True, blank=True)
    cod_collected_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='cod_collections',
        null=True,
        blank=True,
    )
    cod_collection_idempotency_key = models.UUIDField(
        unique=True,
        null=True,
        blank=True,
        editable=False,
    )
    payment_verification_reference = models.CharField(
        max_length=128,
        unique=True,
        null=True,
        blank=True,
        editable=False,
    )
    payment_verified_at = models.DateTimeField(null=True, blank=True, editable=False)

    objects = OrderQuerySet.as_manager()

    class Meta:
        ordering = ('-created_at', '-id')
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(items_subtotal_inclusive__gte=Decimal('0.00'))
                    & Q(shipping_amount_inclusive__gte=Decimal('0.00'))
                    & Q(payable_total_inclusive__gte=Decimal('0.00'))
                ),
                name='catalog_order_amounts_nonnegative',
            ),
            models.CheckConstraint(
                condition=Q(
                    payable_total_inclusive=(
                        models.F('items_subtotal_inclusive')
                        + models.F('shipping_amount_inclusive')
                    ),
                ),
                name='catalog_order_total_matches_parts',
            ),
            models.CheckConstraint(
                condition=(
                    ~Q(payment_method='cod')
                    | Q(payable_total_inclusive__lte=MAX_COD_ORDER_TOTAL)
                ),
                name='catalog_order_cod_total_limit',
            ),
            models.CheckConstraint(
                condition=(
                    ~Q(status='cancelled')
                    | Q(cancellation_reason__regex=r'\S')
                ),
                name='catalog_order_cancel_reason_required',
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        status__in=[
                            'confirmed', 'processing', 'shipped',
                            'out_for_delivery', 'delivered',
                        ],
                        confirmed_at__isnull=False,
                    )
                    | Q(
                        status__in=['pending_payment', 'expired'],
                        confirmed_at__isnull=True,
                    )
                    | Q(status='cancelled')
                ),
                name='catalog_order_confirmed_at_consistent',
            ),
            models.CheckConstraint(
                condition=(
                    ~Q(payment_method='cod')
                    | Q(
                        status__in=[
                            'confirmed', 'processing', 'shipped',
                            'out_for_delivery', 'delivered', 'cancelled',
                        ],
                        confirmed_at__isnull=False,
                    )
                ),
                name='catalog_order_cod_confirmed',
            ),
            models.CheckConstraint(
                condition=Q(currency='INR'),
                name='catalog_order_currency_inr',
            ),
            models.CheckConstraint(
                condition=Q(status__in=[
                    'pending_payment', 'confirmed',
                    'processing', 'shipped', 'out_for_delivery', 'delivered',
                    'cancelled', 'expired',
                ]),
                name='catalog_order_status_valid',
            ),
            models.CheckConstraint(
                condition=Q(payment_method__in=['razorpay', 'cod']),
                name='catalog_order_payment_method_valid',
            ),
            models.CheckConstraint(
                condition=(
                    ~Q(payment_method='razorpay', payment_status='pending')
                    | Q(status__in=['pending_payment', 'cancelled', 'expired'])
                ),
                name='catalog_order_online_unpaid_status',
            ),
            models.CheckConstraint(
                condition=(
                    ~Q(payment_method='razorpay')
                    | (
                        Q(
                            status__in=['pending_payment', 'expired', 'cancelled'],
                            payment_status__in=['pending', 'authorized', 'failed', 'refund_pending', 'refunded'],
                        )
                        | Q(
                            status__in=[
                                'confirmed', 'processing', 'shipped',
                                'out_for_delivery', 'delivered', 'cancelled',
                            ],
                            payment_status__in=[
                                'paid', 'refund_pending', 'partially_refunded', 'refunded',
                            ],
                            payment_verification_reference__isnull=False,
                            payment_verified_at__isnull=False,
                        )
                    )
                ),
                name='catalog_order_online_payment_state',
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        payment_method='razorpay',
                        payment_status__in=[
                            'paid', 'refund_pending', 'partially_refunded', 'refunded',
                        ],
                        payment_verification_reference__isnull=False,
                        payment_verified_at__isnull=False,
                    )
                    | Q(
                        payment_method='razorpay',
                        payment_status__in=['pending', 'authorized', 'failed'],
                        payment_verification_reference__isnull=True,
                        payment_verified_at__isnull=True,
                    )
                    | Q(
                        payment_method='cod',
                        payment_verification_reference__isnull=True,
                        payment_verified_at__isnull=True,
                    )
                ),
                name='catalog_order_payment_verification_consistent',
            ),
            models.CheckConstraint(
                condition=Q(payment_status__in=[
                    'pending', 'authorized', 'paid', 'failed',
                    'refund_pending', 'partially_refunded', 'refunded',
                ]),
                name='catalog_order_payment_status_valid',
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        payment_method='razorpay',
                        cod_collected_at__isnull=True,
                        cod_collected_by__isnull=True,
                        cod_collection_idempotency_key__isnull=True,
                    )
                    | Q(
                        payment_method='cod',
                        payment_status='pending',
                        cod_collected_at__isnull=True,
                        cod_collected_by__isnull=True,
                        cod_collection_idempotency_key__isnull=True,
                    )
                    | Q(
                        payment_method='cod',
                        payment_status__in=[
                            'paid', 'refund_pending', 'partially_refunded', 'refunded',
                        ],
                        cod_collected_at__isnull=False,
                        cod_collected_by__isnull=False,
                        cod_collection_idempotency_key__isnull=False,
                    )
                ),
                name='catalog_order_cod_collection_consistent',
            ),
            models.CheckConstraint(
                condition=(
                    ~Q(customer_name_snapshot='')
                    & ~Q(customer_mobile_snapshot='')
                    & ~Q(delivery_address_line_1_snapshot='')
                    & ~Q(delivery_city_snapshot='')
                    & ~Q(delivery_state_snapshot='')
                    & ~Q(delivery_postal_code_snapshot='')
                    & ~Q(delivery_country_snapshot='')
                ),
                name='catalog_order_snapshots_required',
            ),
        ]
        indexes = [
            models.Index(fields=('customer', '-created_at'), name='cat_order_cust_created_idx'),
            models.Index(fields=('status', 'created_at'), name='cat_order_status_created_idx'),
        ]

    def __str__(self):
        return str(self.order_number)

    def clean(self):
        super().clean()
        errors = {}
        required_snapshots = {
            'customer_name_snapshot': self.customer_name_snapshot,
            'customer_mobile_snapshot': self.customer_mobile_snapshot,
            'delivery_address_line_1_snapshot': self.delivery_address_line_1_snapshot,
            'delivery_city_snapshot': self.delivery_city_snapshot,
            'delivery_state_snapshot': self.delivery_state_snapshot,
            'delivery_postal_code_snapshot': self.delivery_postal_code_snapshot,
            'delivery_country_snapshot': self.delivery_country_snapshot,
        }
        for field, value in required_snapshots.items():
            if not (value or '').strip():
                errors[field] = 'This order snapshot is required.'

        if self.delivery_address_id and self.customer_id:
            if self.delivery_address.user_id != self.customer_id:
                errors['delivery_address'] = 'The selected address must belong to the order customer.'
            else:
                address_snapshot_fields = {
                    'customer_name_snapshot': self.delivery_address.full_name,
                    'customer_mobile_snapshot': self.delivery_address.phone_number,
                    'delivery_address_line_1_snapshot': self.delivery_address.address_line_1,
                    'delivery_address_line_2_snapshot': self.delivery_address.address_line_2,
                    'delivery_city_snapshot': self.delivery_address.city,
                    'delivery_state_snapshot': self.delivery_address.state,
                    'delivery_postal_code_snapshot': self.delivery_address.postal_code,
                    'delivery_country_snapshot': self.delivery_address.country,
                }
                for field, source_value in address_snapshot_fields.items():
                    if getattr(self, field) != source_value:
                        errors[field] = 'This snapshot must match the selected saved address.'
        elif self._state.adding:
            errors['delivery_address'] = 'A saved delivery address is required when creating an order.'

        if self._state.adding:
            expected_status = (
                self.Status.CONFIRMED
                if self.payment_method == self.PaymentMethod.COD
                else self.Status.PENDING_PAYMENT
            )
            if self.status != expected_status:
                errors['status'] = 'New orders must use their payment-method creation status.'
        if self._state.adding and self.customer_id:
            if (
                self.customer.role != 'customer'
                or not self.customer.is_active
                or self.customer.is_blocked
            ):
                errors['customer'] = 'Only an active, unblocked customer can own a new order.'
        confirmed_statuses = {
            self.Status.CONFIRMED,
            self.Status.PROCESSING,
            self.Status.SHIPPED,
            self.Status.OUT_FOR_DELIVERY,
            self.Status.DELIVERED,
        }
        if self.status in confirmed_statuses and self.confirmed_at is None:
            errors['confirmed_at'] = 'Confirmed orders must have a confirmation timestamp.'
        if self.status in {self.Status.PENDING_PAYMENT, self.Status.EXPIRED} and self.confirmed_at is not None:
            errors['confirmed_at'] = 'Pending and expired orders cannot have a confirmation timestamp.'
        if self.status == self.Status.CANCELLED and not (self.cancellation_reason or '').strip():
            errors['cancellation_reason'] = 'A cancellation reason is required.'
        if self.payment_method == self.PaymentMethod.COD and self._state.adding:
            if not getattr(self, '_cod_snapshot_creation_authorized', False):
                errors['payment_method'] = 'COD orders must be created together with their item snapshots.'
        if self.payment_method == self.PaymentMethod.RAZORPAY and self.status != self.Status.PENDING_PAYMENT:
            if self._state.adding:
                errors['status'] = 'New Razorpay orders must await payment.'
        if self.payment_method == self.PaymentMethod.COD:
            if (
                self.payable_total_inclusive is not None
                and self.payable_total_inclusive > MAX_COD_ORDER_TOTAL
            ):
                errors['payment_method'] = 'COD is available only up to ₹10,000.'
            if self._state.adding and self.payment_status != self.PaymentStatus.PENDING:
                errors['payment_status'] = 'COD payment must remain pending until collection is recorded.'
        if (
            self.payment_method == self.PaymentMethod.RAZORPAY
            and self._state.adding
            and self.payment_status != self.PaymentStatus.PENDING
        ):
            errors['payment_status'] = 'New Razorpay orders must remain pending until payment is verified.'
        if self.payment_method == self.PaymentMethod.COD:
            collected_states = {
                self.PaymentStatus.PAID,
                self.PaymentStatus.REFUND_PENDING,
                self.PaymentStatus.PARTIALLY_REFUNDED,
                self.PaymentStatus.REFUNDED,
            }
            if self.payment_status == self.PaymentStatus.PENDING:
                if any((self.cod_collected_at, self.cod_collected_by_id, self.cod_collection_idempotency_key)):
                    errors['payment_status'] = 'Pending COD payment cannot have collection details.'
            elif self.payment_status in collected_states:
                if not all((self.cod_collected_at, self.cod_collected_by_id, self.cod_collection_idempotency_key)):
                    errors['payment_status'] = 'Collected COD payment requires its audit details.'
            else:
                errors['payment_status'] = 'This payment status is not valid for a COD order.'
        elif any((self.cod_collected_at, self.cod_collected_by_id, self.cod_collection_idempotency_key)):
            errors['payment_method'] = 'COD collection details cannot be set on an online order.'
        if self.payment_method == self.PaymentMethod.RAZORPAY:
            verified_states = {
                self.PaymentStatus.PAID,
                self.PaymentStatus.REFUND_PENDING,
                self.PaymentStatus.PARTIALLY_REFUNDED,
                self.PaymentStatus.REFUNDED,
            }
            if self.payment_status in verified_states and not all((
                self.payment_verification_reference,
                self.payment_verified_at,
            )):
                errors['payment_status'] = 'Verified online payment requires its provider reference and timestamp.'
            if self.payment_status in {
                self.PaymentStatus.PENDING,
                self.PaymentStatus.AUTHORIZED,
                self.PaymentStatus.FAILED,
            } and any((self.payment_verification_reference, self.payment_verified_at)):
                errors['payment_status'] = 'Unverified online payment cannot have verification details.'
        if errors:
            raise ValidationError(errors)

    def _validate_item_snapshot_total(self):
        if not self.pk:
            raise ValidationError('An order must be saved before its items can be validated.')
        item_rows = list(self.items.values_list('line_total_inclusive', flat=True))
        if not item_rows:
            raise ValidationError({'items': 'An order must contain at least one item.'})
        if sum(item_rows, Decimal('0.00')) != self.items_subtotal_inclusive:
            raise ValidationError({
                'items_subtotal_inclusive': 'The subtotal must equal the order item snapshots.'
            })

    def _is_cod_snapshot_creation(self):
        return (
            self.payment_method == self.PaymentMethod.COD
            and self.status == self.Status.CONFIRMED
            and self.confirmed_at is not None
            and self.payment_status == self.PaymentStatus.PENDING
            and not self.status_history.exists()
        )

    def save(self, *args, **kwargs):
        creating = self._state.adding
        using = kwargs.get('using') or self._state.db or 'default'
        with transaction.atomic(using=using):
            if creating:
                customer_model = self._meta.get_field('customer').remote_field.model
                self.customer = customer_model._base_manager.using(using).select_for_update().get(
                    pk=self.customer_id,
                )
                if self.delivery_address_id:
                    address_model = self._meta.get_field('delivery_address').remote_field.model
                    self.delivery_address = address_model._base_manager.using(using).select_for_update().get(
                        pk=self.delivery_address_id,
                    )
            if self.pk:
                stored = type(self)._base_manager.using(using).select_for_update().filter(
                    pk=self.pk,
                ).first()
                if stored:
                    immutable_fields = OrderQuerySet.SNAPSHOT_FIELDS | {
                        'payment_status',
                        'status',
                        'cancellation_reason',
                        'confirmed_at',
                        'shipped_at',
                        'out_for_delivery_at',
                        'delivered_at',
                        'cancelled_at',
                        'expired_at',
                        'cod_collected_at',
                        'cod_collected_by_id',
                        'cod_collection_idempotency_key',
                        'payment_verification_reference',
                        'payment_verified_at',
                    }
                    if any(
                        getattr(stored, field) != getattr(self, field)
                        for field in immutable_fields
                    ):
                        raise ValidationError(
                            'Persisted order snapshots and lifecycle fields must use controlled transitions.'
                        )
                    if (
                        stored.delivery_address_id != self.delivery_address_id
                        and self.delivery_address_id is not None
                    ):
                        raise ValidationError('The source address cannot be replaced after order creation.')
            self.full_clean()
            result = super().save(*args, **kwargs)
            if creating and not getattr(self, '_defer_creation_history', False):
                initial_history = OrderStatusHistory(
                    order=self,
                    previous_status=None,
                    new_status=self.status,
                    actor=self.customer,
                    actor_type=OrderStatusHistory.ActorType.CUSTOMER,
                    reason_code='order_created',
                )
                initial_history._order_transition_authorized = True
                initial_history.save(using=using)
        return result

    def record_cod_collection(self, *, actor, idempotency_key):
        """Record an Admin-verified COD collection once, with its audit identity."""
        if not idempotency_key:
            raise ValidationError({'idempotency_key': 'An idempotency key is required.'})
        if actor is None:
            raise ValidationError({'actor': 'An authorized Admin must record COD collection.'})

        using = self._state.db or 'default'
        with transaction.atomic(using=using):
            order = type(self)._base_manager.using(using).select_for_update().get(pk=self.pk)
            user_model = self._meta.get_field('cod_collected_by').remote_field.model
            locked_actor = user_model._base_manager.using(using).select_for_update().get(pk=actor.pk)
            if (
                locked_actor.role != 'admin'
                or not locked_actor.is_active
                or locked_actor.is_blocked
            ):
                raise ValidationError({'actor': 'Only an active, unblocked Admin may record collection.'})

            if order.cod_collection_idempotency_key is not None:
                if (
                    order.cod_collection_idempotency_key == idempotency_key
                    and order.cod_collected_by_id == locked_actor.pk
                ):
                    return order
                raise ValidationError({'idempotency_key': 'COD collection was already recorded.'})
            if type(self)._base_manager.using(using).filter(
                cod_collection_idempotency_key=idempotency_key,
            ).exists():
                raise ValidationError({'idempotency_key': 'This key was used for another collection.'})
            if order.payment_method != self.PaymentMethod.COD:
                raise ValidationError({'payment_method': 'Collection recording is only for COD orders.'})
            if order.payment_status != self.PaymentStatus.PENDING:
                raise ValidationError({'payment_status': 'This COD payment is not awaiting collection.'})
            if order.status not in {self.Status.OUT_FOR_DELIVERY, self.Status.DELIVERED}:
                raise ValidationError({'status': 'COD collection can be recorded only at delivery.'})

            now = timezone.now()
            type(self)._base_manager.using(using).filter(pk=order.pk).update(
                payment_status=self.PaymentStatus.PAID,
                cod_collected_at=now,
                cod_collected_by=locked_actor,
                cod_collection_idempotency_key=idempotency_key,
                updated_at=now,
            )
            order.refresh_from_db(using=using)
            return order

    def transition_to(
        self,
        new_status,
        *,
        actor=None,
        reason='',
        idempotency_key=None,
        source='system',
        payment_status=None,
    ):
        """Apply a controlled, audited order status transition atomically."""
        if not idempotency_key:
            raise ValidationError({'idempotency_key': 'An idempotency key is required.'})
        reason = (reason or '').strip()
        using = self._state.db or 'default'

        with transaction.atomic(using=using):
            order = type(self)._base_manager.using(using).select_for_update().get(pk=self.pk)
            previous_status = order.status
            actor_type = source
            if actor is not None:
                if actor.role == 'customer':
                    actor_type = OrderStatusHistory.ActorType.CUSTOMER
                    if (
                        actor.pk != order.customer_id
                        or not actor.is_active
                        or actor.is_blocked
                        or new_status != self.Status.CANCELLED
                    ):
                        raise ValidationError('Customers may only cancel their own pre-shipment orders.')
                elif actor.role == 'admin' and actor.is_active and not actor.is_blocked:
                    actor_type = OrderStatusHistory.ActorType.ADMIN
                else:
                    raise ValidationError('The actor cannot change order status.')
            elif source not in {
                OrderStatusHistory.ActorType.SYSTEM,
                OrderStatusHistory.ActorType.PROVIDER,
            }:
                raise ValidationError({'source': 'Invalid system transition source.'})

            existing = OrderStatusHistory.objects.using(using).filter(
                idempotency_key=idempotency_key,
            ).first()
            if existing:
                if (
                    existing.order_id == order.pk
                    and existing.new_status == new_status
                    and existing.actor_id == getattr(actor, 'pk', None)
                    and existing.actor_type == actor_type
                    and existing.reason == reason
                    and existing.requested_payment_status == payment_status
                ):
                    return order
                raise ValidationError({'idempotency_key': 'This key conflicts with the original transition request.'})

            if new_status not in self.TRANSITIONS.get(previous_status, set()):
                raise ValidationError({
                    'status': f'Transition from {previous_status} to {new_status} is not allowed.'
                })
            if (
                order.payment_method == self.PaymentMethod.RAZORPAY
                and order.payment_status == self.PaymentStatus.PENDING
                and new_status == self.Status.CONFIRMED
            ):
                raise ValidationError({
                    'status': 'An online order requires verified payment before confirmation.'
                })
            if new_status == self.Status.CANCELLED and not reason:
                raise ValidationError({'reason': 'A cancellation reason is required.'})
            if actor_type == OrderStatusHistory.ActorType.CUSTOMER and previous_status not in {
                self.Status.PENDING_PAYMENT,
                self.Status.CONFIRMED,
                self.Status.PROCESSING,
            }:
                raise ValidationError('Customer cancellation is unavailable after shipment handoff.')
            if new_status == self.Status.EXPIRED and actor_type != OrderStatusHistory.ActorType.SYSTEM:
                raise ValidationError('Only the system may expire an order.')
            if actor_type == OrderStatusHistory.ActorType.SYSTEM and new_status != self.Status.EXPIRED:
                raise ValidationError('System status transitions are limited to reservation expiry.')
            if actor_type == OrderStatusHistory.ActorType.PROVIDER:
                raise ValidationError('Online confirmation requires the verified payment flow, which is not implemented yet.')
            if payment_status is not None:
                raise ValidationError('Payment status can only change through a verified payment operation.')

            now = timezone.now()
            update_values = {'status': new_status, 'updated_at': now}
            if payment_status is not None:
                update_values['payment_status'] = payment_status
            if new_status == self.Status.CONFIRMED:
                update_values['confirmed_at'] = now
            elif new_status == self.Status.SHIPPED:
                update_values['shipped_at'] = now
            elif new_status == self.Status.OUT_FOR_DELIVERY:
                update_values['out_for_delivery_at'] = now
            elif new_status == self.Status.DELIVERED:
                update_values['delivered_at'] = now
            elif new_status == self.Status.CANCELLED:
                update_values['cancelled_at'] = now
                update_values['cancellation_reason'] = reason
            elif new_status == self.Status.EXPIRED:
                update_values['expired_at'] = now

            if new_status == self.Status.CONFIRMED:
                order._validate_item_snapshot_total()
            if new_status == self.Status.CANCELLED:
                refund_pending = False
                if order.payment_method == self.PaymentMethod.RAZORPAY:
                    from .services import create_order_refund_requests_locked

                    refund_pending = create_order_refund_requests_locked(
                        order=order,
                        actor=actor,
                        reason=reason,
                        idempotency_key=idempotency_key,
                        using=using,
                    )
                    if refund_pending:
                        update_values['payment_status'] = self.PaymentStatus.REFUND_PENDING
                from .services import restore_or_release_order_inventory_locked

                restore_or_release_order_inventory_locked(
                    order=order,
                    actor=actor,
                    reason=reason,
                    idempotency_key=idempotency_key,
                    using=using,
                )
            type(self)._base_manager.using(using).filter(pk=order.pk).update(**update_values)
            order.refresh_from_db(using=using)
            history = OrderStatusHistory(
                order=order,
                previous_status=previous_status,
                new_status=new_status,
                actor=actor,
                actor_type=actor_type,
                reason_code=f'order_{new_status}',
                reason=reason,
                requested_payment_status=payment_status,
                idempotency_key=idempotency_key,
            )
            history._order_transition_authorized = True
            history.save(using=using)
            return order

    def delete(self, using=None, keep_parents=False):
        raise ValidationError('Orders are retained as historical records and cannot be deleted.')


class OrderItemQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError('Order item snapshots must be updated through model validation.')

    def bulk_create(self, objs, **kwargs):
        raise ValidationError('Order items must be saved individually with their order lock.')

    def delete(self):
        order_ids = sorted(set(self.values_list('order_id', flat=True)))
        using = self.db
        with transaction.atomic(using=using):
            locked_orders = list(
                Order._base_manager.using(using).select_for_update()
                .filter(pk__in=order_ids).order_by('pk')
            )
            if any(order.confirmed_at is not None for order in locked_orders):
                raise ValidationError('Confirmed order item snapshots cannot be deleted.')
            return super().delete()


class OrderItem(models.Model):
    order = models.ForeignKey(
        Order,
        on_delete=models.PROTECT,
        related_name='items',
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name='order_items',
    )
    product_name_snapshot = models.CharField(max_length=200)
    unit_price_inclusive = models.DecimalField(max_digits=12, decimal_places=2)
    quantity = models.PositiveIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(MAX_CART_ITEM_QUANTITY)],
    )
    line_total_inclusive = models.DecimalField(max_digits=16, decimal_places=2)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = OrderItemQuerySet.as_manager()

    class Meta:
        ordering = ('id',)
        constraints = [
            models.UniqueConstraint(
                fields=('order', 'product'),
                name='catalog_orderitem_order_product_uniq',
            ),
            models.CheckConstraint(
                condition=(
                    Q(quantity__gt=0)
                    & Q(quantity__lte=MAX_CART_ITEM_QUANTITY)
                ),
                name='catalog_orderitem_quantity_range',
            ),
            models.CheckConstraint(
                condition=Q(unit_price_inclusive__gt=Decimal('0.00')),
                name='catalog_orderitem_unit_price_positive',
            ),
            models.CheckConstraint(
                condition=Q(
                    line_total_inclusive=(
                        models.F('unit_price_inclusive') * models.F('quantity')
                    ),
                ),
                name='catalog_orderitem_total_matches_qty',
            ),
            models.CheckConstraint(
                condition=~Q(product_name_snapshot=''),
                name='catalog_orderitem_name_nonempty',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if not (self.product_name_snapshot or '').strip():
            errors['product_name_snapshot'] = 'The product name snapshot is required.'
        if self.quantity and self.quantity > MAX_CART_ITEM_QUANTITY:
            errors['quantity'] = f'Quantity cannot exceed {MAX_CART_ITEM_QUANTITY}.'
        if self.unit_price_inclusive is not None and self.quantity:
            expected_total = self.unit_price_inclusive * self.quantity
            if self.line_total_inclusive != expected_total:
                errors['line_total_inclusive'] = 'The line total must equal unit price times quantity.'
        if self._state.adding and self.product_id and self.quantity:
            product_snapshot = Product.objects.filter(pk=self.product_id).values(
                'maximum_quantity_per_customer', 'name', 'price',
            ).first()
            if product_snapshot:
                if self.quantity > product_snapshot['maximum_quantity_per_customer']:
                    errors['quantity'] = 'Quantity exceeds the product limit for one customer.'
                if self.product_name_snapshot != product_snapshot['name']:
                    errors['product_name_snapshot'] = 'The name must match the current product.'
                if self.unit_price_inclusive != product_snapshot['price']:
                    errors['unit_price_inclusive'] = 'The price must match the current GST-inclusive product price.'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        using = kwargs.get('using') or self._state.db or 'default'
        creating = self._state.adding
        with transaction.atomic(using=using):
            old_item = None
            if self.pk:
                old_item = type(self)._base_manager.using(using).filter(pk=self.pk).values(
                    'order_id', 'product_id',
                ).first()
                if old_item and old_item['order_id'] != self.order_id:
                    raise ValidationError('An order item cannot be moved to a different order.')
                if old_item and old_item['product_id'] != self.product_id:
                    raise ValidationError('An order item cannot be changed to a different product.')

            order = Order._base_manager.using(using).select_for_update().get(pk=self.order_id)
            is_cod_snapshot_creation = order._is_cod_snapshot_creation()
            if (
                order.confirmed_at is not None and not is_cod_snapshot_creation
            ) or (
                order.status != Order.Status.PENDING_PAYMENT and not is_cod_snapshot_creation
            ):
                raise ValidationError('Order items cannot change after order confirmation.')
            if not creating:
                type(self)._base_manager.using(using).select_for_update().get(pk=self.pk)
            Product._base_manager.using(using).select_for_update().get(pk=self.product_id)
            self.full_clean()
            return super().save(*args, **kwargs)

    def delete(self, using=None, keep_parents=False):
        using = using or self._state.db or 'default'
        with transaction.atomic(using=using):
            order = Order._base_manager.using(using).select_for_update().get(pk=self.order_id)
            if order.confirmed_at is not None or order.status not in {
                Order.Status.PENDING_PAYMENT,
            }:
                raise ValidationError('Confirmed order item snapshots cannot be deleted.')
            return super().delete(using=using, keep_parents=keep_parents)

    def __str__(self):
        return f'{self.quantity} x {self.product_name_snapshot}'


class InventoryReservationQuerySet(models.QuerySet):
    CONTROLLED_FIELDS = {
        'order_item', 'order_item_id', 'quantity', 'status', 'expires_at',
        'resolved_at',
    }

    def update(self, **kwargs):
        if self.CONTROLLED_FIELDS.intersection(kwargs):
            raise ValidationError('Reservations must be changed through inventory services.')
        return super().update(**kwargs)

    def delete(self):
        raise ValidationError('Inventory reservations are retained as audit records.')

    def bulk_create(self, objs, **kwargs):
        raise ValidationError('Reservations must be created through inventory services.')


class InventoryReservation(models.Model):
    class Status(models.TextChoices):
        ACTIVE = 'active', 'Active'
        COMMITTED = 'committed', 'Committed'
        RELEASED = 'released', 'Released'
        EXPIRED = 'expired', 'Expired'

    order_item = models.OneToOneField(
        OrderItem,
        on_delete=models.PROTECT,
        related_name='inventory_reservation',
    )
    quantity = models.PositiveIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(MAX_CART_ITEM_QUANTITY)],
    )
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.ACTIVE)
    expires_at = models.DateTimeField()
    resolved_at = models.DateTimeField(null=True, blank=True)
    idempotency_key = models.UUIDField(default=uuid4, unique=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = InventoryReservationQuerySet.as_manager()

    class Meta:
        ordering = ('expires_at', 'id')
        indexes = [
            models.Index(fields=('status', 'expires_at'), name='cat_inv_res_status_exp_idx'),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(quantity__gt=0) & Q(quantity__lte=MAX_CART_ITEM_QUANTITY),
                name='catalog_inv_res_quantity_range',
            ),
            models.CheckConstraint(
                condition=Q(status__in=['active', 'committed', 'released', 'expired']),
                name='catalog_inv_res_status_valid',
            ),
            models.CheckConstraint(
                condition=models.Q(expires_at__gt=models.F('created_at')),
                name='catalog_inv_res_expiry_after_create',
            ),
            models.CheckConstraint(
                condition=(
                    (Q(status='active') & Q(resolved_at__isnull=True))
                    | (~Q(status='active') & Q(resolved_at__isnull=False))
                ),
                name='catalog_inv_res_resolution_consistent',
            ),
        ]

    def clean(self):
        super().clean()
        if self.order_item_id:
            order = self.order_item.order
            if order.payment_method != Order.PaymentMethod.RAZORPAY:
                raise ValidationError({'order_item': 'Only online orders may reserve stock.'})
            if self.quantity != self.order_item.quantity:
                raise ValidationError({'quantity': 'Reservation quantity must match its order item.'})

    def save(self, *args, **kwargs):
        if not getattr(self, '_inventory_service_authorized', False):
            raise ValidationError('Reservations must be written through inventory services.')
        if not self._state.adding:
            raise ValidationError('Reservation updates must use the controlled inventory service.')
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, using=None, keep_parents=False):
        raise ValidationError('Inventory reservations are retained as audit records.')

    def __str__(self):
        return f'Reservation {self.pk} for order item {self.order_item_id}'


class InventoryMovementQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError('Inventory movements are append-only.')

    def delete(self):
        raise ValidationError('Inventory movements are append-only.')

    def bulk_create(self, objs, **kwargs):
        raise ValidationError('Inventory movements must be appended individually.')


class InventoryMovement(models.Model):
    class Type(models.TextChoices):
        STOCK_RECEIPT = 'stock_receipt', 'Stock receipt'
        STOCK_ADJUSTMENT = 'stock_adjustment', 'Stock adjustment'
        SALE_COMMIT = 'sale_commit', 'Sale committed'
        SALE_RESTORE = 'sale_restore', 'Sale restored'
        RESERVATION_HOLD = 'reservation_hold', 'Reservation held'
        RESERVATION_RELEASE = 'reservation_release', 'Reservation released'
        RESERVATION_COMMIT = 'reservation_commit', 'Reservation committed'
        QUARANTINE = 'quarantine', 'Moved to quarantine'
        QUARANTINE_RELEASE = 'quarantine_release', 'Released from quarantine'
        NON_SALEABLE = 'non_saleable', 'Moved to non-saleable stock'
        NON_SALEABLE_RELEASE = 'non_saleable_release', 'Released from non-saleable stock'

    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name='inventory_movements',
    )
    order_item = models.ForeignKey(
        OrderItem,
        on_delete=models.PROTECT,
        related_name='inventory_movements',
        null=True,
        blank=True,
    )
    reservation = models.ForeignKey(
        InventoryReservation,
        on_delete=models.PROTECT,
        related_name='movements',
        null=True,
        blank=True,
    )
    movement_type = models.CharField(max_length=24, choices=Type.choices)
    quantity = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    physical_delta = models.IntegerField(default=0)
    reserved_delta = models.IntegerField(default=0)
    quarantined_delta = models.IntegerField(default=0)
    non_saleable_delta = models.IntegerField(default=0)
    reason_code = models.CharField(max_length=80)
    reason = models.TextField(blank=True)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='inventory_movements',
        null=True,
        blank=True,
    )
    idempotency_key = models.UUIDField(default=uuid4, unique=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = InventoryMovementQuerySet.as_manager()

    class Meta:
        ordering = ('created_at', 'id')
        indexes = [
            models.Index(fields=('product', 'created_at'), name='cat_inv_move_product_time_idx'),
            models.Index(fields=('order_item', 'movement_type'), name='cat_inv_move_item_type_idx'),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(quantity__gt=0),
                name='catalog_inv_move_quantity_positive',
            ),
            models.CheckConstraint(
                condition=Q(movement_type__in=[
                    'stock_receipt', 'stock_adjustment', 'sale_commit',
                    'sale_restore', 'reservation_hold', 'reservation_release',
                    'reservation_commit', 'quarantine', 'quarantine_release',
                    'non_saleable', 'non_saleable_release',
                ]),
                name='catalog_inv_move_type_valid',
            ),
            models.CheckConstraint(
                condition=~Q(
                    physical_delta=0,
                    reserved_delta=0,
                    quarantined_delta=0,
                    non_saleable_delta=0,
                ),
                name='catalog_inv_move_nonzero_delta',
            ),
            models.CheckConstraint(
                condition=(
                    (Q(movement_type='stock_receipt')
                     & Q(physical_delta=models.F('quantity'))
                     & Q(reserved_delta=0, quarantined_delta=0, non_saleable_delta=0))
                    | (Q(movement_type='stock_adjustment')
                       & Q(physical_delta=-models.F('quantity'))
                       & Q(reserved_delta=0, quarantined_delta=0, non_saleable_delta=0))
                    | (Q(movement_type='sale_commit')
                       & Q(physical_delta=-models.F('quantity'))
                       & Q(reserved_delta=0, quarantined_delta=0, non_saleable_delta=0))
                    | (Q(movement_type='sale_restore')
                       & Q(physical_delta=models.F('quantity'))
                       & Q(reserved_delta=0, quarantined_delta=0, non_saleable_delta=0))
                    | (Q(movement_type='reservation_hold')
                       & Q(physical_delta=0, reserved_delta=models.F('quantity'))
                       & Q(quarantined_delta=0, non_saleable_delta=0))
                    | (Q(movement_type='reservation_release')
                       & Q(physical_delta=0, reserved_delta=-models.F('quantity'))
                       & Q(quarantined_delta=0, non_saleable_delta=0))
                    | (Q(movement_type='reservation_commit')
                       & Q(physical_delta=-models.F('quantity'))
                       & Q(reserved_delta=-models.F('quantity'))
                       & Q(quarantined_delta=0, non_saleable_delta=0))
                    | (Q(movement_type='quarantine')
                       & Q(physical_delta=0, reserved_delta=0)
                       & Q(quarantined_delta=models.F('quantity'), non_saleable_delta=0))
                    | (Q(movement_type='quarantine_release')
                       & Q(physical_delta=0, reserved_delta=0)
                       & Q(quarantined_delta=-models.F('quantity'), non_saleable_delta=0))
                    | (Q(movement_type='non_saleable')
                       & Q(physical_delta=0, reserved_delta=0, quarantined_delta=0)
                       & Q(non_saleable_delta=models.F('quantity')))
                    | (Q(movement_type='non_saleable_release')
                       & Q(physical_delta=0, reserved_delta=0, quarantined_delta=0)
                       & Q(non_saleable_delta=-models.F('quantity')))
                ),
                name='catalog_inv_move_delta_type',
            ),
            models.CheckConstraint(
                condition=(
                    (Q(movement_type__in=(
                        'stock_receipt', 'stock_adjustment', 'quarantine',
                        'quarantine_release', 'non_saleable',
                        'non_saleable_release',
                    )) & Q(order_item__isnull=True, reservation__isnull=True))
                    | (Q(movement_type='sale_commit')
                       & Q(order_item__isnull=False, reservation__isnull=True))
                    | (Q(movement_type='sale_restore')
                       & Q(order_item__isnull=False))
                    | (Q(movement_type__in=(
                        'reservation_hold', 'reservation_release', 'reservation_commit',
                    )) & Q(order_item__isnull=False, reservation__isnull=False))
                ),
                name='catalog_inv_move_links_valid',
            ),
            models.UniqueConstraint(
                fields=('order_item',),
                condition=Q(movement_type__in=('sale_commit', 'reservation_commit')),
                name='catalog_inv_move_item_once',
            ),
            models.UniqueConstraint(
                fields=('order_item',),
                condition=Q(movement_type='sale_restore'),
                name='catalog_inv_move_restore_once',
            ),
            models.UniqueConstraint(
                fields=('reservation', 'movement_type'),
                condition=Q(movement_type__in=(
                    'reservation_hold', 'reservation_release', 'reservation_commit',
                )),
                name='catalog_inv_move_res_once',
            ),
        ]

    def clean(self):
        super().clean()
        deltas = (
            self.physical_delta,
            self.reserved_delta,
            self.quarantined_delta,
            self.non_saleable_delta,
        )
        if not any(deltas):
            raise ValidationError({'physical_delta': 'A movement must change at least one stock bucket.'})
        if self.order_item_id and self.product_id != self.order_item.product_id:
            raise ValidationError({'product': 'Movement product must match the order item.'})
        if self.reservation_id:
            if (
                self.order_item_id
                and self.reservation.order_item_id != self.order_item_id
            ):
                raise ValidationError({'reservation': 'Movement reservation must belong to its order item.'})
            reservation_product_id = self.reservation.order_item.product_id
            if self.product_id != reservation_product_id:
                raise ValidationError({'product': 'Movement product must match the reservation.'})
        expected_deltas = {
            self.Type.STOCK_RECEIPT: (self.quantity, 0, 0, 0),
            self.Type.SALE_COMMIT: (-self.quantity, 0, 0, 0),
            self.Type.SALE_RESTORE: (self.quantity, 0, 0, 0),
            self.Type.RESERVATION_HOLD: (0, self.quantity, 0, 0),
            self.Type.RESERVATION_RELEASE: (0, -self.quantity, 0, 0),
            self.Type.RESERVATION_COMMIT: (-self.quantity, -self.quantity, 0, 0),
            self.Type.QUARANTINE: (0, 0, self.quantity, 0),
            self.Type.QUARANTINE_RELEASE: (0, 0, -self.quantity, 0),
            self.Type.NON_SALEABLE: (0, 0, 0, self.quantity),
            self.Type.NON_SALEABLE_RELEASE: (0, 0, 0, -self.quantity),
        }
        if self.movement_type in expected_deltas and deltas != expected_deltas[self.movement_type]:
            raise ValidationError({'movement_type': 'Movement deltas do not match its movement type and quantity.'})
        if self.movement_type == self.Type.STOCK_ADJUSTMENT and (
            self.physical_delta != -self.quantity
            or any((self.reserved_delta, self.quarantined_delta, self.non_saleable_delta))
        ):
            raise ValidationError({'movement_type': 'A stock adjustment must reduce physical stock by its quantity.'})

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError('Inventory movements are append-only.')
        if not getattr(self, '_inventory_service_authorized', False):
            raise ValidationError('Inventory movements must be recorded through inventory services.')
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, using=None, keep_parents=False):
        raise ValidationError('Inventory movements are append-only.')

    def __str__(self):
        return f'{self.movement_type} {self.quantity} for product {self.product_id}'


class OrderStatusHistoryQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError('Order status history is append-only.')

    def delete(self):
        raise ValidationError('Order status history is append-only.')

    def bulk_create(self, objs, **kwargs):
        raise ValidationError('Order status history must be appended through individual saves.')


class OrderStatusHistory(models.Model):
    class ActorType(models.TextChoices):
        CUSTOMER = 'customer', 'Customer'
        ADMIN = 'admin', 'Admin'
        SYSTEM = 'system', 'System'
        PROVIDER = 'provider', 'Payment provider'

    order = models.ForeignKey(
        Order,
        on_delete=models.PROTECT,
        related_name='status_history',
    )
    previous_status = models.CharField(
        max_length=32,
        choices=Order.Status.choices,
        null=True,
        blank=True,
    )
    new_status = models.CharField(max_length=32, choices=Order.Status.choices)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='order_status_changes',
        null=True,
        blank=True,
    )
    actor_type = models.CharField(max_length=12, choices=ActorType.choices)
    reason_code = models.CharField(max_length=80)
    reason = models.TextField(blank=True)
    requested_payment_status = models.CharField(
        max_length=24,
        choices=Order.PaymentStatus.choices,
        null=True,
        blank=True,
    )
    idempotency_key = models.UUIDField(default=uuid4, unique=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = OrderStatusHistoryQuerySet.as_manager()

    class Meta:
        ordering = ('created_at', 'id')
        indexes = [
            models.Index(fields=('order', 'created_at'), name='cat_orderhist_order_time_idx'),
        ]
        constraints = [
            models.CheckConstraint(
                condition=(
                    ~Q(new_status=Order.Status.CANCELLED)
                    | Q(reason__regex=r'\S')
                ),
                name='catalog_orderhistory_cancel_reason',
            ),
            models.CheckConstraint(
                condition=(
                    Q(requested_payment_status__isnull=True)
                    | Q(requested_payment_status__in=[
                        value for value, _ in Order.PaymentStatus.choices
                    ])
                ),
                name='catalog_orderhistory_payment_status_valid',
            ),
            models.CheckConstraint(
                condition=Q(new_status__in=[value for value, _ in Order.Status.choices]),
                name='catalog_orderhistory_new_status_valid',
            ),
            models.CheckConstraint(
                condition=(
                    Q(previous_status__isnull=True)
                    | Q(previous_status__in=[value for value, _ in Order.Status.choices])
                ),
                name='catalog_orderhistory_previous_status_valid',
            ),
            models.CheckConstraint(
                condition=Q(actor_type__in=['customer', 'admin', 'system', 'provider']),
                name='catalog_orderhistory_actor_type_valid',
            ),
            models.CheckConstraint(
                condition=(
                    ~Q(actor_type__in=('system', 'provider'))
                    | Q(actor__isnull=True)
                ),
                name='catalog_orderhistory_system_no_actor',
            ),
            models.CheckConstraint(
                condition=(
                    ~Q(actor_type__in=('customer', 'admin'))
                    | Q(actor__isnull=False)
                ),
                name='catalog_orderhistory_user_has_actor',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.new_status == Order.Status.CANCELLED and not (self.reason or '').strip():
            errors['reason'] = 'A cancellation reason is required.'
        if self.actor_type == self.ActorType.SYSTEM and self.actor_id is not None:
            errors['actor'] = 'System-generated transitions must not have a user actor.'
        if (
            self.actor_type == self.ActorType.CUSTOMER
            and self.actor_id is not None
            and self.order_id
        ):
            if self.actor.role != 'customer' or self.actor_id != self.order.customer_id:
                errors['actor'] = 'Customer history must belong to the order customer.'
        if self.actor_type == self.ActorType.ADMIN and self.actor_id is not None:
            if self.actor.role != 'admin' or not self.actor.is_active or self.actor.is_blocked:
                errors['actor'] = 'Admin history requires an active, unblocked admin.'
        if errors:
            raise ValidationError(errors)

        if self.order_id and self.new_status != self.order.status:
            raise ValidationError({'new_status': 'History must match the current order status.'})
        previous = type(self).objects.filter(order_id=self.order_id).order_by(
            '-created_at', '-id',
        ).first()
        if previous is None:
            if self.previous_status is not None:
                raise ValidationError({'previous_status': 'Initial history must not have a previous status.'})
        elif previous.new_status != self.previous_status:
            raise ValidationError({'previous_status': 'History does not continue the previous status.'})
        elif self.new_status not in Order.TRANSITIONS.get(self.previous_status, set()):
            raise ValidationError({'new_status': 'This order status transition is not allowed.'})

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError('Order status history is append-only.')
        if not getattr(self, '_order_transition_authorized', False):
            raise ValidationError('Status history must be written through an order transition.')
        using = kwargs.get('using') or self._state.db or 'default'
        with transaction.atomic(using=using):
            Order._base_manager.using(using).select_for_update().get(pk=self.order_id)
            self.full_clean()
            return super().save(*args, **kwargs)

    def delete(self, using=None, keep_parents=False):
        raise ValidationError('Order status history is append-only.')

    def __str__(self):
        return f'Order {self.order_id}: {self.previous_status} → {self.new_status}'


class PaymentAttempt(models.Model):
    """A durable record of one customer-facing attempt to pay an online order."""

    class Status(models.TextChoices):
        PENDING = 'pending', 'Pending'
        AUTHORIZED = 'authorized', 'Authorized'
        FAILED = 'failed', 'Failed'
        CAPTURED = 'captured', 'Captured'

    order = models.ForeignKey(
        Order,
        on_delete=models.PROTECT,
        related_name='payment_attempts',
    )
    provider = models.CharField(max_length=24, default='razorpay')
    attempt_number = models.PositiveSmallIntegerField()
    provider_order_id = models.CharField(max_length=128, null=True, blank=True)
    amount = models.DecimalField(max_digits=16, decimal_places=2)
    currency = models.CharField(max_length=3, default='INR')
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    idempotency_key = models.UUIDField(default=uuid4, unique=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ('order_id', 'attempt_number')
        indexes = [
            models.Index(fields=('order', 'status'), name='cat_payatt_ord_stat_idx'),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=('order', 'attempt_number'),
                name='cat_payatt_order_num_uniq',
            ),
            models.UniqueConstraint(
                fields=('provider', 'provider_order_id'),
                condition=Q(provider_order_id__isnull=False),
                name='cat_payatt_provider_order_uniq',
            ),
            models.CheckConstraint(
                condition=Q(provider='razorpay'),
                name='cat_payatt_provider_valid',
            ),
            models.CheckConstraint(
                condition=Q(attempt_number__gt=0),
                name='cat_payatt_number_positive',
            ),
            models.CheckConstraint(
                condition=Q(amount__gt=Decimal('0.00')),
                name='cat_payatt_amount_positive',
            ),
            models.CheckConstraint(
                condition=Q(currency='INR'),
                name='cat_payatt_currency_inr',
            ),
            models.CheckConstraint(
                condition=Q(status__in=['pending', 'authorized', 'failed', 'captured']),
                name='cat_payatt_status_valid',
            ),
        ]

    def clean(self):
        super().clean()
        if self.order_id and self.order.payment_method != Order.PaymentMethod.RAZORPAY:
            raise ValidationError({'order': 'Payment attempts are only valid for online orders.'})

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)


class PaymentEventQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError('Provider payment events are append-only.')

    def delete(self):
        raise ValidationError('Provider payment events are retained as financial records.')

    def bulk_create(self, objs, **kwargs):
        raise ValidationError('Provider payment events must be recorded individually.')


class PaymentEvent(models.Model):
    """A verified provider capture event; provider identifiers are never overwritten."""

    class ProcessingStatus(models.TextChoices):
        INVENTORY_COMMITTED = 'inventory_committed', 'Inventory committed'
        REFUND_PENDING = 'refund_pending', 'Refund pending'
        RECONCILIATION_REQUIRED = 'reconciliation_required', 'Legacy reconciliation required'

    order = models.ForeignKey(
        Order,
        on_delete=models.PROTECT,
        related_name='payment_events',
    )
    attempt = models.ForeignKey(
        PaymentAttempt,
        on_delete=models.PROTECT,
        related_name='payment_events',
        null=True,
        blank=True,
    )
    provider = models.CharField(max_length=24, default='razorpay')
    provider_event_id = models.CharField(max_length=128)
    provider_capture_id = models.CharField(max_length=128)
    amount = models.DecimalField(max_digits=16, decimal_places=2)
    currency = models.CharField(max_length=3, default='INR')
    captured_at = models.DateTimeField()
    processing_status = models.CharField(max_length=24, choices=ProcessingStatus.choices)
    reconciliation_note = models.TextField(blank=True)
    received_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('received_at', 'id')
        indexes = [
            models.Index(fields=('order', 'processing_status'), name='cat_payevt_ord_stat_idx'),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=('provider', 'provider_event_id'),
                name='cat_payevt_provider_evt_uniq',
            ),
            models.UniqueConstraint(
                fields=('provider', 'provider_capture_id'),
                name='cat_payevt_provider_cap_uniq',
            ),
            models.CheckConstraint(
                condition=Q(provider='razorpay'),
                name='cat_payevt_provider_valid',
            ),
            models.CheckConstraint(
                condition=Q(amount__gt=Decimal('0.00')),
                name='cat_payevt_amount_positive',
            ),
            models.CheckConstraint(
                condition=Q(currency='INR'),
                name='cat_payevt_currency_inr',
            ),
            models.CheckConstraint(
                condition=Q(processing_status__in=[
                    'inventory_committed', 'refund_pending', 'reconciliation_required',
                ]),
                name='cat_payevt_status_valid',
            ),
            models.CheckConstraint(
                condition=(
                    ~Q(processing_status='reconciliation_required')
                    | ~Q(reconciliation_note='')
                ),
                name='cat_payevt_recon_note',
            ),
        ]

    objects = PaymentEventQuerySet.as_manager()

    def clean(self):
        super().clean()
        errors = {}
        if self.order_id and self.order.payment_method != Order.PaymentMethod.RAZORPAY:
            errors['order'] = 'Payment captures are only valid for online orders.'
        if self.attempt_id and self.order_id and self.attempt.order_id != self.order_id:
            errors['attempt'] = 'The payment attempt must belong to the same order.'
        if (
            self.processing_status == self.ProcessingStatus.RECONCILIATION_REQUIRED
            and not (self.reconciliation_note or '').strip()
        ):
            errors['reconciliation_note'] = 'A manual reconciliation reason is required.'
        if (
            self.processing_status != self.ProcessingStatus.RECONCILIATION_REQUIRED
            and self.reconciliation_note
        ):
            errors['reconciliation_note'] = 'Only legacy reconciliation events may have a reconciliation note.'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.pk:
            stored = type(self)._base_manager.using(kwargs.get('using') or self._state.db or 'default').filter(
                pk=self.pk,
            ).first()
            if stored and any(
                getattr(stored, field) != getattr(self, field)
                for field in (
                    'order_id', 'attempt_id', 'provider', 'provider_event_id',
                    'provider_capture_id', 'amount', 'currency', 'captured_at',
                    'processing_status', 'reconciliation_note', 'received_at',
                )
            ):
                raise ValidationError('Provider payment events are immutable after recording.')
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, using=None, keep_parents=False):
        raise ValidationError('Provider payment events are retained as financial records.')


class RefundQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError('Refund state must use the verified refund completion service.')

    def delete(self):
        raise ValidationError('Refund records are retained as financial records.')

    def bulk_create(self, objs, **kwargs):
        raise ValidationError('Refund requests must be created individually.')


class Refund(models.Model):
    """A durable refund request; creating it never represents a completed refund."""

    class Status(models.TextChoices):
        REQUESTED = 'requested', 'Requested'
        PROCESSING = 'processing', 'Processing'
        SUCCEEDED = 'succeeded', 'Succeeded'
        FAILED = 'failed', 'Failed'

    class ReasonCode(models.TextChoices):
        LATE_CAPTURE = 'late_capture', 'Capture after expiry or cancellation'
        ADDITIONAL_CAPTURE = 'additional_capture', 'Additional capture'
        ORDER_CANCELLED = 'order_cancelled', 'Online order cancelled'

    order = models.ForeignKey(
        Order,
        on_delete=models.PROTECT,
        related_name='refunds',
    )
    payment_event = models.ForeignKey(
        PaymentEvent,
        on_delete=models.PROTECT,
        related_name='refunds',
    )
    provider = models.CharField(max_length=24, default='razorpay')
    provider_refund_id = models.CharField(max_length=128, null=True, blank=True)
    amount = models.DecimalField(max_digits=16, decimal_places=2)
    currency = models.CharField(max_length=3, default='INR')
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.REQUESTED)
    reason_code = models.CharField(max_length=24, choices=ReasonCode.choices)
    reason = models.TextField(blank=True)
    idempotency_key = models.UUIDField(default=uuid4, unique=True, editable=False)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='requested_order_refunds',
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ('created_at', 'id')
        indexes = [
            models.Index(fields=('order', 'status'), name='cat_refund_ord_stat_idx'),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=('provider', 'provider_refund_id'),
                condition=Q(provider_refund_id__isnull=False),
                name='cat_refund_provider_id_uniq',
            ),
            models.CheckConstraint(
                condition=Q(provider='razorpay'),
                name='cat_refund_provider_valid',
            ),
            models.CheckConstraint(
                condition=Q(amount__gt=Decimal('0.00')),
                name='cat_refund_amount_positive',
            ),
            models.CheckConstraint(
                condition=Q(currency='INR'),
                name='cat_refund_currency_inr',
            ),
            models.CheckConstraint(
                condition=Q(status__in=['requested', 'processing', 'succeeded', 'failed']),
                name='cat_refund_status_valid',
            ),
            models.CheckConstraint(
                condition=Q(reason_code__in=['late_capture', 'additional_capture', 'order_cancelled']),
                name='cat_refund_reason_valid',
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        status='succeeded',
                        completed_at__isnull=False,
                        provider_refund_id__isnull=False,
                    ) & ~Q(provider_refund_id='')
                    | (~Q(status='succeeded') & Q(completed_at__isnull=True))
                ),
                name='cat_refund_completion_valid',
            ),
        ]

    objects = RefundQuerySet.as_manager()

    def clean(self):
        super().clean()
        errors = {}
        if self.payment_event_id and self.order_id != self.payment_event.order_id:
            errors['payment_event'] = 'The refund and capture must belong to the same order.'
        if self.payment_event_id and self.amount is not None and self.amount > self.payment_event.amount:
            errors['amount'] = 'A refund cannot exceed its captured payment amount.'
        if self.status == self.Status.SUCCEEDED and self.completed_at is None:
            errors['completed_at'] = 'A completed refund requires a completion timestamp.'
        if self.status == self.Status.SUCCEEDED and not self.provider_refund_id:
            errors['provider_refund_id'] = 'A completed refund requires its provider reference.'
        if self.status != self.Status.SUCCEEDED and self.completed_at is not None:
            errors['completed_at'] = 'Only a completed refund may have a completion timestamp.'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        using = kwargs.get('using') or self._state.db or 'default'
        if self._state.adding:
            if self.status != self.Status.REQUESTED or self.provider_refund_id or self.completed_at:
                raise ValidationError('Refunds must be created as uncompleted requests.')
        else:
            stored = type(self)._base_manager.using(using).select_for_update().filter(
                pk=self.pk,
            ).first()
            if stored:
                immutable_fields = (
                    'order_id', 'payment_event_id', 'provider', 'amount',
                    'currency', 'reason_code', 'reason', 'idempotency_key',
                    'requested_by_id', 'created_at',
                )
                if any(getattr(stored, field) != getattr(self, field) for field in immutable_fields):
                    raise ValidationError('Refund request details are immutable after creation.')
                lifecycle_changed = any(
                    getattr(stored, field) != getattr(self, field)
                    for field in ('status', 'provider_refund_id', 'completed_at')
                )
                verified_completion = getattr(self, '_verified_completion_authorized', False)
                verified_failure = getattr(self, '_verified_provider_failure_authorized', False)
                if lifecycle_changed and not (verified_completion or verified_failure):
                    raise ValidationError('Refund lifecycle changes require verified provider completion.')
                valid_completion = (
                    stored.status in {self.Status.REQUESTED, self.Status.PROCESSING}
                    and self.status == self.Status.SUCCEEDED
                    and bool(self.provider_refund_id)
                    and self.completed_at is not None
                    and verified_completion
                )
                valid_failure = (
                    stored.status in {self.Status.REQUESTED, self.Status.PROCESSING}
                    and self.status == self.Status.FAILED
                    and self.completed_at is None
                    and verified_failure
                )
                if lifecycle_changed and not (valid_completion or valid_failure):
                    raise ValidationError('This refund status transition is not allowed.')
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, using=None, keep_parents=False):
        raise ValidationError('Refund records are retained as financial records.')

    def __str__(self):
        return f'Refund {self.pk} for payment capture {self.payment_event_id}'


class RazorpayWebhookEventQuerySet(models.QuerySet):
    def delete(self):
        raise ValidationError('Razorpay webhook deliveries are retained for audit and recovery.')


class RazorpayWebhookEvent(models.Model):
    """Durable, normalized inbox row for an authenticated Razorpay webhook."""

    class Status(models.TextChoices):
        RECEIVED = 'received', 'Received'
        PROCESSED = 'processed', 'Processed'
        IGNORED = 'ignored', 'Ignored'
        FAILED = 'failed', 'Failed'
        RECONCILIATION_REQUIRED = 'reconciliation_required', 'Reconciliation required'

    provider_event_id = models.CharField(max_length=128, unique=True)
    event_type = models.CharField(max_length=64)
    provider_payment_id = models.CharField(max_length=128, blank=True)
    provider_order_id = models.CharField(max_length=128, blank=True)
    provider_refund_id = models.CharField(max_length=128, blank=True)
    provider_receipt = models.CharField(max_length=128, blank=True)
    amount_paise = models.PositiveBigIntegerField(null=True, blank=True)
    currency = models.CharField(max_length=3, blank=True)
    occurred_at = models.DateTimeField(null=True, blank=True)
    payload_fingerprint = models.CharField(max_length=64)
    status = models.CharField(max_length=32, choices=Status.choices, default=Status.RECEIVED)
    processing_attempt_count = models.PositiveSmallIntegerField(default=0)
    safe_error_code = models.CharField(max_length=64, blank=True)
    received_at = models.DateTimeField(auto_now_add=True)
    processed_at = models.DateTimeField(null=True, blank=True)
    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name='razorpay_webhook_events', null=True, blank=True)
    attempt = models.ForeignKey(PaymentAttempt, on_delete=models.PROTECT, related_name='razorpay_webhook_events', null=True, blank=True)
    payment_event = models.ForeignKey(PaymentEvent, on_delete=models.PROTECT, related_name='razorpay_webhook_events', null=True, blank=True)
    refund = models.ForeignKey(Refund, on_delete=models.PROTECT, related_name='razorpay_webhook_events', null=True, blank=True)

    objects = RazorpayWebhookEventQuerySet.as_manager()

    class Meta:
        ordering = ('received_at', 'id')
        indexes = [
            models.Index(fields=('status', 'received_at'), name='cat_rzw_evt_status_time_idx'),
            models.Index(fields=('provider_payment_id',), name='cat_rzw_evt_payment_idx'),
        ]
        constraints = [
            models.CheckConstraint(condition=~Q(provider_event_id=''), name='cat_rzw_evt_event_id_nonempty'),
            models.CheckConstraint(condition=~Q(event_type=''), name='cat_rzw_evt_type_nonempty'),
            models.CheckConstraint(condition=Q(status__in=['received', 'processed', 'ignored', 'failed', 'reconciliation_required']), name='cat_rzw_evt_status_valid'),
            models.CheckConstraint(
                condition=(Q(status__in=['processed', 'ignored']) & Q(processed_at__isnull=False))
                | (~Q(status__in=['processed', 'ignored']) & Q(processed_at__isnull=True)),
                name='cat_rzw_evt_proc_time_valid',
            ),
        ]

    def clean(self):
        super().clean()
        if len(self.payload_fingerprint) != 64:
            raise ValidationError({'payload_fingerprint': 'A SHA-256 payload fingerprint is required.'})
        if self.attempt_id and self.order_id and self.attempt.order_id != self.order_id:
            raise ValidationError({'attempt': 'The attempt must belong to the same order.'})
        if self.payment_event_id and self.order_id and self.payment_event.order_id != self.order_id:
            raise ValidationError({'payment_event': 'The capture must belong to the same order.'})
        if self.refund_id and self.order_id and self.refund.order_id != self.order_id:
            raise ValidationError({'refund': 'The refund must belong to the same order.'})

    def delete(self, using=None, keep_parents=False):
        raise ValidationError('Razorpay webhook deliveries are retained for audit and recovery.')


class PaymentProviderOperationQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError('Provider operation state must use the operation service.')

    def delete(self):
        raise ValidationError('Provider operations are retained for idempotency and recovery.')

    def bulk_create(self, objs, **kwargs):
        raise ValidationError('Provider operations must be created individually.')


class PaymentProviderOperation(models.Model):
    class Type(models.TextChoices):
        CREATE_ORDER = 'create_order', 'Create provider order'
        CREATE_REFUND = 'create_refund', 'Create provider refund'

    class Status(models.TextChoices):
        PENDING = 'pending', 'Pending'
        SUBMITTING = 'submitting', 'Submitting'
        SUCCEEDED = 'succeeded', 'Succeeded'
        UNKNOWN = 'unknown', 'Unknown outcome'
        FAILED = 'failed', 'Failed'
        RECONCILIATION_REQUIRED = 'reconciliation_required', 'Reconciliation required'

    operation_type = models.CharField(max_length=24, choices=Type.choices)
    payment_attempt = models.ForeignKey(PaymentAttempt, on_delete=models.PROTECT, related_name='provider_operations', null=True, blank=True)
    refund = models.ForeignKey(Refund, on_delete=models.PROTECT, related_name='provider_operations', null=True, blank=True)
    idempotency_key = models.UUIDField(default=uuid4, unique=True, editable=False)
    request_fingerprint = models.CharField(max_length=64)
    status = models.CharField(max_length=32, choices=Status.choices, default=Status.PENDING)
    provider_reference_id = models.CharField(max_length=128, blank=True)
    attempt_count = models.PositiveSmallIntegerField(default=0)
    safe_error_code = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ('created_at', 'id')
        indexes = [models.Index(fields=('status', 'updated_at'), name='cat_payop_status_time_idx')]
        constraints = [
            models.UniqueConstraint(fields=('payment_attempt',), condition=Q(operation_type='create_order'), name='cat_payop_attempt_order_uniq'),
            models.UniqueConstraint(fields=('refund',), condition=Q(operation_type='create_refund'), name='cat_payop_refund_uniq'),
            models.UniqueConstraint(fields=('operation_type', 'provider_reference_id'), condition=~Q(provider_reference_id=''), name='cat_payop_provider_ref_uniq'),
            models.CheckConstraint(
                condition=(Q(operation_type='create_order', payment_attempt__isnull=False, refund__isnull=True)
                           | Q(operation_type='create_refund', payment_attempt__isnull=True, refund__isnull=False)),
                name='cat_payop_link_shape_valid',
            ),
            models.CheckConstraint(condition=Q(operation_type__in=['create_order', 'create_refund']), name='cat_payop_type_valid'),
            models.CheckConstraint(condition=Q(status__in=['pending', 'submitting', 'succeeded', 'unknown', 'failed', 'reconciliation_required']), name='cat_payop_status_valid'),
            models.CheckConstraint(condition=Q(request_fingerprint__regex=r'^[0-9a-f]{64}$'), name='cat_payop_fingerprint_valid'),
            models.CheckConstraint(
                condition=(~Q(status='succeeded') | ~Q(provider_reference_id='')),
                name='cat_payop_success_ref_valid',
            ),
        ]

    objects = PaymentProviderOperationQuerySet.as_manager()

    def clean(self):
        super().clean()
        if self.operation_type == self.Type.CREATE_ORDER:
            if self.payment_attempt_id is None or self.refund_id is not None:
                raise ValidationError('Create-order operations must reference only a PaymentAttempt.')
            if self.payment_attempt.order.payment_method != Order.PaymentMethod.RAZORPAY:
                raise ValidationError({'payment_attempt': 'Provider order operations require online orders.'})
        elif self.operation_type == self.Type.CREATE_REFUND:
            if self.refund_id is None or self.payment_attempt_id is not None:
                raise ValidationError('Create-refund operations must reference only a Refund.')
        else:
            raise ValidationError({'operation_type': 'Unsupported provider operation.'})

    def save(self, *args, **kwargs):
        using = kwargs.get('using') or self._state.db or 'default'
        if self._state.adding:
            if (self.status != self.Status.PENDING or self.provider_reference_id
                    or self.attempt_count):
                raise ValidationError('Provider operations must begin in pending state.')
        else:
            stored = type(self)._base_manager.using(using).filter(pk=self.pk).first()
            if stored:
                immutable = (
                    'operation_type', 'payment_attempt_id', 'refund_id',
                    'idempotency_key', 'request_fingerprint', 'created_at',
                )
                if any(getattr(stored, field) != getattr(self, field) for field in immutable):
                    raise ValidationError('Provider operation identity is immutable.')
                lifecycle_changed = any(
                    getattr(stored, field) != getattr(self, field)
                    for field in ('status', 'provider_reference_id')
                )
                if lifecycle_changed and not getattr(self, '_provider_operation_authorized', False):
                    raise ValidationError('Provider operation state must use the operation service.')
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, using=None, keep_parents=False):
        raise ValidationError('Provider operations are retained for idempotency and recovery.')

    def __str__(self):
        return f'{self.operation_type} operation {self.pk}'


class Wishlist(models.Model):
    customer = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='wishlist',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f'Wishlist {self.pk}'


class WishlistItem(models.Model):
    wishlist = models.ForeignKey(
        Wishlist,
        on_delete=models.CASCADE,
        related_name='items',
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name='wishlist_items',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=('wishlist', 'product'),
                name='catalog_wishlistitem_wishlist_product_uniq',
            ),
        ]

    def __str__(self):
        return f'{self.product} in wishlist {self.wishlist_id}'


def product_image_upload_to(instance, filename):
    extension = PurePosixPath(filename).suffix.lower()
    return f'product_images/product_{instance.product_id}/{uuid4().hex}{extension}'


class ProductImage(models.Model):
    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name='images',
    )
    image = models.ImageField(upload_to=product_image_upload_to)
    alt_text = models.CharField(max_length=255, blank=True)
    sort_order = models.PositiveSmallIntegerField(default=0)
    is_primary = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ('sort_order', 'id')
        constraints = [
            models.UniqueConstraint(
                fields=('product',),
                condition=Q(is_primary=True),
                name='catalog_product_one_primary_image_uniq',
            ),
            models.CheckConstraint(
                condition=Q(sort_order__gte=0),
                name='catalog_product_image_sort_nonnegative',
            ),
        ]

    def __str__(self):
        return f'Image for {self.product}'

    def save(self, *args, **kwargs):
        if not self.product_id:
            raise ValidationError({'product': 'A saved product is required.'})
        if not self.image:
            raise ValidationError({'image': 'An image is required.'})

        new_upload = not self.image._committed
        if new_upload:
            self.image = process_product_image(self.image.file)

        using = kwargs.get('using') or self._state.db or 'default'
        with transaction.atomic(using=using):
            Product.objects.using(using).select_for_update().get(pk=self.product_id)
            if self._state.adding:
                image_count = type(self).objects.using(using).filter(
                    product_id=self.product_id,
                ).count()
                if image_count >= MAX_PRODUCT_IMAGES:
                    raise ValidationError({
                        'image': f'A product cannot have more than {MAX_PRODUCT_IMAGES} images.'
                    })

            if self.is_primary and type(self).objects.using(using).filter(
                product_id=self.product_id,
                is_primary=True,
            ).exclude(pk=self.pk).exists():
                raise ValidationError({'is_primary': 'This product already has a primary image.'})

            try:
                return super().save(*args, **kwargs)
            except Exception:
                # File storage is not part of the database transaction. Remove
                # this upload if the database write fails after storage saves it.
                if new_upload and self.image.name:
                    self.image.storage.delete(self.image.name)
                raise
