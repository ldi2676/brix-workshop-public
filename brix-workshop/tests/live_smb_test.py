"""Exercise the actual worker and encrypted SMB3 with a disposable Samba share."""
import hashlib
import json
import os
import secrets
import sqlite3
import subprocess
import tempfile
import time
from pathlib import Path


NAME = 'brix-smb-e2e-' + str(os.getpid())
NETWORK = NAME + '-net'
WORKER = NAME + '-worker'
SERVER = NAME + '-server'
WORKER_IMAGE = os.environ.get('BRIX_TEST_WORKER_IMAGE', 'brix-workshop-worker:latest')


def run(*args, **kwargs):
    return subprocess.run(args, check=True, text=True, **kwargs)


def wait_for(label, fn, seconds=100):
    deadline = time.monotonic()+seconds
    while time.monotonic()<deadline:
        try:
            result=fn()
            if result:
                print(label,'OK',flush=True)
                return result
        except (OSError, sqlite3.Error):
            pass
        time.sleep(2)
    raise RuntimeError(label+' timed out')


def rows(db):
    with sqlite3.connect(db.as_uri()+'?mode=ro',uri=True) as conn:
        return conn.execute("SELECT rel,sha,backed,archive_error FROM jobs ORDER BY created").fetchall()


def main():
    with tempfile.TemporaryDirectory(prefix='brix-smb-e2e-') as tmp:
        root=Path(tmp)
        data=root/'data'; private=data/'private'; private.mkdir(parents=True)
        share=root/'share'; share.mkdir(mode=0o700)
        secret=secrets.token_urlsafe(24)
        config=private/'nas.json'
        config.write_text(json.dumps(dict(server=SERVER,share='WorkshopArchive',username='workshop-test',password=secret,encrypt=True)))
        config.chmod(0o600)
        env=root/'smb.env'; env.write_text('SMB_TEST_PASSWORD='+secret+'\n'); env.chmod(0o600)
        source=data/'sync/00_SHARED/SMB-E2E-test.txt'; source.parent.mkdir(parents=True)
        first=b'BRIX encrypted SMB retry test version one\n'; second=b'BRIX encrypted SMB retry test version two\n'
        source.write_bytes(first)
        db=data/'state/queue.sqlite3'
        run('docker','network','create','--internal',NETWORK,stdout=subprocess.DEVNULL)
        try:
            run('docker','run','-d','--name',WORKER,'--network',NETWORK,'--user',f'{os.getuid()}:{os.getgid()}',
                '-e','DATA_ROOT=/data','-e','POLL_SECONDS=1','-e','STABLE_SECONDS=1','-e','RESERVE_GIB=0','-e','MAX_FILE_GIB=1',
                '-v',f'{data}:/data',WORKER_IMAGE,stdout=subprocess.DEVNULL)
            wait_for('Offline NAS leaves snapshot queued',lambda: next((r for r in rows(db) if r[2]==0),None),60)
            wait_for('Offline SMB connection error is retained',lambda: next((r for r in rows(db) if r[3]),None),65)
            pending=list((data/'state/pending').glob('*.bin'))
            assert len(pending)==1 and pending[0].read_bytes()==first
            run('docker','run','-d','--name',SERVER,'--network',NETWORK,'--env-file',str(env),'-v',f'{share}:/archive','brix-workshop-smb-test:local',stdout=subprocess.DEVNULL)
            wait_for('SMB3 remote backup verified after server recovery',lambda: next((r for r in rows(db) if r[2]==1),None),100)
            files=list((share/'BRIX-Archive/00_SHARED').glob('*.txt'))
            assert len(files)==1 and files[0].read_bytes()==first
            metadata=json.loads(Path(str(files[0])+'.json').read_text())
            assert metadata['sha256']==hashlib.sha256(first).hexdigest() and metadata['relative_path']=='00_SHARED/SMB-E2E-test.txt'
            assert not list((data/'state/pending').glob('*.bin'))
            assert source.read_bytes()==first
            source.write_bytes(second)
            wait_for('Second version stored without overwriting first',lambda: len([r for r in rows(db) if r[2]==1])==2,100)
            files=list((share/'BRIX-Archive/00_SHARED').glob('*.txt'))
            assert {p.read_bytes() for p in files}=={first,second}
            for p in files:
                metadata=json.loads(Path(str(p)+'.json').read_text())
                assert hashlib.sha256(p.read_bytes()).hexdigest()==metadata['sha256']
            restored='/data/sync/05_RESULTS/Restored/SMB-E2E-test.txt'
            run('docker','exec',WORKER,'python','-c',
                'import json,sys; from nas import restore; restore(json.load(open("/data/private/nas.json")), sys.argv[1], sys.argv[2], sys.argv[3])',
                '00_SHARED/SMB-E2E-test.txt',hashlib.sha256(first).hexdigest(),restored)
            assert (data/'sync/05_RESULTS/Restored/SMB-E2E-test.txt').read_bytes()==first
            assert source.read_bytes()==second
            print('Encrypted SMB backup: two verified versions; restore verified; original preserved; offline queue drained.',flush=True)
        finally:
            for container in (WORKER,SERVER):
                r=subprocess.run(['docker','logs','--tail','15',container],text=True,capture_output=True)
                if r.returncode==0: print(container+':\n'+r.stdout+r.stderr,flush=True)
                subprocess.run(['docker','rm','-f',container],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            subprocess.run(['docker','network','rm',NETWORK],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)

if __name__=='__main__':
    main()
