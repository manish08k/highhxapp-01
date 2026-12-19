"""Server-assigned media partitions. Room documents and messages remain shared."""
from time import time
from uuid import uuid4

SCHEMA=(
    """CREATE TABLE breakout_epochs(room TEXT PRIMARY KEY REFERENCES rooms(id)
       ON DELETE CASCADE,epoch TEXT NOT NULL)""",
    """CREATE TABLE breakout_seats(room TEXT REFERENCES rooms(id) ON DELETE CASCADE,
       actor TEXT NOT NULL,group_no INTEGER NOT NULL,PRIMARY KEY(room,actor))""",
    """CREATE TRIGGER breakout_departure BEFORE DELETE ON members BEGIN
       DELETE FROM breakout_seats WHERE actor=OLD.id; END""",
    "ALTER TABLE sfu_grants ADD COLUMN channel TEXT",
    "ALTER TABLE sfu_tickets ADD COLUMN channel TEXT",
    "UPDATE sfu_grants SET channel=room",
    "UPDATE sfu_tickets SET channel=room",
)


def seat(db,room,actor):
    row=db.execute("""SELECT epoch,coalesce(group_no,0) FROM breakout_epochs e
        LEFT JOIN breakout_seats s ON e.room=s.room AND s.actor=? WHERE e.room=?""",(actor,room)).fetchone()
    if not row:
        return dict(epoch="",group=0,channel=room)
    return dict(epoch=row[0],group=row[1],channel=f"{room}-{row[0]}-{row[1]}")


def manage(db,calls,room,actor,data):
    if actor["role"]!="owner":
        raise ValueError("Only the owner assigns breakout groups.")
    key=room["id"]
    current=seat(db,key,"owner")["epoch"]
    members={"owner":"Workspace owner"}
    members.update(db.execute("""SELECT m.id,m.name FROM members m JOIN rooms r ON r.id=m.room
        WHERE m.room=? OR (r.space=? AND m.scope='workspace' AND ?=0) ORDER BY m.name""",(key,room["space"],room["private_channel"])))
    if data["action"]=="breakouts":
        return dict(epoch=current,members=members,assignments=dict(db.execute(
            "SELECT actor,group_no FROM breakout_seats WHERE room=?",(key,))))
    if data.get("epoch")!=current:
        raise ValueError("Assignments changed. Refresh the roster.")
    seats=data.get("assignments")
    if not isinstance(seats,dict) or any(user not in members or type(group) is not int or
                                        not 1<=group<=20 for user,group in seats.items()):
        raise ValueError("Choose current room members and groups 1 through 20.")
    epoch=uuid4().hex
    db.execute("INSERT OR REPLACE INTO breakout_epochs VALUES(?,?)",(key,epoch))
    db.execute("DELETE FROM breakout_seats WHERE room=?",(key,))
    db.executemany("INSERT INTO breakout_seats VALUES(?,?,?)",((key,user,g) for user,g in seats.items()))
    db.execute("UPDATE sfu_grants SET revoked=1,due=0 WHERE room=?",(key,))
    db.execute("UPDATE attendance SET departed=?,reason='regrouped' WHERE room=? AND departed IS NULL",(time(),key))
    for channel in list(calls.rooms):
        if channel==key or channel.startswith(key+"-"):
            del calls.rooms[channel]
    return {"epoch":epoch}
