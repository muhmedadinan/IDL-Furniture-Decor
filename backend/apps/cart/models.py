from django.conf import settings
from django.db import models
from django.db.models import Q

from apps.products.models import Product


class Cart(models.Model):
    customer = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='cart',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'catalog_cart'

    def __str__(self):
        return f'Cart {self.pk}'


class CartItem(models.Model):
    cart = models.ForeignKey(Cart, on_delete=models.CASCADE, related_name='items')
    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name='cart_items',
    )
    quantity = models.PositiveIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'catalog_cartitem'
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
