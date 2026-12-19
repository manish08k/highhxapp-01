from base64 import b64encode
from collections import Counter
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from highhxapp.note_link_updates import rewrite
from highhxapp.text_documents import document


class Documents(TestCase):
    def setUp(self):
        folder=TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root=Path(folder.name)

    def test_plain(self):
        info=document(self.root,dict(op='save',name='Doc.txt',content='é\n'))
        with self.assertRaises(ValueError):
            document(self.root,dict(op='save',name='Doc.txt',content='overwrite'))
        (self.root/'Doc.txt').write_bytes(b'outside')
        with self.assertRaises(ValueError):
            document(self.root,dict(op='save',name='Doc.txt',content='overwrite',**info))
        for name in ['../bad.txt','.env.txt','no.md','a/b.txt']:
            with self.assertRaises(ValueError):
                document(self.root,dict(op='save',name=name,content=''))
        (self.root/'alias.txt').symlink_to(self.root/'Doc.txt')
        with self.assertRaises(ValueError):
            document(self.root,dict(op='read',name='alias.txt'))
        self.assertEqual(document(self.root,dict(op='list'))['files'],['Doc.txt'])

    def test_newlines(self):
        path=self.root/'Doc.txt'
        path.write_bytes(b'\xef\xbb\xbfFirst\r\n')
        doc=document(self.root,dict(op='read',name=path.name))
        document(self.root,dict(op='save',name=path.name,base=doc['base'],content='Next\n'))
        self.assertEqual(path.read_bytes(),b'\xef\xbb\xbfNext\r\n')

    def test_moves(self):
        text='[[./Other#Heading|Title]] [A](/Old/A.md#section) `[[./Other]]`'
        out=rewrite(text,'Old/A.md','New/B.md',{'Old/A.md':'New/B.md'},Counter())
        self.assertEqual(out,'[[../Old/Other#Heading|Title]] [A](/New/B.md#section) `[[./Other]]`')

    def test_text_archive(self):
        from highhxapp.portable_vault import PortableVault
        folder=self.root/'Deep'/'Nested'
        folder.mkdir(parents=True)
        (folder/'Doc.txt').write_bytes(b'plain **text**')
        archive=BytesIO()
        vault=PortableVault(self.root)
        vault.export(archive)
        out=vault.import_archive('Recovered',b64encode(archive.getvalue()).decode())
        self.assertEqual(out['texts'],1)
        self.assertEqual((self.root/'Recovered/Deep/Nested/Doc.txt').read_bytes(),b'plain **text**')

    def test_opt_in_text_sync_and_encryption(self):
        from highhxapp.local_sync import LocalSync
        from highhxapp.sync_transport import pack,unpack,encryption,generate_key
        local=self.root/'source'
        remote=self.root/'peer'
        (local/'Inbox').mkdir(parents=True)
        remote.mkdir()
        (local/'Inbox'/'text.txt').write_text('owned by the user')
        (local/'Inbox'/'markdown.md').write_text('Documentation')
        sync=LocalSync(local)
        def run(kinds):
            sync.action(dict(action='configure',folder=str(remote),kinds=kinds))
            sync.action(dict(action='run'))
        run(['notes'])
        self.assertFalse((remote/'Inbox'/'text.txt').exists())
        run(['notes','text'])
        cipher,invalid=encryption(generate_key())
        encrypted=cipher.encrypt(pack(remote))
        with self.assertRaises(invalid):
            cipher.decrypt(encrypted[:-8])
        target=self.root/'target'
        target.mkdir()
        unpack(cipher.decrypt(encrypted),target)
        self.assertEqual((target/'Inbox'/'text.txt').read_text(),'owned by the user')
