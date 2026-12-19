import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from highhxapp.collaboration_store import CollaborationStore
from highhxapp.presenter_output import build


class MeetOutputTests(TestCase):
    def test_egress_consent_and_policy(self):
        from livekit import api
        with TemporaryDirectory() as root, patch.dict(os.environ,HIGHHX_LIVEKIT_URL='wss://conference.example.org',
                HIGHHX_LIVEKIT_KEY='test',HIGHHX_LIVEKIT_SECRET='x'*40,
                HIGHHX_RECORD_BUCKET='meetingtest',HIGHHX_RECORD_REGION='us-east-1',
                HIGHHX_LIVE_RTMPS='rtmps://broadcast.example.org/ingest/test'):
            store=CollaborationStore(Path(root))
            room=store.action(dict(action='create',title='Meeting'),True)['id']
            def owner(action,**fields):
                return store.action(dict(action=action,room=room,**fields),True)
            owner('media_encryption',enabled=True,previous=False)
            with self.assertRaises(ValueError):
                owner('sfu_ticket',peer='old-client')
            ticket=owner('sfu_ticket',peer='current',encryptedMedia=True)
            self.assertTrue(ticket['encryptedMedia'])
            self.assertNotIn('outputs',ticket)
            with self.assertRaises(ValueError):
                owner('media_encryption',enabled=False,previous=True)
            with self.assertRaisesRegex(ValueError,'encrypted'):
                owner('presenter_output',op='start',mode='stream',identity=ticket['identity'],consent=True)
            with self.assertRaisesRegex(ValueError,'consent'):
                owner('presenter_output',op='start',mode='record',identity=ticket['identity'])
            for mode in ['record','stream']:
                req=build(api,room,ticket['identity'],mode,'file.mp4')
                self.assertEqual(req.identity,ticket['identity'])
                self.assertFalse(req.screen_share)
                self.assertEqual(len(req.file_outputs),int(mode=='record'))
                self.assertEqual(len(req.stream_outputs),int(mode=='stream'))

    def test_regional_route_validation(self):
        from services.meet_regions import render
        cfg=dict(pools={'local':['10.0.1.1:7880','10.0.1.2:7880'],'edge':['[fd00::a]:7880']},
                 default='local',routes={'203.0.113.0/24':'edge'})
        proxy=render(cfg)
        self.assertIn('203.0.113.0/24 meeting_edge;',proxy)
        self.assertIn('proxy_pass http://$meeting_pool;',proxy)
        self.assertNotIn('HIGHHX_SIGNAL_PRIMARY',proxy)
        cfg['pools']['edge']=['10.0.0.1:123; include /tmp/x']
        with self.assertRaises(ValueError):
            render(cfg)
