from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from rest_framework import status
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.auth.permissions import IsAdminUser

from .models import StoreConfiguration
from .serializers import AdminStoreConfigurationSerializer


def _settings_error(message, errors=None, http_status=status.HTTP_400_BAD_REQUEST):
    body = {'success': False, 'message': message}
    if errors is not None:
        body['errors'] = errors
    return Response(body, status=http_status)


class AdminStoreConfigurationAPIView(APIView):
    permission_classes = [IsAuthenticated, IsAdminUser]
    parser_classes = [JSONParser, FormParser, MultiPartParser]

    def get(self, request):
        configuration = StoreConfiguration.objects.filter(
            pk=StoreConfiguration.SINGLETON_PK,
        ).first()
        target = configuration or StoreConfiguration(pk=StoreConfiguration.SINGLETON_PK)
        return Response({
            'success': True,
            'message': 'Store configuration retrieved successfully.',
            'configuration': AdminStoreConfigurationSerializer(
                target,
                context={'request': request},
            ).data,
        }, status=status.HTTP_200_OK)

    def patch(self, request):
        serializer = AdminStoreConfigurationSerializer(
            data=request.data,
            partial=True,
            context={'request': request},
        )
        if not serializer.is_valid():
            return _settings_error('Invalid store configuration.', serializer.errors)

        try:
            with transaction.atomic():
                configuration = StoreConfiguration.objects.select_for_update().filter(
                    pk=StoreConfiguration.SINGLETON_PK,
                ).first()
                if configuration is None:
                    StoreConfiguration.objects.bulk_create(
                        [StoreConfiguration(pk=StoreConfiguration.SINGLETON_PK)],
                        ignore_conflicts=True,
                    )
                    configuration = StoreConfiguration.objects.select_for_update().get(
                        pk=StoreConfiguration.SINGLETON_PK,
                    )
                configuration = serializer.update(configuration, serializer.validated_data)
        except DRFValidationError as exc:
            return _settings_error('Invalid store configuration.', exc.detail)
        except DjangoValidationError as exc:
            return _settings_error(
                'Invalid store configuration.',
                getattr(exc, 'message_dict', {'non_field_errors': exc.messages}),
            )
        except IntegrityError:
            return _settings_error(
                'Store configuration could not be saved. Please retry.',
                http_status=status.HTTP_409_CONFLICT,
            )

        return Response({
            'success': True,
            'message': 'Store configuration updated successfully.',
            'configuration': AdminStoreConfigurationSerializer(
                configuration,
                context={'request': request},
            ).data,
        }, status=status.HTTP_200_OK)
