import importlib.util
import tempfile
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1] / "tools"
spec = importlib.util.spec_from_file_location("queue_server", TOOLS/"video-queue-server.py")
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)

class QueueTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.catalog = {"YOUTUBE_CHANNELS": [], "VIDEO_SERIES": []}
        self.q = server.Queue(Path(self.temp.name)/"queue.db", {
            "get_catalog":lambda:self.catalog,
            "save_catalog":lambda value:setattr(self,"catalog",value)})
        self.data = dict(url="https://youtu.be/abcdefghijk",channel="history",
            channel_name="History",video_id="test-1",title="Test",quality=720,
            subtitles=True,languages="en")

    def tearDown(self):
        self.q.db.close()
        self.temp.cleanup()

    def test_canonical_url_and_bad_inputs(self):
        self.assertEqual(server.validate(self.data)["url"],
                         "https://www.youtube.com/watch?v=abcdefghijk")
        for changes in ({"url":"https://youtube.com.example/watch?v=abcdefghijk"},
                        {"channel":"../unsafe"}, {"quality":1080}, {"video_id":"../bad"}):
            with self.assertRaises(ValueError):
                server.validate(dict(self.data,**changes))

    def test_duplicate_and_edit(self):
        self.q.add(self.data)
        with self.assertRaises(ValueError):
            self.q.add(dict(self.data,video_id="test-2"))
        self.q.add(dict(self.data,title="New title"),exclude=1)
        self.assertEqual(self.q.get(1)["title"],"New title")

    def test_resume_and_publish(self):
        self.q.add(self.data)
        self.q.add(dict(self.data,url="https://youtu.be/abcdefghij2",video_id="test-2"))
        job=self.q.claim()
        self.assertEqual(job["id"],1)
        self.assertEqual(self.q.claim()["id"],1)
        self.q.finish(job,dict(height=720,duration=83,tracks=["en"]))
        self.assertEqual(self.q.get(1)["state"],"published")
        item=self.catalog["YOUTUBE_CHANNELS"][0]["videos"][0]
        self.assertEqual(item["videoPath"],"/youtube/history/test-1/video.mp4")
        self.assertEqual(item["subtitles"][0]["path"],"/youtube/history/test-1/en.vtt")
        self.assertEqual(item["duration"],"1:23")
        self.assertEqual(self.q.claim()["id"],2)
        with self.assertRaises(ValueError):
            self.q.add(self.data)

    def test_auto_metadata(self):
        data = dict(self.data, channel="", channel_name="The Tank Museum", video_id="", title="", auto_title=True)
        self.q.add(data)
        job = self.q.claim()
        self.assertEqual(job["channel"], "the-tank-museum")
        self.assertEqual(job["video_id"], "yt-" + b"abcdefghijk".hex())
        self.assertTrue(job["auto_title"])
        with self.assertRaises(ValueError):
            self.q.finish(job,dict(height=720,duration=10,tracks=[]))
        self.q.finish(job,dict(height=720,duration=10,tracks=[],source_title="Original title"))
        self.assertEqual(self.q.get(1)["title"],"Original title")
        self.assertEqual(self.catalog["YOUTUBE_CHANNELS"][0]["videos"][0]["title"],"Original title")

    def test_reject_bad_finish(self):
        self.q.add(self.data)
        job=self.q.claim()
        for media in (dict(height=1080,duration=10),dict(height=720,duration=0),
                      dict(height=720,duration=10,tracks=["../evil"])):
            with self.assertRaises(ValueError):
                self.q.finish(job,media)
        self.assertFalse(self.catalog["YOUTUBE_CHANNELS"])

if __name__=="__main__":
    unittest.main()
