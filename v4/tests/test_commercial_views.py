import os
import unittest

from test_workspace import runtime


class CommercialBrowser(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("HIGHHX_BROWSER_TESTS"), "opt-in Chromium")
    def test_commercial_views(self):
        from http.server import ThreadingHTTPServer
        from threading import Thread
        from playwright.sync_api import sync_playwright

        server=ThreadingHTTPServer(("127.0.0.1",0),runtime.H)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        Thread(target=server.serve_forever,daemon=True).start()
        origin=f"http://127.0.0.1:{server.server_port}"

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=os.getenv("HIGHHX_BROWSER_CHANNEL"), args=["--single-process", "--in-process-gpu", "--disable-gpu"])
            page = browser.new_page()
            page.set_default_timeout(8000)
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.context.add_cookies([dict(name="jot",value=runtime.TOKEN,url=origin)])
            page.goto(origin+"/")
            page.evaluate("""async()=>{
              InputProfiles.layouts();
              Expansion.open();
              openTransfers();
              openNetworkActivity();
              await openImageStudio();
            }""")
            page.locator('#image-studio').get_by_role('button',name='Add',exact=True).click()
            page.locator('#image-studio').get_by_role('button',name='Undo',exact=True).click()
            page.get_by_text("HIGHHX Media · optimize and package images",exact=True).click()
            page.once("dialog",lambda d:d.accept("Web assets"))
            page.get_by_text("Save preset",exact=True).click()
            self.assertEqual(page.get_by_label("Image presets",exact=True).input_value(),"Web assets")
            limit=page.locator('#image-studio [name=max_mp]')
            limit.fill("4")
            page.get_by_text("Load preset",exact=True).click()
            self.assertEqual(limit.input_value(),"16")
            page.once("dialog",lambda d:d.accept())
            page.get_by_text("Delete preset",exact=True).click()
            self.assertEqual(page.get_by_label("Image presets",exact=True).input_value(),"")
            page.evaluate("async()=>{const project=await api('/api/projects',{action:'create',name:'Recording review'});await openCollaboration({id:project.id,name:'Recording review'})}")
            page.locator('#collaboration-workspace [data-minutes]').click()
            dialog=page.locator('#meeting-minutes')
            dialog.locator('textarea').fill("1\n00:00:01,020 --> 00:00:03,500\nAction: Review footage\n\n2\n00:00:04,000 --> 00:00:05,000\nDecision: Ship")
            dialog.get_by_text("Search transcript and review recording",exact=True).click()
            dialog.locator("[data-find]").fill("footage")
            self.assertEqual(dialog.locator("[data-matches] button").count(),1)
            dialog.locator("[data-matches] button").click()
            self.assertEqual(dialog.locator("textarea").evaluate("t=>t.value.slice(t.selectionStart,t.selectionEnd)"),"Action: Review footage")
            with page.expect_download() as event:
                dialog.locator("[data-vtt]").click()
            body=event.value.path().read_text()
            self.assertTrue(body.startswith("WEBVTT"))
            self.assertIn("00:00:01.020 --> 00:00:03.500",body)
            self.assertIn("Decision: Ship",body)
            with page.expect_download() as subtitles:
                dialog.locator("[data-srt]").click()
            self.assertEqual(subtitles.value.path().read_text().strip(),dialog.locator("textarea").input_value())
            dialog.locator("[data-summarize]").click()
            self.assertIn("Decision: Ship",dialog.locator("[data-summary]").inner_text())
            dialog.locator("[data-save-summary]").click()
            dialog.get_by_text("Saved Inbox/",exact=False).wait_for(timeout=5000)
            dialog.locator("[data-extract]").click()
            self.assertEqual(dialog.get_by_label("Include task").count(),2)
            dialog.locator("[data-create]").click()
            dialog.get_by_text("Created 2 tasks · 0 already linked",exact=True).wait_for()
            dialog.locator("[data-create]").click()
            dialog.get_by_text("Created 0 tasks · 2 already linked",exact=True).wait_for()
            import imageio_ffmpeg,subprocess
            speech=os.environ.get("HIGHHX_TEST_SPEECH")
            source=["-i",speech] if speech else ["-f","lavfi","-i","sine=frequency=440:duration=1"]
            clip=subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(),"-nostdin","-loglevel","error",*source,
                "-c:a","libopus","-f","webm","pipe:1"],capture_output=True,check=True).stdout
            dialog.locator("[data-media]").set_input_files({"name":"test.webm","mimeType":"audio/webm","buffer":clip})
            dialog.get_by_text("Private recording library",exact=True).click()
            page.once("dialog",lambda d:d.accept())
            dialog.get_by_text("Import selected recording",exact=True).click()
            dialog.get_by_text("Verify checksum",exact=True).click()
            dialog.get_by_text("Verified SHA-256",exact=False).wait_for()
            dialog.locator("[data-files]").get_by_text("Play",exact=True).click()
            page.wait_for_function("""()=>{const player=document.querySelector('#meeting-minutes video');
                return player.src.includes('/api/recording_file')&&player.currentTime>0;}""")
            dialog.get_by_text("Recording chapters",exact=True).click()
            dialog.get_by_label("Chapter title").fill("Introduction")
            dialog.get_by_label("Start (seconds)").fill("0")
            dialog.get_by_label("End (seconds)").fill("0.5")
            dialog.get_by_text("Add chapter",exact=True).click()
            dialog.get_by_text("00:00:00.000 · Introduction",exact=True).click()
            with page.expect_download() as chapters:
                dialog.get_by_text("Export chapters",exact=True).click()
            self.assertIn("00:00:00.500\nIntroduction",chapters.value.path().read_text())
            dialog.get_by_text("00:00:00.000 · Introduction",exact=True).click()
            page.once("dialog",lambda d:d.accept())
            dialog.get_by_text("Delete chapter",exact=True).click()
            dialog.get_by_text("Export chapters",exact=True).wait_for(state="detached")
            with page.expect_download() as saved:
                dialog.get_by_text("Download",exact=True).click()
            self.assertEqual(saved.value.path().read_bytes(),clip)
            from urllib.parse import parse_qs,urlsplit
            import hashlib,json
            url=dialog.locator("[data-files] a[download]").get_attribute("href")
            room=parse_qs(urlsplit(url).query)["room"][0]
            def owner(action,**data):
                return runtime.COLLABORATION.action(dict(room=room,action=action,peer="review",**data),True)
            owner("call_join")
            approval=owner("recording",mode="audio",speakers=True,decision="request")
            owner("recording",decision="stop",id=approval["id"])
            owner("call_leave")
            timeline=dict(version=1,consent=approval["id"],digest=hashlib.sha256(clip).hexdigest(),spans=[[0,0,900]])
            dialog.get_by_label("Speaker timeline for").set_input_files(dict(name="test.json",mimeType="application/json",
                buffer=json.dumps(timeline).encode()))
            dialog.get_by_text("Attach speaker timeline",exact=True).click()
            dialog.get_by_text("Remove speaker timeline",exact=True).wait_for()
            if speech:
                runtime.BACKGROUND.start()
                self.addCleanup(runtime.BACKGROUND.close)
                page.once("dialog",lambda d:d.accept())
                dialog.get_by_text("Transcribe locally",exact=True).click()
                page.once("dialog",lambda d:d.accept())
                dialog.get_by_text("Open captions",exact=True).click(timeout=90000)
                dialog.get_by_text("Timed captions loaded",exact=True).wait_for()
                self.assertIn("project",dialog.locator("textarea").input_value().lower())
                page.once("dialog",lambda d:d.accept())
                dialog.get_by_text("Open with speaker labels",exact=True).click()
                dialog.get_by_text("Estimated microphone labels loaded.",exact=False).wait_for()
                self.assertIn("[1 Workspace owner]",dialog.locator("textarea").input_value())
                page.once("dialog",lambda d:d.accept())
                dialog.get_by_text("Delete captions",exact=True).click()
                dialog.get_by_text("Transcribe locally",exact=True).wait_for()
            page.once("dialog",lambda d:d.accept())
            dialog.get_by_text("Remove speaker timeline",exact=True).click()
            dialog.get_by_text("Attach speaker timeline",exact=True).wait_for()
            page.once("dialog",lambda d:d.accept())
            dialog.get_by_text("Delete recording",exact=True).click()
            dialog.get_by_text("No imported recordings for this room.",exact=True).wait_for()
            dialog.locator("[data-close]").click()
            page.locator("#collaboration-workspace [data-directory]").click()
            directory=page.locator("#room-directory")
            directory.get_by_text("Save policy",exact=True).wait_for()
            page.once("dialog",lambda d:d.accept())
            with page.expect_download() as exported:
                directory.locator("[data-export-chat]").click()
            from zipfile import ZipFile
            with ZipFile(exported.value.path()) as archive:
                self.assertIn("messages.jsonl",archive.namelist())
            self.assertFalse(errors)
