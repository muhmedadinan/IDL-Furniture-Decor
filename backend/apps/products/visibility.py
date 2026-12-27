def is_customer_visible_product(product):
    return bool(
        product.is_published
        and not product.is_deleted
        and product.category.is_active
        and not product.category.is_deleted
    )
