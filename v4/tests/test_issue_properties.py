from highhxapp.project_store import ProjectStore
from tempfile import TemporaryDirectory
from pathlib import Path
import unittest


class IssueTests(unittest.TestCase):
    def test_project_round_trip(self):
        with TemporaryDirectory() as directory:
            store=ProjectStore(Path(directory))
            project=store.action(dict(action='create',name='T'))['id']
            def act(action,**kw):
                return store.action(dict(action=action,project=project,**kw))
            task=act('save_task',task=dict(title='Test',issue_type='Bug',estimate_minutes=42,
                                          collaborators=['Kai'],custom_fields={'environment':'Mac'}))
            act('log_time',**task,minutes=45)
            with self.assertRaises(ValueError):
                act('bulk_update',selected=[dict(**task,revision=1),dict(id=1000,revision=1)],
                    changes={'priority':'high'})
            export=act('export')['project']
            copy=act('import',document=export)
            row=store.action(dict(action='load',project=copy['id']))['tasks'][0]
            self.assertEqual(row['priority'],'normal')
            self.assertEqual(row['issue_type'],'Bug')
            self.assertEqual(row['worklogs'][0]['minutes'],45)
            self.assertEqual(row['custom_fields'],{'environment':'Mac'})

    def test_workflow_transition_and_capacity(self):
        with TemporaryDirectory() as directory:
            store=ProjectStore(Path(directory))
            project=store.action(dict(action="create",name="Workflow"))["id"]
            def act(action,**kw):
                return store.action(dict(action=action,project=project,**kw))
            rules={"doing":{"sources":["todo"],"limit":1,"assign":"Alex","label":"Started"},
                   "done":{"sources":["doing"],"due":True,"dependencies":True}}
            act("save_workflow",revision=0,rules=rules)
            with self.assertRaises(ValueError):
                act("save_workflow",revision=0,rules={})
            first=act("save_task",task={"title":"First"})["id"]
            second=act("save_task",task={"title":"Second"})["id"]
            def move(key,status,**fields):
                task=next(t for t in act("load")["tasks"] if t["id"]==key)
                act("save_task",id=key,task={**task,"status":status,**fields})
            with self.assertRaises(ValueError):
                move(first,"done",due="2027-03-01")
            move(first,"doing")
            with self.assertRaises(ValueError):
                move(second,"doing")
            with self.assertRaises(ValueError):
                move(first,"done",due="2027-03-01",dependencies=[second])
            with self.assertRaises(ValueError):
                move(first,"done")
            move(first,"done",due="2027-03-01")
            move(second,"doing")
            self.assertEqual(act("load")["tasks"][0]["assignee"],"Alex")
            self.assertIn("Started",act("load")["tasks"][0]["labels"])

    def test_sprint_capacity_roundtrip(self):
        with TemporaryDirectory() as directory:
            store=ProjectStore(Path(directory))
            project=store.action(dict(action="create",name="Capacity"))["id"]
            store.action(dict(action="sprint",project=project,name="Launch",start="2027-01-01",
                              end="2027-01-14",capacity=28,retro="Pair on reviews"))
            exported=store.action(dict(action="export",project=project))["project"]
            copy=store.action(dict(action="import",document=exported))
            result=store.action(dict(action="load",project=copy["id"]))["sprints"][0]
            self.assertEqual(result["capacity"],28)
            self.assertEqual(result["retro"],"Pair on reviews")
