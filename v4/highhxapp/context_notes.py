"""Create portable project, issue and agenda notes from owner-authorized records."""
from datetime import datetime, timezone
from hashlib import sha256
import json

from .storage import note_folder, clean_name, unique, join_meta, rel, write_atomic, tree


def context_note(data, projects, rooms):
    from .project_store import _id
    kind=data.get('kind')
    if kind=='meeting':
        room=data.get('room')
        if not isinstance(room,str) or not room or len(room)>128:
            raise ValueError('Choose a meeting room.')
        event=_id(data.get('event'))
        entries=rooms.action(dict(action='event_list',room=room),True)
        meeting=next((r for r in entries if r['id']==event),None)
        if not meeting:
            raise ValueError('Meeting no longer scheduled.')
        scope=[kind,room,event]
        title='Meeting – '+meeting['title']
        start=datetime.fromtimestamp(meeting['starts'],timezone.utc)
        body=start.isoformat()+'\n\n## Attendees\n\n## Agenda\n\n## Decisions\n\n## Actions\n- [ ] '
    elif kind in ('project','issue'):
        project=_id(data.get('project'))
        with projects.transaction() as db:
            row=projects._require(db,'projects',project)
            scope=[kind,project,row['created']]
            title='Project – '+row['name']
            if kind=='issue':
                task=projects._require(db,'tasks',data.get('issue'),project)
                scope.append(task['id'])
                title='Issue '+str(task['id'])+' – '+task['title']
        body='## Goal\n\n## Decisions\n\n## References\n\n## Next steps\n- [ ] '
    else:
        raise ValueError('Unsupported note context.')
    key=sha256(json.dumps(scope).encode()).hexdigest()
    matches=[note['path'] for folder in tree() for note in folder['notes']
             if note.get('props',{}).get('highhx_context')==key]
    if matches:
        return {'paths':matches,'created':False}
    if not isinstance(data.get('folder'),str) or not data['folder'].strip('./'):
        raise ValueError('Select a visible note folder.')
    folder=note_folder(data['folder'])
    title=clean_name(title)
    path=unique(folder,title)
    props={'highhx_context':key,'highhx_kind':kind}
    if kind!='meeting':
        props.update(highhx_project=project,highhx_project_created=row['created'])
        if kind=='issue':
            props['highhx_issue']=task['id']
    write_atomic(path,join_meta(title+'\n\n'+body,props))
    return {'paths':[rel(path)],'created':True}
