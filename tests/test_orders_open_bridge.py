"""Opening the page uses saved orders and never starts a full refresh."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from controller import Bridge


class OrdersOpenBridgeTests(unittest.TestCase):
    def setUp(self):
        self.bridge = Bridge.__new__(Bridge)
        self.orders = SimpleNamespace(loading=False, open_cached=Mock(), refresh=Mock())
        self.bridge.app = SimpleNamespace()
        self.bridge.f = SimpleNamespace(orders=self.orders)
        self.bridge.sports = SimpleNamespace(cancelling=False, cancel_message='existing result')
        self.bridge.offline = True
        self.bridge.snapshot = Mock(return_value={'orders': {}})

    def test_open_routes_to_saved_records_without_full_refresh(self):
        self.assertEqual(self.bridge.dispatch({'action': 'orders_open'}), {'orders': {}})
        self.orders.open_cached.assert_called_once_with()
        self.orders.refresh.assert_not_called()
        self.assertEqual(self.bridge.sports.cancel_message, 'existing result')

    def test_open_during_cancellation_or_existing_load_keeps_current_query(self):
        self.bridge.sports.cancelling = True
        self.bridge.dispatch({'action': 'orders_open'})
        self.bridge.sports.cancelling = False
        self.orders.loading = True
        self.bridge.dispatch({'action': 'orders_open'})
        self.orders.open_cached.assert_not_called()
        self.orders.refresh.assert_not_called()

    def test_manual_refresh_still_rechecks_official_orders(self):
        self.bridge.dispatch({'action': 'orders_refresh'})
        self.orders.refresh.assert_called_once_with()
        self.orders.open_cached.assert_not_called()
        self.assertEqual(self.bridge.sports.cancel_message, '')
        self.bridge.sports.cancelling = True
        with self.assertRaisesRegex(ValueError, '取消结果核对中'):
            self.bridge.dispatch({'action': 'orders_refresh'})
        self.orders.refresh.assert_called_once()


if __name__ == '__main__':
    unittest.main()
