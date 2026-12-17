"""Beijing one-shot/weekly scheduler with explicit bounded late policy."""
from datetime import datetime, timedelta
from policies import BEIJING, now


class Plan:
    def __init__(self, data=None):
        data = dict(data or {})
        self.enabled = bool(data.get("enabled", False))
        self.mode = data.get("mode", "once")
        self.once = data.get("once", "")
        self.weekdays = tuple(int(x) for x in data.get("weekdays", range(7)))
        self.open_time = data.get("open_time", "07:00")
        self.preflight_minutes = max(0, int(data.get("preflight_minutes", 5)))
        self.window_minutes = max(0, int(data.get("window_minutes", 15)))
        self.entry_offset = int(data.get("entry_offset", 1))
        self.exceptions = dict(data.get("exceptions", {}))
        self.weekly_rules = dict(data.get("weekly_rules", {}))
        self.authorized_at=data.get('authorized_at')

    def rules_for(self, entry):
        from datetime import date
        day=date.fromisoformat(entry)
        rules=dict(self.weekly_rules.get(str(day.weekday()),{}))
        override=self.exceptions.get(entry)
        if isinstance(override,dict):rules.update(override)
        elif isinstance(override,bool):rules['rest']=not override
        return rules

    def serialize(self):
        return dict(vars(self))

    def occurrences(self, moment=None, days=7):
        moment = moment or now()
        if self.mode == "once":
            if not self.once:
                return []
            value = datetime.fromisoformat(self.once)
            if value.tzinfo is None:
                value = value.replace(tzinfo=BEIJING)
            return [(value, (value.date() + timedelta(days=self.entry_offset)).isoformat())]
        result = []
        hour, minute = map(int, self.open_time.split(":"))
        for offset in range(days):
            operation = moment.date() + timedelta(days=offset)
            entry = operation + timedelta(days=self.entry_offset)
            rules=self.rules_for(entry.isoformat())
            allowed = not rules.get('rest',entry.weekday() not in self.weekdays)
            if allowed:
                result.append((datetime.combine(operation, datetime.min.time(), BEIJING).replace(hour=hour, minute=minute), entry.isoformat()))
        return result

    def due(self, moment=None, completed=()):
        moment = moment or now()
        candidates=self.occurrences(moment-timedelta(days=1),days=8) if self.mode=='weekly' else self.occurrences(moment)
        for when, entry in candidates:
            key = when.isoformat()
            if key in completed:
                continue
            if when <= moment <= when + timedelta(minutes=self.window_minutes):
                return key, entry
        return None

    def next(self, moment=None, completed=()):
        moment = moment or now()
        candidates=self.occurrences(moment-timedelta(days=1),days=8) if self.mode=='weekly' else self.occurrences(moment)
        if self.mode=='weekly':
            hour,minute=map(int,self.open_time.split(':'))
            for entry in self.exceptions:
                try:
                    day=datetime.fromisoformat(entry).date()
                    rules=self.rules_for(entry)
                    if rules.get('rest',day.weekday() not in self.weekdays):continue
                    operation=day-timedelta(days=self.entry_offset)
                    when=datetime.combine(operation,datetime.min.time(),BEIJING).replace(hour=hour,minute=minute)
                    if (when,entry) not in candidates:candidates.append((when,entry))
                except ValueError:continue
            candidates.sort(key=lambda row:row[0])
        return next(((when, entry) for when, entry in candidates
                     if when.isoformat() not in completed and when + timedelta(minutes=self.window_minutes) >= moment), None)

    def expired(self,moment=None,completed=()):
        moment=moment or now()
        candidates=self.occurrences(moment-timedelta(days=1),days=2) if self.mode=='weekly' else self.occurrences(moment)
        authorized=datetime.fromisoformat(self.authorized_at) if self.authorized_at else None
        if authorized and authorized.tzinfo is None:authorized=authorized.replace(tzinfo=BEIJING)
        return [(when,entry) for when,entry in candidates if when.isoformat() not in completed
                and when+timedelta(minutes=self.window_minutes)<moment and (authorized is None or when>=authorized)]
