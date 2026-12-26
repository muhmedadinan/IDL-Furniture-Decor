from django.utils.text import slugify
from rest_framework import serializers

from .models import Category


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


class CustomerProductCategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = Category
        fields = ('id', 'name', 'slug')
