from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.auth.permissions import IsAdminUser, IsCustomerUser

from .models import CommerceConfiguration
from .commerce_serializers import AdminCommerceConfigurationSerializer
from .services import CommerceConfigurationUnavailable


def _order_error(message, errors=None, http_status=status.HTTP_400_BAD_REQUEST):
    body = {'success': False, 'message': message}
    if errors is not None:
        body['errors'] = errors
    return Response(body, status=http_status)


def _validation_errors(exc):
    if getattr(exc, 'message_dict', None):
        return exc.message_dict
    return {'order': exc.messages}


class AdminCommerceConfigurationAPIView(APIView):
    permission_classes = [IsAuthenticated, IsAdminUser]

    @staticmethod
    def _get_configuration():
        return CommerceConfiguration.objects.filter(
            pk=CommerceConfiguration.SINGLETON_PK,
        ).first()

    def get(self, request):
        configuration = self._get_configuration()
        if configuration is None:
            return _order_error(
                'Commerce configuration is not initialized.',
                http_status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        return Response({
            'success': True,
            'message': 'Commerce configuration retrieved successfully.',
            'configuration': AdminCommerceConfigurationSerializer(configuration).data,
        }, status=status.HTTP_200_OK)

    def patch(self, request):
        serializer = AdminCommerceConfigurationSerializer(
            data=request.data,
            partial=True,
        )
        if not serializer.is_valid():
            return _order_error('Invalid commerce configuration.', serializer.errors)

        try:
            with transaction.atomic():
                configuration = CommerceConfiguration.objects.select_for_update().filter(
                    pk=CommerceConfiguration.SINGLETON_PK,
                ).first()
                if configuration is None:
                    return _order_error(
                        'Commerce configuration is not initialized.',
                        http_status=status.HTTP_503_SERVICE_UNAVAILABLE,
                    )
                configuration = serializer.update(configuration, serializer.validated_data)
        except DjangoValidationError as exc:
            return _order_error('Invalid commerce configuration.', _validation_errors(exc))
        except IntegrityError:
            return _order_error(
                'The shipping amount could not be saved. Please retry.',
                http_status=status.HTTP_409_CONFLICT,
            )

        return Response({
            'success': True,
            'message': 'Shipping amount updated successfully.',
            'configuration': AdminCommerceConfigurationSerializer(configuration).data,
        }, status=status.HTTP_200_OK)


class CustomerShippingConfigurationAPIView(APIView):
    permission_classes = [IsAuthenticated, IsCustomerUser]

    def get(self, request):
        configuration = CommerceConfiguration.objects.filter(
            pk=CommerceConfiguration.SINGLETON_PK,
        ).only('shipping_amount_inclusive').first()
        if configuration is None:
            return _order_error(
                'Shipping configuration is not initialized.',
                http_status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        return Response({
            'success': True,
            'message': 'Shipping charge retrieved successfully.',
            'shipping_charge': format(configuration.shipping_amount_inclusive, '.2f'),
        }, status=status.HTTP_200_OK)
