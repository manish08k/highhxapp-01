import asyncio
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase

from highhxapp.collaboration_store import CollaborationStore
from highhxapp.workspace_center import center
from highhxapp.project_store import ProjectStore


class CenterTests(TestCase):
    def setUp(self):
        folder=TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root=Path(folder.name)
        (self.root/'Inbox').mkdir()
        self.rooms=CollaborationStore(self.root)
        projects=ProjectStore(self.root)
        self.project=projects.action(dict(action='create',name='Planning'))['id']
        self.task=projects.action(dict(action='save_task',project=self.project,
                                       task=dict(title='Release',due='2027-01-18')))['id']

    def test_project_calendar(self):
        data=dict(section='calendar',start='2027-01-01',end='2027-02-01',zone='Asia/Kolkata')
        result=center(self.root,self.rooms,data)
        self.assertEqual(result['items'][0]['task'],self.task)
        with self.assertRaises(ValueError):
            center(self.root,self.rooms,dict(data,end='2029-01-01'))
        for section in ('files','activity','notifications'):
            self.assertIsInstance(center(self.root,self.rooms,dict(section=section))['items'],list)

    def test_inbox_scope(self):
        room=self.rooms.action(dict(action='create',title='Room'),True)['id']
        owner=lambda action,**fields:self.rooms.action(dict(action=action,room=room,**fields),True)
        token=self.rooms.action(dict(action='join',name='Guest',invitation=owner('invite',role='editor')['invitation']))['token']
        self.rooms.action(dict(action='send',room=room,nonce='unique-event-01234567',body='Hello'),token=token)
        inbox=lambda:center(self.root,self.rooms,dict(section='notifications'))['items']
        self.assertEqual(inbox()[0]['unread'],1)
        owner('mark_read',cursor=inbox()[0]['message'])
        self.assertEqual(inbox(),[])

    def test_mcp_scope(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        async def run():
            config=StdioServerParameters(command=sys.executable,args=['-m','highhxapp.workspace_cli',
                '--workspace',str(self.root),'mcp','--allow','calendar'],env={'PYTHONPATH':os.environ.get('PYTHONPATH','')})
            async with stdio_client(config) as (reader,writer):
                async with ClientSession(reader,writer) as client:
                    await client.initialize()
                    self.assertEqual([t.name for t in (await client.list_tools()).tools],['workspace_calendar'])
                    value=await client.call_tool('workspace_calendar',dict(start='2027-01-01',end='2027-02-01'))
                    self.assertFalse(value.isError)
                    self.assertIn('Release',json.dumps(value.structuredContent))
        asyncio.run(run())
