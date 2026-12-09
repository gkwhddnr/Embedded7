#define _DEFAULT_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <signal.h>
#include <unistd.h>
#include <fcntl.h>
#include <sys/ioctl.h>
#include <linux/i2c-dev.h>
static volatile sig_atomic_t running = 1;
static void stop(int sig) { (void)sig; running = 0; }
/* Single-ended input, DAC disabled. Discard the previous conversion. */
static int sample(int fd, int channel) {
    uint8_t control = (uint8_t)channel, data[2];
    if (write(fd, &control, 1) != 1) return -1;
    if (read(fd, data, 2) != 2) return -1;
    return data[1];
}
int main(int argc, char **argv) {
    int scan = argc == 2 && strcmp(argv[1], "--scan") == 0;
    int channel = 0;
    if (!scan) {
        if (argc != 2) { fprintf(stderr,"Usage: %s CHANNEL(0..3) | --scan\n",argv[0]); return 2; }
        char *end;
        long n = strtol(argv[1], &end, 10);
        if (!*argv[1] || *end || n < 0 || n > 3) return 2;
        channel = (int)n;
    }
    int fd = open("/dev/i2c-1", O_RDWR);
    if (fd < 0) { perror("I2C open"); return 1; }
    if (ioctl(fd, I2C_SLAVE, 0x48) < 0) { perror("I2C address"); close(fd); return 1; }
    signal(SIGINT,stop); signal(SIGTERM,stop);
    while (running) {
        if (scan) {
            int values[4];
            for (int i=0; i<4; i++) {
                values[i]=sample(fd,i);
                if (values[i]<0) { perror("PCF8591 read"); close(fd); return 1; }
            }
            printf("AIN0=%d AIN1=%d AIN2=%d AIN3=%d\n",values[0],values[1],values[2],values[3]);
        } else {
            int value=sample(fd,channel);
            if (value<0) { perror("PCF8591 read"); close(fd); return 1; }
            printf("%d\n",value);
        }
        fflush(stdout);
        usleep(100000);
    }
    close(fd); return 0;
}
