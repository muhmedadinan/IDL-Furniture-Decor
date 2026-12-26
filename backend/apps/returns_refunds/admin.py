from django.contrib import admin

from .models import CustomerRefundRequest, ReturnRequest, ReturnRequestItem


@admin.register(CustomerRefundRequest)
class CustomerRefundRequestAdmin(admin.ModelAdmin):
    list_display = (
        'id',
        'order',
        'customer',
        'amount',
        'currency',
        'status',
        'source',
        'requested_at',
        'decided_at',
        'decided_by',
    )
    list_filter = ('status', 'source', 'currency', 'requested_at')
    search_fields = ('order__order_number', 'customer__email', 'reason')
    ordering = ('-requested_at', '-id')
    readonly_fields = (
        'order',
        'customer',
        'amount',
        'currency',
        'status',
        'source',
        'reason',
        'idempotency_key',
        'requested_at',
        'decided_at',
        'decided_by',
        'rejection_reason',
    )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class ReturnRequestItemInline(admin.TabularInline):
    model = ReturnRequestItem
    extra = 0
    can_delete = False
    readonly_fields = (
        'order_item',
        'requested_quantity',
        'reason',
        'explanation',
        'accepted_quantity',
        'rejected_quantity',
        'saleable_quantity',
        'is_saleable',
        'company_fault',
        'inventory_restored',
        'refund_amount',
    )


@admin.register(ReturnRequest)
class ReturnRequestAdmin(admin.ModelAdmin):
    list_display = (
        'id',
        'order',
        'customer',
        'status',
        'refund_amount',
        'wallet_credited',
        'requested_at',
        'decided_at',
        'decided_by',
    )
    list_filter = ('status', 'wallet_credited', 'requested_at')
    search_fields = ('order__order_number', 'customer__email', 'rejection_reason')
    ordering = ('-requested_at', '-id')
    inlines = (ReturnRequestItemInline,)
    readonly_fields = (
        'order',
        'customer',
        'status',
        'currency',
        'product_refund_amount',
        'shipping_refund_amount',
        'refund_amount',
        'wallet_credited',
        'wallet_transaction_id',
        'inspection_notes',
        'idempotency_key',
        'requested_at',
        'decided_at',
        'decided_by',
        'rejection_reason',
    )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
