"""A shared, revisioned JSON Canvas for each authorized room."""
import json
from time import time
from uuid import uuid4
from .canvas_store import CanvasStore

SCHEMA=("""CREATE TABLE room_canvas(
    room TEXT PRIMARY KEY REFERENCES rooms(id) ON DELETE CASCADE,
    revision TEXT NOT NULL, document TEXT NOT NULL, updated REAL NOT NULL)""",)
ACTIONS=('canvas_state','canvas_save')


def validate(root,doc):
    CanvasStore(root).validate(doc)
    if len(doc['nodes'])>300 or len(doc['edges'])>600 or set(doc)!={'nodes','edges'}:
        raise ValueError('Share up to 300 text cards and 600 connectors.')
    for node in doc['nodes']:
        if (node['type']!='text' or set(node)-{'type','id','text','width','height','x','y'}
                or not node['text'].strip() or len(node['text'])>4000
                or abs(node['x'])>30000 or abs(node['y'])>30000
                or not 100<=node['width']<=800 or not 60<=node['height']<=800):
            raise ValueError('Use plain text cards of 1–4000 characters on the shared board.')
    for edge in doc['edges']:
        if edge['fromNode']==edge['toNode'] or set(edge)-{'id','fromNode','toNode','label'}:
            raise ValueError('Choose two distinct cards for each connection.')
    encoded=json.dumps(doc,separators=(',',':'),ensure_ascii=False,allow_nan=False)
    if len(encoded.encode())>256000:
        raise ValueError('Shared canvas exceeds 250 KiB.')
    return encoded


def perform(store,db,room,actor,data,policy):
    key=room['id']
    edit=actor['role'] in ('owner','admin') or (
        actor['role']=='editor' and not policy['announcements'] and not policy['webinar'])
    edit=edit and not policy["hold"]
    row=db.execute('SELECT revision,document FROM room_canvas WHERE room=?',(key,)).fetchone()
    revision=row[0] if row else ''
    if data['action']=='canvas_state':
        result={'revision':revision,'edit':edit}
        if data.get('revision')!=revision:
            result['document']=json.loads(row[1]) if row else {'nodes':[],'edges':[]}
        return result
    if not edit:
        raise ValueError('Editing is restricted in this room.')
    if data.get('revision')!=revision:
        raise ValueError('The shared canvas changed. Reload before saving or download your edits.')
    encoded=validate(store.root,data.get('document'))
    revision=uuid4().hex
    db.execute('INSERT OR REPLACE INTO room_canvas VALUES(?,?,?,?)',(key,revision,encoded,time()))
    store.log(db,key,actor['name'],'updated shared canvas')
    return {'revision':revision}
