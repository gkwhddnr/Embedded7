# Pi 1 PCF8591 I2C 조도센서 → USB 램프

사진의 보드 형태와 주소 0x48에 근거한 **PCF8591용 코드**입니다. 칩 각인이 다르면 사용 전 확인하세요.
기존 DO/P27 버전을 대체합니다. Pi 2와 가스 감지 파일은 변경하지 않았습니다.

## 배선

전원 분리 후 모듈 VCC → 3V3, GND → GND, SDA → P2(물리3), SCL → P3(물리5).
P27은 사용하지 않습니다. 보드 내장 조도센서를 사용합니다. 모듈의 센서 연결 점퍼는 유지하세요.
램프 빛이 센서에 직접 닿으면 꺼짐/켜짐이 반복될 수 있으므로 배치를 조절하세요.

## 설치 및 센서 확인

기존 서버를 Ctrl+C로 종료하고 pi1_gas 폴더에서:

```sh
sudo raspi-config
# Interface Options → I2C → Yes (이미 0x48이 보이면 활성화된 상태)
sudo apt install -y i2c-tools uhubctl
gcc -Wall -Wextra light_sensor.c -o light_sensor
gcc -Wall -Wextra gas_buzzer.c -o gas_buzzer -lwiringPi
sudo i2cdetect -y 1
sudo ./light_sensor --scan
```

PCF8591의 AIN0..3 원시값(0..255)을 표시합니다. 손으로 조도센서만 가렸다가 떼서 크게 변하는 채널을 확인하세요.
기본 AIN0은 가정이며 실제 점퍼/보드 배선에 따라 다릅니다. 주소가 0x48이라고 칩/채널까지 확정되는 것은 아닙니다.
변하는 채널이 없으면 칩 종류, 점퍼, 센서 연결을 확인하세요. Ctrl+C로 종료하세요.

## USB 확인

Pi 1은 SD카드 부팅, USB에는 램프만 사용합니다. USB 저장장치/네트워크 어댑터는 사용하지 마세요.
uhubctl 2.6.0 이상 사용. `sudo uhubctl`에서 온보드 USB3 루트 허브 번호 두 개를 확인하세요.
공식 예시는 2,4이나 OS에 따라 달라집니다. 아래 명령은 번호를 확인한 경우에만 사용하세요.

```sh
sudo uhubctl -l 2 -a 0
sudo uhubctl -l 4 -a 0
# 램프 OFF 확인
sudo uhubctl -l 2 -a 1
sudo uhubctl -l 4 -a 1
```

https://github.com/mvp/uhubctl#raspberry-pi-5

## 실행 및 문턱값

가렸을 때 AIN0이 220, 밝을 때 80이었다면 예시:

```sh
sudo python3 gas_status_server.py --light-channel 0 --dark-direction high --lamp-on 180 --lamp-off 140 --usb-hubs 2,4
```

가렸을 때 AIN0이 30, 밝을 때 200이었다면 예시:

```sh
sudo python3 gas_status_server.py --light-channel 0 --dark-direction low --lamp-on 80 --lamp-off 120 --usb-hubs 2,4
```

측정된 밝음/어두움 값 사이에서 두 문턱값을 정하세요. 이 수치는 lux가 아닌 ADC 원시값입니다.
high는 ON > OFF, low는 ON < OFF여야 합니다. 다른 채널이면 --light-channel을 1,2,3 중 실제 값으로 바꾸세요.
문턱값 사이에서는 이전 상태를 유지하며, 변경 조건이 1초 유지될 때 전원을 바꿉니다.
시작 시 값이 두 문턱값 사이면 처음 조건을 만족할 때까지 USB 전원을 그대로 둡니다.
기본 실행값은 channel0, high, ON180/OFF140, hubs2,4입니다. 테스트로 확인 후 실행하세요.

가스만 실행: `sudo python3 gas_status_server.py --no-lamp`
가스 HTTP 주소/포트와 Pi 2 실행 방법은 기존 START.md 그대로입니다.
USB 명령 실패는 로그를 남기고 5초 후 재시도하며 가스 감지는 계속됩니다.
Ctrl+C/센서 읽기 오류 시 USB ON 복구를 시도합니다. 강제 종료/전원 차단 시 복구는 보장되지 않습니다.
실물 하드웨어 시험은 수행하지 못했습니다.


## GPIO 종료 버튼 (추가)

순간 누름 버튼을 **P22(GPIO22, 물리15번) ↔ GND** 사이에 연결합니다.
전원을 분리한 상태에서 배선하고 P22를 다른 장치가 사용하지 않는지 확인하세요.
4핀 택트 스위치는 같은 쪽의 이미 연결된 두 핀이 아니라, 누를 때만 연결되는 두 접점을 사용하세요.
외부 전압은 연결하지 않습니다. 내부 풀업을 사용합니다.

```sh
gcc -Wall -Wextra stop_button.c -o stop_button -lwiringPi
```

이후 기존 서버 실행 명령을 그대로 사용합니다. 기본 버튼은 P22입니다.
다른 GPIO면 `--stop-pin BCM번호`를 추가하세요. I2C 2/3, 가스17, 부저18은 금지합니다.
프로그램 시작 후 버튼에서 손을 뗀 다음 누르세요. 약 0.1초 디바운스를 적용합니다.
누르면 가스/조도 프로그램과 HTTP 서버가 종료되고 USB 전원 ON 복구를 시도합니다.
터미널 창과 Pi 전원은 유지됩니다. 가스 감지/부저도 종료되며 Pi 2는 가스 상태 확인 불가가 됩니다.
USB 전원 복구 명령은 환경에 따라 최대 수 초~수십 초 소요될 수 있습니다.
버튼 리더가 시작하지 못하면 USB 제어를 시작하지 않습니다. 실행 중 리더 오류도 서버 종료를 요청합니다.
키보드 복구는 올바른 허브 번호와 정상 동작하는 uhubctl을 전제로 합니다.
