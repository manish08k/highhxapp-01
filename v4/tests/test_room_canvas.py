from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from highhxapp.collaboration_store import CollaborationStore


class RoomCanvasTests(TestCase):
    def test_collaboration(self):
        with TemporaryDirectory() as temp:
            store=CollaborationStore(Path(temp))
            room=store.action(dict(action='create',title='Team'),True)['id']
            def join(role):
                code=store.action(dict(action='invite',room=room,role=role),True)['invitation']
                return store.action(dict(action='join',invitation=code,name='Guest'))['token']
            viewer,editor=join('viewer'),join('editor')
            def read():
                return store.action(dict(action='canvas_state',room=room),token=viewer)
            req=dict(action='canvas_save',room=room,revision=read()['revision'],
                     document=dict(nodes=[dict(id='one',type='text',text='Agenda',width=200,height=100,x=0,y=0)],edges=[]))
            with self.assertRaises(ValueError):
                store.action(req,token=viewer)
            reply=store.action(req,token=editor)
            with self.assertRaises(ValueError):
                store.action(req,token=editor)
            store=CollaborationStore(Path(temp))
            self.assertEqual(read()['document'],req['document'])
            self.assertEqual(read()['revision'],reply['revision'])
            req['revision']=reply['revision']
            req['document']['nodes'][0].update(type='file',file='Private.md')
            with self.assertRaises(ValueError):
                store.action(req,token=editor)

    def test_workspace_governance(self):
        with TemporaryDirectory() as temp:
            store=CollaborationStore(Path(temp))
            room=store.action(dict(action='create',title='Team'),True)['id']
            other=store.action(dict(action='create',title='Other'),True)['id']
            def act(action,**fields):
                return store.action(dict(action=action,room=room,**fields),True)
            overview=act('retention_overview')
            act('rename_space',previous=overview['title'],title='Work')
            self.assertEqual(act('retention_overview')['title'],'Work')
            params=dict(days=30,hold=True,reason='Preserve')
            with self.assertRaises(ValueError):
                act('retention_batch',rooms=overview['rooms']+[{'id':other}],**params)
            self.assertEqual(act('policy')['hold'],0)
            act('retention_batch',rooms=overview['rooms'],**params)
            self.assertEqual(act('policy')['hold'],1)
            self.assertFalse(act('canvas_state')['edit'])
            with self.assertRaises(ValueError):
                act('retention_batch',rooms=overview['rooms'],**params)
            invite=act('invite',role='editor')
            token=store.action(dict(action='join',invitation=invite['invitation'],name='Guest'))['token']
            member=act('directory')['members'][0]
            act('directory_role',id=member['id'],previous='editor',role='viewer')
            self.assertEqual(act('directory')['members'][0]['role'],'viewer')
            with self.assertRaises(ValueError):
                store.action(dict(action='retention_overview',room=room),token=token)

    def test_team_device_approval(self):
        with TemporaryDirectory() as temp:
            store=CollaborationStore(Path(temp))
            room=store.action(dict(action='create',title='Team'),True)['id']
            def owner(action,**fields):
                return store.action(dict(action=action,room=room,**fields),True)
            def join():
                invite=owner('invite',role='viewer')
                return store.action(dict(action='join',invitation=invite['invitation'],name='Member'))['token']
            a,b=join(),join()
            def call(token,action='package_list',**fields):
                return store.action(dict(action=action,room=room,**fields),token=token)
            self.assertEqual(call(a),[])
            owner('package_gate',previous=False,enabled=True)
            with self.assertRaises(ValueError):
                call(a)
            device=call(a,'package_register',label='Notebook')
            credential=dict(deviceCredential=device['credential'])
            self.assertNotIn(device['credential'],str(owner('package_devices')))
            with self.assertRaises(ValueError):
                call(a,**credential)
            with self.assertRaises(ValueError):
                call(a,'package_approve',id=device['id'])
            owner('package_approve',id=device['id'])
            self.assertEqual(call(a,**credential),[])
            with self.assertRaises(ValueError):
                call(b,**credential)
            owner('package_revoke',id=device['id'])
            with self.assertRaises(ValueError):
                call(a,**credential)

    def test_document_acl_and_history(self):
        with TemporaryDirectory() as temp:
            store=CollaborationStore(Path(temp))
            room=store.action(dict(action='create',title='History',body='first'),True)['id']
            def owner(action,**fields):
                return store.action(dict(action=action,room=room,**fields),True)
            code=owner('invite',role='editor')['invitation']
            token=store.action(dict(action='join',name='Author',invitation=code))['token']
            def edit():
                return store.action(dict(action='edit',room=room,key='edit-one',base=1,markdown='second'),token=token)
            owner('document_policy',minimum='owner',previous='editor')
            with self.assertRaises(ValueError):
                edit()
            owner('document_policy',minimum='editor',previous='owner')
            self.assertEqual(edit()['head'],2)
            self.assertEqual(edit()['head'],2)
            with self.assertRaises(ValueError):
                store.action(dict(action='document_versions',room=room),token=token)
            self.assertEqual(owner('document_versions')[0]['author'],'Author')
            with self.assertRaises(ValueError):
                owner('document_restore',revision=1,head=1)
            self.assertEqual(owner('document_restore',revision=1,head=2)['head'],3)
            self.assertEqual(owner('state')['markdown'],'first')

    def test_recurring_digests(self):
        from time import time
        from highhxapp.project_store import ProjectStore
        with TemporaryDirectory() as temp:
            root=Path(temp)
            pid=ProjectStore(root).action(dict(action='create',name='Private title'))['id']
            store=CollaborationStore(root)
            room=store.action(dict(action='project_channel',project=pid),True)['id']
            def owner(action,**fields):
                return store.action(dict(action=action,room=room,**fields),True)
            def add(kind):
                owner('add_workflow',name=kind,kind=kind,period=60,due=int(time())+90)
            def tick():
                with store.db.transaction() as db:
                    db.execute('UPDATE room_workflows SET due=due-100')
                store.maintain()
                with store.db.transaction() as db:
                    return [r[0] for r in db.execute('SELECT body FROM messages ORDER BY id')]
            with self.assertRaises(ValueError):
                add('project')
            owner('share_progress',enabled=True)
            add('project')
            add('agenda')
            owner('schedule',title='Review',starts=int(time())+600,minutes=30,interval=7,count=1)
            posts=tick()
            self.assertEqual(len(posts),2)
            self.assertIn('Review',' '.join(posts))
            self.assertIn('0/0',' '.join(posts))
            self.assertNotIn('Private title',' '.join(posts))
            owner('share_progress',enabled=False)
            with store.db.transaction() as db:
                db.execute("UPDATE room_workflows SET due=123 WHERE kind='project'")
            self.assertEqual(posts,tick())

    def test_partner_isolation(self):
        with TemporaryDirectory() as temp:
            store=CollaborationStore(Path(temp))
            room=store.action(dict(action='create', title='External'),True)['id']
            def owner(action, **data):
                return store.action(dict(action=action,room=room,**data),True)
            for scope,role in [('workspace','viewer'),('room','admin'),('room','editor')]:
                with self.assertRaises(ValueError):
                    owner('invite',partner='corp.example',scope=scope,role=role)
            invite=owner('invite',partner='Corp.example',role='commenter',uses=2)
            guest=store.action(dict(action='join',invitation=invite['invitation'],name='Sam'))
            self.assertEqual(guest['name'],'[corp.example] Sam')
            self.assertEqual(owner('state')['partners'],[dict(partner='corp.example',active=1,pending=1)])
            with self.assertRaises(ValueError):
                owner('member',user=guest['user'],role='editor')
            with self.assertRaises(ValueError):
                store.action(dict(action='partner_disconnect',room=room,partner='corp.example'),token=guest['token'])
            self.assertEqual(owner('partner_disconnect',partner='corp.example'),dict(members=1,invitations=1))
            with self.assertRaises(ValueError):
                store.action(dict(action='state',room=room),token=guest['token'])
            with self.assertRaises(ValueError):
                store.action(dict(action='join',invitation=invite['invitation'],name='Sam'))
