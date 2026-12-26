from decimal import Decimal


MAX_COD_ORDER_TOTAL = Decimal('10000.00')

CUSTOMER_CANCELLATION_REASONS = (
    ('Ordered by mistake', 'Ordered by mistake'),
    ('Found a better price', 'Found a better price'),
    ('Delivery taking too long', 'Delivery taking too long'),
    ('No longer needed', 'No longer needed'),
    ('Other', 'Other'),
)
