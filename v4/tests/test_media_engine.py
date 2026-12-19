import importlib.util
from pathlib import Path
import tempfile
import unittest

from highhxapp.media import encode
from highhxapp.project_store import ProjectStore


@unittest.skipUnless(importlib.util.find_spec("PIL"), "requires Pillow")
class MediaTests(unittest.TestCase):
    def test_decode_limit(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as root:
            image=Path(root)/"photo.png"
            Image.new("RGB",(1100,1000),"blue").save(image)
            for limit in (True,0,1,17):
                with self.assertRaises(ValueError):
                    encode(image,max_mp=limit)
            self.assertEqual(encode(image,max_mp=2)[1]["width"],1100)

    def test_copy(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as root:
            store = ProjectStore(Path(root))
            store.assets.mkdir()
            image = store.assets / "example.bmp"
            Image.new("RGB",(320,200),"blue").save(image)
            original = image.read_bytes()
            project = store.action(dict(action="create",name="Team"))["id"]
            task = store.action(dict(action="save_task",project=project,task={"title":"Logo"}))["id"]
            fields = dict(project=project,id=task,name=image.name)
            with self.assertRaises(ValueError):
                store.action(dict(action="compress_attachment",**fields))
            store.action(dict(action="attach",**fields))
            stats = store.action(dict(action="compress_attachment",**fields))
            self.assertLess(stats["output"],stats["input"])
            with Image.open(store.assets/stats["name"]) as output:
                self.assertEqual(output.size,(320,200))
            self.assertEqual(original,image.read_bytes())
            self.assertEqual(encode(image,size=80,target=500)[1]["height"],50)
            with self.assertRaises(ValueError):
                encode(image,target=1)

    def test_auto_quality_and_pack(self):
        from highhxapp.image_queue import image_batch,preview
        from unittest.mock import Mock
        from PIL import Image
        import zipfile
        import json
        with tempfile.TemporaryDirectory() as directory:
            assets=Path(directory)
            im=Image.linear_gradient("L").convert("RGB")
            im.save(assets/"gradient.png")
            options=dict(min_psnr=34,quality=95,fmt="JPEG")
            info=preview(assets,dict(name="gradient.png",size=200,options=options))
            stats=info["stats"]
            self.assertTrue(stats["identical_pixels"] or stats["rgba_psnr_db"]>=34)
            self.assertLess(stats["quality"],95)
            result=image_batch(Mock(key="auto"),assets,dict(names=["gradient.png"],sizes=[200,100],
                               options=options,workers=2))
            with zipfile.ZipFile(assets/result["name"]) as archive:
                entries=json.loads(archive.read("manifest.json"))
                self.assertEqual([item["width"] for item in entries],[200,100])
            with self.assertRaises(ValueError):
                preview(assets,dict(name="../gradient.png",size=200,options=options))
