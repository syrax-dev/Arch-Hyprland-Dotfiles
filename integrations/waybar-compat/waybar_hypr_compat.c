#define _GNU_SOURCE
#include <dlfcn.h>
#include <unistd.h>
#include <string.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/socket.h>

static ssize_t (*real_write)(int fd, const void *buf, size_t count) = NULL;
static ssize_t (*real_send)(int fd, const void *buf, size_t count, int flags) = NULL;

static void setup_real(void) {
    if (!real_write) real_write = dlsym(RTLD_NEXT, "write");
    if (!real_send)  real_send  = dlsym(RTLD_NEXT, "send");
}

static int translate_dispatch(const void *buf, size_t count, char *out, size_t out_cap) {
    if (count < 9 || !buf) return 0;
    const char *p = (const char *)buf;

    // Check if buffer contains "dispatch " anywhere at beginning
    // Sometimes it may have flag prefix like "/dispatch " or "dispatch "
    const char *dispatch_ptr = NULL;
    if (strncmp(p, "dispatch ", 9) == 0) {
        dispatch_ptr = p + 9;
    } else if (strncmp(p, "/dispatch ", 10) == 0) {
        dispatch_ptr = p + 10;
    }

    if (!dispatch_ptr) return 0;

    size_t cmd_len = count - (dispatch_ptr - p);

    if (strncmp(dispatch_ptr, "workspace ", 10) == 0) {
        const char *arg = dispatch_ptr + 10;
        char clean[256];
        size_t len = cmd_len - 10;
        if (len >= sizeof(clean)) len = sizeof(clean) - 1;
        memcpy(clean, arg, len);
        clean[len] = '\0';
        while (len > 0 && (clean[len-1] == '\n' || clean[len-1] == '\r' || clean[len-1] == ' ')) {
            clean[--len] = '\0';
        }
        return snprintf(out, out_cap, "/dispatch hl.dsp.focus({ workspace = \"%s\" })\n", clean);
    }

    if (strncmp(dispatch_ptr, "focusworkspaceoncurrentmonitor ", 31) == 0) {
        const char *arg = dispatch_ptr + 31;
        char clean[256];
        size_t len = cmd_len - 31;
        if (len >= sizeof(clean)) len = sizeof(clean) - 1;
        memcpy(clean, arg, len);
        clean[len] = '\0';
        while (len > 0 && (clean[len-1] == '\n' || clean[len-1] == '\r' || clean[len-1] == ' ')) {
            clean[--len] = '\0';
        }
        return snprintf(out, out_cap, "/dispatch hl.dsp.focus({ workspace = \"%s\", on_current_monitor = true })\n", clean);
    }

    if (strncmp(dispatch_ptr, "togglespecialworkspace", 22) == 0) {
        const char *arg = dispatch_ptr + 22;
        if (*arg == ' ') arg++;
        char clean[256];
        size_t len = strlen(arg);
        if (len >= sizeof(clean)) len = sizeof(clean) - 1;
        memcpy(clean, arg, len);
        clean[len] = '\0';
        while (len > 0 && (clean[len-1] == '\n' || clean[len-1] == '\r' || clean[len-1] == ' ')) {
            clean[--len] = '\0';
        }
        if (clean[0] == '\0') {
            return snprintf(out, out_cap, "/dispatch hl.dsp.workspace.toggle_special()\n");
        } else {
            return snprintf(out, out_cap, "/dispatch hl.dsp.workspace.toggle_special(\"%s\")\n", clean);
        }
    }

    return 0;
}

ssize_t write(int fd, const void *buf, size_t count) {
    setup_real();
    char translated[1024];
    int len = translate_dispatch(buf, count, translated, sizeof(translated));
    if (len > 0) {
        ssize_t res = real_write(fd, translated, (size_t)len);
        if (res > 0) return count;
        return res;
    }
    return real_write(fd, buf, count);
}

ssize_t send(int fd, const void *buf, size_t count, int flags) {
    setup_real();
    char translated[1024];
    int len = translate_dispatch(buf, count, translated, sizeof(translated));
    if (len > 0) {
        ssize_t res = real_send(fd, translated, (size_t)len, flags);
        if (res > 0) return count;
        return res;
    }
    return real_send(fd, buf, count, flags);
}
