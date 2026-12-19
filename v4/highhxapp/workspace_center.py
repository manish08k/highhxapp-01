"""Owner-only, on-demand projections. Never query password vaults or direct messages."""
from datetime import date, datetime
from time import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .project_store import ProjectStore
from .productivity_store import ProductivityStore
from .room_inbox import quiet_now
from .workspace_search import lookup
from .search import NoteSearch


def window(data):
    try:
        first,last=(date.fromisoformat(data[k]) for k in ('start','end'))
        zone=ZoneInfo(data.get('zone','UTC'))
        if not 0<(last-first).days<=93 or first.year<1970 or last.year>2200:
            raise ValueError()
        return (first.isoformat(),last.isoformat(),
                int(datetime.combine(first,datetime.min.time(),zone).timestamp()),
                int(datetime.combine(last,datetime.min.time(),zone).timestamp()))
    except (KeyError,ValueError,TypeError,ZoneInfoNotFoundError,OverflowError):
        raise ValueError('Choose a time zone and a date range of 1 to 93 days.') from None


def center(root,rooms,data):
    section=data.get('section')
    if section=='search':
        hits=lookup(root,rooms,data)
        return hits+NoteSearch(root).search(data['query'],file_type='all',limit=50)
    if section not in ('calendar','activity','notifications','files'):
        raise ValueError('Unknown workspace section.')
    now=time()
    projects=ProjectStore(root)
    productivity=ProductivityStore(root)
    items=[]
    if section=='calendar':
        first,last,start,end=window(data)
    if projects.database.exists():
        with projects.transaction() as db:
            if section=='calendar':
                items.extend(dict(row,module='Agile') for row in db.execute("""SELECT t.title,t.project,
                    t.id task,t.due day,p.name detail FROM tasks t JOIN projects p ON t.project=p.id
                    WHERE t.due>=? AND t.due<? AND t.status!='done' ORDER BY t.due,t.id LIMIT 1001""",(first,last)))
                items.extend(dict(row,module='Release') for row in db.execute("""SELECT m.name title,m.project,
                    m.due day,p.name detail FROM milestones m JOIN projects p ON m.project=p.id
                    WHERE m.due>=? AND m.due<? ORDER BY m.due LIMIT 1001""",(first,last)))
            if section=='activity':
                items.extend(dict(row,module='Agile') for row in db.execute("""SELECT a.summary title,a.project,
                    p.name detail,CAST(strftime('%s',a.happened) AS INTEGER) stamp FROM activity a
                    JOIN projects p ON p.id=a.project ORDER BY a.id DESC LIMIT 200"""))
            if section=='notifications':
                items.extend(dict(row,module='Agile') for row in db.execute("""SELECT t.project,w.task,t.title,
                    w.serial,p.name detail,w.serial-w.seen unread FROM issue_watches w JOIN tasks t ON t.id=w.task
                    JOIN projects p ON p.id=t.project WHERE w.serial>w.seen ORDER BY w.task LIMIT 1001"""))
            if section=='files':
                items.extend(dict(row,module='Agile') for row in db.execute("""SELECT a.name title,t.title detail,
                    t.project,t.id task FROM attachments a JOIN tasks t ON t.id=a.task ORDER BY t.id DESC LIMIT 1001"""))
    if productivity.path.exists():
        with productivity.transaction() as db:
            if section=='calendar':
                items.extend(dict(row,module='Reminders',productivity='reminders') for row in db.execute(
                    'SELECT title,scheduled stamp FROM reminders WHERE enabled=1 AND scheduled>=? AND scheduled<? ORDER BY scheduled LIMIT 1001',(start,end)))
                items.extend(dict(row,module='Planner',productivity='planner') for row in db.execute(
                    'SELECT title,day FROM planner WHERE done=0 AND day>=? AND day<? ORDER BY day LIMIT 1001',(first,last)))
            elif section=='notifications':
                items.extend(dict(row,module='Reminders',productivity='reminders') for row in db.execute(
                    'SELECT title,body detail,scheduled stamp,id reminder FROM reminder_inbox WHERE seen=0 ORDER BY id DESC LIMIT 1001'))
    if rooms.db.path.exists():
        with rooms.db.transaction() as db:
            if section=='calendar':
                items.extend(dict(row,module='Meet') for row in db.execute("""SELECT m.title,m.room,m.starts stamp,
                    m.starts,m.ends,m.id meeting,r.title detail FROM meeting_schedule m JOIN rooms r ON m.room=r.id
                    WHERE m.ends>? AND m.starts<? ORDER BY m.starts LIMIT 1001""",(start,end)))
            elif section=='activity':
                items.extend(dict(row,module='Connect') for row in db.execute("""SELECT a.action title,a.room,
                    a.time stamp,r.title||' · '||a.actor detail FROM activity a JOIN rooms r ON a.room=r.id
                    ORDER BY a.id DESC LIMIT 200"""))
            elif section=='files':
                items.extend(dict(row,module='Connect') for row in db.execute("""SELECT f.name title,m.room,
                    m.id message,r.title detail FROM post_files f JOIN messages m ON f.message=m.id
                    JOIN rooms r ON r.id=m.room LEFT JOIN room_policy p ON p.room=m.room
                    WHERE m.body!='' AND (coalesce(p.days,0)=0 OR p.hold=1 OR m.sent>=?-p.days*86400)
                    AND NOT EXISTS(SELECT 1 FROM message_blocks b WHERE b.room=m.room AND b.viewer='owner'
                    AND b.subject=m.author) ORDER BY m.id DESC LIMIT 1001""",(now,)))
            else:
                items.extend(unread(db,now))
    assets=root/'_assets'
    if section=='files' and assets.is_dir() and not assets.is_symlink():
        for file in assets.iterdir():
            if not file.name.startswith('.') and not file.is_symlink() and file.is_file():
                items.append(dict(module='Knowledge',title=file.name,attachment=file.name,detail='Local attachment'))
                if len(items)>4000:break
    if section=='activity':
        from .storage import vault_notes
        from heapq import nlargest
        def notes():
            for note in vault_notes():
                try:stamp=note.stat().st_mtime
                except FileNotFoundError:continue
                if note.is_relative_to(root):
                    yield dict(title=note.stem,stamp=stamp,path=note.relative_to(root).as_posix(),module='Knowledge')
        items.extend(nlargest(200,notes(),key=lambda item:item['stamp']))
        items.sort(key=lambda item:item.get('stamp') or 0,reverse=True)
    if section=='calendar':
        zone=ZoneInfo(data.get('zone','UTC'))
        for item in items:
            if 'day' not in item:
                item['day']=datetime.fromtimestamp(item['stamp'],zone).date().isoformat()
        items.sort(key=lambda row:(row['day'],row.get('stamp',0)))
    return {'items':items[:1000],'limited':len(items)>1000}


def unread(db,now,floor=0):
    rows=db.execute("""SELECT m.room,r.title,m.id,m.body,i.mode,i.keywords,i.quiet_until,i.quiet_start,i.quiet_end,i.zone
        FROM messages m JOIN rooms r ON r.id=m.room LEFT JOIN inbox i ON i.actor='owner' AND i.room=m.room
        LEFT JOIN room_policy p ON p.room=m.room
        WHERE m.id>? AND m.body!='' AND m.author!='owner' AND m.id>coalesce(i.cursor,0) AND coalesce(i.mode,'all')!='mute'
        AND (coalesce(p.days,0)=0 OR p.hold=1 OR m.sent>=?-p.days*86400)
        AND NOT EXISTS(SELECT 1 FROM message_blocks b WHERE b.room=m.room AND b.viewer='owner' AND b.subject=m.author)
        ORDER BY m.id DESC""",(floor,now))
    counts={}
    for row in rows:
        if row['mode'] and (row['quiet_until']>now or quiet_now(row['quiet_start'],row['quiet_end'],row['zone'],now)):
            continue
        if row['mode']=='mentions':
            terms=['@workspace owner']+[k.strip().casefold() for k in row['keywords'].split(',') if k.strip()]
            if not any(k in row['body'].casefold() for k in terms):
                continue
        item=counts.setdefault(row['room'],dict(module='Connect',title=row['title'],room=row['room'],
                                                 message=row['id'],unread=0))
        item['unread']+=1
    return list(counts.values())
