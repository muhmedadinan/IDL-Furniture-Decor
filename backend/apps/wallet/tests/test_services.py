import uuid
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase

from apps.auth.models import User
from apps.wallet.models import Wallet, WalletTransaction
from apps.wallet.services import (
    InsufficientWalletBalance,
    WalletIdempotencyConflict,
    credit_wallet,
    debit_wallet,
)


class WalletServiceTests(TestCase):
    def setUp(self):
        self.customer = User.objects.create_user(
            email='wallet-customer@example.test',
            username='wallet-customer',
            password='not-a-real-secret',
        )
        self.credit_key = uuid.uuid4()

    def credit(self, **overrides):
        values = {
            'customer': self.customer,
            'amount': Decimal('500.00'),
            'reason': WalletTransaction.Reason.STOCK_SHORTAGE_AUTO_REFUND,
            'idempotency_key': self.credit_key,
            'reference_type': 'payment_capture',
            'reference_id': 'capture-reference-1',
        }
        values.update(overrides)
        return credit_wallet(**values)

    def test_credit_creates_one_auditable_entry_and_retries_idempotently(self):
        first = self.credit()
        retry = self.credit()

        self.assertEqual(first.pk, retry.pk)
        self.assertEqual(Wallet.objects.get(customer=self.customer).balance, Decimal('500.00'))
        self.assertEqual(first.balance_after, Decimal('500.00'))
        self.assertEqual(first.reference_id, 'capture-reference-1')
        self.assertEqual(WalletTransaction.objects.filter(wallet=first.wallet).count(), 1)

    def test_reusing_key_for_a_different_request_is_rejected(self):
        self.credit()
        with self.assertRaises(WalletIdempotencyConflict):
            self.credit(amount=Decimal('501.00'))

    def test_idempotency_key_cannot_be_reused_for_another_customer(self):
        self.credit()
        other_customer = User.objects.create_user(
            email='wallet-customer-2@example.test',
            username='wallet-customer-2',
            password='not-a-real-secret',
        )
        with self.assertRaises(WalletIdempotencyConflict):
            self.credit(customer=other_customer)
        self.assertFalse(Wallet.objects.filter(customer=other_customer).exists())

    def test_debit_checks_balance_and_records_the_resulting_balance(self):
        self.credit()
        entry = debit_wallet(
            customer=self.customer,
            amount=Decimal('125.00'),
            idempotency_key=uuid.uuid4(),
            reference_type='order',
            reference_id='order-reference-1',
        )

        self.assertEqual(entry.reason, WalletTransaction.Reason.CHECKOUT_WALLET_DEBIT)
        self.assertEqual(entry.balance_after, Decimal('375.00'))
        self.assertEqual(Wallet.objects.get(customer=self.customer).balance, Decimal('375.00'))

    def test_insufficient_debit_does_not_change_balance_or_ledger(self):
        with self.assertRaises(InsufficientWalletBalance):
            debit_wallet(
                customer=self.customer,
                amount=Decimal('1.00'),
                idempotency_key=uuid.uuid4(),
                reference_type='order',
                reference_id='order-reference-2',
            )

        self.assertFalse(Wallet.objects.filter(customer=self.customer).exists())
        self.assertEqual(WalletTransaction.objects.count(), 0)

    def test_ledger_entries_cannot_be_updated_or_deleted(self):
        entry = self.credit()
        with self.assertRaises(ValidationError):
            entry.save()
        with self.assertRaises(ValidationError):
            WalletTransaction.objects.filter(pk=entry.pk).update(amount=Decimal('1.00'))
        with self.assertRaises(ValidationError):
            entry.delete()

    def test_wallet_balance_cannot_be_changed_without_a_ledger_entry(self):
        wallet = Wallet.objects.create(customer=self.customer)
        wallet.balance = Decimal('10.00')
        with self.assertRaises(ValidationError):
            wallet.save(update_fields=['balance'])
