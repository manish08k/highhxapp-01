from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from highhxapp.collaboration_store import CollaborationStore
from highhxapp.note_publications import manage, retrieve
from highhxapp.note_repository import MarkdownRepository, LocalNoteFiles


class PublicationTests(TestCase):
    def test_expiry_revocation_and_fragment(self):
        from highhxapp.storage import ROOT
        with TemporaryDirectory(dir=ROOT) as folder:
            root=Path(folder)
            doc=root/'Demo.md'
            doc.write_text('Page\n<script>alert(1)</script>\n\n<!--jot {"secret":"hidden"}-->',encoding='utf8')
            notes=MarkdownRepository(LocalNoteFiles())
            store=CollaborationStore(root)
            origin='https://notes.example.test'
            with store.db.transaction() as db:
                def act(op,**fields):
                    return manage(db,dict(op=op,path=doc.relative_to(ROOT).as_posix(),origin=origin,**fields),origin,notes)
                preview=act('preview')
                self.assertNotIn('hidden',preview['html'])
                self.assertNotIn('<script',preview['html'])
                args=dict(version=preview['version'],days=1)
                public=act('publish',private=False,**args)['url'].split('/')[-1]
                slug,key=act('publish',private=True,**args)['url'].split('/')[-1].split('#')
                self.assertEqual(retrieve(db,public),preview['html'])
                self.assertEqual(retrieve(db,slug,key),preview['html'])
                self.assertIsNone(retrieve(db,slug))
                self.assertNotIn(key,str(act('list')))
                doc.write_text('Changed')
                with self.assertRaises(ValueError):
                    act('publish',private=False,**args)
                act('remove',slug=public)
                self.assertIsNone(retrieve(db,public))
                db.execute('UPDATE note_publications SET expires=0')
                self.assertIsNone(retrieve(db,slug,key))
