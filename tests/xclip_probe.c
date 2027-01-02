#define _DEFAULT_SOURCE
// Independent X11 CLIPBOARD probe used by physical clipboard parity tests.
// This is test-only oracle code; the application implementation does not depend on it.
#include <X11/Xlib.h>
#include <X11/Xatom.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/select.h>
#include <time.h>
#include <unistd.h>

static void serve(Display *display, Window window, const unsigned char *data, size_t data_len, Atom data_target, Atom utf8, Atom targets, Atom clipboard, unsigned long delay_ms) {
    (void)window;
    XEvent event;
    for (;;) {
        XNextEvent(display, &event);
        if (event.type != SelectionRequest || event.xselectionrequest.selection != clipboard) {
            continue;
        }
        const char *log_path = getenv("XCLIP_PROBE_LOG");
        if (log_path != NULL) {
            FILE *log = fopen(log_path, "a");
            if (log != NULL) {
                struct timespec now;
                clock_gettime(CLOCK_MONOTONIC, &now);
                fprintf(log, "%ld.%03ld pid=%ld target=%lu\n", (long)now.tv_sec, now.tv_nsec / 1000000L, (long)getpid(), (unsigned long)event.xselectionrequest.target);
                fclose(log);
            }
        }
        if (delay_ms > 0) {
            usleep(delay_ms * 1000ul);
        }
        XSelectionRequestEvent *request = &event.xselectionrequest;
        Atom property = request->property ? request->property : XA_PRIMARY;
        int served = 0;
        if (request->target == data_target || (data_target == utf8 && request->target == XA_STRING)) {
            XChangeProperty(display, request->requestor, property, request->target, 8,
                            PropModeReplace, data, (int)data_len);
            served = 1;
        } else if (request->target == targets) {
            Atom values[2] = { targets, data_target };
            XChangeProperty(display, request->requestor, property, XA_ATOM, 32,
                            PropModeReplace, (const unsigned char *)values, 2);
            served = 1;
        }
        if (!served) {
            property = None;
        }
        XSelectionEvent notify;
        memset(&notify, 0, sizeof(notify));
        notify.type = SelectionNotify;
        notify.display = request->display;
        notify.requestor = request->requestor;
        notify.selection = request->selection;
        notify.target = request->target;
        notify.property = property;
        notify.time = request->time;
        XSendEvent(display, request->requestor, True, 0, (XEvent *)&notify);
        XFlush(display);
    }
}

int main(int argc, char **argv) {
    if (argc < 2) {
        return 99;
    }
    Display *display = XOpenDisplay(NULL);
    if (!display) {
        fprintf(stderr, "no display\n");
        return 2;
    }
    Atom clipboard = XInternAtom(display, "CLIPBOARD", False);
    Atom utf8 = XInternAtom(display, "UTF8_STRING", False);
    Atom targets = XInternAtom(display, "TARGETS", False);
    Atom property_atom = XInternAtom(display, "XCLIP_PROBE_DATA", False);
    Window window = XCreateSimpleWindow(display, DefaultRootWindow(display), 0, 0, 1, 1, 0, 0, 0);
    if (window == None) {
        return 3;
    }

    if (argc >= 3 && strcmp(argv[1], "write") == 0) {
        XSetSelectionOwner(display, clipboard, window, CurrentTime);
        XFlush(display);
        if (XGetSelectionOwner(display, clipboard) != window) {
            return 4;
        }
        serve(display, window, (const unsigned char *)argv[2], strlen(argv[2]), utf8, utf8, targets, clipboard, 0);
        return 0;
    }

    if (argc >= 4 && strcmp(argv[1], "writedelay") == 0) {
        unsigned long delay_ms = strtoul(argv[3], NULL, 10);
        XSetSelectionOwner(display, clipboard, window, CurrentTime);
        XFlush(display);
        if (XGetSelectionOwner(display, clipboard) != window) {
            return 4;
        }
        serve(display, window, (const unsigned char *)argv[2], strlen(argv[2]), utf8, utf8, targets, clipboard, delay_ms);
        return 0;
    }

    if (argc >= 4 && strcmp(argv[1], "writeimagedelay") == 0) {
        unsigned long delay_ms = strtoul(argv[3], NULL, 10);
        FILE *file = fopen(argv[2], "rb");
        if (!file) {
            return 9;
        }
        if (fseek(file, 0, SEEK_END) != 0) {
            fclose(file);
            return 10;
        }
        long size = ftell(file);
        if (size < 0 || fseek(file, 0, SEEK_SET) != 0) {
            fclose(file);
            return 11;
        }
        unsigned char *bytes = malloc((size_t)size ? (size_t)size : 1u);
        if (!bytes) {
            fclose(file);
            return 12;
        }
        if (size > 0 && fread(bytes, 1, (size_t)size, file) != (size_t)size) {
            fclose(file);
            free(bytes);
            return 13;
        }
        fclose(file);
        Atom png = XInternAtom(display, "image/png", False);
        XSetSelectionOwner(display, clipboard, window, CurrentTime);
        XFlush(display);
        if (XGetSelectionOwner(display, clipboard) != window) {
            free(bytes);
            return 4;
        }
        serve(display, window, bytes, (size_t)size, png, utf8, targets, clipboard, delay_ms);
        free(bytes);
        return 0;
    }

    if (argc >= 3 && strcmp(argv[1], "writeimage") == 0) {
        FILE *file = fopen(argv[2], "rb");
        if (!file) {
            return 9;
        }
        if (fseek(file, 0, SEEK_END) != 0) {
            fclose(file);
            return 10;
        }
        long size = ftell(file);
        if (size < 0 || fseek(file, 0, SEEK_SET) != 0) {
            fclose(file);
            return 11;
        }
        unsigned char *bytes = malloc((size_t)size ? (size_t)size : 1u);
        if (!bytes) {
            fclose(file);
            return 12;
        }
        if (size > 0 && fread(bytes, 1, (size_t)size, file) != (size_t)size) {
            fclose(file);
            free(bytes);
            return 13;
        }
        fclose(file);
        Atom png = XInternAtom(display, "image/png", False);
        XSetSelectionOwner(display, clipboard, window, CurrentTime);
        XFlush(display);
        if (XGetSelectionOwner(display, clipboard) != window) {
            free(bytes);
            return 4;
        }
        serve(display, window, bytes, (size_t)size, png, utf8, targets, clipboard, 0);
        free(bytes);
        return 0;
    }

    if (strcmp(argv[1], "read") == 0) {
        if (XGetSelectionOwner(display, clipboard) == None) {
            return 5;
        }
        XConvertSelection(display, clipboard, utf8, property_atom, window, CurrentTime);
        XFlush(display);
        int got = 0;
        int refused = 0;
        time_t end = time(NULL) + 3;
        while (!got && time(NULL) < end) {
            int fd = ConnectionNumber(display);
            fd_set set;
            FD_ZERO(&set);
            FD_SET(fd, &set);
            struct timeval tv = { 1, 0 };
            if (select(fd + 1, &set, NULL, NULL, &tv) <= 0) {
                continue;
            }
            while (XPending(display) > 0) {
                XEvent event;
                XNextEvent(display, &event);
                if (event.type == SelectionNotify && event.xselection.selection == clipboard) {
                    got = 1;
                    refused = event.xselection.property == None;
                    break;
                }
            }
        }
        if (!got || refused) {
            return 6;
        }
        Atom actual_type = None;
        int format = 0;
        unsigned long count = 0;
        unsigned long after = 0;
        unsigned char *data = NULL;
        if (XGetWindowProperty(display, window, property_atom, 0, 1 << 20, True,
                               AnyPropertyType, &actual_type, &format, &count, &after, &data) != Success) {
            return 7;
        }
        if (!data || format != 8) {
            return 8;
        }
        fwrite(data, 1, count, stdout);
        XFree(data);
        return 0;
    }
    return 98;
}
