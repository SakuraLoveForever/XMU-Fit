"""Independent read-only official sessions for notification worker verification."""
from dataclasses import dataclass,field


@dataclass(frozen=True)
class ReminderSession:
    sid:str=field(repr=False)
    uid:str=field(repr=False)
    account:str=''


class ReadonlyOrders:
    def __init__(self,snapshot):
        self.snapshot=snapshot
        self.account=snapshot.account

    def fetch_orders(self):
        from xdty_booking.api import ApiClient,XdtyApi
        from orders import fetch_orders
        client=ApiClient()
        try:
            client.set_session_token(self.snapshot.sid)
            return fetch_orders(XdtyApi(client,self.snapshot.uid),active_only=True)
        finally:client.session.close()
