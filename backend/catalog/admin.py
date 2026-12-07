from django.contrib import admin

from .constants import MAX_PRODUCT_IMAGES
from .models import Category, Product, ProductImage


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ('id', 'name', 'slug', 'is_active', 'is_deleted', 'created_at', 'updated_at')
    list_filter = ('is_active', 'is_deleted', 'created_at')
    search_fields = ('name', 'slug', 'description')
    ordering = ('-created_at', '-id')
    readonly_fields = ('is_deleted', 'created_at', 'updated_at')


class ProductImageInline(admin.TabularInline):
    model = ProductImage
    extra = 0
    max_num = MAX_PRODUCT_IMAGES
    validate_max = True
    fields = ('image', 'alt_text', 'sort_order', 'is_primary', 'created_at')
    readonly_fields = ('created_at',)


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = (
        'id',
        'name',
        'slug',
        'category',
        'price',
        'stock_quantity',
        'is_published',
        'is_deleted',
        'created_at',
    )
    list_filter = ('is_published', 'is_deleted', 'category', 'created_at')
    search_fields = ('name', 'slug', 'description')
    ordering = ('-created_at', '-id')
    readonly_fields = ('slug', 'is_deleted', 'created_at', 'updated_at')
    inlines = (ProductImageInline,)


@admin.register(ProductImage)
class ProductImageAdmin(admin.ModelAdmin):
    list_display = ('id', 'product', 'alt_text', 'sort_order', 'is_primary', 'created_at')
    list_filter = ('is_primary', 'created_at')
    search_fields = ('product__name', 'product__slug', 'alt_text')
    ordering = ('product_id', 'sort_order', 'id')
    readonly_fields = ('created_at', 'updated_at')
