from django.http import HttpResponse
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.auth.permissions import IsCustomerUser

from .pdf import render_invoice_pdf
from .services import (
    InvoiceConfigurationIncompleteError,
    InvoiceIssuanceConflictError,
    InvoiceNotEligibleError,
    build_invoice_payload,
    get_or_issue_invoice_for_customer,
)


def _invoice_error(message, http_status=status.HTTP_400_BAD_REQUEST, extra=None):
    body = {'success': False, 'message': message}
    if extra:
        body.update(extra)
    return Response(body, status=http_status)


def _resolve_invoice(request, order_id):
    try:
        invoice = get_or_issue_invoice_for_customer(
            order_id=order_id,
            customer=request.user,
            request=request,
        )
    except InvoiceNotEligibleError as exc:
        return None, _invoice_error(str(exc), status.HTTP_400_BAD_REQUEST)
    except InvoiceConfigurationIncompleteError as exc:
        return None, _invoice_error(
            str(exc),
            status.HTTP_409_CONFLICT,
            extra={'missing_fields': exc.missing_fields},
        )
    except InvoiceIssuanceConflictError as exc:
        return None, _invoice_error(str(exc), status.HTTP_409_CONFLICT)
    if invoice is None:
        return None, _invoice_error('Order not found.', status.HTTP_404_NOT_FOUND)
    return invoice, None


class CustomerOrderInvoiceAPIView(APIView):
    permission_classes = [IsAuthenticated, IsCustomerUser]

    def get(self, request, order_id):
        invoice, error_response = _resolve_invoice(request, order_id)
        if error_response is not None:
            return error_response
        return Response({
            'success': True,
            'message': 'Invoice retrieved successfully.',
            'invoice': build_invoice_payload(invoice),
        }, status=status.HTTP_200_OK)


class CustomerOrderInvoicePDFAPIView(APIView):
    permission_classes = [IsAuthenticated, IsCustomerUser]

    def get(self, request, order_id):
        invoice, error_response = _resolve_invoice(request, order_id)
        if error_response is not None:
            return error_response
        payload = build_invoice_payload(invoice)
        pdf_bytes = render_invoice_pdf(payload)
        safe_filename = ''.join(
            ch for ch in payload['invoice_number'] if ch.isalnum() or ch in {'-', '_'}
        ) or f'order-{order_id}'
        response = HttpResponse(pdf_bytes, content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="invoice-{safe_filename}.pdf"'
        response['X-Invoice-Number'] = payload['invoice_number']
        response['Cache-Control'] = 'private, no-store'
        return response
