"""Opt-in end-to-end test with a disposable real Syncthing peer on the BRIX Docker network."""
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SYNC = ROOT / 'data/sync'
TAG = 'BRIX-TEST-' + time.strftime('%Y%m%d-%H%M%S')
NAME = 'brix-workshop-test-peer-' + str(os.getpid())
PORT = 13087
FOLDER = 'brix-workshop'


def run(*args, **kw):
    return subprocess.run(args, check=True, text=True, **kw)


def key(path):
    return ET.parse(path).findtext('gui/apikey')


def api(port, token, path, method='GET', data=None):
    url = f'http://127.0.0.1:{port}/rest/{path}'
    req = urllib.request.Request(url, method=method, headers={'X-API-Key': token, 'Content-Type': 'application/json'},
                                 data=json.dumps(data).encode() if data is not None else None)
    with urllib.request.urlopen(req, timeout=10) as response:
        body = response.read()
        return json.loads(body) if body else None


def wait_for(description, fn, seconds=180):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            result = fn()
            if result:
                print(description, 'OK', flush=True)
                return result
        except (OSError, ValueError, ET.ParseError, sqlite3.Error):
            pass
        time.sleep(2)
    raise RuntimeError(description + ' timed out')


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def result_for(relative, checksum, directory, suffix):
    digest = hashlib.sha256((relative+'\0'+checksum).encode()).hexdigest()[:20]
    return f'05_RESULTS/{directory}/{Path(relative).stem}--{digest}{suffix}'


def fixture(base):
    for folder in ('00_SHARED','01_SORT','02_MP3','03_MP4_720P','04_JPG'):
        (base/folder).mkdir(parents=True)
    (base/'01_SORT'/f'{TAG}-report.txt').write_text('BRIX Workshop E2E test\n',encoding='utf-8')
    (base/'00_SHARED'/f'{TAG}-duplicate.txt').write_text('BRIX Workshop E2E test\n',encoding='utf-8')
    command = '''ffmpeg -v error -f lavfi -i sine=frequency=440:duration=0.5 -y /fixture/02_MP3/{tag}-tone.wav &&
ffmpeg -v error -f lavfi -i testsrc2=s=1920x1080:d=0.4 -c:v libx264 -preset ultrafast -threads 1 -y /fixture/03_MP4_720P/{tag}-video.mp4 &&
ffmpeg -v error -f lavfi -i color=c=blue:s=2400x1600 -frames:v 1 -threads 1 -y /fixture/04_JPG/{tag}-image.png'''.format(tag=TAG)
    run('docker','run','--rm','--network','none','--user',f'{os.getuid()}:{os.getgid()}',
        '-v',f'{base}:/fixture','brix-workshop-worker:latest','sh','-ec',command)
    return {p.relative_to(base).as_posix():sha(p) for p in base.glob('*/*') if p.is_file()}


def main():
    working_dir = run('docker', 'inspect', '--format',
                      '{{index .Config.Labels "com.docker.compose.project.working_dir"}}',
                      'brix-workshop-syncthing-1', capture_output=True).stdout.strip()
    if Path(working_dir).resolve() != ROOT:
        raise RuntimeError('The running Workshop belongs to a different checkout; refusing to test it')
    primary_key = key(ROOT/'data/syncthing/config/config.xml')
    primary_id = api(3087,primary_key,'system/status')['myID']
    original = api(3087,primary_key,'config/folders/'+FOLDER)
    if len(original['devices']) != 1:
        raise RuntimeError('Real devices are configured; refusing to add the test peer to a user folder')
    existing = [p for p in SYNC.rglob('*') if p.is_file() and not any(x.startswith('.') for x in p.relative_to(SYNC).parts)]
    if any('BRIX-TEST-' not in p.name and 'BRIX-Duplicates--' not in p.name for p in existing):
        raise RuntimeError('Non-test files exist; refusing to replicate them to the disposable peer')
    peer_id = None
    container_started = False
    with tempfile.TemporaryDirectory(prefix='brix-sync-test-') as temp:
        tmp = Path(temp)
        peer = tmp/'peer'; peer.mkdir()
        base = peer/'fixture'; base.mkdir()
        inputs = fixture(base)
        try:
            image = run('docker','inspect','--format','{{.Image}}','brix-workshop-syncthing-1',capture_output=True).stdout.strip()
            run('docker','run','-d','--name',NAME,'--network','brix-workshop_default','--memory','256m','--cpus','0.5',
                '-e',f'PUID={os.getuid()}','-e',f'PGID={os.getgid()}','-e','STGUIADDRESS=0.0.0.0:8384',
                '-p',f'127.0.0.1:{PORT}:8384','-v',f'{peer}:/var/syncthing',image,stdout=subprocess.DEVNULL)
            container_started = True
            peer_key = wait_for('Test peer API',lambda: key(peer/'config/config.xml') if api(PORT,key(peer/'config/config.xml'),'system/status') else None,60)
            peer_id = api(PORT,peer_key,'system/status')['myID']
            for folder in api(PORT,peer_key,'config/folders'):
                api(PORT,peer_key,'config/folders/'+folder['id'],'DELETE')
            api(PORT,peer_key,'config/options','PATCH',dict(globalAnnounceEnabled=False,localAnnounceEnabled=False,relaysEnabled=False,natEnabled=False,listenAddresses=['tcp://0.0.0.0:22000']))
            for port,token,device,name,address in [(PORT,peer_key,primary_id,'BRIX Workshop','tcp://brix-workshop-syncthing-1:22000'),(3087,primary_key,peer_id,NAME,f'tcp://{NAME}:22000')]:
                config = api(port,token,'config/defaults/device')
                config.update(deviceID=device,name=name,addresses=[address])
                api(port,token,'config/devices','POST',config)
            peer_folder = api(PORT,peer_key,'config/defaults/folder')
            peer_folder.update(id=FOLDER,label='BRIX Workshop Test',path='/var/syncthing/fixture',type='sendreceive',devices=[{'deviceID':primary_id},{'deviceID':peer_id}],rescanIntervalS=5,fsWatcherEnabled=True)
            api(PORT,peer_key,'config/folders','POST',peer_folder)
            api(3087,primary_key,'config/folders/'+FOLDER,'PATCH',{'devices':original['devices']+[{'deviceID':peer_id}]})
            wait_for('Peer connection',lambda: api(3087,primary_key,'system/connections')['connections'].get(peer_id,{}).get('connected'),90)
            wait_for('Test inputs synchronized',lambda: all((SYNC/p).is_file() and sha(SYNC/p)==h for p,h in inputs.items()),120)
            source_names = {'01_SORT':'Documents','02_MP3':'MP3','03_MP4_720P':'MP4_720P','04_JPG':'JPG'}
            extension = {'01_SORT':'.txt','02_MP3':'.mp3','03_MP4_720P':'.mp4','04_JPG':'.jpg'}
            outputs = [result_for(p,h,source_names[p.split('/')[0]],extension[p.split('/')[0]]) for p,h in inputs.items() if p.split('/')[0] in source_names]
            wait_for('All automatic result files',lambda: all((SYNC/p).is_file() and (SYNC/p).stat().st_size for p in outputs),300)
            wait_for('All result files synchronized back to peer',lambda: all((base/p).is_file() and sha(base/p)==sha(SYNC/p) for p in outputs),120)
            duplicate_report = wait_for('Cross-name SHA-256 duplicate CSV',lambda: next((p for p in (SYNC/'05_RESULTS/Duplicates').glob('*.csv') if TAG in p.read_text(encoding='utf-8-sig')),None),90)
            assert all(sha(SYNC/p)==h for p,h in inputs.items()), 'Original content changed'
            sorted_path = next(p for p in outputs if p.startswith('05_RESULTS/Documents/'))
            assert sha(SYNC/sorted_path)==inputs[f'01_SORT/{TAG}-report.txt']
            for path in outputs:
                if path==sorted_path: continue
                info=json.loads(run('docker','exec','brix-workshop-worker-1','ffprobe','-v','error','-show_streams','-of','json','/data/sync/'+path,capture_output=True).stdout)
                stream=info['streams'][0]
                if path.endswith('.mp3'): assert stream['codec_name']=='mp3'
                if path.endswith('.mp4'): assert stream['codec_name']=='h264' and stream['width']<=1280 and stream['height']<=720
                if path.endswith('.jpg'): assert stream['codec_name']=='mjpeg' and max(stream['width'],stream['height'])<=1920
                print('Verified media:',Path(path).name,stream['codec_name'],stream.get('width',''),stream.get('height',''),flush=True)
            print('Test ID:',TAG,'originals preserved:',len(inputs),'outputs verified:',len(outputs),'report:',duplicate_report.name,flush=True)
        finally:
            if peer_id:
                try:
                    folder=api(3087,primary_key,'config/folders/'+FOLDER)
                    api(3087,primary_key,'config/folders/'+FOLDER,'PATCH',{'devices':[d for d in folder['devices'] if d['deviceID']!=peer_id]})
                    api(3087,primary_key,'config/devices/'+peer_id,'DELETE')
                    print('Temporary pairing removed',flush=True)
                except Exception as exc:
                    print('Temporary pairing cleanup:',type(exc).__name__,file=sys.stderr)
            if container_started:
                subprocess.run(['docker','rm','-f',NAME],stdout=subprocess.DEVNULL,check=False)

if __name__=='__main__':
    main()
