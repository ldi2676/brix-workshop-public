import getpass
import ipaddress
import json
import os
import re
from pathlib import Path

base=Path(__file__).resolve().parent/"data"/"private"/"nas"
base.mkdir(parents=True,exist_ok=True,mode=0o700)
if (base/"nas.json").exists() and input("기존 NAS 설정을 교체합니까? [y/N] ").strip().lower()!="y":
    raise SystemExit("변경 없음")
server=input("NAS 내부 IPv4 또는 호스트명: ").strip()
if not re.fullmatch(r"[A-Za-z0-9._-]+",server):
    raise SystemExit("IPv4 또는 호스트명만 입력하세요.")
try:
    addr=ipaddress.ip_address(server)
except ValueError:
    pass
else:
    if addr.is_global or addr.is_loopback or addr.is_multicast or addr.is_unspecified:
        raise SystemExit("NAS 내부 주소만 입력하세요.")
share=input("DSM 전용 공유 폴더 이름 (예: BRIX-Archive): ").strip()
if not share or share in (".","..") or any(c in share for c in '/\\\r\n'):
    raise SystemExit("공유 폴더의 이름 하나만 입력하세요.")
username=input("DSM 전용 사용자 계정: ").strip()
password=getpass.getpass("DSM 비밀번호 (화면에 표시되지 않음): ")
if not username or not password:
    raise SystemExit("사용자와 비밀번호가 필요합니다.")
config=dict(server=server,share=share,username=username,password=password,encrypt=True)
tmp=base/"nas.json.new"
fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
with os.fdopen(fd,"w",encoding="utf-8") as f:
    json.dump(config,f,ensure_ascii=False)
os.replace(tmp,base/"nas.json")
print("저장 완료. 다음 주기부터 NAS가 켜져 있을 때 백업합니다.")
mac=input("선택 사항: NAS 유선 MAC (WOL, 생략 Enter): ").strip()
if mac:
    if not re.fullmatch(r"(?i)([0-9a-f]{2}[:-]){5}[0-9a-f]{2}",mac):
        raise SystemExit("MAC 형식 오류. NAS 백업 설정은 저장되었습니다.")
    broadcast=input("NAS LAN 브로드캐스트 (예: 192.168.0.255): ").strip()
    if not isinstance(ipaddress.ip_address(broadcast),ipaddress.IPv4Address):
        raise SystemExit("IPv4 필요")
    tmp=base/"wol.json.new"
    fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,"w") as f:
        json.dump({"mac":mac,"broadcast":broadcast},f)
    os.replace(tmp,base/"wol.json")
