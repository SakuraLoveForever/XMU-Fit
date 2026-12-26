import json
from contextlib import closing,contextmanager
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock,patch
from event_notifications import EventNotifier,KINDS

class EventNotificationTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.path=Path(self.temp.name)/'events.sqlite3'
        self.sender=Mock();self.service=EventNotifier(self.path,sender=self.sender,clock=lambda:1000)
    def tearDown(self):self.service.close();self.temp.cleanup()
    def drain(self,service=None):
        service=service or self.service
        for _ in range(100):
            with service._lock:workers=list(service._workers.values())
            if not workers:return
            for worker in workers:worker.join(.02)
        self.fail('notification workers did not stop')
    def enable(self,*kinds):self.service.configure(**{kind:True for kind in kinds})
    def test_default_off_no_send_or_record(self):
        for kind in KINDS:self.assertFalse(self.service.emit(kind,'user','2026-12-17'))
        self.assertEqual(self.service.history(),[]);self.sender.assert_not_called()
    def test_enabled_once_per_account_day_kind_and_restart(self):
        self.enable('login_expired')
        self.assertTrue(self.service.emit('login_expired','user','2026-12-17'))
        self.drain();self.assertFalse(self.service.emit('login_expired','user','2026-12-17'))
        self.sender.assert_called_once();self.assertEqual(self.service.history()[0][2],'accepted')
        restarted=EventNotifier(self.path,sender=self.sender)
        try:
            self.assertTrue(restarted.settings['login_expired'])
            self.assertFalse(restarted.emit('login_expired','user','2026-12-17'))
        finally:restarted.close()
    def test_unknown_never_retried(self):
        self.enable('result_unknown');self.sender.side_effect=TimeoutError('sensitive server error')
        self.assertTrue(self.service.emit('result_unknown','user','2026-12-17'))
        self.drain();self.assertEqual(self.service.history()[0][2],'unknown')
        self.assertFalse(self.service.emit('result_unknown','user','2026-12-17'))
        self.assertNotIn('sensitive',self.service.status)
    def test_different_accounts_days_kinds(self):
        self.enable('booking_failed','missed_plan')
        for kind,account,day in [('booking_failed','a','2026-12-17'),('booking_failed','b','2026-12-17'),('booking_failed','a','2026-12-18'),('missed_plan','a','2026-12-17')]:
            self.assertTrue(self.service.emit(kind,account,day))
        self.drain();self.assertEqual(self.sender.call_count,4)
    def test_invalid_and_capacity_bounded(self):
        self.enable('login_expired')
        self.assertFalse(self.service.emit('capacity_full','a','2026-12-17'))
        self.assertFalse(self.service.emit('login_expired','a','secret?token=x'))
        self.assertFalse(self.service.emit('login_expired','','2026-12-17'))
        with patch('event_notifications.MAX_RECORDS',0):
            self.assertFalse(self.service.emit('login_expired','a','2026-12-17'))
        self.sender.assert_not_called()
    def test_no_private_data_persisted(self):
        self.enable('network_down')
        self.service.emit('network_down','private-account-marker','2026-12-17','private-hook-marker','private-secret-marker')
        self.drain()
        raw=self.path.read_bytes()
        for marker in [b'private-account-marker',b'private-hook-marker',b'private-secret-marker']:self.assertNotIn(marker,raw)
    def test_blocked_first_does_not_block_second_first_send(self):
        release=threading.Event();first=threading.Event();second=threading.Event()
        def sender(hook,secret,text):
            if '登录失效' in text:first.set();release.wait(2)
            else:second.set()
        self.service.sender=sender;self.enable('login_expired','network_recovered')
        try:
            self.assertTrue(self.service.emit('login_expired','a','2026-12-17'))
            self.assertTrue(first.wait(.5))
            self.assertFalse(self.service.emit('login_expired','a','2026-12-17'))
            self.assertTrue(self.service.emit('network_recovered','a','2026-12-17'))
            self.assertTrue(second.wait(.5))
        finally:release.set();self.drain()
    def test_close_disallows_new_events(self):
        self.enable('task_stopped');self.service.close()
        self.assertFalse(self.service.emit('task_stopped','a','2026-12-17'));self.sender.assert_not_called()
    def test_interrupted_reservation_remains_unknown(self):
        self.enable('login_expired')
        with closing(sqlite3.connect(self.path)) as db:
            with db:db.execute('INSERT INTO event_notifications VALUES (?,?,?,?,?,?)',('offline','login_expired','digest','2026-12-17',0,'reserved'))
        restarted=EventNotifier(self.path,sender=self.sender)
        try:self.assertEqual(restarted.history()[0][2],'unknown')
        finally:restarted.close()
    def test_production_pipe_no_secret_cli_and_acceptance(self):
        self.service.sender=None;self.enable('login_expired')
        proc=Mock();proc.communicate.return_value=(b'accepted',b'');proc.returncode=0
        with patch('event_notifications.subprocess.Popen',return_value=proc) as popen:
            self.assertTrue(self.service.emit('login_expired','a','2026-12-17','hook-marker','secret-marker'));self.drain()
        command=popen.call_args.args[0]
        self.assertNotIn('hook-marker',str(command));self.assertNotIn('secret-marker',str(command))
        self.assertIn('secret-marker',proc.communicate.call_args.args[0].decode())
        self.assertEqual(self.service.history()[0][2],'accepted')
    def test_close_kills_production_process_and_joins(self):
        self.service.sender=None;self.enable('login_expired')
        started=threading.Event();release=threading.Event()
        proc=Mock();proc.returncode=1;proc.poll.return_value=None;proc.kill.side_effect=release.set
        def communicate(*args,**kwargs):started.set();release.wait(2);return b'unknown',b''
        proc.communicate.side_effect=communicate
        with patch('event_notifications.subprocess.Popen',return_value=proc):
            self.assertTrue(self.service.emit('login_expired','a','2026-12-17'))
            self.assertTrue(started.wait(.5));self.service.close()
        proc.kill.assert_called_once();self.assertFalse(self.service._workers)
    def test_disable_kills_inflight_process(self):
        self.service.sender=None;self.enable('network_down')
        started=threading.Event();release=threading.Event();proc=Mock();proc.returncode=1;proc.poll.return_value=None;proc.kill.side_effect=release.set
        def communicate(*args,**kwargs):started.set();release.wait(2);return b'unknown',b''
        proc.communicate.side_effect=communicate
        with patch('event_notifications.subprocess.Popen',return_value=proc):
            self.service.emit('network_down','a','2026-12-17');self.assertTrue(started.wait(.5))
            self.service.configure(network_down=False);self.drain()
        proc.kill.assert_called_once();self.assertEqual(self.service.history()[0][2],'unknown')
    def test_disable_commits_settings_before_process_exit_updates_state(self):
        self.service.sender=None;self.enable('network_down')
        started=threading.Event();release=threading.Event();saved=threading.Event()
        proc=Mock();proc.returncode=1;proc.poll.return_value=None
        database=self.service._db
        @contextmanager
        def observed_database():
            try:
                with database() as db:yield db
            finally:
                if threading.current_thread().name=='FitnessEventNotice':saved.set()
        def communicate(*args,**kwargs):
            started.set();release.wait(2);return b'unknown',b''
        def kill():
            release.set()
            # Hold configure in kill until the worker has attempted its final
            # database write, so the original transaction race is deterministic.
            self.assertTrue(saved.wait(2),'worker did not save its final state')
        proc.communicate.side_effect=communicate;proc.kill.side_effect=kill
        with patch.object(self.service,'_db',observed_database),patch('event_notifications.subprocess.Popen',return_value=proc):
            self.assertTrue(self.service.emit('network_down','a','2026-12-17'))
            self.assertTrue(started.wait(2))
            self.service.configure(network_down=False);self.drain()
        proc.kill.assert_called_once();self.assertEqual(self.service.history()[0][2],'unknown')
        self.enable('network_down')
        self.assertFalse(self.service.emit('network_down','a','2026-12-17'))
        self.service.close()
        restarted=EventNotifier(self.path,sender=self.sender)
        try:
            self.assertEqual(restarted.history()[0][2],'unknown')
            self.assertFalse(restarted.emit('network_down','a','2026-12-17'))
        finally:restarted.close()
        self.sender.assert_not_called()
    def test_failed_settings_transaction_does_not_disable_or_kill(self):
        self.enable('network_down')
        proc=Mock();proc.poll.return_value=None
        self.service._processes['inflight']=proc
        self.service._worker_kinds['inflight']='network_down'
        database=self.service._db
        @contextmanager
        def failed_commit():
            with database() as db:
                yield db
                raise sqlite3.OperationalError('fixture commit failure')
        with patch.object(self.service,'_db',failed_commit):
            with self.assertRaises(sqlite3.OperationalError):self.service.configure(network_down=False)
        self.assertTrue(self.service.settings['network_down'])
        proc.kill.assert_not_called()
        with database() as db:self.assertEqual(db.execute("SELECT enabled FROM event_settings WHERE kind='network_down'").fetchone(),(1,))
        self.service._processes.clear();self.service._worker_kinds.clear()
    def test_concurrent_settings_changes_keep_both_updates(self):
        lock=threading.RLock();attempts=[threading.Event(),threading.Event()];errors=[]
        class ObservedLock:
            def __enter__(self):
                name=threading.current_thread().name
                if name in ('configure-0','configure-1'):attempts[int(name[-1])].set()
                lock.acquire();return self
            def __exit__(self,*args):lock.release()
        self.service._lock=ObservedLock()
        def configure(kind):
            try:self.service.configure(**{kind:True})
            except Exception as error:errors.append(error)
        threads=[threading.Thread(target=configure,args=(kind,),name=f'configure-{index}')
                 for index,kind in enumerate(('network_down','login_expired'))]
        with lock:
            for thread in threads:thread.start()
            for attempted in attempts:self.assertTrue(attempted.wait(2),'configure did not reach its lock')
        for thread in threads:
            thread.join(2);self.assertFalse(thread.is_alive(),'configure deadlocked')
        self.assertEqual(errors,[])
        for kind in ('network_down','login_expired'):self.assertTrue(self.service.settings[kind])
        with self.service._db() as db:
            self.assertEqual(db.execute('SELECT kind FROM event_settings WHERE enabled=1 ORDER BY kind').fetchall(),[('login_expired',),('network_down',)])
    def test_real_tk_seven_switches_and_cleanup(self):
        import tkinter as tk
        from event_notifications_view import EventNotificationsView
        root=tk.Tk();root.withdraw()
        try:
            view=EventNotificationsView(root,self.service);view.pack();root.update_idletasks()
            self.assertEqual(len(view.values),len(KINDS));self.assertFalse(any(v.get() for v in view.values.values()))
            view.values['login_expired'].set(True);view.save();self.assertTrue(self.service.settings['login_expired'])
            view.destroy();root.update_idletasks();del view;__import__('gc').collect()
        finally:root.destroy()

if __name__=='__main__':unittest.main()
