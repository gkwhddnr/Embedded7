#define _POSIX_C_SOURCE 200809L
#include <errno.h>
#include <poll.h>
#include <signal.h>
#include <spawn.h>
#include <stdio.h>
#include <string.h>
#include <sys/wait.h>
#include <unistd.h>
#include <wiringPi.h>

/* BCM numbering, active-low common-anode RGB. */
#define RED 21
#define BLUE 20
#define GREEN 19

static volatile sig_atomic_t stopping = 0;
extern char **environ;

static void on_signal(int signal_number)
{
    (void)signal_number;
    stopping = 1;
}

static void color(int red, int green, int blue)
{
    digitalWrite(RED, red ? LOW : HIGH);
    digitalWrite(GREEN, green ? LOW : HIGH);
    digitalWrite(BLUE, blue ? LOW : HIGH);
}

static pid_t play_warning(const char *device, const char *wav)
{
    char *args[] = {"aplay", "-q", "-D", (char *)device, "--", (char *)wav, NULL};
    posix_spawn_file_actions_t actions;
    int error = posix_spawn_file_actions_init(&actions);
    if (error == 0) {
        error = posix_spawn_file_actions_addclose(&actions, STDIN_FILENO);
        pid_t playback = 0;
        if (error == 0)
            error = posix_spawnp(&playback, args[0], &actions, NULL, args, environ);
        posix_spawn_file_actions_destroy(&actions);
        if (error == 0)
            return playback;
    }
    fprintf(stderr, "Speaker playback could not start: %s\n", strerror(error));
    return 0;
}

int main(int argc, char **argv)
{
    if (argc != 1 && argc != 3) {
        fprintf(stderr, "Usage: %s [ALSA_DEVICE WARNING_WAV]\n", argv[0]);
        return 2;
    }
    const char *device = argc == 3 ? argv[1] : NULL;
    if (device && access(argv[2], R_OK) < 0) {
        fprintf(stderr, "Speaker WAV is unreadable: %s\n", argv[2]);
        device = NULL;
    }

    struct sigaction action = {0};
    action.sa_handler = on_signal;
    sigemptyset(&action.sa_mask);
    sigaction(SIGINT, &action, NULL);
    sigaction(SIGTERM, &action, NULL);

    if (wiringPiSetupGpio() < 0) {
        fprintf(stderr, "wiringPiSetupGpio failed\n");
        return 1;
    }
    pinMode(RED, OUTPUT);
    pinMode(GREEN, OUTPUT);
    pinMode(BLUE, OUTPUT);
    color(0, 0, 0);

    /* Keep stdin unbuffered so poll sees every newline-delimited command. */
    setvbuf(stdin, NULL, _IONBF, 0);
    struct pollfd input = {.fd = STDIN_FILENO, .events = POLLIN};
    char command[32];
    pid_t playback = 0;
    int warning_pending = 0;
    while (!stopping) {
        if (playback > 0) {
            int status;
            pid_t finished = waitpid(playback, &status, WNOHANG);
            if (finished > 0) {
                if (!WIFEXITED(status) || WEXITSTATUS(status) != 0)
                    fprintf(stderr, "Speaker playback failed on ALSA device %s\n", device);
                playback = 0;
            } else if (finished < 0 && errno != EINTR) {
                playback = 0;
            }
        }
        if (warning_pending && playback == 0) {
            warning_pending = 0;
            playback = play_warning(device, argv[2]);
        }

        int ready = poll(&input, 1, playback > 0 ? 250 : -1);
        if (ready < 0 && errno != EINTR) {
            perror("LED command poll");
            break;
        }
        if (ready <= 0)
            continue;
        if (!(input.revents & POLLIN) || !fgets(command, sizeof(command), stdin))
            break;

        switch (command[0]) {
        case 'A':
            if (device) {
                if (playback == 0)
                    playback = play_warning(device, argv[2]);
                else
                    warning_pending = 1;
            }
            break;
        case 'R': color(1, 0, 0); break;
        case 'G': color(0, 1, 0); break;
        case 'B': color(0, 0, 1); break;
        default:  color(0, 0, 0); break;
        }
    }
    color(0, 0, 0);
    if (playback > 0) {
        kill(playback, SIGKILL);
        while (waitpid(playback, NULL, 0) < 0 && errno == EINTR) {
        }
    }
    return 0;
}
