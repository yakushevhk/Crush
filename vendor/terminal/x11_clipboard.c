// MIT License — terminal package Linux X11 clipboard integration.
//
// Implements the same small ownership model Crush's upstream clipboard backend uses on X11:
// each write creates a short-lived owner window and a serving thread; a later owner sends
// SelectionClear and ends that thread. Reads use an independent connection and a bounded wait.
#define _DEFAULT_SOURCE
#include <stdint.h>
#include <stddef.h>

#if defined(__linux__) && defined(__has_include)
#if __has_include(<X11/Xlib.h>) && __has_include(<X11/Xatom.h>)
#define CRUSH_TERMINAL_X11 1
#endif
#endif

#if defined(CRUSH_TERMINAL_X11)
#include <X11/Xlib.h>
#include <X11/Xatom.h>
#include <pthread.h>
#include <stdlib.h>
#include <string.h>
#include <sys/select.h>
#include <unistd.h>

#if defined(__ELF__) && (defined(__clang__) || defined(__GNUC__))
#define CRUSH_XCLIP_DEP_CAT_(a, b) a##b
#define CRUSH_XCLIP_DEP_CAT(a, b) CRUSH_XCLIP_DEP_CAT_(a, b)
#define CRUSH_XCLIP_DEP_LIB(lib) \
    static const char CRUSH_XCLIP_DEP_CAT(crush_xclip_deplib_, __LINE__)[] \
        __attribute__((used, section(".blood.deplibs"), aligned(1))) = lib
#else
#define CRUSH_XCLIP_DEP_LIB(lib) extern int crush_xclip_deplib_unused(void)
#endif
CRUSH_XCLIP_DEP_LIB("X11");

static pthread_once_t xclip_threads_once = PTHREAD_ONCE_INIT;
static pthread_mutex_t xclip_read_mutex = PTHREAD_MUTEX_INITIALIZER;
static int xclip_threads_ready = 0;

static int xclip_error_handler(Display *display, XErrorEvent *event) {
    (void)display;
    (void)event;
    return 0;
}

static void xclip_init_threads(void) {
    xclip_threads_ready = XInitThreads() != 0;
    if (xclip_threads_ready) {
        XSetErrorHandler(xclip_error_handler);
    }
}

typedef struct {
    Display *display;
    Window window;
    Atom clipboard;
    Atom targets;
    Atom utf8;
    unsigned char *data;
    size_t len;
} XClipServe;

static int xclip_connect(Display **display, Window *window, Atom *clipboard, Atom *targets, Atom *utf8) {
    Display *d = XOpenDisplay(NULL);
    if (d == NULL) {
        return 0;
    }
    Window w = XCreateSimpleWindow(d, DefaultRootWindow(d), 0, 0, 1, 1, 0, 0, 0);
    if (w == None) {
        XCloseDisplay(d);
        return 0;
    }
    *display = d;
    *window = w;
    *clipboard = XInternAtom(d, "CLIPBOARD", False);
    *targets = XInternAtom(d, "TARGETS", False);
    *utf8 = XInternAtom(d, "UTF8_STRING", False);
    return *clipboard != None && *targets != None && *utf8 != None;
}

static void xclip_answer_request(XClipServe *serve, XSelectionRequestEvent *request) {
    Atom property = request->property;
    if (property == None) {
        property = XA_PRIMARY;
    }
    int served = 0;
    if (request->target == serve->targets) {
        Atom atoms[2] = { serve->targets, serve->utf8 };
        XChangeProperty(serve->display, request->requestor, property, XA_ATOM, 32,
                        PropModeReplace, (const unsigned char *)atoms, 2);
    } else if (request->target == serve->utf8) {
        if (serve->len <= (size_t)INT32_MAX) {
            XChangeProperty(serve->display, request->requestor, property, serve->utf8, 8,
                            PropModeReplace, serve->data, (int)serve->len);
            served = 1;
        }
    }
    if (request->target != serve->targets && !served) {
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
    XSendEvent(serve->display, request->requestor, True, 0, (XEvent *)&notify);
    XFlush(serve->display);
}

static void *xclip_serve_thread(void *opaque) {
    XClipServe *serve = (XClipServe *)opaque;
    XEvent event;
    for (;;) {
        if (XNextEvent(serve->display, &event) != 0) {
            break;
        }
        if (event.type == SelectionClear) {
            break;
        }
        if (event.type == SelectionRequest && event.xselectionrequest.selection == serve->clipboard) {
            xclip_answer_request(serve, &event.xselectionrequest);
        }
    }
    XCloseDisplay(serve->display);
    free(serve->data);
    free(serve);
    return NULL;
}

typedef struct {
    unsigned char *data;
    size_t len;
} XClipRead;

// Reads one selection target exactly once into heap memory. Returning an opaque handle lets the
// Blood caller size its own vector after the single X11 conversion instead of probing with one
// conversion and copying with a second conversion (which doubles slow-owner latency).
static int xclip_read_bytes_dynamic(const char *target_name, unsigned char **data_out, size_t *len_out) {
    *data_out = NULL;
    *len_out = 0;
    Display *d = NULL;
    Window w = None;
    Atom clipboard = None, targets = None, utf8 = None;
    if (!xclip_connect(&d, &w, &clipboard, &targets, &utf8)) {
        return -1;
    }
    Atom property_atom = XInternAtom(d, "CRUSH_CLIPBOARD_DATA", False);
    Atom target = XInternAtom(d, target_name, False);
    Window owner = XGetSelectionOwner(d, clipboard);
    if (owner == None) {
        XCloseDisplay(d);
        return 0;
    }

    XConvertSelection(d, clipboard, target, property_atom, w, CurrentTime);
    XFlush(d);

    int got_notify = 0;
    int refused = 0;
    long deadline_us = 5000000;
    while (!got_notify && deadline_us > 0) {
        int fd = ConnectionNumber(d);
        fd_set read_set;
        FD_ZERO(&read_set);
        FD_SET(fd, &read_set);
        struct timeval tv;
        tv.tv_sec = deadline_us / 1000000;
        tv.tv_usec = deadline_us % 1000000;
        int ready = select(fd + 1, &read_set, NULL, NULL, &tv);
        if (ready < 0) {
            XCloseDisplay(d);
            return -1;
        }
        if (ready == 0) {
            break;
        }
        while (XPending(d) > 0) {
            XEvent event;
            XNextEvent(d, &event);
            if (event.type == SelectionNotify && event.xselection.selection == clipboard) {
                got_notify = 1;
                refused = event.xselection.property == None;
                break;
            }
        }
        deadline_us -= 10000;
    }
    if (!got_notify) {
        XCloseDisplay(d);
        return -1;
    }
    if (refused) {
        XCloseDisplay(d);
        return 0;
    }

    unsigned char *data = NULL;
    size_t total = 0;
    size_t offset = 0;
    int failed = 0;
    for (;;) {
        Atom actual_type = None;
        int actual_format = 0;
        unsigned long item_count = 0;
        unsigned long bytes_after = 0;
        unsigned char *chunk = NULL;
        int rc = XGetWindowProperty(d, w, property_atom, (long)(offset / 4), 4096, False,
                                    AnyPropertyType, &actual_type, &actual_format,
                                    &item_count, &bytes_after, &chunk);
        if (rc != Success) {
            failed = 1;
            break;
        }
        size_t chunk_len = 0;
        if (actual_format == 8) {
            chunk_len = (size_t)item_count;
        } else if (actual_format == 16) {
            chunk_len = (size_t)item_count * 2u;
        } else if (actual_format == 32) {
            chunk_len = (size_t)item_count * 4u;
        }
        if (chunk != NULL) {
            if (chunk_len > SIZE_MAX - total) {
                failed = 1;
                XFree(chunk);
                break;
            }
            if (chunk_len > 0) {
                unsigned char *grown = (unsigned char *)realloc(data, total + chunk_len);
                if (grown == NULL) {
                    failed = 1;
                    XFree(chunk);
                    break;
                }
                data = grown;
                memcpy(data + total, chunk, chunk_len);
            }
            total += chunk_len;
            offset += chunk_len;
            XFree(chunk);
        }
        if (bytes_after == 0) {
            break;
        }
    }
    XDeleteProperty(d, w, property_atom);
    XFlush(d);
    XCloseDisplay(d);
    if (failed) {
        free(data);
        return -1;
    }
    if (total == 0) {
        free(data);
        return 0;
    }
    *data_out = data;
    *len_out = total;
    return 1;
}

static uint64_t xclip_open_read(const char *target_name) {
    pthread_once(&xclip_threads_once, xclip_init_threads);
    if (!xclip_threads_ready) {
        return 0;
    }
    XClipRead *read = (XClipRead *)calloc(1, sizeof(XClipRead));
    if (read == NULL) {
        return 0;
    }
    // golang.design/x/clipboard serializes Read calls process-wide. Keep the
    // same ordering when independent paste workers race for one slow owner.
    pthread_mutex_lock(&xclip_read_mutex);
    int rc = xclip_read_bytes_dynamic(target_name, &read->data, &read->len);
    pthread_mutex_unlock(&xclip_read_mutex);
    if (rc != 1) {
        free(read->data);
        free(read);
        return 0;
    }
    return (uint64_t)(uintptr_t)read;
}

// Returns 1 when data was read (possibly zero-length), 0 for empty/no format, and -1 for
// unavailable or transport failure. `out == NULL` probes the byte length without copying.
static int xclip_read_bytes(const char *target_name, unsigned char *out, size_t cap, size_t *len_out) {
    *len_out = 0;
    Display *d = NULL;
    Window w = None;
    Atom clipboard = None, targets = None, utf8 = None;
    if (!xclip_connect(&d, &w, &clipboard, &targets, &utf8)) {
        return -1;
    }
    Atom property_atom = XInternAtom(d, "CRUSH_CLIPBOARD_DATA", False);
    Atom target = XInternAtom(d, target_name, False);
    Window owner = XGetSelectionOwner(d, clipboard);
    if (owner == None) {
        XCloseDisplay(d);
        return 0;
    }

    XConvertSelection(d, clipboard, target, property_atom, w, CurrentTime);
    XFlush(d);

    int got_notify = 0;
    int refused = 0;
    long deadline_us = 5000000;
    while (!got_notify && deadline_us > 0) {
        int fd = ConnectionNumber(d);
        fd_set read_set;
        FD_ZERO(&read_set);
        FD_SET(fd, &read_set);
        struct timeval tv;
        tv.tv_sec = deadline_us / 1000000;
        tv.tv_usec = deadline_us % 1000000;
        int ready = select(fd + 1, &read_set, NULL, NULL, &tv);
        if (ready < 0) {
            XCloseDisplay(d);
            return -1;
        }
        if (ready == 0) {
            break;
        }
        while (XPending(d) > 0) {
            XEvent event;
            XNextEvent(d, &event);
            if (event.type == SelectionNotify && event.xselection.selection == clipboard) {
                got_notify = 1;
                refused = event.xselection.property == None;
                break;
            }
        }
        // select(2) reports the timeout actually waited; use a coarse decrement because
        // clipboard reads are bounded, not real-time operations.
        deadline_us -= 10000;
    }
    if (!got_notify) {
        XCloseDisplay(d);
        return -1;
    }
    if (refused) {
        XCloseDisplay(d);
        return 0;
    }

    size_t total = 0;
    size_t offset = 0;
    int truncated = 0;
    for (;;) {
        Atom actual_type = None;
        int actual_format = 0;
        unsigned long item_count = 0;
        unsigned long bytes_after = 0;
        unsigned char *chunk = NULL;
        int rc = XGetWindowProperty(d, w, property_atom, (long)(offset / 4), 4096, False,
                                    AnyPropertyType, &actual_type, &actual_format,
                                    &item_count, &bytes_after, &chunk);
        if (rc != Success) {
            XCloseDisplay(d);
            return -1;
        }
        size_t chunk_len = 0;
        if (actual_format == 8) {
            chunk_len = (size_t)item_count;
        } else if (actual_format == 16) {
            chunk_len = (size_t)item_count * 2u;
        } else if (actual_format == 32) {
            chunk_len = (size_t)item_count * 4u;
        }
        if (chunk != NULL) {
            if (out != NULL && cap > 0 && total < cap) {
                size_t take = chunk_len;
                if (take > cap - total) {
                    take = cap - total;
                    truncated = 1;
                }
                memcpy(out + total, chunk, take);
            } else if (out != NULL && cap > 0 && chunk_len > 0) {
                truncated = 1;
            }
            total += chunk_len;
            offset += chunk_len;
            XFree(chunk);
        }
        if (bytes_after == 0) {
            break;
        }
    }
    XDeleteProperty(d, w, property_atom);
    XFlush(d);
    XCloseDisplay(d);
    if (truncated) {
        return -2;
    }
    *len_out = total;
    return total == 0 ? 0 : 1;
}

uint64_t blood_xclip_available(void) {
    pthread_once(&xclip_threads_once, xclip_init_threads);
    if (!xclip_threads_ready) {
        return 0;
    }
    Display *d = XOpenDisplay(NULL);
    if (d == NULL) {
        return 0;
    }
    XCloseDisplay(d);
    return 1;
}

uint64_t blood_xclip_read_text_open(void) {
    return xclip_open_read("UTF8_STRING");
}

uint64_t blood_xclip_read_image_open(void) {
    return xclip_open_read("image/png");
}

uint64_t blood_xclip_read_len(uint64_t handle) {
    XClipRead *read = (XClipRead *)(uintptr_t)handle;
    if (read == NULL) {
        return 0;
    }
    return (uint64_t)read->len;
}

uint64_t blood_xclip_read_copy(uint64_t handle, uint8_t *out, uint64_t cap) {
    XClipRead *read = (XClipRead *)(uintptr_t)handle;
    if (read == NULL || out == NULL || cap < read->len) {
        return 0;
    }
    memcpy(out, read->data, read->len);
    return (uint64_t)read->len;
}

uint64_t blood_xclip_read_close(uint64_t handle) {
    XClipRead *read = (XClipRead *)(uintptr_t)handle;
    if (read == NULL) {
        return 0;
    }
    free(read->data);
    free(read);
    return 1;
}

uint64_t blood_xclip_write_text(const uint8_t *data, uint64_t len) {
    pthread_once(&xclip_threads_once, xclip_init_threads);
    if (!xclip_threads_ready) {
        return 0;
    }
    for (int attempt = 0; attempt < 3; attempt++) {
        if (attempt > 0) {
            usleep(5000);
        }
        Display *d = NULL;
        Window w = None;
        Atom clipboard = None, targets = None, utf8 = None;
        if (!xclip_connect(&d, &w, &clipboard, &targets, &utf8)) {
            continue;
        }
        XSetSelectionOwner(d, clipboard, w, CurrentTime);
        XFlush(d);
        if (XGetSelectionOwner(d, clipboard) != w) {
            XCloseDisplay(d);
            continue;
        }

        XClipServe *serve = (XClipServe *)calloc(1, sizeof(XClipServe));
        if (serve == NULL) {
            XCloseDisplay(d);
            continue;
        }
        serve->display = d;
        serve->window = w;
        serve->clipboard = clipboard;
        serve->targets = targets;
        serve->utf8 = utf8;
        serve->len = (size_t)len;
        if (len > 0) {
            serve->data = (unsigned char *)malloc((size_t)len);
            if (serve->data == NULL) {
                free(serve);
                XCloseDisplay(d);
                continue;
            }
            memcpy(serve->data, data, (size_t)len);
        }
        pthread_t thread;
        if (pthread_create(&thread, NULL, xclip_serve_thread, serve) != 0) {
            free(serve->data);
            free(serve);
            XCloseDisplay(d);
            continue;
        }
        pthread_detach(thread);

        if (len == 0) {
            return 1;
        }
        size_t got_len = 0;
        int read_rc = xclip_read_bytes("UTF8_STRING", NULL, 0, &got_len);
        if (read_rc > 0 && got_len == (size_t)len) {
            unsigned char *verify = (unsigned char *)malloc((size_t)len);
            if (verify != NULL) {
                size_t verify_len = 0;
                read_rc = xclip_read_bytes("UTF8_STRING", verify, (size_t)len, &verify_len);
                int same = read_rc > 0 && verify_len == (size_t)len && memcmp(verify, data, (size_t)len) == 0;
                free(verify);
                if (same) {
                    return 1;
                }
            }
        }
    }
    return 0;
}

#else

uint64_t blood_xclip_available(void) { return 0; }
uint64_t blood_xclip_read_text_open(void) { return 0; }
uint64_t blood_xclip_read_image_open(void) { return 0; }
uint64_t blood_xclip_read_len(uint64_t handle) {
    (void)handle;
    return 0;
}
uint64_t blood_xclip_read_copy(uint64_t handle, uint8_t *out, uint64_t cap) {
    (void)handle;
    (void)out;
    (void)cap;
    return 0;
}
uint64_t blood_xclip_read_close(uint64_t handle) {
    (void)handle;
    return 0;
}
uint64_t blood_xclip_write_text(const uint8_t *data, uint64_t len) {
    (void)data;
    (void)len;
    return 0;
}

#endif
