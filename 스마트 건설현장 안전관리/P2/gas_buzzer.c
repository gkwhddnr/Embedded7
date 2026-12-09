#include <signal.h>
#include <stdio.h>
#include <string.h>
#include <wiringPi.h>

#define GAS_PIN 17
#define BUZZER 18

static volatile sig_atomic_t running = 1;

static void stopBuzzer(int sig)
{
    (void)sig;
    running = 0;
}

int main(int argc, char **argv)
{
    int monitor = argc == 2 && strcmp(argv[1], "--monitor") == 0;
    if (wiringPiSetupGpio() < 0) {
        fprintf(stderr, "GPIO 초기화 실패\n");
        return 1;
    }

    signal(SIGINT, stopBuzzer);
    signal(SIGTERM, stopBuzzer);
    if (monitor)
        signal(SIGPIPE, SIG_IGN);

    pinMode(GAS_PIN, INPUT);
    pullUpDnControl(GAS_PIN, PUD_OFF);

    pinMode(BUZZER, PWM_OUTPUT);
    pwmSetMode(PWM_MODE_MS);
    pwmSetClock(19);
    pwmSetRange(1000);
    pwmWrite(BUZZER, 0);

    if (!monitor)
        puts("가스 감지 시스템 시작!");

    while (running) {
        int gas = digitalRead(GAS_PIN) == HIGH;
        pwmWrite(BUZZER, gas ? 500 : 0);

        if (monitor) {
            /* Send a sample even when the state has not changed. */
            if (puts(gas ? "ALARM" : "NORMAL") == EOF || fflush(stdout) == EOF)
                break;
        } else {
            puts(gas ? "가스 감지! 부저 ON" : "D0: 정상 / 부저 OFF");
        }
        delay(500);
    }

    pwmWrite(BUZZER, 0);
    if (!monitor)
        puts("시스템 종료");
    return 0;
}
