from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response


class AdminCategoryPagination(PageNumberPagination):
    page_size = 10
    page_size_query_param = 'page_size'
    max_page_size = 100

    def get_paginated_response(self, data):
        return Response({
            'success': True,
            'message': 'Categories retrieved successfully.',
            'count': self.page.paginator.count,
            'page': self.page.number,
            'page_size': self.get_page_size(self.request),
            'total_pages': self.page.paginator.num_pages,
            'next': self.get_next_link(),
            'previous': self.get_previous_link(),
            'categories': data,
        })


class AdminProductPagination(AdminCategoryPagination):
    def get_paginated_response(self, data):
        return Response({
            'success': True,
            'message': 'Products retrieved successfully.',
            'count': self.page.paginator.count,
            'page': self.page.number,
            'page_size': self.get_page_size(self.request),
            'total_pages': self.page.paginator.num_pages,
            'next': self.get_next_link(),
            'previous': self.get_previous_link(),
            'products': data,
        })


class AdminPaymentPagination(AdminCategoryPagination):
    page_size = 10
    max_page_size = 50

    def get_paginated_response(self, data):
        return Response({
            'success': True,
            'message': 'Payment records retrieved successfully.',
            'count': self.page.paginator.count,
            'page': self.page.number,
            'page_size': self.get_page_size(self.request),
            'total_pages': self.page.paginator.num_pages,
            'next': self.get_next_link(),
            'previous': self.get_previous_link(),
            'payments': data,
        })
