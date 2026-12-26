import logging

from django.contrib.auth import get_user_model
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
        old_image = request.user.profile_image
        old_image_name = old_image.name if old_image else None
        old_image_storage = old_image.storage if old_image else None

        serializer = ProfileImageSerializer(
            request.user,
            data=request.data
        )

        if serializer.is_valid():
            serializer.save()

            if old_image_name and old_image_name != request.user.profile_image.name:
                try:
                    old_image_storage.delete(old_image_name)
                except Exception:
                    logger.exception(
                        "Failed to delete previous profile image."
                    )

            image_url = request.build_absolute_uri(
                request.user.profile_image.url
            )
            return Response({
                "success": True,
                "message": "Profile image uploaded successfully.",
                "profile_image": image_url
            }, status=status.HTTP_200_OK)

        return Response({
            "success": False,
            "message": "Profile image upload failed.",
            "errors": serializer.errors
        }, status=status.HTTP_400_BAD_REQUEST)

    def delete(self, request):
        user = request.user

        if not user.profile_image:
            return Response({
                "success": False,
                "message": "No profile image found."
            }, status=status.HTTP_404_NOT_FOUND)

        old_image_name = user.profile_image.name
        old_image_storage = user.profile_image.storage
        user.profile_image = None
        user.save(update_fields=['profile_image'])

        try:
            old_image_storage.delete(old_image_name)
        except Exception:
            logger.exception(
                "Failed to delete profile image from storage."
            )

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
