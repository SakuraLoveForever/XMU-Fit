"""Beijing one-shot/weekly scheduler at minute precision."""
from datetime import datetime, timedelta
from policies import BEIJING, now


PLAN_COURT_FIELDS = (
    "category_id",
    "stadium_id",
    "venue_id",
    "area_id",
    "stadium_name",
    "project_name",
    "name",
    "campus",
    "badminton_mode",
)


def plan_court_info(court):
    if not isinstance(court, dict):
        return None
    if not court.get("stadium_id") or not court.get("venue_id"):
        return None
    info = {}
    for key in PLAN_COURT_FIELDS:
        value = court.get(key)
        if value is not None and value != "":
            info[key] = str(value)
    return info or None


def court_key(court):
    info = plan_court_info(court)
    if not info:
        return None
    mode = info.get("badminton_mode", "")
    if not mode and info.get("category_id") == "3":
        mode = "time"
    area = "" if mode == "time" else info.get("area_id", "")
    return (
        info.get("category_id", ""),
        info.get("stadium_id", ""),
        info.get("venue_id", ""),
        area,
        mode,
    )


def format_court(court):
    info = plan_court_info(court)
    if not info:
        return ""
    mode = info.get("badminton_mode", "")
    if not mode and info.get("category_id") == "3":
        mode = "time"
    place = "任意场地" if mode == "time" else info.get("name", "")
    parts = [info.get("project_name", ""), info.get("stadium_name", ""), place]
    return " · ".join(part for part in parts if part)


class Plan:
    def __init__(self, data=None):
        data = dict(data or {})
        self.enabled = bool(data.get("enabled", False))
        self.mode = data.get("mode", "once")
        self.once = data.get("once", "")
        self.weekdays = tuple(int(x) for x in data.get("weekdays", range(7)))
        self.open_time = data.get("open_time", "07:00")
        self.preflight_minutes = max(0, int(data.get("preflight_minutes", 5)))
        self.entry_offset = int(data.get("entry_offset", 1))
        # Older date-specific rest rules belong in the skip-date calendar.
        self.exceptions = {day: False if isinstance(rule, dict) and rule.get("rest") else rule
                           for day, rule in data.get("exceptions", {}).items()}
        self.weekly_priority = data.get("weekly_priority")
        self.weekly_rules = dict(data.get("weekly_rules", {}))
        # Once-mode forms use the lobby. Retain explicit date rules from old
        # once-only plans, while repairing old once plans carrying weekly data.
        self.once_lobby = bool(data.get("once_lobby", self.mode == "once" and self.weekly_rules))
        self.authorized_at=data.get('authorized_at')
        self.account = data.get("account", "")
        self.court = plan_court_info(data.get("court"))

    def rules_for(self, entry):
        from datetime import date
        day=date.fromisoformat(entry)
        rules=dict(self.weekly_rules.get(str(day.weekday()),{}))
        override=self.exceptions.get(entry)
        if isinstance(override,dict):rules.update(override)
        elif isinstance(override,bool):rules['rest']=not override
        if self.mode == "weekly" and self.weekly_priority:
            rules["priority"] = self.weekly_priority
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

    @staticmethod
    def trigger_end(when):
        return when.replace(second=0, microsecond=0) + timedelta(minutes=1)

    def due(self, moment=None, completed=()):
        moment = moment or now()
        candidates=self.occurrences(moment-timedelta(days=1),days=8) if self.mode=='weekly' else self.occurrences(moment)
        for when, entry in candidates:
            key = when.isoformat()
            if key in completed:
                continue
            if when <= moment < self.trigger_end(when):
                return key, entry
        return None

    def next(self, moment=None, completed=()):
        moment = moment or now()
        completed = set(completed)
        candidates = self.occurrences(moment) if self.mode != 'weekly' else []
        if self.mode=='weekly':
            hour,minute=map(int,self.open_time.split(':'))
            # Find each recurring weekday directly. A fixed seven-day window
            # loses next week's sole occurrence after today's trigger passes.
            first_entry = moment.date() + timedelta(days=self.entry_offset)
            for weekday in range(7):
                weekly_rule = self.weekly_rules.get(str(weekday), {})
                if weekly_rule.get('rest', weekday not in self.weekdays):
                    continue
                day = first_entry + timedelta(days=(weekday - first_entry.weekday()) % 7)
                # Every skipped future week must have a finite completion or
                # date exception, so this also terminates for sparse plans.
                for _ in range(len(completed) + len(self.exceptions) + 2):
                    entry = day.isoformat()
                    rules = self.rules_for(entry)
                    operation = day - timedelta(days=self.entry_offset)
                    when = datetime.combine(operation, datetime.min.time(), BEIJING).replace(hour=hour, minute=minute)
                    if (not rules.get('rest', weekday not in self.weekdays)
                            and when.isoformat() not in completed
                            and moment < self.trigger_end(when)):
                        candidates.append((when, entry))
                        break
                    day += timedelta(days=7)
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
                     if when.isoformat() not in completed and moment < self.trigger_end(when)), None)

    def expired(self,moment=None,completed=()):
        moment=moment or now()
        candidates=self.occurrences(moment-timedelta(days=1),days=2) if self.mode=='weekly' else self.occurrences(moment)
        authorized=datetime.fromisoformat(self.authorized_at) if self.authorized_at else None
        if authorized and authorized.tzinfo is None:authorized=authorized.replace(tzinfo=BEIJING)
        return [(when,entry) for when,entry in candidates if when.isoformat() not in completed
                and self.trigger_end(when) <= moment and (authorized is None or when>=authorized)]
