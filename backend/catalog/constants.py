from decimal import Decimal


MAX_CART_ITEM_QUANTITY = 99
MAX_COD_ORDER_TOTAL = Decimal('10000.00')
ONLINE_STOCK_RESERVATION_MINUTES = 15

CUSTOMER_CANCELLATION_REASONS = (
    ('Ordered by mistake', 'Ordered by mistake'),
    ('Found a better price', 'Found a better price'),
    ('Delivery taking too long', 'Delivery taking too long'),
    ('No longer needed', 'No longer needed'),
    ('Other', 'Other'),
)

MAX_PRODUCT_IMAGES = 8
MAX_PRODUCT_IMAGE_SIZE = 5 * 1024 * 1024
MIN_PRODUCT_IMAGE_DIMENSION = 100
MAX_PRODUCT_IMAGE_DIMENSION = 4000

PRODUCT_IMAGE_FORMAT_EXTENSIONS = {
    'JPEG': '.jpg',
    'PNG': '.png',
    'WEBP': '.webp',
}

PRODUCT_IMAGE_ALLOWED_EXTENSIONS = {
    'JPEG': {'.jpg', '.jpeg'},
    'PNG': {'.png'},
    'WEBP': {'.webp'},
}
