"""Room-scoped event registration and reusable scheduling settings."""
from time import time

SCHEMA=(
    """CREATE TABLE meeting_registrations(event INTEGER NOT NULL REFERENCES meeting_schedule(id)
       ON DELETE CASCADE,actor TEXT NOT NULL,name TEXT NOT NULL,registered REAL NOT NULL,
       PRIMARY KEY(event,actor))""",
    """CREATE TABLE meeting_templates(room TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
       title TEXT NOT NULL,minutes INTEGER NOT NULL,count INTEGER NOT NULL,interval INTEGER NOT NULL,
       PRIMARY KEY(room,title))""",
    """CREATE TRIGGER clear_event_registration AFTER DELETE ON members
       BEGIN DELETE FROM meeting_registrations WHERE actor=OLD.id; END""",
)
ACTIONS=("event_analytics","event_list","register_event","event_roster","event_templates","save_template","remove_template")


def perform(db,room,actor,data):
    from .room_services import field
    action=data["action"]
    admin=actor["role"] in ("admin","owner")
    now=time()
    if action=="event_analytics":
        if not admin:
            raise ValueError("Meeting administrator permission required.")
        before=data.get("before",2**63-1)
        if type(before)!=int or not 0<before<2**63:
            raise ValueError("Invalid event page.")
        events=db.execute("""SELECT id,title,starts,ends FROM meeting_schedule
            WHERE room=? AND starts<=? AND id<? ORDER BY id DESC LIMIT 21""",(room,now,before)).fetchall()
        reports=[]
        for event in events[:20]:
            start,end=event["starts"],min(now,event["ends"])
            registrations={r[0] for r in db.execute("SELECT actor FROM meeting_registrations WHERE event=?",(event["id"],))}
            intervals={}
            for user,joined,left in db.execute("""SELECT actor,joined,coalesce(departed,seen) FROM attendance
                    WHERE room=? AND joined<? AND coalesce(departed,seen)>? ORDER BY joined""",(room,end,start)):
                spans=intervals.setdefault(user,[])
                left=min(left,end)
                if spans and joined<=spans[-1][1]:
                    spans[-1][1]=max(spans[-1][1],left)
                else:
                    spans.append([max(joined,start),left])
            edges=[]
            duration=0
            for spans in intervals.values():
                for a,b in spans:
                    if b>a:
                        edges.extend(((a,1),(b,-1)))
                        duration+=b-a
            peak=active=0
            for _,delta in sorted(edges):
                active+=delta
                peak=max(peak,active)
            # Only a matching signed departure establishes a duration. An open
            # visit counts as a join in its own window, never as perpetual presence.
            sfu_members=set()
            incomplete=0
            confirmed={}
            for identity,joined,departed in db.execute("""SELECT identity,joined,departed FROM sfu_visits
                    WHERE room=? AND joined<? AND (departed>? OR (departed IS NULL AND joined>=?))
                    ORDER BY joined""",(room,end,start,start)):
                member=identity.rsplit("-",1)[0]
                sfu_members.add(member)
                if departed is None:
                    incomplete+=1
                    continue
                spans=confirmed.setdefault(member,[])
                left=min(end,departed)
                if spans and joined<=spans[-1][1]:
                    spans[-1][1]=max(spans[-1][1],left)
                else:
                    spans.append([max(start,joined),left])
            sfu_seconds=sum(b-a for spans in confirmed.values() for a,b in spans)
            observed=sfu_members.union(intervals)
            tickets=db.execute("""SELECT count(*) FROM meeting_access_log
                WHERE room=? AND created>=? AND created<? AND event IN ('SFU presenter ticket','SFU audience ticket')""",
                (room,start,end)).fetchone()[0]
            engagement=dict(db.execute("""SELECT kind,count(*) FROM audience_items
                WHERE room=? AND created>=? AND created<? GROUP BY kind""",(room,start,end)).fetchall())
            reports.append(dict(event,registrations=len(registrations),directMembers=len(intervals),
                registeredDirectMembers=len(registrations.intersection(intervals)),directPeak=peak,
                directMemberMinutes=round(duration/60,2),sfuTickets=tickets,audienceItems=engagement,
                observedMembers=len(observed),registeredAttendees=len(observed.intersection(registrations)),
                sfuMembers=len(sfu_members),sfuUnconfirmedDepartures=incomplete,
                sfuConfirmedMemberMinutes=round(sfu_seconds/60,2)))
        return dict(reports=reports,before=events[19]["id"] if len(events)>20 else None)
    if action=="event_list":
        return [dict(row) for row in db.execute("""SELECT s.id,s.title,s.starts,s.ends,
            EXISTS(SELECT 1 FROM meeting_registrations r WHERE r.event=s.id AND r.actor=?) AS enrolled
            FROM meeting_schedule s WHERE s.room=? AND s.ends>? ORDER BY s.starts LIMIT 100""",(actor["id"],room,now))]
    if action in ("register_event","event_roster"):
        event=data.get("id")
        if type(event)!=int or not 0<event<2**63:
            raise ValueError("Invalid event.")
        session=db.execute("SELECT * FROM meeting_schedule WHERE room=? AND id=?",(room,event)).fetchone()
        if not session:
            raise ValueError("Event unavailable.")
        if action=="register_event":
            attending=data.get("attending")
            if type(attending)!=bool or session["ends"]<=now:
                raise ValueError("Registration closed.")
            if attending:
                db.execute("INSERT OR IGNORE INTO meeting_registrations VALUES(?,?,?,?)",
                           (event,actor["id"],actor["name"],now))
            else:
                db.execute("DELETE FROM meeting_registrations WHERE event=? AND actor=?",(event,actor["id"]))
            return {"attending":attending}
        if not admin:
            raise ValueError("Only meeting administrators can view registrations.")
        return [dict(row) for row in db.execute("SELECT name,registered FROM meeting_registrations WHERE event=? ORDER BY registered",(event,))]
    if not admin:
        raise ValueError("Only meeting administrators can manage templates.")
    if action!="event_templates":
        title=field(data.get("title"),150)
        if action=="remove_template":
            if not db.execute("DELETE FROM meeting_templates WHERE room=? AND title=?",(room,title)).rowcount:
                raise ValueError("Template already removed.")
        else:
            minutes,count,interval=(data.get(k) for k in ("minutes","count","interval"))
            if (any(type(v)!=int for v in (minutes,count,interval)) or not 1<=minutes<=1440
                    or not 1<=count<=52 or interval not in (1,7,14,28)):
                raise ValueError("Invalid meeting duration or repetition.")
            if db.execute("SELECT count(*) FROM meeting_templates WHERE room=? AND title!=?",(room,title)).fetchone()[0]>=100:
                raise ValueError("Remove an old template first.")
            db.execute("INSERT OR REPLACE INTO meeting_templates VALUES(?,?,?,?,?)",(room,title,minutes,count,interval))
    return [dict(row) for row in db.execute("SELECT title,minutes,count,interval FROM meeting_templates WHERE room=? ORDER BY title",(room,))]
