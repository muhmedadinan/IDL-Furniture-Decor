from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q
from django.db.models.functions import Lower
from django.utils import timezone
from django.utils.text import slugify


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

            from apps.products.models import Product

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
        db_table = 'catalog_category'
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
