from rest_framework.permissions import BasePermission


class IsAdminUser(BasePermission):
    """Allow active, unblocked users with the custom admin role."""

    def has_permission(self, request, view):
        user = request.user
        return bool(
            user
            and user.is_authenticated
            and user.role == 'admin'
            and user.is_active
            and not user.is_blocked
        )


class IsCustomerUser(BasePermission):
    """Allow active, unblocked users with the customer role."""

    def has_permission(self, request, view):
        user = request.user
        return bool(
            user
            and user.is_authenticated
            and user.role == 'customer'
            and user.is_active
            and not user.is_blocked
        )
