import hashlib
import logging

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Q
from rest_framework import status
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.auth.permissions import IsAdminUser, IsCustomerUser
from .serializers import (
    AdminCustomerSerializer,
    CustomerProfileSerializer,
    EditCustomerProfileSerializer,
    ProfileImageSerializer,
)


User = get_user_model()
logger = logging.getLogger(__name__)


def _asset_label(name):
    return hashlib.sha256(str(name).encode("utf-8")).hexdigest()[:12]


def _delete_storage_file_safely(storage, name, *, context):
    try:
        storage.delete(name)
    except Exception as exc:
        logger.warning(
            "Failed to delete %s profile image (asset=%s, exception=%s).",
            context,
            _asset_label(name),
            type(exc).__name__,
        )


def _is_profile_image_referenced_safely(image_name, *, using, context):
    """Return True if referenced or if the check fails (fail closed)."""
    try:
        return (
            User.objects.using(using)
            .filter(profile_image=image_name)
            .exists()
        )
    except Exception as exc:
        logger.warning(
            "Skipped %s profile image cleanup (asset=%s, exception=%s).",
            context,
            _asset_label(image_name),
            type(exc).__name__,
        )
        return True


def _schedule_old_profile_image_cleanup(storage, old_image_name, *, using):
    if not storage or not old_image_name:
        return

    def _cleanup():
        if _is_profile_image_referenced_safely(
            old_image_name,
            using=using,
            context="previous",
        ):
            return
        _delete_storage_file_safely(storage, old_image_name, context="previous")

    transaction.on_commit(_cleanup, using=using)


class CustomerProfileAPIView(APIView):
    permission_classes = [IsCustomerUser]

    def get(self, request):
        serializer = CustomerProfileSerializer(
            request.user,
            context={"request": request},
        )
        return Response({
            "success": True,
            "message": "Profile retrieved successfully.",
            "user": serializer.data
        }, status=status.HTTP_200_OK)

    def patch(self, request):
        serializer = EditCustomerProfileSerializer(
            request.user,
            data=request.data
        )

        if serializer.is_valid():
            serializer.save()
            profile_serializer = CustomerProfileSerializer(
                request.user,
                context={"request": request},
            )
            return Response({
                "success": True,
                "message": "Profile updated successfully.",
                "user": profile_serializer.data
            }, status=status.HTTP_200_OK)

        return Response({
            "success": False,
            "message": "Profile update failed.",
            "errors": serializer.errors
        }, status=status.HTTP_400_BAD_REQUEST)


class ProfileImageUploadAPIView(APIView):
    permission_classes = [IsCustomerUser]

    def post(self, request):
        if (
            "profile_image" not in request.data
            or request.data.get("profile_image") is None
        ):
            return Response({
                "success": False,
                "message": "Profile image upload failed.",
                "errors": {"profile_image": ["A valid image file is required."]},
            }, status=status.HTTP_400_BAD_REQUEST)

        serializer = ProfileImageSerializer(
            request.user,
            data=request.data
        )

        if not serializer.is_valid():
            return Response({
                "success": False,
                "message": "Profile image upload failed.",
                "errors": serializer.errors
            }, status=status.HTTP_400_BAD_REQUEST)

        processed_file = serializer.validated_data.get("profile_image")
        if not processed_file:
            return Response({
                "success": False,
                "message": "Profile image upload failed.",
                "errors": {"profile_image": ["A valid image file is required."]},
            }, status=status.HTTP_400_BAD_REQUEST)

        field = User._meta.get_field("profile_image")
        storage = field.storage
        upload_name = field.generate_filename(request.user, processed_file.name)
        saved_name = storage.save(upload_name, processed_file)
        reused_existing_asset = False
        using = request.user._state.db or "default"

        try:
            with transaction.atomic():
                locked_user = User.objects.select_for_update().get(
                    pk=request.user.pk
                )
                old_image = locked_user.profile_image
                old_image_name = old_image.name if old_image else None
                old_image_storage = old_image.storage if old_image else None
                using = locked_user._state.db or "default"
                reused_existing_asset = bool(
                    old_image_name and old_image_name == saved_name
                )

                locked_user.profile_image.name = saved_name
                locked_user.profile_image._committed = True
                locked_user.save(update_fields=["profile_image"])

                if old_image_name and old_image_name != saved_name:
                    _schedule_old_profile_image_cleanup(
                        old_image_storage,
                        old_image_name,
                        using=using,
                    )
        except Exception:
            if not reused_existing_asset and not _is_profile_image_referenced_safely(
                saved_name,
                using=using,
                context="uncommitted",
            ):
                _delete_storage_file_safely(
                    storage,
                    saved_name,
                    context="uncommitted",
                )
            raise

        request.user.profile_image = locked_user.profile_image
        image_url = request.build_absolute_uri(
            locked_user.profile_image.url
        )
        return Response({
            "success": True,
            "message": "Profile image uploaded successfully.",
            "profile_image": image_url
        }, status=status.HTTP_200_OK)

    def delete(self, request):
        with transaction.atomic():
            locked_user = User.objects.select_for_update().get(
                pk=request.user.pk
            )

            if not locked_user.profile_image:
                return Response({
                    "success": False,
                    "message": "No profile image found."
                }, status=status.HTTP_404_NOT_FOUND)

            old_image_name = locked_user.profile_image.name
            old_image_storage = locked_user.profile_image.storage
            using = locked_user._state.db or "default"

            locked_user.profile_image = None
            locked_user.save(update_fields=['profile_image'])

            _schedule_old_profile_image_cleanup(
                old_image_storage,
                old_image_name,
                using=using,
            )

        request.user.profile_image = locked_user.profile_image
        return Response({
            "success": True,
            "message": "Profile image removed successfully.",
            "profile_image": None
        }, status=status.HTTP_200_OK)


class AdminCustomerPagination(PageNumberPagination):
    page_size = 10
    page_size_query_param = 'page_size'
    max_page_size = 100

    def get_paginated_response(self, data):
        return Response({
            "success": True,
            "message": "Customers retrieved successfully.",
            "count": self.page.paginator.count,
            "page": self.page.number,
            "page_size": self.get_page_size(self.request),
            "total_pages": self.page.paginator.num_pages,
            "next": self.get_next_link(),
            "previous": self.get_previous_link(),
            "customers": data,
        }, status=status.HTTP_200_OK)


class AdminCustomerListAPIView(APIView):
    permission_classes = [IsAdminUser]

    def get(self, request):
        customers = User.objects.filter(
            role='customer',
            is_superuser=False,
        )

        search = request.query_params.get('search', '').strip()
        if search:
            customers = customers.filter(
                Q(first_name__icontains=search)
                | Q(last_name__icontains=search)
                | Q(email__icontains=search)
            )

        customers = customers.order_by('-date_joined', '-id')
        paginator = AdminCustomerPagination()
        page = paginator.paginate_queryset(customers, request, view=self)
        serializer = AdminCustomerSerializer(
            page,
            many=True,
            context={"request": request},
        )
        return paginator.get_paginated_response(serializer.data)


class AdminCustomerDetailAPIView(APIView):
    permission_classes = [IsAdminUser]

    @staticmethod
    def get_customer(customer_id):
        return User.objects.filter(
            id=customer_id,
            role='customer',
            is_superuser=False,
        ).first()

    def get(self, request, customer_id):
        customer = self.get_customer(customer_id)
        if customer is None:
            return Response({
                "success": False,
                "message": "Customer not found.",
            }, status=status.HTTP_404_NOT_FOUND)

        serializer = AdminCustomerSerializer(
            customer,
            context={"request": request},
        )
        return Response({
            "success": True,
            "message": "Customer retrieved successfully.",
            "customer": serializer.data,
        }, status=status.HTTP_200_OK)


class AdminCustomerBlockAPIView(APIView):
    permission_classes = [IsAdminUser]
    blocked_value = True
    success_message = "Customer blocked successfully."
    already_message = "Customer is already blocked."

    def post(self, request, customer_id):
        customer = AdminCustomerDetailAPIView.get_customer(customer_id)
        if customer is None:
            return Response({
                "success": False,
                "message": "Customer not found.",
            }, status=status.HTTP_404_NOT_FOUND)

        if customer.is_blocked != self.blocked_value:
            customer.is_blocked = self.blocked_value
            customer.save(update_fields=['is_blocked'])
            message = self.success_message
        else:
            message = self.already_message

        return Response({
            "success": True,
            "message": message,
            "customer": {
                "id": customer.id,
                "is_blocked": customer.is_blocked,
            },
        }, status=status.HTTP_200_OK)


class AdminCustomerUnblockAPIView(AdminCustomerBlockAPIView):
    blocked_value = False
    success_message = "Customer unblocked successfully."
    already_message = "Customer is already unblocked."
