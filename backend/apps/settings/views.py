from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from rest_framework import serializers, status
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.auth.permissions import IsAdminUser

from .models import StoreConfiguration
from .serializers import (
    AdminStoreConfigurationSerializer,
    _delete_logo_file_safely,
    _is_store_logo_referenced_safely,
)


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

        new_logo = serializer.validated_data.get('store_logo', serializers.empty)
        storage = None
        saved_logo_name = None
        if new_logo is not serializers.empty and new_logo is not None:
            logo_field = StoreConfiguration._meta.get_field('store_logo')
            storage = logo_field.storage
            upload_name = logo_field.generate_filename(None, new_logo.name)
            saved_logo_name = storage.save(upload_name, new_logo)

        reused_existing_asset = False
        using = 'default'
        try:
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
                    using = configuration._state.db or 'default'
                    if saved_logo_name and configuration.store_logo:
                        reused_existing_asset = (
                            configuration.store_logo.name == saved_logo_name
                        )
                    configuration = serializer.update(
                        configuration,
                        serializer.validated_data,
                        pre_uploaded_logo_name=saved_logo_name,
                    )
            except Exception:
                if (
                    saved_logo_name
                    and not reused_existing_asset
                    and not _is_store_logo_referenced_safely(
                        saved_logo_name,
                        using=using,
                        context='uncommitted',
                    )
                ):
                    _delete_logo_file_safely(
                        storage,
                        saved_logo_name,
                        context='uncommitted',
                    )
                raise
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
