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
    discount_percentage = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal('0.00'),
        validators=[
            MinValueValidator(Decimal('0.00')),
            MaxValueValidator(Decimal('99.00')),
        ],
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
                condition=(
                    Q(discount_percentage__gte=Decimal('0.00'))
                    & Q(discount_percentage__lte=Decimal('99.00'))
                ),
                name='cat_prod_discount_range',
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

    def clean(self):
        super().clean()
        self._meta.get_field('discount_percentage').clean(
            self.discount_percentage,
            self,
        )

    @property
    def calculated_price(self):
        from .pricing import calculate_product_price

        return calculate_product_price(self.price, self.discount_percentage)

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
                'discount_percentage',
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
            if stored_product and 'discount_percentage' not in update_fields:
                self.discount_percentage = stored_product['discount_percentage']
            required_fields = {'slug'}
            if self.is_deleted:
                required_fields.update({'is_published', 'updated_at'})
            kwargs['update_fields'] = set(update_fields) | required_fields

        self.clean()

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
                    from inventory.services import record_product_stock_adjustment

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
                from inventory.services import record_product_stock_adjustment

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
