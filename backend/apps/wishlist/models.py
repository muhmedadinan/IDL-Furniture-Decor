from django.conf import settings
from django.db import models

from apps.products.models import Product


class Wishlist(models.Model):
    customer = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='wishlist',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'catalog_wishlist'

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
        db_table = 'catalog_wishlistitem'
        constraints = [
            models.UniqueConstraint(
                fields=('wishlist', 'product'),
                name='catalog_wishlistitem_wishlist_product_uniq',
            ),
        ]

    def __str__(self):
        return f'{self.product} in wishlist {self.wishlist_id}'
