import runpy
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

App = runpy.run_path(str(Path(__file__).resolve().parents[1] / "backend/app.pyw"))["App"]


class LoginRefreshTests(unittest.TestCase):
    def setUp(self):
        self.app = object.__new__(App)
        self.app._closing = False
        self.app.login_process = Mock()
        self.app.features = Mock()
        self.app.features.resume_paused.return_value = False
        self.app.client = None
        self.app.status = Mock()
        self.app.controls = Mock()
        self.app.refresh = Mock()
        self.app._session = Mock(side_effect=lambda: setattr(self.app, "client", Mock()))
        self.identity = self.app.features.identity
        self.session = dict(sid="test", uid="fixture", auth_params={"uid":"fixture"})

    def assert_refreshed(self):
        self.assertIsNone(self.app.login_process)
        self.identity.manager.accept_session.assert_called_once_with(self.session)
        self.identity.validate.assert_called_once_with()
        self.app.refresh.assert_called_once_with()

    def test_qr_success(self):
        self.app.login_process.poll.return_value = 0
        with patch.dict(App.check_login.__globals__, load=lambda key: self.session):
            self.app.check_login()
        self.assert_refreshed()

    def test_cancel_does_not_revalidate_old_session(self):
        self.app.login_process.poll.return_value = 1
        self.app.check_login()
        self.identity.validate.assert_not_called()
        self.app.refresh.assert_not_called()

    def test_school_callback(self):
        proc = self.app.login_process
        proc.returncode = 0
        proc.communicate.return_value = (b"https://xdty.xmu.edu.cn/bdlp_h5_fitness_test/view/main/login/xdLogin.html?uid=fixture&token=test", None)
        with patch("cas_client.CasQrLoginClient._finish_login", return_value=dict(phpsessid="test", auth_params={"uid":"fixture"})):
            self.app._finish_login(self.app._official_session(proc), None)
        self.assert_refreshed()

    def test_untrusted_callback(self):
        proc = self.app.login_process
        proc.returncode = 0
        proc.communicate.return_value = (b"https://example.org/", None)
        from booking import SafeError
        with patch("cas_client.CasQrLoginClient._finish_login") as exchange, self.assertRaises(SafeError):
            self.app._official_session(proc)
        exchange.assert_not_called()
