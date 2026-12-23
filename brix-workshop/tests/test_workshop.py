import hashlib
import importlib.util
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"app"))
from worker import Workshop, stamp, copy_snapshot, duplicate_groups
from nas import archive_name, publish
spec=importlib.util.spec_from_file_location("st",Path(__file__).resolve().parents[1]/"setup-syncthing.py")
st=importlib.util.module_from_spec(spec)
spec.loader.exec_module(st)

class FakeSMB:
    def __init__(self, base):
        self.base=Path(base)
    def open_file(self,path,mode):
        return (self.base/path).open(mode)
    def rename(self,src,dest):
        if (self.base/dest).exists():
            raise FileExistsError(dest)
        (self.base/src).rename(self.base/dest)
    def remove(self,path):
        (self.base/path).unlink()

class Tests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        self.w=Workshop(self.root,max_size=10*1024**2,spool_limit=40*1024**2,reserve=0,stable=0)
    def tearDown(self):
        self.w.db.close()
        self.temp.cleanup()
    def scan(self):
        self.w.scan()
        self.w.scan()
    def drain(self):
        for _ in range(20):
            self.w.process_one()
    def test_sort_and_archive_pending(self):
        f=self.w.sync/"01_SORT"/"report.txt"
        f.write_bytes(b"hello")
        self.scan(); self.drain()
        items=list((self.w.sync/"05_RESULTS"/"Documents").iterdir())
        self.assertEqual(len(items),1)
        self.assertEqual(items[0].read_bytes(),b"hello")
        self.assertEqual(f.read_bytes(),b"hello")
        self.w.archive_one(interval=0)
        row=self.w.db.execute("SELECT backed,id FROM jobs WHERE rel=?",("01_SORT/report.txt",)).fetchone()
        self.assertEqual(row[0],0)
        f.unlink() # queued copy survives source deletion
        self.assertEqual((self.w.pending/(row[1]+".bin")).read_bytes(),b"hello")
        self.scan(); self.drain()
        self.assertEqual(len(list((self.w.sync/"05_RESULTS"/"Documents").iterdir())),1)
    def test_content_duplicates_across_names_and_folders(self):
        first = self.w.sync / "00_SHARED" / "original.txt"
        second = self.w.sync / "01_SORT" / "renamed.txt"
        first.write_bytes(b"same content")
        second.write_bytes(b"same content")
        self.scan(); self.drain(); self.scan(); self.drain()
        groups = duplicate_groups(self.w.db)
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["paths"], ["00_SHARED/original.txt", "01_SORT/renamed.txt"])
        reports = list((self.w.sync / "05_RESULTS" / "Duplicates").glob("*.csv"))
        self.assertEqual(len(reports), 1)
        self.assertIn("01_SORT/renamed.txt", reports[0].read_text(encoding="utf-8-sig"))
        self.assertEqual(first.read_bytes(), second.read_bytes())
        # Generated copies are excluded and a changed file leaves the active group.
        second.write_bytes(b"different")
        self.scan(); self.drain()
        self.assertEqual(duplicate_groups(self.w.db), [])
        self.assertEqual(first.read_bytes(), b"same content")

    def test_seen_schema_migration(self):
        self.w.db.close()
        db = sqlite3.connect(self.w.state / "queue.sqlite3")
        db.execute("DROP TABLE seen")
        db.execute("CREATE TABLE seen(rel TEXT PRIMARY KEY, stamp TEXT NOT NULL)")
        db.commit(); db.close()
        self.w = Workshop(self.root, max_size=10*1024**2, spool_limit=40*1024**2, reserve=0, stable=0)
        self.assertIn("sha", {r[1] for r in self.w.db.execute("PRAGMA table_info(seen)")})
        (self.w.sync / "00_SHARED" / "migration.txt").write_text("migration")
        self.scan(); self.drain()
        self.assertEqual(self.w.db.execute("SELECT count(*) FROM jobs").fetchone()[0], 1)

    def test_changed_source_new_version(self):
        f=self.w.sync/"00_SHARED"/"data.txt"
        f.write_text("one"); self.scan(); self.drain()
        f.write_text("two"); self.scan(); self.drain()
        self.assertEqual(self.w.db.execute("SELECT count(*) FROM jobs").fetchone()[0],2)
    def test_symlink_skipped(self):
        f=self.root/"unrelated.txt"; f.write_text("secret")
        (self.w.sync/"00_SHARED"/"link.txt").symlink_to(f)
        self.scan()
        self.assertEqual(self.w.db.execute("SELECT count(*) FROM jobs").fetchone()[0],0)
    def test_limit(self):
        self.w.spool_limit=2
        (self.w.sync/"00_SHARED"/"big.txt").write_bytes(b"abc")
        self.scan()
        self.assertEqual(self.w.db.execute("SELECT count(*) FROM jobs").fetchone()[0],0)
    def test_archive_verify_no_overwrite(self):
        target=self.root/"remote"; target.mkdir()
        local=self.root/"local"; local.write_bytes(b"data")
        smb=FakeSMB(target)
        sha=hashlib.sha256(b"data").hexdigest()
        publish(smb,local,"remote.txt",sha)
        publish(smb,local,"remote.txt",sha)
        self.assertEqual((target/"remote.txt").read_bytes(),b"data")
        (target/"remote.txt").write_bytes(b"other")
        with self.assertRaises(ValueError):
            publish(smb,local,"remote.txt",sha)
        self.assertEqual((target/"remote.txt").read_bytes(),b"other")
        self.assertTrue(archive_name("00_SHARED/홍길동.pdf",sha).endswith(".pdf"))
    def test_syncthing_initial_config(self):
        p=self.root/"config.xml"
        p.write_text('<configuration><folder id="default" path="old"/><device id="DEMO"/><gui><user>workshop</user><password>hash</password></gui><options><globalAnnounceEnabled>true</globalAnnounceEnabled></options></configuration>')
        st.configure(p)
        import xml.etree.ElementTree as ET
        root=ET.parse(p).getroot()
        self.assertEqual(root.find("folder").get("id"),"brix-workshop")
        self.assertEqual(root.findtext("options/globalAnnounceEnabled"),"false")
        self.assertEqual(root.find("folder/versioning").get("type"),"simple")
    @unittest.skipUnless(shutil.which("ffmpeg"),"ffmpeg not installed")
    def test_mp3(self):
        f=self.w.sync/"02_MP3"/"tone.wav"
        subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i","sine=frequency=440:duration=0.4",str(f)],check=True)
        self.scan(); self.drain()
        outputs=list((self.w.sync/"05_RESULTS"/"MP3").glob("*.mp3"))
        self.assertEqual(len(outputs),1)
        self.assertGreater(outputs[0].stat().st_size,0)
        self.assertTrue(f.exists())
    @unittest.skipUnless(shutil.which("ffmpeg"),"ffmpeg not installed")
    def test_mp4_and_jpg(self):
        f=self.w.sync/"03_MP4_720P"/"sample.mp4"
        subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i","color=c=red:s=160x120:d=0.2","-c:v","libx264","-threads","1",str(f)],check=True)
        image=self.w.sync/"04_JPG"/"sample.png"
        subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i","color=c=blue:s=160x120","-frames:v","1","-threads","1",str(image)],check=True)
        self.scan(); self.drain()
        self.assertEqual(len(list((self.w.sync/"05_RESULTS"/"MP4_720P").glob("*.mp4"))),1)
        self.assertEqual(len(list((self.w.sync/"05_RESULTS"/"JPG").glob("*.jpg"))),1)

if __name__=="__main__":
    unittest.main()
