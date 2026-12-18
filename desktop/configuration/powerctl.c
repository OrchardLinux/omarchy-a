/*
 * omarchy-powerctl: tell omarchy-powerd about the session (idle, blank, wake,
 * lock, dim, undim, unlocked, idle-config, blank-config) or query it (input,
 * status).
 *
 * input: exit 0 while the panel is lit, 3 while it is dark (a dark screen
 * ignores taps), 1 on unknown or error. See docs/power-and-lock.md.
 */
#define _POSIX_C_SOURCE 200809L

#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <sys/un.h>
#include <unistd.h>

#define DEFAULT_SOCK "/run/omarchy-powerd.sock"
#define TIMEOUT_SEC  3

int main(int argc, char *argv[]) {
    if (argc < 2 || !argv[1][0]) {
        fprintf(stderr, "omarchy-powerctl: missing command\n");
        return 1;
    }

    const char *sock_path = getenv("OMARCHY_POWERD_SOCK");
    if (!sock_path || !*sock_path)
        sock_path = DEFAULT_SOCK;

    struct sockaddr_un addr;
    memset(&addr, 0, sizeof(addr));
    addr.sun_family = AF_UNIX;
    if (strlen(sock_path) >= sizeof(addr.sun_path)) {
        fprintf(stderr, "omarchy-powerctl: socket path too long\n");
        return 1;
    }
    memcpy(addr.sun_path, sock_path, strlen(sock_path) + 1);

    int fd = socket(AF_UNIX, SOCK_STREAM, 0);
    if (fd < 0) {
        fprintf(stderr, "omarchy-powerctl: %s\n", strerror(errno));
        return 1;
    }

    struct timeval tv = { .tv_sec = TIMEOUT_SEC, .tv_usec = 0 };
    setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
    setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));

    if (connect(fd, (struct sockaddr *)&addr, sizeof(addr)) < 0) {
        fprintf(stderr, "omarchy-powerctl: %s\n", strerror(errno));
        close(fd);
        return 1;
    }

    size_t len = strlen(argv[1]);
    char msg[256];
    if (len + 1 >= sizeof(msg)) {
        fprintf(stderr, "omarchy-powerctl: command too long\n");
        close(fd);
        return 1;
    }
    memcpy(msg, argv[1], len);
    msg[len] = '\n';

    size_t sent = 0;
    while (sent < len + 1) {
        ssize_t n = send(fd, msg + sent, (len + 1) - sent, MSG_NOSIGNAL);
        if (n < 0) {
            if (errno == EINTR)
                continue;
            fprintf(stderr, "omarchy-powerctl: %s\n", strerror(errno));
            close(fd);
            return 1;
        }
        sent += (size_t)n;
    }

    char buf[65];
    ssize_t r;
    do {
        r = recv(fd, buf, 64, 0);
    } while (r < 0 && errno == EINTR);
    close(fd);
    if (r < 0) {
        fprintf(stderr, "omarchy-powerctl: %s\n", strerror(errno));
        return 1;
    }
    buf[r] = '\0';

    char *start = buf;
    while (*start == ' ' || *start == '\t' || *start == '\r' || *start == '\n')
        start++;
    char *end = start + strlen(start);
    while (end > start && (end[-1] == ' ' || end[-1] == '\t' || end[-1] == '\r' || end[-1] == '\n'))
        *--end = '\0';

    printf("%s\n", start);
    if (strcmp(start, "dark") == 0)
        return 3;
    if (strcmp(start, "unknown") == 0)
        return 1;
    return 0;
}
