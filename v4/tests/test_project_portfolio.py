from pathlib import Path
import tempfile
import unittest

from highhxapp.project_store import ProjectStore


class PortfolioTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.action = ProjectStore(self.root).action
        self.a, self.b = [self.action(dict(action='create', name=n))['id'] for n in 'AB']
        parent = None
        for name in ('Org', 'Team', 'Ops'):
            parent = self.action(dict(action='portfolio_create', node=parent, name=name))[-1]['id']
        self.node = parent

    def assign(self, project, links, revision=None):
        return self.action(dict(action='portfolio_assign', node=self.node, project=project,
                                requires=links, revision=revision))

    def test_cycle_and_stale_write_rollback(self):
        self.assign(self.a, [self.b])
        with self.assertRaisesRegex(ValueError, 'cycle'):
            self.assign(self.b, [self.a])
        with self.assertRaisesRegex(ValueError, 'changed'):
            self.assign(self.a, [])
        first, second = ProjectStore(self.root).action(dict(action='portfolio'))
        self.assertEqual(first['requires'], [self.b])
        self.assertIsNone(second['node'])
        self.assign(self.a, [], first['revision'])

    def test_policy_inheritance_and_move(self):
        self.assign(self.a, [])
        org = self.action(dict(action='portfolio_directory'))[0]['id']
        self.action(dict(action='portfolio_policy', node=org, responsible=True, deadline=False, wip=1))

        def start(project, owner):
            self.action(dict(action='save_task', project=project,
                             task=dict(title='Work', status='doing', assignee=owner)))

        with self.assertRaisesRegex(ValueError, 'policy'):
            start(self.a, '')
        start(self.a, 'Owner')
        with self.assertRaisesRegex(ValueError, 'policy'):
            start(self.a, 'Other')
        start(self.b, '')
        with self.assertRaisesRegex(ValueError, 'policy'):
            self.assign(self.b, [])

    def test_resolution_deadlines(self):
        from datetime import datetime, timezone, timedelta
        store = ProjectStore(self.root)
        task = self.action(dict(action='save_task', project=self.a, task=dict(title='Incident')))['id']
        settings = dict(action='resolution_target', project=self.a, hours=4, warning=1, escalate=True)
        self.action(settings)
        with self.assertRaisesRegex(ValueError, 'changed'):
            self.action(settings)
        with store.transaction() as db:
            created = datetime.fromisoformat(db.execute('SELECT created FROM tasks WHERE id=?',(task,)).fetchone()[0])
        self.assertEqual([],store.resolution_alerts(created+timedelta(hours=2)))
        self.assertIn('approaching',store.resolution_alerts(created+timedelta(hours=3))[0]['message'])
        for _ in range(2):
            self.assertIn('breached',store.resolution_alerts(created+timedelta(hours=4))[0]['message'])
        with store.transaction() as db:
            self.assertEqual(('urgent',2),tuple(db.execute('SELECT priority,revision FROM tasks WHERE id=?',(task,)).fetchone()))
        sla = self.action(dict(action='portfolio'))[0]['sla']
        self.assertEqual(sla['open'],1)
        self.action(dict(settings,version=sla['version'],hours=0,warning=0,escalate=False))
        self.assertEqual([],store.resolution_alerts(created+timedelta(days=1)))

    def test_deployment_scope_replay_and_rotation(self):
        from highhxapp.project_deployments import incoming
        event = dict(event='run-1', environment='staging', release='v3', result='succeeded')
        issue = dict(action='deployment_key', project=self.a, enabled=True, revision=0)
        token = self.action(issue)['token']
        self.assertFalse(incoming(self.root, token, dict(event,project=self.b))['duplicate'])
        self.assertTrue(incoming(self.root, token, event)['duplicate'])
        with self.assertRaises(ValueError):
            incoming(self.root, token, dict(event,result='failed'))
        self.assertFalse(self.action(dict(action='deployments',project=self.b))['events'])
        self.action(dict(issue,revision=1))
        with self.assertRaises(ValueError):
            incoming(self.root,token,event)
        self.assertEqual(len(self.action(dict(action='deployments',project=self.a))['events']),1)

    def test_agile_sdk(self):
        from highhxapp.agile_sdk import Agile, report_deployment
        api = Agile(self.root)
        project = api.create_project('SDK')
        issue = api.create_issue(project,'Review',priority='high')
        doc = api.project(project)['tasks'][0]
        api.replace_issue(project,issue,doc['revision'],dict(doc,title='Reviewed'))
        with self.assertRaisesRegex(ValueError,'changed'):
            api.replace_issue(project,issue,doc['revision'],doc)
        self.assertEqual(api.project(project)['tasks'][0]['title'],'Reviewed')
        self.assertEqual(list(api.deployments(project)),[])
        with self.assertRaises(ValueError):
            report_deployment('http://localhost','',event='1',environment='test',release='1',result='started')

    def test_custom_status_roundtrip(self):
        from highhxapp.agile_sdk import Agile
        api = Agile(self.root)
        api.request('save_lane',project=self.a,name='QA',state='doing')
        with self.assertRaises(ValueError):
            api.create_issue(self.a,'Bad',status='done',lane='QA')
        api.create_issue(self.a,'Check',status='doing',lane='QA')
        with self.assertRaises(ValueError):
            api.request('remove_lane',project=self.a,name='QA',state='doing')
        api.request('save_lane',project=self.a,previous='QA',name='Review',state='doing')
        doc = api.project(self.a)
        self.assertEqual(doc['tasks'][0]['lane'],'Review')
        new = api.request('import',document=doc)['id']
        self.assertEqual(api.project(new)['tasks'][0]['lane'],'Review')
