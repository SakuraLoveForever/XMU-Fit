"""Offline official catalog and exact free cancellation contracts."""
from types import SimpleNamespace
from unittest.mock import Mock
import unittest

from sports_catalog import Catalog, CatalogError, CancelTarget, read_cancel_target, cancel
from orders import OfficialOrder


def response(data):
    return dict(status=1, data=data)


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.api = Mock()
        self.catalog = Catalog(self.api)

    def test_home_strips_nonbusiness_fields(self):
        self.api.client.post.return_value.json.return_value = response(dict(
            category=[[dict(category_id=3, name='羽毛球', url='private-signed-url')]],
            stadium=[dict(id=9, name='思明校区风雨球馆', location='思明校区', cover='private-signed-url')]))
        result = self.catalog.home()
        self.assertEqual(result['categories'], [dict(category_id='3',name='羽毛球')])
        self.assertEqual(result['stadiums'][0]['campus'], '思明')
        self.assertNotIn('private', str(result))
        self.api.client.post.assert_called_once_with('public/index.php/index/Stadium/getStadiumList', data={})

    def test_venues_deduplicates_days_and_preserves_server_ids(self):
        self.api.get_stadium_details.return_value = response(dict(name='思明校区风雨球馆',location='思明校区',
            user_range='[23,24]', venue=[dict(name='羽毛球',category_id=3,list=[dict(venue_id=8),dict(venue_id=8)])]))
        result = self.catalog.venues('9')
        self.assertEqual(len(result),1)
        self.assertEqual((result[0]['stadium_id'],result[0]['venue_id'],result[0]['category_id']),('9','8','3'))
        self.assertEqual(result[0]['user_range'],'[23,24]')

    def test_rejects_unconfirmed_ranges_and_errors(self):
        for raw in ('[]','invalid','[0]'):
            self.api.get_stadium_details.return_value=response(dict(user_range=raw))
            with self.assertRaises(CatalogError):
                self.catalog.venues(9)
        self.api.client.post.return_value.json.return_value=dict(status=-1,info='private')
        with self.assertRaisesRegex(CatalogError,'官方场馆信息'):
            self.catalog.home()

    def test_areas_use_all_columns_in_server_range(self):
        self.api.get_intervals.return_value=SimpleNamespace(status=1,time_slot_list=[SimpleNamespace(time_range="09:00-10:00",slots=[
            SimpleNamespace(column_id='23',area_name='1号场地',price=0),
            SimpleNamespace(column_id='24',area_name='2号场地',price=10),
            SimpleNamespace(column_id='999',area_name='other',price=0)])])
        result=self.catalog.areas(dict(stadium_id='9',venue_id='8',category_id='3',user_range='[23,24]'))
        self.assertEqual(result,[dict(area_id='23',name='1号场地',has_free_slots=True,times=['09:00-10:00']),dict(area_id='24',name='2号场地',has_free_slots=False,times=[])])


class CancelTests(unittest.TestCase):
    def setUp(self):
        self.api=Mock()
        self.api.client.base_url='https://example.invalid'
        self.row=dict(details_id='13',date='2099-01-01',interval_time='18:00-19:00',area_name='1号场地',price='0.00',status=1)
        self.data=dict(order_id='12',order_num='official',price='免费',audit_status=1,details=[self.row])
        self.order=OfficialOrder('12','official','2099-01-01','18:00-19:00','周四','思明','风雨球馆 / 羽毛球 / 1号场地','9','8','23','active','有效预约')
        self.api.order_details.side_effect=lambda *args: response(self.data)

    def test_exact_free_active_target(self):
        target=read_cancel_target(self.api,self.order)
        self.assertEqual(target,CancelTarget('12','official','13','2099-01-01','18:00-19:00','1号场地'))
        self.api.client.post.assert_not_called()

    def test_changed_identity_or_price_never_cancel(self):
        for field,value in (('order_num','other'),('price','2.00'),('audit_status',2)):
            saved=self.data[field];self.data[field]=value
            with self.assertRaises(CatalogError):read_cancel_target(self.api,self.order)
            self.data[field]=saved
        self.api.client.post.assert_not_called()

    def test_duplicate_detail_and_unknown_status_rejected(self):
        self.data['details']=[self.row,self.row]
        with self.assertRaises(CatalogError):read_cancel_target(self.api,self.order)
        self.data['details']=[self.row]
        self.row['status']=0
        with self.assertRaises(CatalogError):read_cancel_target(self.api,self.order)

    def test_cancel_exact_detail_then_readback(self):
        target=read_cancel_target(self.api,self.order)
        def posted(*args,**kwargs):
            self.row['status']=3
            return Mock(json=lambda:dict(status=1))
        self.api.client.post.side_effect=posted
        self.assertTrue(cancel(self.api,target))
        call=self.api.client.post.call_args
        self.assertEqual(call.args[0],'public/index.php/index/stadium/cancelOrder')
        self.assertEqual(call.kwargs['data'],dict(order_id='12',order_num='official',school_id='',details_id='13'))

    def test_whole_cancelled_header_without_details(self):
        target=read_cancel_target(self.api,self.order)
        def post(*args,**kwargs):
            self.data.update(audit_status=3,details=[])
            return Mock(json=lambda:dict(status=1))
        self.api.client.post.side_effect=post
        self.assertTrue(cancel(self.api,target))
        from sports_catalog import verify_cancelled
        for invalid in (dict(audit_status=1),dict(order_num="other"),dict(order_id="different")):
            with self.assertRaises(CatalogError):
                verify_cancelled({**self.data,**invalid},target)

    def test_recheck_blocks_changed_target_before_post(self):
        target=read_cancel_target(self.api,self.order)
        self.row['date']='2099-01-02'
        with self.assertRaises(CatalogError):cancel(self.api,target)
        self.api.client.post.assert_not_called()

    def test_unknown_cancel_result_is_not_success(self):
        target=read_cancel_target(self.api,self.order)
        for status in (0,2,-1):
            self.api.client.post.return_value.json.return_value=dict(status=status,info='private')
            with self.assertRaises(CatalogError):cancel(self.api,target)
        self.api.client.post.return_value.json.return_value=dict(status=1)
        with self.assertRaisesRegex(CatalogError,'取消结果待核对'):cancel(self.api,target)


if __name__ == '__main__':
    unittest.main()
