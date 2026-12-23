# BRIX Workshop

[English](README.md)

BRIX Workshop은 Linux 개인 서버에서 파일 작업을 자동화하는 도구입니다. 브라우저에서 파일을 제출하거나 PC의 Syncthing 폴더에 복사하면 서버가 분류, 변환, 중복 검사를 처리하고 결과물을 돌려줍니다. 전용 NAS 공유 폴더에는 원본의 버전별 백업을 보관할 수 있습니다.

## 할 수 있는 작업

| 작업 | 기능 | 결과 위치 |
| --- | --- | --- |
| 공유 및 백업 | PC 간 파일 동기화 및 NAS 백업 | `00_SHARED` |
| 자동 분류 | 확장자별 문서, 이미지, 영상, 음악, 압축 자료 분류 | `05_RESULTS/Documents` 등 |
| 중복 검출 | SHA-256으로 내용이 같은 파일을 찾아 CSV 보고서 생성 | `05_RESULTS/Duplicates` |
| 음원 추출 | FFmpeg로 음원을 MP3로 변환 | `05_RESULTS/MP3` |
| 영상 변환 | 화면 비율을 유지하며 최대 1280×720 H.264 MP4 생성 | `05_RESULTS/MP4_720P` |
| 이미지 변환 | 긴 변 기준 최대 1920px JPG 생성 | `05_RESULTS/JPG` |
| NAS 복원 | 보관한 파일 버전의 SHA-256 검증 후 복사 | `05_RESULTS/Restored` |

입력 원본은 작업 과정에서 그대로 유지됩니다. NAS가 꺼져 있으면 백업 대기열에 스냅샷을 보관하고 다시 연결될 때 전송합니다.

## 준비 사항

- Linux x86-64 서버, Docker Engine 및 Compose, Python 3
- 서버 디스크 여유 공간 25 GiB 이상
- 서버와 접속 기기에 설치된 Tailscale. 서버에서 일반 사용자 계정으로 로그인하고 접속 기기에서도 같은 사용자로 로그인합니다.
- 로컬 TCP 포트 8080, 3087, 3089 및 Tailscale TCP 포트 3088
- 선택 사항으로 SMB3 암호화가 가능한 NAS와 전용 공유 폴더

기존 BRIX Workshop이 실행 중인 서버에서는 기존 설치 경로를 사용하세요. 처음 설치할 때는 새 테스트 서버 또는 전용 서버에서 진행합니다.

## 설치

Docker 실행 권한이 있는 일반 사용자로 다음 명령을 실행합니다.

```bash
git clone https://github.com/ldi2676/brix-workshop-public.git
cd brix-workshop-public
tailscale status

cd brix-workshop
bash install.sh

cd ../brix-hub-dashboard
docker compose up -d --build
```

새로운 전용 서버에서는 다음 명령으로 개인 HTTPS 주소를 활성화합니다.

```bash
sudo tailscale serve --bg http://127.0.0.1:8080
tailscale serve status
```

이미 Tailscale Serve를 사용하는 서버에서는 현재 구성을 먼저 확인하고 비어 있는 HTTPS 포트나 경로를 사용합니다. 공개 인터넷으로 연결되는 Tailscale Funnel은 비활성화한 상태로 사용합니다.

`tailscale serve status`에 표시된 HTTPS 주소 뒤에 `/workshop/`을 붙여 브라우저에서 접속하면 됩니다. 접속 기기는 서버와 같은 Tailnet 및 사용자 계정을 사용해야 합니다.

## 첫 작업 확인하기

1. Workshop 화면에서 **자동 분류**를 선택합니다.
2. 작은 TXT 파일을 선택하거나 끌어 놓고 **작업 시작**을 누릅니다.
3. 1~2분 후 작업 내역에서 성공 여부를 확인합니다.
4. **파일 및 결과물**에서 `05_RESULTS/Documents`에 생성된 파일을 다운로드합니다.

서버에서 예제 파일을 만들어 확인할 수도 있습니다.

```bash
cd brix-workshop-public/brix-workshop
bash workshop.sh demo
bash workshop.sh status
```

동일한 내용의 파일을 다른 이름으로 두 개 올리면 **중복 파일**에서 그룹을 확인할 수 있습니다. 짧은 WAV, MP4, PNG 파일을 각각 변환 메뉴에 넣어 미디어 결과물도 확인할 수 있습니다.

## PC 폴더와 자동 동기화

1. PC에 [Syncthing](https://syncthing.net/)을 설치합니다.
2. Workshop의 **PC 동기화** 메뉴에서 서버 기기 ID와 직접 연결 주소를 복사합니다.
3. PC의 Syncthing에서 서버 기기를 추가하고 복사한 직접 연결 주소를 입력합니다.
4. PC의 기기 ID를 Workshop에 등록합니다.
5. PC에서 `BRIX Workshop` 폴더 공유 요청을 수락하고 새로운 전용 로컬 폴더를 지정합니다.

이제 PC에 있는 작업별 폴더에 파일을 넣으면 서버가 처리하고, 결과는 같은 `05_RESULTS` 폴더로 동기화됩니다. Syncthing은 양방향 동기화이므로 PC에서 지운 파일도 서버에 반영됩니다. NAS에 이미 보관된 버전은 별도로 유지됩니다.

## NAS 백업 및 복원

NAS에서 SMB3를 활성화하고 예를 들어 `BRIX-Archive`라는 전용 공유 폴더를 만듭니다. 이 폴더에 읽기/쓰기 권한만 가진 전용 사용자 계정을 생성합니다.

Workshop의 **NAS 백업** 메뉴에 NAS의 내부 IPv4, 공유 폴더 이름 및 전용 계정을 입력합니다. 서버에서 `bash workshop.sh nas`로 같은 설정을 할 수도 있습니다. 백업이 완료되면 작업 내역과 NAS에 생성된 `BRIX-Archive/<입력 폴더>/` 파일을 확인합니다. 각 버전에는 원본 경로와 SHA-256을 담은 JSON이 함께 보관됩니다.

복원할 버전의 JSON에서 `relative_path`와 `sha256`을 확인하고 서버에서 다음을 실행합니다.

```bash
cd brix-workshop-public/brix-workshop
bash workshop.sh restore '00_SHARED/example.txt' '<JSON의 sha256 값>'
```

실제 JSON에 기록된 경로와 64자리 해시를 사용하세요. 복원된 파일은 `05_RESULTS/Restored`에서 확인할 수 있으며 이미 존재하는 파일은 덮어쓰지 않습니다.

NAS 전원 켜기 기능은 NAS에서 Wake-on-LAN을 지원하고 설정한 경우 이용할 수 있습니다. Dashboard의 NAS 설정에 해당 NAS 유선 네트워크의 MAC 주소와 브로드캐스트 주소를 입력합니다.

## 운영 및 문제 해결

| 상황 | 확인 방법 |
| --- | --- |
| 작업 및 백업 상태 | `bash workshop.sh status` |
| 처리 오류 | `bash workshop.sh logs` |
| 서비스 시작 및 중지 | `bash workshop.sh start` / `bash workshop.sh stop` |
| HTTPS 접속 오류 | `tailscale status`, `tailscale serve status`, 서버와 연결된 클라이언트 확인 |
| NAS 대기 상태 | NAS 전원, SMB3 암호화, 공유 폴더와 계정 권한 확인 |
| 새 파일 처리 지연 | 파일 변경이 멈춘 뒤 약 40초 대기, 디스크 잔여 공간과 백업 대기열 확인 |

재부팅 시 컨테이너는 Docker의 `unless-stopped` 재시작 정책을 따릅니다. Syncthing이 Tailscale IP 할당 전에 시작해 포트 바인딩에 실패하면 `recover-syncthing-on-boot.sh` 복구 도구를 사용할 수 있습니다.

## 테스트 및 개인정보

단위 테스트와 실제 Syncthing/SMB 테스트의 실행 방법은 [English README](README.md#tests)에 있습니다. 실제 파일 동기화 테스트는 등록된 실제 기기나 개인 파일이 없는 별도 설치에서 실행합니다.

`.env`, `data/`, Syncthing 기기 키, 접근 토큰, NAS 비밀번호 및 실제 파일은 각 서버에만 보관합니다. 공개 저장소에는 소스 코드와 예제 설정만 포함됩니다.
