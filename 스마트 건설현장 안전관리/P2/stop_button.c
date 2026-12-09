#define _DEFAULT_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <signal.h>
#include <wiringPi.h>
static volatile sig_atomic_t running=1;
static void stop(int sig) { (void)sig; running=0; }
int main(int argc,char **argv) {
    if(argc!=2) return 2;
    char *end; long pin=strtol(argv[1],&end,10);
    if(!*argv[1] || *end || pin<0 || pin>27 || pin==2 || pin==3 || pin==17 || pin==18) return 2;
    if(wiringPiSetupGpio()<0) return 1;
    signal(SIGINT,stop); signal(SIGTERM,stop);
    pinMode((int)pin,INPUT); pullUpDnControl((int)pin,PUD_UP);
    puts("READY"); fflush(stdout);
    int armed=0, released=0, pressed=0;
    while(running) {
        if(digitalRead((int)pin)==HIGH) {
            pressed=0;
            if(++released>=5) armed=1;
        } else {
            released=0;
            if(armed && ++pressed>=5) {
                puts("PRESSED"); fflush(stdout); break;
            }
        }
        delay(20);
    }
    return 0;
}
