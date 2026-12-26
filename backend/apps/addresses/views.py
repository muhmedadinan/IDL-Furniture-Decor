from django.db import transaction
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.auth.permissions import IsCustomerUser
from .models import Address
from .serializers import AddressSerializer


class CustomerAddressListCreateAPIView(APIView):
    permission_classes = [IsCustomerUser]

    def get(self, request):
        addresses = Address.objects.filter(
            user=request.user
        ).order_by('-is_default', '-created_at')
        serializer = AddressSerializer(addresses, many=True)

        return Response({
            "success": True,
            "message": "Addresses retrieved successfully.",
            "total_addresses": addresses.count(),
            "addresses": serializer.data
        }, status=status.HTTP_200_OK)

    def post(self, request):
        serializer = AddressSerializer(data=request.data)

        if serializer.is_valid():
            is_first_address = not Address.objects.filter(
                user=request.user
            ).exists()

            address = serializer.save(
                user=request.user,
                is_default=is_first_address,
            )

            if not Address.objects.filter(
                user=request.user
            ).exclude(id=address.id).exists():
                address.is_default = True
                address.save(update_fields=['is_default'])

            return Response({
                "success": True,
                "message": "Address added successfully.",
                "address": AddressSerializer(address).data
            }, status=status.HTTP_201_CREATED)

        return Response({
            "success": False,
            "message": "Address creation failed.",
            "errors": serializer.errors
        }, status=status.HTTP_400_BAD_REQUEST)


class CustomerAddressDetailAPIView(APIView):
    permission_classes = [IsCustomerUser]

    def get_object(self, request, address_id):
        try:
            return Address.objects.get(
                id=address_id,
                user=request.user
            )
        except Address.DoesNotExist:
            return None

    def patch(self, request, address_id):
        address = self.get_object(request, address_id)

        if address is None:
            return Response({
                "success": False,
                "message": "Address not found."
            }, status=status.HTTP_404_NOT_FOUND)

        serializer = AddressSerializer(
            address,
            data=request.data,
            partial=True
        )

        if serializer.is_valid():
            serializer.save()
            return Response({
                "success": True,
                "message": "Address updated successfully.",
                "address": AddressSerializer(address).data
            }, status=status.HTTP_200_OK)

        return Response({
            "success": False,
            "message": "Address update failed.",
            "errors": serializer.errors
        }, status=status.HTTP_400_BAD_REQUEST)

    def delete(self, request, address_id):
        with transaction.atomic():
            address = Address.objects.select_for_update().filter(
                id=address_id,
                user=request.user
            ).first()

            if address is None:
                return Response(
                    {
                        "success": False,
                        "message": "Address not found."
                    },
                    status=status.HTTP_404_NOT_FOUND
                )

            was_default = address.is_default
            address.delete()

            if was_default:
                next_address = Address.objects.select_for_update().filter(
                    user=request.user
                ).order_by('-created_at', '-id').first()

                if next_address:
                    next_address.is_default = True
                    next_address.save(update_fields=['is_default', 'updated_at'])

        return Response(
            {
                "success": True,
                "message": "Address deleted successfully."
            },
            status=status.HTTP_200_OK
        )


class SetDefaultAddressAPIView(APIView):
    permission_classes = [IsCustomerUser]

    def patch(self, request, address_id):
        with transaction.atomic():
            addresses = Address.objects.select_for_update().filter(
                user=request.user
            )
            list(addresses.values_list('id', flat=True))
            address = addresses.filter(id=address_id).first()

            if address is None:
                return Response(
                    {
                        "success": False,
                        "message": "Address not found."
                    },
                    status=status.HTTP_404_NOT_FOUND
                )

            addresses.update(is_default=False)
            address.is_default = True
            address.save(update_fields=['is_default', 'updated_at'])

        return Response(
            {
                "success": True,
                "message": "Default address updated successfully."
            },
            status=status.HTTP_200_OK
        )
