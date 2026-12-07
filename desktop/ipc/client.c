/* One request on the shell's display/config-specific AF_UNIX socket.
 * Exit 2 only if it is safe for the wrapper to try qs ipc. The wrapper's
 * timeout covers connect, send and receive together. */
#include <errno.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

static int write_all(int fd, const char *data, size_t size) {
    while (size) {
        ssize_t n = write(fd, data, size);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) return -1;
        data += n;
        size -= (size_t)n;
    }
    return 0;
}

int main(int argc, char **argv) {
    struct sockaddr_un addr = {.sun_family = AF_UNIX};
    if (argc < 4 || strlen(argv[1]) >= sizeof addr.sun_path) return 2;
    strcpy(addr.sun_path, argv[1]);
    size_t size = 0;
    for (int i = 2; i < argc; ++i) {
        if (strpbrk(argv[i], "\036\037")) return 2;
        size += strlen(argv[i]) + 1;
    }
    char *request = malloc(size);
    if (!request) return 1;
    char *field = request;
    for (int i = 2; i < argc; ++i) {
        size_t len = strlen(argv[i]);
        memcpy(field, argv[i], len);
        field += len;
        *field++ = i + 1 == argc ? '\036' : '\037';
    }

    int fd = socket(AF_UNIX, SOCK_STREAM, 0);
    if (fd < 0 || connect(fd, (struct sockaddr *)&addr, sizeof addr) < 0) return 2;
    if (write_all(fd, request, size) < 0) return 1;
    free(request);

    FILE *stream = fdopen(fd, "r");
    if (!stream) return 1;
    char *reply = NULL;
    size_t capacity = 0;
    ssize_t n = getdelim(&reply, &capacity, '\036', stream);
    if (n <= 0 || reply[n - 1] != '\036') return 1;
    if (n == 5 && !memcmp(reply, "SKIP\036", 5)) return 2;
    if (n < 4 || memcmp(reply, "OK\037", 3)) return 1;
    return write_all(STDOUT_FILENO, reply + 3, (size_t)n - 4) < 0;
}
