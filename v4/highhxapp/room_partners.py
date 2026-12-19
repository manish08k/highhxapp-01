"""Owner-labelled external organization access to one hosted shared channel."""
import re

SCHEMA=(
    "ALTER TABLE invitations ADD COLUMN partner TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE members ADD COLUMN partner TEXT NOT NULL DEFAULT ''",
    "CREATE INDEX members_partner ON members(room,partner)",
    """CREATE TRIGGER partner_scope BEFORE UPDATE OF role,scope,room,expires,partner ON members
       WHEN OLD.partner!='' AND (NEW.role NOT IN ('viewer','commenter') OR NEW.scope!='room'
       OR NEW.room!=OLD.room OR NEW.partner!=OLD.partner OR NEW.expires IS NULL OR NEW.expires>OLD.expires)
       BEGIN SELECT RAISE(ABORT,'Invalid external membership change'); END""",
)


def organization(value):
    if not isinstance(value,str):
        raise ValueError("Invalid partner domain.")
    value=value.strip().lower()
    if len(value)>60 or not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}",value):
        raise ValueError("Enter a partner domain such as partner.example.")
    return value


def directory(db,room):
    return [dict(row) for row in db.execute("""SELECT partner,sum(active) active,count(*)-sum(active) pending
            FROM (SELECT partner,1 active FROM members WHERE room=? AND partner!=''
                  UNION ALL SELECT partner,0 active FROM invitations WHERE room=? AND partner!='')
            GROUP BY partner ORDER BY partner""",(room,room))]


def disconnect(store,db,room,data):
    from .room_admin import revoke
    label=organization(data.get('partner'))
    users=db.execute("SELECT id FROM members WHERE room=? AND partner=?",(room,label)).fetchall()
    removed=db.execute("DELETE FROM invitations WHERE room=? AND partner=?",(room,label)).rowcount
    for row in users:
        revoke(db,store.calls,row["id"])
    store.log(db,room,"Workspace owner",f"removed partner {label}: {len(users)} memberships and {removed} invitations")
    return {"members":len(users),"invitations":removed}
